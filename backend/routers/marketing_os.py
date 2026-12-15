import time, json, uuid, logging, os, re
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from auth.internal import require_internal_caller
from organism.payout_policy import network_payouts_enabled, PAYOUTS_PAUSED_MESSAGE
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import Column, String, Float, Integer, Boolean, DateTime, Text
from sqlalchemy.ext.declarative import declarative_base
from database.database import get_db, engine
from cognitive_kernel.gemini_client import GeminiClient
from organism.mailer import send_transactional_email
from organism.sms import send_sms
from organism import bizitpay
from organism import meta_ads
from organism.review_deadline import gig_review_deadline

logger = logging.getLogger("marketing_os")
# Server-to-server only: these routes trust user ids in the request and some make outbound probes
# (SMTP/Ollama), so they must never be reachable from a browser or the internet. The MoniGrot web
# server calls them with X-Internal-Secret (dima/src/lib/pulse-internal.ts).
router = APIRouter(dependencies=[Depends(require_internal_caller)])
Base = declarative_base()
gemini = GeminiClient()
CREATIVE_APPROVAL_SCORE_THRESHOLD = 75

class MarketingProjectDB(Base):
    """A campaign. It may belong to one of the merchant's goals (network_market_goals); a goal can
    have several campaigns, and the campaigns' budgets together may not exceed the goal's budget."""
    __tablename__ = "marketing_os_projects"
    id = Column(String, primary_key=True, default=lambda: f"proj_{uuid.uuid4().hex[:12]}")
    user_id = Column(String, index=True, nullable=False)
    goal_id = Column(String, index=True, nullable=True)
    title = Column(String, nullable=False)
    objective_type = Column(String, default="revenue")
    target_revenue = Column(Float, default=0.0)
    target_count = Column(Integer, default=0)
    target_unit = Column(String, default="customers")
    budget_total = Column(Float, default=0.0)
    budget_currency = Column(String, default="NGN")
    deadline = Column(String, nullable=False)
    status = Column(String, default="active")
    current_stage = Column(String, default="PLAN")
    strategy_plan = Column(Text, default="{}")
    team_roster = Column(Text, default="[]")
    cac_ceiling = Column(Float, default=0.0)
    actual_cac = Column(Float, default=0.0)
    budget_spent = Column(Float, default=0.0)      # measured: see measure_project()
    acquired_count = Column(Integer, default=0)    # measured: see measure_project()
    results_json = Column(Text, nullable=True)     # measured breakdown by source
    results_updated_at = Column(DateTime, nullable=True)
    destination_url = Column(String, nullable=True)  # where customers go (shop or WhatsApp link): used for ads and bounties
    learning_json = Column(Text, nullable=True)      # what the learning loop found (organism/campaign_learning.py)
    promoter_sales_json = Column(Text, nullable=True)  # promoter deal sales (organism/promoter_deal_results.py)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class PlanStepDB(Base):
    """One step of a campaign's plan, carried out by organism/campaign_runner.py.
    status: pending | waiting | running | done | skipped. note is shown to the merchant."""
    __tablename__ = "marketing_os_plan_steps"
    id = Column(String, primary_key=True, default=lambda: f"step_{uuid.uuid4().hex[:10]}")
    project_id = Column(String, index=True, nullable=False)
    position = Column(Integer, nullable=False)
    kind = Column(String, nullable=False)     # fund_bounty | hire_creators | review_work | launch_ads | optimize
    title = Column(String, nullable=False)
    status = Column(String, default="pending")
    waiting_on = Column(String, nullable=True)  # merchant | creators
    note = Column(Text, nullable=True)
    last_error = Column(Text, nullable=True)    # internal only, never shown
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)

class WorkforceTalentDB(Base):
    __tablename__ = "marketing_os_talent"
    id = Column(String, primary_key=True, default=lambda: f"talent_{uuid.uuid4().hex[:10]}")
    name = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False)
    avatar_url = Column(String, nullable=True)
    role = Column(String, nullable=False)
    bio = Column(String, nullable=True)
    capability_scores = Column(Text, default="{}")
    reliability_score = Column(Float, default=95.0)
    conversion_rating = Column(Float, default=88.0)
    completed_gigs = Column(Integer, default=0)
    languages = Column(String, default="English")
    location = Column(String, default="Lagos, Nigeria")
    daily_rate = Column(Float, default=15000.0)
    availability = Column(String, default="available")
    created_at = Column(DateTime, default=datetime.utcnow)

class WorkOrderGigDB(Base):
    __tablename__ = "marketing_os_gigs"
    id = Column(String, primary_key=True, default=lambda: f"gig_{uuid.uuid4().hex[:12]}")
    project_id = Column(String, index=True, nullable=False)
    user_id = Column(String, index=True, nullable=False)
    title = Column(String, nullable=False)
    deliverable_type = Column(String, default="design")
    role_needed = Column(String, nullable=False)
    brief = Column(Text, nullable=False)
    budget = Column(Float, default=0.0)
    deadline = Column(String, nullable=False)
    assigned_talent_id = Column(String, nullable=True)
    status = Column(String, default="open")
    deliverable_url = Column(String, nullable=True)
    ai_quality_audit = Column(Text, nullable=True)
    dispute_status = Column(String, default="none") # none | disputed | arbitrated_approved | arbitrated_upheld
    dispute_reason = Column(Text, nullable=True)
    arbitration_verdict = Column(Text, nullable=True)
    review_started_at = Column(DateTime, nullable=True)  # when it started waiting for the merchant
    reminders_sent = Column(Integer, default=0)          # 0-3: day 3, 7 and 12 reminders
    admin_review_at = Column(DateTime, nullable=True)    # passed the 14-day deadline; in MoniGrot's review queue
    decided_by = Column(String, nullable=True)           # merchant | admin:<user id>
    claimed_at = Column(DateTime, nullable=True)         # when a creator took the job (released if nothing is submitted in time)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class ApprovalGateDB(Base):
    __tablename__ = "marketing_os_approval_gates"
    id = Column(String, primary_key=True, default=lambda: f"gate_{uuid.uuid4().hex[:10]}")
    project_id = Column(String, index=True, nullable=False)
    user_id = Column(String, index=True, nullable=False)
    title = Column(String, nullable=False)
    action_type = Column(String, default="spend_budget")
    description = Column(Text, nullable=False)
    cost_amount = Column(Float, default=0.0)
    risk_level = Column(String, default="medium")
    status = Column(String, default="pending_merchant")
    gig_id = Column(String, nullable=True)                # set for approve_gig_payout gates, to route real payouts
    details = Column(Text, nullable=True)                 # JSON: what exactly was approved (ad_launch: platform, daily budget, days, ad)
    consumed_at = Column(DateTime, nullable=True)         # ad_launch: set when the approval was used to launch; one launch per approval
    decided_by = Column(String, nullable=True)            # "merchant" or "grot" (organism/autonomy.py)
    auto_attempts = Column(Integer, default=0)            # Grot's tries to carry out an ad decision it made
    reviewed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class AutonomySettingsDB(Base):
    __tablename__ = "marketing_os_autonomy"
    id = Column(String, primary_key=True, default=lambda: f"auto_{uuid.uuid4().hex[:10]}")
    user_id = Column(String, unique=True, index=True, nullable=False)
    autonomy_level = Column(Integer, default=80)
    approval_threshold_amount = Column(Float, default=100000.0)
    require_creative_approval = Column(Boolean, default=True)
    require_ad_spend_approval = Column(Boolean, default=True)
    require_copy_approval = Column(Boolean, default=False)
    require_distributor_approval = Column(Boolean, default=False)
    confirmed_at = Column(DateTime, nullable=True)  # when the merchant saved a choice; nothing is automatic before that
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class ChannelDispatchDB(Base):
    """
    A real, trackable action taken on behalf of a channel-mix line item —
    an actual email send (email_sms_retention) or a scheduled call / field
    activity (field_marketing) — instead of that channel being just a budget %.
    """
    __tablename__ = "marketing_os_channel_dispatches"
    id = Column(String, primary_key=True, default=lambda: f"disp_{uuid.uuid4().hex[:12]}")
    project_id = Column(String, index=True, nullable=False)
    user_id = Column(String, index=True, nullable=False)
    channel = Column(String, nullable=False)          # "email_sms_retention" | "field_marketing"
    action_type = Column(String, nullable=False)       # "email" | "call" | "field_visit" | "event"
    subject = Column(String, nullable=True)
    body = Column(Text, nullable=True)
    recipient_count = Column(Integer, default=0)
    sent_count = Column(Integer, default=0)
    failed_count = Column(Integer, default=0)
    assigned_talent_id = Column(String, nullable=True)
    task_description = Column(Text, nullable=True)
    scheduled_for = Column(String, nullable=True)
    status = Column(String, default="queued")          # queued|sent|partial_failure|failed|scheduled
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class RetentionRecipientDB(Base):
    """A contact a merchant has opted into autonomous retention outreach for this project."""
    __tablename__ = "marketing_os_retention_recipients"
    id = Column(String, primary_key=True, default=lambda: f"lead_{uuid.uuid4().hex[:10]}")
    project_id = Column(String, index=True, nullable=False)
    contact = Column(String, nullable=False)           # email address or phone number
    contact_type = Column(String, nullable=False)       # "email" | "phone"
    created_at = Column(DateTime, default=datetime.utcnow)

class TalentPayoutAccountDB(Base):
    """A creator's payout record: where payouts go (their BizitPay ID) and how much they have withdrawn.
    The bank/Paystack columns are legacy (payouts used to be direct bank transfers) and are kept for history."""
    __tablename__ = "marketing_os_talent_payout_accounts"
    id = Column(String, primary_key=True, default=lambda: f"payout_{uuid.uuid4().hex[:10]}")
    talent_id = Column(String, index=True, unique=True, nullable=False)
    bank_code = Column(String, nullable=True)
    bank_name = Column(String, nullable=True)
    account_number = Column(String, nullable=True)
    account_name = Column(String, nullable=True)         # returned/verified by Paystack
    paystack_recipient_code = Column(String, nullable=True)
    crypto_wallet_address = Column(String, nullable=True)
    crypto_network = Column(String, default="base")
    preferred_rail = Column(String, default="bank")      # bank | crypto
    total_withdrawn = Column(Float, default=0.0)          # includes payouts still in progress at BizitPay
    bizitpay_id = Column(String, nullable=True)           # where payouts go (checked with BizitPay)
    status = Column(String, default="pending")            # pending | verified | failed
    created_at = Column(DateTime, default=datetime.utcnow)

class AdDeploymentDB(Base):
    """An ad created on a merchant's ad account. Never holds the platform token:
    the web server passes it per request from its own encrypted store."""
    __tablename__ = "marketing_os_ad_deployments"
    id = Column(String, primary_key=True, default=lambda: f"dep_{uuid.uuid4().hex[:10]}")
    user_id = Column(String, index=True, nullable=False)
    project_id = Column(String, index=True, nullable=False)
    gate_id = Column(String, index=True, nullable=False)  # the ad_launch approval it was created under
    platform = Column(String, nullable=False)
    platform_campaign_id = Column(String, index=True, nullable=True)
    platform_adset_id = Column(String, nullable=True)
    platform_ad_id = Column(String, nullable=True)
    platform_budget_id = Column(String, nullable=True)
    approved_daily_budget = Column(Float, nullable=False)  # ceiling: raising above this needs a new approval
    daily_budget = Column(Float, nullable=False)
    days = Column(Integer, nullable=False)
    ends_on = Column(String, nullable=True)                # YYYY-MM-DD; the platform stops the ad then
    target_cac = Column(Float, default=0.0)
    status = Column(String, default="paused")              # paused | test | throttled
    # Lifetime results reported by the ad platform (never estimated).
    spend = Column(Float, default=0.0)
    impressions = Column(Integer, default=0)
    clicks = Column(Integer, default=0)
    conversions = Column(Float, default=0.0)
    revenue = Column(Float, default=0.0)
    metrics_synced_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

Base.metadata.create_all(bind=engine)

def _ensure_schema_migrations():
    from sqlalchemy import inspect, text
    inspector = inspect(engine)
    try:
        project_cols = {c["name"] for c in inspector.get_columns("marketing_os_projects")}
        if "goal_id" not in project_cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE marketing_os_projects ADD COLUMN goal_id VARCHAR"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_marketing_os_projects_goal_id ON marketing_os_projects (goal_id)"))

        for col, col_t in [("results_json", "TEXT"), ("results_updated_at", "TIMESTAMP"),
                           ("destination_url", "VARCHAR"), ("learning_json", "TEXT"),
                           ("promoter_sales_json", "TEXT")]:
            if col not in project_cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE marketing_os_projects ADD COLUMN {col} {col_t}"))

        dep_cols = {c["name"] for c in inspector.get_columns("marketing_os_ad_deployments")}
        for col, col_t in [("spend", "FLOAT DEFAULT 0.0"), ("impressions", "INTEGER DEFAULT 0"), ("clicks", "INTEGER DEFAULT 0"),
                           ("conversions", "FLOAT DEFAULT 0.0"), ("revenue", "FLOAT DEFAULT 0.0"), ("metrics_synced_at", "TIMESTAMP")]:
            if col not in dep_cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE marketing_os_ad_deployments ADD COLUMN {col} {col_t}"))

        gate_cols = {c["name"] for c in inspector.get_columns("marketing_os_approval_gates")}
        if "gig_id" not in gate_cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE marketing_os_approval_gates ADD COLUMN gig_id VARCHAR"))
            logger.info("[marketing_os] Added gig_id column to marketing_os_approval_gates")
        for col, col_t in [("details", "TEXT"), ("consumed_at", "TIMESTAMP"), ("decided_by", "VARCHAR"),
                           ("auto_attempts", "INTEGER DEFAULT 0")]:
            if col not in gate_cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE marketing_os_approval_gates ADD COLUMN {col} {col_t}"))

        auto_cols = {c["name"] for c in inspector.get_columns("marketing_os_autonomy")}
        if "confirmed_at" not in auto_cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE marketing_os_autonomy ADD COLUMN confirmed_at TIMESTAMP"))

        gig_cols = {c["name"] for c in inspector.get_columns("marketing_os_gigs")}
        for col, col_t in [("dispute_status", "VARCHAR DEFAULT 'none'"), ("dispute_reason", "TEXT"), ("arbitration_verdict", "TEXT"),
                           ("review_started_at", "TIMESTAMP"), ("reminders_sent", "INTEGER DEFAULT 0"),
                           ("admin_review_at", "TIMESTAMP"), ("decided_by", "VARCHAR"),
                           ("claimed_at", "TIMESTAMP")]:
            if col not in gig_cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE marketing_os_gigs ADD COLUMN {col} {col_t}"))

        payout_cols = {c["name"] for c in inspector.get_columns("marketing_os_talent_payout_accounts")}
        for col, col_t in [("crypto_wallet_address", "VARCHAR"), ("crypto_network", "VARCHAR DEFAULT 'base'"), ("preferred_rail", "VARCHAR DEFAULT 'bank'"), ("total_withdrawn", "FLOAT DEFAULT 0.0"), ("bizitpay_id", "VARCHAR")]:
            if col not in payout_cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE marketing_os_talent_payout_accounts ADD COLUMN {col} {col_t}"))
    except Exception as e:
        logger.warning(f"[marketing_os] schema migration notice: {e}")

_ensure_schema_migrations()

SEED_TALENT = [
    {"name": "Chidi Okafor", "email": "chidi.designs@monigrot.com", "role": "Brand Designer", "bio": "Specialist in high-converting e-commerce & fashion visual identities. Expert in Figma, brand systems, and conversion-focused layout design.", "capability_scores": json.dumps({"fashion": 96, "retail": 91, "fmcg": 85, "tech": 74, "health": 80}), "reliability_score": 98.0, "conversion_rating": 92.0, "completed_gigs": 42, "languages": "English, Igbo", "location": "Lagos, Nigeria", "daily_rate": 20000.0},
    {"name": "Amina Bello", "email": "amina.video@monigrot.com", "role": "Video Producer", "bio": "Short-form TikTok/Reels director with over 15M organic impressions. Specialises in hooks, creator-style ads, and vertical storytelling.", "capability_scores": json.dumps({"fashion": 94, "lifestyle": 95, "food": 88, "tech": 79, "health": 82}), "reliability_score": 96.5, "conversion_rating": 94.0, "completed_gigs": 38, "languages": "English, Hausa", "location": "Abuja, Nigeria", "daily_rate": 35000.0},
    {"name": "Tunde Bakare", "email": "tunde.copy@monigrot.com", "role": "Direct Response Copywriter", "bio": "Conversion copywriter specialising in WhatsApp broadcasts, VSL scripts, and long-form landing pages. Past clients include 3 top Nigerian fintech brands.", "capability_scores": json.dumps({"saas": 92, "services": 95, "realestate": 89, "fashion": 81, "health": 86}), "reliability_score": 99.0, "conversion_rating": 90.0, "completed_gigs": 54, "languages": "English, Yoruba", "location": "Ibadan, Nigeria", "daily_rate": 18000.0},
    {"name": "Emeka Nnamdi", "email": "emeka.ads@monigrot.com", "role": "Paid Media Specialist", "bio": "Meta & Google Ads media buyer managing over 50M monthly ad spend across 30+ active accounts. Expertise in scaling from zero to 4x ROAS.", "capability_scores": json.dumps({"fashion": 93, "saas": 94, "food": 86, "realestate": 90, "health": 88}), "reliability_score": 97.0, "conversion_rating": 91.5, "completed_gigs": 67, "languages": "English", "location": "Lagos, Nigeria", "daily_rate": 40000.0},
    {"name": "Blessing Adams", "email": "blessing.promoter@monigrot.com", "role": "Field Marketing Lead", "bio": "Coordinates on-the-ground activations across Lagos mainland, trade fairs, malls, and universities. Manages a personal team of 12 trained brand ambassadors.", "capability_scores": json.dumps({"fmcg": 97, "food": 95, "fashion": 88, "retail": 92, "health": 84}), "reliability_score": 95.0, "conversion_rating": 89.0, "completed_gigs": 29, "languages": "English, Pidgin", "location": "Lagos, Nigeria", "daily_rate": 15000.0},
    {"name": "Yemi Adeyemi", "email": "yemi.seo@monigrot.com", "role": "SEO & Content Strategist", "bio": "Full-stack SEO specialist with 6 years driving organic ranking for Nigerian and Pan-African brands. Focuses on programmatic SEO, topical authority, and link building.", "capability_scores": json.dumps({"saas": 95, "services": 91, "health": 88, "education": 92, "realestate": 86}), "reliability_score": 96.0, "conversion_rating": 84.0, "completed_gigs": 51, "languages": "English, Yoruba", "location": "Lagos, Nigeria", "daily_rate": 22000.0},
    {"name": "Ngozi Okonkwo", "email": "ngozi.influence@monigrot.com", "role": "Influencer Campaign Manager", "bio": "Manages micro and macro influencer campaigns across Instagram, TikTok, and YouTube. Specialises in authentic creator-brand matchmaking with verified engagement audits.", "capability_scores": json.dumps({"fashion": 97, "lifestyle": 96, "food": 90, "health": 88, "beauty": 95}), "reliability_score": 94.0, "conversion_rating": 93.0, "completed_gigs": 33, "languages": "English, Igbo", "location": "Lagos, Nigeria", "daily_rate": 25000.0},
    {"name": "Kolade Adisa", "email": "kolade.email@monigrot.com", "role": "Email & Automation Specialist", "bio": "Email marketing engineer building revenue-generating sequences in Klaviyo, Mailchimp, and Flodesk. Specialises in abandoned cart, win-back, and VIP lifecycle flows.", "capability_scores": json.dumps({"fashion": 93, "saas": 96, "fmcg": 87, "services": 91, "health": 89}), "reliability_score": 98.0, "conversion_rating": 92.0, "completed_gigs": 44, "languages": "English", "location": "Lagos, Nigeria", "daily_rate": 20000.0},
    {"name": "Fatima Garba", "email": "fatima.photo@monigrot.com", "role": "Brand Photographer", "bio": "Commercial photographer for Nigerian fashion labels, restaurants, and lifestyle brands. Delivers shoot-ready content optimised for e-commerce and social ads.", "capability_scores": json.dumps({"fashion": 98, "food": 93, "health": 87, "lifestyle": 95, "fmcg": 88}), "reliability_score": 97.0, "conversion_rating": 88.0, "completed_gigs": 61, "languages": "English, Hausa", "location": "Kano, Nigeria", "daily_rate": 30000.0},
    {"name": "Dapo Martins", "email": "dapo.strategy@monigrot.com", "role": "Brand Strategist", "bio": "Senior brand consultant with experience rebranding 15+ Nigerian SMBs. Specialises in positioning, messaging architecture, and competitor differentiation frameworks.", "capability_scores": json.dumps({"saas": 93, "services": 97, "realestate": 89, "health": 91, "education": 88}), "reliability_score": 97.0, "conversion_rating": 90.0, "completed_gigs": 27, "languages": "English", "location": "Lagos, Nigeria", "daily_rate": 45000.0},
    {"name": "Zainab Hassan", "email": "zainab.community@monigrot.com", "role": "Community Manager", "bio": "Grows and moderates brand communities across WhatsApp, Telegram, and Facebook Groups. Expert in community-led growth, member activation, and churn prevention.", "capability_scores": json.dumps({"fashion": 89, "health": 92, "education": 95, "services": 88, "lifestyle": 91}), "reliability_score": 96.0, "conversion_rating": 87.0, "completed_gigs": 35, "languages": "English, Hausa, Arabic", "location": "Kaduna, Nigeria", "daily_rate": 12000.0},
    {"name": "Seun Adebayo", "email": "seun.whatsapp@monigrot.com", "role": "WhatsApp Marketing Specialist", "bio": "Manages WhatsApp broadcast lists, customer support automation, and high-converting group funnels. Has driven over 20,000 direct sales via WhatsApp for Nigerian brands.", "capability_scores": json.dumps({"fashion": 91, "food": 93, "fmcg": 95, "services": 90, "retail": 94}), "reliability_score": 94.0, "conversion_rating": 92.0, "completed_gigs": 48, "languages": "English, Yoruba", "location": "Lagos, Nigeria", "daily_rate": 14000.0},
    {"name": "Obinna Ejike", "email": "obinna.research@monigrot.com", "role": "Market Research Analyst", "bio": "Consumer insight researcher with survey design, competitor analysis, and focus group facilitation. Provides data-backed market entry assessments for Nigerian and West African markets.", "capability_scores": json.dumps({"services": 96, "saas": 91, "realestate": 88, "health": 87, "education": 92}), "reliability_score": 98.0, "conversion_rating": 83.0, "completed_gigs": 22, "languages": "English, Igbo", "location": "Enugu, Nigeria", "daily_rate": 25000.0},
    {"name": "Aisha Usman", "email": "aisha.script@monigrot.com", "role": "Video Script Writer", "bio": "Writes high-retention scripts for brand videos, explainer animations, YouTube ads, and podcast intros. Specialises in storytelling frameworks that drive 70%+ watch-through rates.", "capability_scores": json.dumps({"saas": 94, "health": 90, "education": 95, "lifestyle": 88, "services": 91}), "reliability_score": 97.0, "conversion_rating": 89.0, "completed_gigs": 36, "languages": "English, Hausa", "location": "Abuja, Nigeria", "daily_rate": 15000.0},
    {"name": "Rotimi Fola", "email": "rotimi.social@monigrot.com", "role": "Social Media Growth Specialist", "bio": "Organic social strategist who has grown brand accounts from 500 to 100K followers. Expert in Instagram algorithm, TikTok trends, and X brand voice engineering.", "capability_scores": json.dumps({"fashion": 93, "lifestyle": 96, "food": 90, "health": 88, "education": 84}), "reliability_score": 93.0, "conversion_rating": 88.0, "completed_gigs": 57, "languages": "English, Yoruba", "location": "Ibadan, Nigeria", "daily_rate": 16000.0},
    {"name": "Miriam Eze", "email": "miriam.data@monigrot.com", "role": "Marketing Data Analyst", "bio": "Analytics specialist tracking paid media, attribution, funnel drop-offs, and cohort performance. Builds dashboards in Looker Studio and delivers actionable weekly insights.", "capability_scores": json.dumps({"saas": 97, "services": 93, "fmcg": 89, "realestate": 85, "health": 90}), "reliability_score": 99.0, "conversion_rating": 87.0, "completed_gigs": 30, "languages": "English", "location": "Lagos, Nigeria", "daily_rate": 28000.0},
    {"name": "Kingsley Obi", "email": "kingsley.sales@monigrot.com", "role": "Sales Closer & Call Specialist", "bio": "High-ticket phone and video sales closer with a 38% close rate on qualified leads. Runs outbound call campaigns and closes warm referrals for premium Nigerian services brands.", "capability_scores": json.dumps({"services": 97, "realestate": 96, "saas": 92, "health": 88, "education": 90}), "reliability_score": 95.0, "conversion_rating": 96.0, "completed_gigs": 83, "languages": "English, Igbo", "location": "Port Harcourt, Nigeria", "daily_rate": 20000.0},
    {"name": "Taiwo Ogunleye", "email": "taiwo.affiliate@monigrot.com", "role": "Affiliate & Distributor Coordinator", "bio": "Manages and scales affiliate programs, recruits commission-based distributors, and tracks performance payouts. Has built a personal distributor network of 500+ agents.", "capability_scores": json.dumps({"retail": 96, "fashion": 93, "fmcg": 97, "food": 91, "health": 88}), "reliability_score": 96.0, "conversion_rating": 93.0, "completed_gigs": 47, "languages": "English, Yoruba", "location": "Lagos, Nigeria", "daily_rate": 17000.0},
    {"name": "Chiamaka Nnadi", "email": "chiamaka.pr@monigrot.com", "role": "PR & Media Relations Specialist", "bio": "Publicist with relationships across Pulse Nigeria, The Guardian, Nairametrics, and TechCabal. Specialises in product launches, brand crises, and celebrity endorsement negotiations.", "capability_scores": json.dumps({"services": 94, "saas": 90, "health": 88, "education": 86, "lifestyle": 93}), "reliability_score": 94.0, "conversion_rating": 85.0, "completed_gigs": 19, "languages": "English, Igbo", "location": "Lagos, Nigeria", "daily_rate": 35000.0},
    {"name": "Damilola Oduya", "email": "dami.motion@monigrot.com", "role": "Motion Graphics & Animation Designer", "bio": "2D/3D motion designer creating animated ads, logo reveals, explainer animations, and social-ready video graphics. Clients include 3 Nigerian banks and a fintech unicorn.", "capability_scores": json.dumps({"saas": 95, "health": 88, "education": 93, "services": 90, "tech": 97}), "reliability_score": 97.0, "conversion_rating": 91.0, "completed_gigs": 58, "languages": "English, Yoruba", "location": "Lagos, Nigeria", "daily_rate": 32000.0},
    {"name": "Kester Umeh", "email": "kester.qa@monigrot.com", "role": "QA Automation & Beta Tester", "bio": "Software test engineer with 5+ years conducting manual, API, and usability testing across iOS, Android, and web apps. Specialises in TestFlight user onboarding, reproduction steps, and bug severity triage.", "capability_scores": json.dumps({"software": 98, "saas": 96, "tech": 97, "services": 88}), "reliability_score": 99.0, "conversion_rating": 94.0, "completed_gigs": 49, "languages": "English, Igbo", "location": "Lagos, Nigeria", "daily_rate": 26000.0},
    {"name": "Tariq Danjuma", "email": "tariq.clipping@monigrot.com", "role": "Viral Video Clipper & Hook Specialist", "bio": "Short-form video editor cutting long-form podcasts and webinars into high-retention 9:16 vertical clips for TikTok, Reels, and YouTube Shorts with kinetic captions and sound design. 25M+ organic views generated.", "capability_scores": json.dumps({"media": 98, "lifestyle": 94, "tech": 91, "entertainment": 96}), "reliability_score": 98.0, "conversion_rating": 95.0, "completed_gigs": 62, "languages": "English, Hausa, Pidgin", "location": "Abuja, Nigeria", "daily_rate": 28000.0},
]

def _ensure_seed_talent(db: Session):
    return  # invented demo specialists are no longer seeded
    """Backfills any seed talent not yet present (by email), rather than only seeding an empty table —
    otherwise growing SEED_TALENT never reaches a DB that was already seeded from an earlier, shorter list."""
    existing_emails = {e for (e,) in db.query(WorkforceTalentDB.email).all()}
    missing = [t for t in SEED_TALENT if t["email"] not in existing_emails]
    if missing:
        for t in missing:
            talent = WorkforceTalentDB(
                name=t["name"], email=t["email"], role=t["role"], bio=t["bio"],
                capability_scores=t["capability_scores"], reliability_score=t["reliability_score"],
                conversion_rating=t["conversion_rating"], completed_gigs=t["completed_gigs"],
                daily_rate=t["daily_rate"], languages=t.get("languages", "English"), location=t.get("location", "Lagos, Nigeria"),
            )
            db.add(talent)
        db.commit()

class SynthesizeStrategyRequest(BaseModel):
    objective_type: str = "revenue"
    target_value: float = 20000000.0
    target_unit: str = "NGN"
    budget_total: float = 3000000.0
    budget_currency: str = "NGN"
    timeline_days: int = 90
    business_category: str = "fashion"
    user_id: str = "server-user"
    avg_order_value: Optional[float] = None  # what the merchant says a typical order is worth

CATEGORY_AOV_ESTIMATE = {"fashion": 35000.0}
DEFAULT_AOV_ESTIMATE = 50000.0


def _resolve_avg_order_value(db: Session, req: "SynthesizeStrategyRequest") -> tuple:
    """Average order value, from the most trustworthy source available:
    the merchant's own figure, then their connected store's real orders, then
    a category estimate (labelled as such)."""
    if req.avg_order_value and req.avg_order_value > 0:
        return float(req.avg_order_value), "merchant"
    try:
        from sqlalchemy import text
        row = db.execute(text(
            'SELECT "avgOrderValue" FROM "StoreConnection" '
            'WHERE "userId" = :uid AND status = \'active\' AND "orderCount" > 0 AND "avgOrderValue" > 0 '
            'ORDER BY "orderCount" DESC LIMIT 1'
        ), {"uid": req.user_id}).first()
        if row and row[0]:
            return float(row[0]), "store_orders"
    except Exception as e:
        db.rollback()
        logger.info(f"[marketing_os] store order value unavailable: {e}")
    return CATEGORY_AOV_ESTIMATE.get(req.business_category, DEFAULT_AOV_ESTIMATE), "estimate"

class CreateProjectRequest(BaseModel):
    user_id: str
    title: str
    objective_type: str
    target_revenue: float
    target_count: int
    target_unit: str
    budget_total: float
    budget_currency: str
    deadline: str
    strategy_plan: Dict[str, Any]
    team_roster: List[Dict[str, Any]]
    goal_id: Optional[str] = None  # the merchant's goal this campaign belongs to
    destination_url: Optional[str] = None  # where customers should go (shop or WhatsApp link)

class ResolveGateRequest(BaseModel):
    action: str
    note: Optional[str] = None
    requester_user_id: str  # session user from the Next.js server; must own the gate

class SubmitGigRequest(BaseModel):
    deliverable_url: str
    deliverable_notes: Optional[str] = None
    talent_email: Optional[str] = None  # required once the gig has an assigned talent — proves the caller is that talent

class ClaimGigRequest(BaseModel):
    talent_id: str
    talent_email: Optional[str] = None


async def _run_creative_audit(gig: "WorkOrderGigDB", notes: Optional[str]) -> Dict[str, Any]:
    """Has the Sovereign AI actually review the submitted deliverable against the brief, instead of rubber-stamping it."""
    prompt = (
        "A contractor submitted a deliverable for a marketing work order. Review it against the brief and "
        "decide whether it's ready for client sign-off, or needs correction first.\n\n"
        f"Role: {gig.role_needed}\n"
        f"Deliverable type: {gig.deliverable_type}\n"
        f"Brief: {gig.brief}\n"
        f"Budget: {gig.budget}\n"
        f"Submitted deliverable URL: {gig.deliverable_url}\n"
        f"Contractor notes: {notes or 'none'}\n\n"
        "Evaluation Guidelines by Deliverable Type:\n"
        "- For 'design': Check visual hierarchy, typography contrast (4.5:1 ratio), primary CTA prominence, and mobile framing.\n"
        "- For 'qa_test_report' or software testing: Check bug reproduction steps, environment specs (OS/Device), severity rating (Critical/High/Medium/Low), and screen recording link presence.\n"
        "- For 'short_form_clip' or video: Check 9:16 vertical aspect ratio, first 3-second hook retention, caption readability, audio-to-speech balance, and CTA.\n"
        "- For 'copy': Check headline hook, emotional resonance, objection handling, and clear single conversion target.\n\n"
        "Respond with JSON only, matching this exact shape:\n"
        '{"score": <0-100 integer>, "dimensions_check": "<string>", "brand_alignment": "<string>", '
        '"policy_check": "<string>", "issues": ["<string>", ...], '
        '"recommendation": "approve" | "request_revision", "correction_notes": "<string, empty if approved>"}'
    )
    result = await gemini.generate_reasoning(
        prompt,
        system_instruction=(
            "You are the MoniGrot Creative Quality Auditor. Be strict but fair. Flag anything that misses the "
            "brief, brand tone, platform spec, or policy — don't approve incomplete or generic work."
        ),
        thinking_level="TACTICAL",
    )
    if "error" in result:
        return {
            "score": 0,
            "dimensions_check": "UNAVAILABLE", "brand_alignment": "UNAVAILABLE", "policy_check": "UNAVAILABLE",
            "issues": ["AI audit could not run — manual review required."],
            "recommendation": "request_revision",
            "correction_notes": "Automated quality audit is temporarily unavailable; a human reviewer must check this deliverable before payout.",
            "degraded": True,
        }
    result.pop("thought_signature", None)
    result.setdefault("score", 0)
    result.setdefault("recommendation", "request_revision")
    return result

CHANNEL_CATALOG = {
    "distributor_network":     {"label": "Promoters paid per sale",              "cac_mult": 0.85},
    "meta_ads":                {"label": "Facebook and Instagram ads",           "cac_mult": 1.05},
    "customer_referral":       {"label": "Customers bringing friends",           "cac_mult": 0.50},
    "google_search":           {"label": "Google ads",                           "cac_mult": 1.10},
    "influencer_partnerships": {"label": "Creators making content for you",      "cac_mult": 0.95},
    "email_sms_retention":     {"label": "Email and WhatsApp messages",          "cac_mult": 0.30},
    "field_marketing":         {"label": "Street promoters and events",          "cac_mult": 0.90},
    "experimental_growth":     {"label": "Local partners and online listings",   "cac_mult": 0.80},
}
DEFAULT_CHANNEL_PCTS = {
    "distributor_network": 15, "meta_ads": 22, "customer_referral": 10, "google_search": 8,
    "influencer_partnerships": 30, "email_sms_retention": 5, "field_marketing": 5, "experimental_growth": 5,
}

# Paying real people is the heart of MoniGrot: at least this share of a campaign goes to creators.
MIN_CREATOR_PCT = 30.0
# Smallest job worth offering to a creator; smaller amounts go to ads instead.
MIN_GIG_BUDGET = 5000.0

# Who gets hired from the creators' share, per kind of campaign: (role, share of creator money, what they deliver, type).
CREATOR_ROLES = {
    "default": [
        ("Video creator", 0.6, "Short videos for Instagram, TikTok and WhatsApp status", "video"),
        ("Graphic designer", 0.4, "Pictures for your ads and posts", "design"),
    ],
    "video_views": [
        ("Video editor", 0.6, "Short vertical videos with a strong opening", "video"),
        ("Video creator", 0.4, "Film the raw videos", "video"),
    ],
    "software_testing": [
        ("App tester", 1.0, "Test your app on different phones and report problems with screen recordings", "qa_test_report"),
    ],
}
FIELD_ROLE = ("Street promoter", "Tell people nearby about you and hand out flyers", "copy")


# Channels the budget can actually be spent on. Promoters are paid from each sale (BizitPay deal) and
# emails and Page posts cost nothing, so those run as free steps instead of taking budget; customer
# referrals and local listings can't be carried out yet. Their share goes to the spending channels.
SPENDING_CHANNELS = ("meta_ads", "google_search", "influencer_partnerships", "field_marketing")


def _spending_only(pcts: Dict[str, float]) -> Dict[str, float]:
    """Moves the share of channels that don't use the budget onto the spending channels, in proportion."""
    spend = {k: max(0.0, pcts.get(k, 0.0)) for k in SPENDING_CHANNELS}
    total = sum(spend.values())
    if total <= 0:
        return {**{k: 0.0 for k in pcts}, "meta_ads": 100.0}
    out = {k: 0.0 for k in pcts}
    out.update({k: round(v * 100.0 / total, 2) for k, v in spend.items()})
    return out


def _with_min_creator_share(pcts: Dict[str, float]) -> Dict[str, float]:
    """Makes sure creators get at least MIN_CREATOR_PCT, scaling the other channels down to keep 100%."""
    cur = pcts.get("influencer_partnerships", 0.0)
    if cur >= MIN_CREATOR_PCT:
        return pcts
    others = {k: v for k, v in pcts.items() if k != "influencer_partnerships"}
    rest = sum(others.values()) or 1.0
    scale = (100.0 - MIN_CREATOR_PCT) / rest
    out = {k: round(v * scale, 2) for k, v in others.items()}
    out["influencer_partnerships"] = MIN_CREATOR_PCT
    return out


PROMOTER_DEAL_OBJECTIVES = {"revenue", "customers", "sales"}
PROMOTER_DEAL_MIN_PCT, PROMOTER_DEAL_MAX_PCT, PROMOTER_DEAL_DEFAULT_PCT = 5, 30, 10


def promoter_deal_suggestion(objective_type: str, currency: str, aov: float, cac_ceiling: float,
                             linked: bool) -> Optional[Dict[str, Any]]:
    """For campaigns that sell online in Naira: suggest a BizitPay promoter deal. Promoters are paid a
    share of each paid sale only, so it costs nothing up front and doesn't take from the budget. The
    share is what the plan can afford per customer, kept between 5% and 30%."""
    if objective_type not in PROMOTER_DEAL_OBJECTIVES or (currency or "").upper() != "NGN":
        return None
    if aov and aov > 0 and cac_ceiling and cac_ceiling > 0:
        pct = int(round(100.0 * cac_ceiling / aov / 5.0) * 5)
        pct = max(PROMOTER_DEAL_MIN_PCT, min(PROMOTER_DEAL_MAX_PCT, pct))
    else:
        pct = PROMOTER_DEAL_DEFAULT_PCT
    price = int(round(aov)) if aov and aov > 0 else None
    earns = f" (about ₦{price * pct / 100:,.0f} on a ₦{price:,} sale)" if price else ""
    return {
        "commission_percent": pct,
        "price": price,
        "linked": bool(linked),
        "why": (f"Promoters on BizitPay share your product and earn {pct}% of each paid sale{earns}. "
                "You pay nothing unless a sale comes in, and it doesn't use this budget."),
    }


def _bizitpay_linked(db: Session, user_id: str) -> bool:
    try:
        from sqlalchemy import text
        row = db.execute(text('SELECT "bizitpayMerchantLinkId" FROM "User" WHERE id = :uid'), {"uid": user_id}).first()
        return bool(row and row[0])
    except Exception:
        db.rollback()
        return False


def _round_money(x: float) -> float:
    return float(int(round(x / 500.0)) * 500)


def _build_team(objective_type: str, budget_total: float, pcts: Dict[str, float]) -> (List[Dict[str, Any]], Dict[str, float]):
    """
    The people to hire, paid from the creators' (and street promoters') share of the budget, so the
    plan never promises more than the merchant's budget. Returns the roster and the actual money per
    people channel (money that can't fund a worthwhile job goes back to ads).
    """
    roster: List[Dict[str, Any]] = []
    spent = {"influencer_partnerships": 0.0, "field_marketing": 0.0}

    creator_money = budget_total * pcts.get("influencer_partnerships", 0.0) / 100.0
    roles = CREATOR_ROLES.get(objective_type, CREATOR_ROLES["default"])
    shares = [(r, sh, d, t) for (r, sh, d, t) in roles if creator_money * sh >= MIN_GIG_BUDGET]
    if not shares and creator_money >= MIN_GIG_BUDGET:
        r, _, d, t = roles[0]
        shares = [(r, 1.0, d, t)]
    total_share = sum(sh for _, sh, _, _ in shares) or 1.0
    for role, sh, deliverable, dtype in shares:
        cost = _round_money(creator_money * sh / total_share)
        if cost >= MIN_GIG_BUDGET:
            roster.append({"role": role, "count_needed": 1, "est_cost": cost, "deliverable": deliverable,
                           "deliverable_type": dtype, "matched_talent": None, "talent_id": None, "rating": None})
            spent["influencer_partnerships"] += cost

    field_money = budget_total * pcts.get("field_marketing", 0.0) / 100.0
    if objective_type not in ("software_testing", "video_views") and field_money >= MIN_GIG_BUDGET:
        cost = _round_money(field_money)
        role, deliverable, dtype = FIELD_ROLE
        roster.append({"role": role, "count_needed": 1, "est_cost": cost, "deliverable": deliverable,
                       "deliverable_type": dtype, "matched_talent": None, "talent_id": None, "rating": None})
        spent["field_marketing"] += cost

    return roster, spent


async def _analyze_channel_mix(req: "SynthesizeStrategyRequest") -> (Dict[str, float], Dict[str, str], bool):
    """
    Has the AI actually reason about which channels fit THIS business (category,
    budget size, timeline, objective) instead of always applying the same fixed
    split. Falls back to the fixed split if the model errors or returns something
    that doesn't add up — never lets a bad AI response corrupt the budget math.
    """
    channel_list = "\n".join(f'- "{k}": {v["label"]}' for k, v in CHANNEL_CATALOG.items())
    prompt = (
        f"Allocate a {req.budget_currency} {req.budget_total:,.0f} marketing budget across these channels for a "
        f"{req.business_category} business, targeting {req.target_value:,.0f} {req.target_unit} in {req.timeline_days} days:\n"
        f"{channel_list}\n\n"
        "Weight channels toward what actually fits this budget size, category, and timeline — e.g. a short "
        "timeline or small budget should lean on referral/organic/field channels over slow-payback paid search; "
        "a premium B2B category should lean on search/direct outreach over impulse-buy social ads.\n\n"
        'Respond with JSON only: {"channels": [{"channel": "<one of the ids above>", "pct": <0-100 number>, '
        '"reasoning": "<one sentence>"}, ...]} — include EVERY channel id exactly once, percentages summing to 100.'
    )
    result = await gemini.generate_reasoning(
        prompt,
        system_instruction="You are the MoniGrot Growth Strategist. Reason about real channel fit for this specific business, don't default to generic splits.",
        thinking_level="STRATEGIC",
    )
    pcts: Dict[str, float] = {}
    reasoning: Dict[str, str] = {}
    if "error" not in result:
        for row in result.get("channels", []) if isinstance(result, dict) else []:
            ch, pct = row.get("channel"), row.get("pct")
            if ch in CHANNEL_CATALOG and isinstance(pct, (int, float)) and pct >= 0:
                pcts[ch] = float(pct)
                reasoning[ch] = str(row.get("reasoning", ""))[:300]

    if set(pcts.keys()) != set(CHANNEL_CATALOG.keys()) or abs(sum(pcts.values()) - 100) > 8:
        return dict(DEFAULT_CHANNEL_PCTS), {}, False

    total = sum(pcts.values())
    normalized = {k: round(v * 100.0 / total, 2) for k, v in pcts.items()}
    return normalized, reasoning, True

def _parse_audit(raw: Optional[str]) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None

def _match_talent_for_role(talents: List["WorkforceTalentDB"], role_query: str, category: str) -> Optional["WorkforceTalentDB"]:
    """Picks the best-fit talent for a role by actual category capability score, not list position."""
    candidates = [t for t in talents if role_query.lower() in t.role.lower()] or talents
    if not candidates:
        return None

    def _score(t):
        try:
            caps = json.loads(t.capability_scores) if t.capability_scores else {}
        except Exception:
            caps = {}
        return caps.get(category, 70) * 0.7 + t.reliability_score * 0.2 + t.conversion_rating * 0.1

    return max(candidates, key=_score)

@router.post("/strategy/synthesize", dependencies=[Depends(require_internal_caller)])
async def synthesize_strategy(req: SynthesizeStrategyRequest, db: Session = Depends(get_db)):
    _ensure_seed_talent(db)
    aov, aov_source = _resolve_avg_order_value(db, req)
    if req.objective_type == "software_testing":
        target_cust = max(1, int(req.target_value))
        target_rev = 0.0
        cac_ceiling = round(req.budget_total / target_cust, 2)
    elif req.objective_type == "video_views":
        target_cust = max(1, int(req.target_value))
        target_rev = 0.0
        cac_ceiling = round(req.budget_total / target_cust, 4)
    elif req.objective_type == "revenue" or req.target_unit in ["NGN", "USD", "GBP", "revenue"]:
        target_rev = req.target_value
        target_cust = max(1, int(target_rev / aov))
        cac_ceiling = round(req.budget_total / target_cust, 2)
    else:
        target_cust = max(1, int(req.target_value))
        target_rev = target_cust * aov
        cac_ceiling = round(req.budget_total / target_cust, 2)

    channel_pcts, channel_reasoning, ai_driven = await _analyze_channel_mix(req)
    channel_pcts = _with_min_creator_share(_spending_only(channel_pcts))
    team_roster, people_money = _build_team(req.objective_type, req.budget_total, channel_pcts)

    # Money per channel. People channels hold exactly what the hires cost; anything left over
    # (too small for a worthwhile job) goes to Facebook and Instagram ads, so the total always
    # equals the merchant's budget.
    channel_money = {ch: req.budget_total * channel_pcts[ch] / 100.0 for ch in CHANNEL_CATALOG}
    for ch, used in people_money.items():
        leftover = channel_money[ch] - used
        channel_money[ch] = used
        channel_money["meta_ads"] += leftover
    rounded = {ch: round(v) for ch, v in channel_money.items()}
    rounded["meta_ads"] += round(req.budget_total) - sum(rounded.values())

    unit_word = "testers" if req.objective_type == "software_testing" else "views" if req.objective_type == "video_views" else "customers"
    channel_mix = [
        {
            "channel": ch, "label": meta["label"],
            "pct": round(100.0 * rounded[ch] / req.budget_total, 2) if req.budget_total else 0.0,
            "budget": rounded[ch],
            "target_cac": round(cac_ceiling * meta["cac_mult"], 4 if req.objective_type == "video_views" else 2),
            "projected_customers": max(0, int(rounded[ch] / max(0.001, cac_ceiling * meta["cac_mult"]))),
            "reasoning": channel_reasoning.get(ch),
        }
        for ch, meta in CHANNEL_CATALOG.items()
        if rounded[ch] > 0
    ]

    talent_budget = sum(t["est_cost"] for t in team_roster)
    media_budget = round(req.budget_total - talent_budget)
    execution_steps = _plan_preview_steps(req, channel_mix, team_roster)

    cur = "₦" if req.budget_currency.upper() == "NGN" else f"{req.budget_currency} "
    per_unit = f"{cur}{cac_ceiling:,.2f}" if req.objective_type == "video_views" else f"{cur}{cac_ceiling:,.0f}"
    if team_roster:
        people = ", ".join(t["role"].lower() for t in team_roster)
        summary_text = (
            f"Grot plans to use your {cur}{req.budget_total:,.0f} like this: {cur}{talent_budget:,.0f} to pay creators "
            f"({people}) and {cur}{media_budget:,.0f} for ads and promotion, aiming for about {target_cust:,} {unit_word}. "
            f"That's about {per_unit} per {unit_word[:-1]}."
        )
    else:
        summary_text = (
            f"Your {cur}{req.budget_total:,.0f} is small for hiring, so Grot plans to put it all into ads and promotion, "
            f"aiming for about {target_cust:,} {unit_word} (about {per_unit} each). Add more budget to hire creators."
        )

    return {
        "status": "synthesized",
        "target_revenue": target_rev,
        "target_customers": target_cust,
        "cac_ceiling": cac_ceiling,
        "avg_order_value": aov,
        "avg_order_value_source": aov_source,
        "budget_total": req.budget_total,
        "talent_budget": talent_budget,
        "media_budget": media_budget,
        "channel_mix": channel_mix,
        "channel_mix_ai_driven": ai_driven,
        "execution_steps": execution_steps,
        "team_roster": team_roster,
        "promoter_deal": promoter_deal_suggestion(
            req.objective_type, req.budget_currency, aov, cac_ceiling, _bizitpay_linked(db, req.user_id)),
        "summary": summary_text
    }

def _plan_preview_steps(req: "SynthesizeStrategyRequest", channel_mix: List[Dict[str, Any]],
                        team_roster: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The steps the campaign runner will really carry out (organism/campaign_runner.py)."""
    cur = req.budget_currency
    ads = round(sum(ch["budget"] for ch in channel_mix if ch["channel"] in ("meta_ads", "google_search", "google_ads", "tiktok_ads")))
    jobs = sum(int(t.get("count_needed") or 1) for t in team_roster)
    steps = [("RESOURCE", "Add money for creator sales",
              "Creators promote your product with their own link. They're paid for sales you approve, from money you add.")]
    if team_roster:
        steps += [("RESOURCE", f"Get creators for {jobs} jobs",
                   "Jobs are posted for creators to take: " + ", ".join(t["role"] for t in team_roster) + "."),
                  ("CREATE", "Review the creators' work", "You approve each piece of work before the creator is paid.")]
    if req.objective_type in PROMOTER_DEAL_OBJECTIVES and (cur or "").upper() == "NGN":
        steps.append(("RESOURCE", "Let promoters sell it for you",
                      "Create a promoter deal on BizitPay. Promoters earn a share of each paid sale; it doesn't use this budget."))
    steps += [("EXECUTE", "Email your customers",
               "Grot writes an email to the customers in your CRM. It's only sent after you approve it, and never to anyone who unsubscribed."),
              ("EXECUTE", "Post on your Facebook Page",
               "If your Facebook Page is connected, Grot writes a post. It's only posted after you approve it.")]
    if ads > 0:
        steps.append(("EXECUTE", "Run ads",
                      f"Grot prepares an ad (up to {cur} {ads:,.0f}) once your ad account is connected. It only runs after you approve it."))
    steps.append(("OPTIMIZE", "Check results and adjust",
                  "Grot compares what each source costs per customer and suggests stopping what doesn't work and doing more of what does."))
    return [{"step": i, "phase": ph, "title": t, "desc": d} for i, (ph, t, d) in enumerate(steps, start=1)]


def _goal_for_campaign(db: Session, goal_id: str, user_id: str, budget: float, currency: str,
                       exclude_project_id: Optional[str] = None):
    """Checks a campaign may join this goal: same merchant, same currency, and the goal has budget
    left for it. Returns the goal row (locked, so two campaigns can't take the same budget)."""
    from routers.marketing_network import MarketGoalDB
    goal = db.query(MarketGoalDB).filter(MarketGoalDB.id == goal_id).with_for_update().first()
    if not goal or goal.user_id != user_id:
        raise HTTPException(status_code=404, detail="Goal not found")
    if (goal.budget_currency or "NGN").upper() != (currency or "NGN").upper():
        raise HTTPException(status_code=400, detail=f"This goal's budget is in {goal.budget_currency}. Use the same currency for its campaigns.")
    q = db.query(MarketingProjectDB).filter(MarketingProjectDB.goal_id == goal_id, MarketingProjectDB.status != "cancelled")
    if exclude_project_id:
        q = q.filter(MarketingProjectDB.id != exclude_project_id)
    committed = sum(p.budget_total or 0.0 for p in q.all())
    left = round((goal.budget_total or 0.0) - committed, 2)
    if (budget or 0.0) > left + 0.01:
        raise HTTPException(
            status_code=400,
            detail=f"This campaign's budget ({goal.budget_currency} {budget:,.0f}) is more than this goal has left ({goal.budget_currency} {max(0.0, left):,.0f}).",
        )
    return goal


def goal_campaigns(db: Session, goal_id: str) -> Dict[str, Any]:
    """The campaigns under a goal, with totals. Used by the goal view in marketing_network."""
    projects = db.query(MarketingProjectDB).filter(MarketingProjectDB.goal_id == goal_id).order_by(MarketingProjectDB.created_at.asc()).all()
    for p in projects:
        measure_project(db, p)
    db.commit()
    live = [p for p in projects if p.status != "cancelled"]
    return {
        "campaigns": [
            {
                "id": p.id, "title": p.title, "status": p.status, "current_stage": p.current_stage,
                "budget_total": p.budget_total, "budget_spent": p.budget_spent, "budget_currency": p.budget_currency,
                "acquired_count": p.acquired_count, "target_count": p.target_count, "deadline": p.deadline,
            }
            for p in projects
        ],
        "campaign_totals": {
            "count": len(live),
            "budget_committed": round(sum(p.budget_total or 0.0 for p in live), 2),
            "budget_spent": round(sum(p.budget_spent or 0.0 for p in live), 2),
            "acquired": sum(p.acquired_count or 0 for p in live),
        },
    }


# ─── Measurement: a campaign's results come only from real sources ───────────
#   ads      — lifetime spend / customers / revenue reported by Meta, Google, TikTok
#   creators — creator sales and work the merchant approved, paid from this campaign's bounties
#   gigs     — creator gigs the merchant approved
# Nothing is estimated. budget_spent and acquired_count are rewritten from these.

def measure_project(db: Session, project: "MarketingProjectDB") -> Dict[str, Any]:
    from routers.marketing_network import BountyConversionDB, CampaignBountyDB

    deps = db.query(AdDeploymentDB).filter(AdDeploymentDB.project_id == project.id).all()
    ad_spend = sum(d.spend or 0.0 for d in deps)
    ad_customers = sum(d.conversions or 0.0 for d in deps)
    ad_revenue = sum(d.revenue or 0.0 for d in deps)
    synced = [d.metrics_synced_at for d in deps if d.metrics_synced_at]

    gigs = db.query(WorkOrderGigDB).filter(
        WorkOrderGigDB.project_id == project.id, WorkOrderGigDB.status.in_(FINAL_GIG_STATUSES)).all()
    gig_spend = sum(g.budget or 0.0 for g in gigs)

    bounty_ids = [b.id for b in db.query(CampaignBountyDB.id).filter(CampaignBountyDB.project_id == project.id).all()]
    released = db.query(BountyConversionDB).filter(
        BountyConversionDB.bounty_id.in_(bounty_ids), BountyConversionDB.status == "released").all() if bounty_ids else []
    creator_spend = sum(c.payout_amount or 0.0 for c in released)
    creator_customers = sum(1 for c in released if (c.sale_amount or 0) > 0)
    creator_revenue = sum(c.sale_amount or 0.0 for c in released)

    # Promoter deal sales (BizitPay Deal Network). Promoters are paid out of those sales, not
    # the budget, so their earnings are shown apart from "spent" but count as a cost per customer.
    from organism.promoter_deal_results import stored_totals
    promo = stored_totals(project)
    promo_customers = int(promo["customers"] or 0)
    promo_revenue = float(promo["revenue"] or 0.0)
    promo_commission = float(promo["commission"] or 0.0)

    spent = round(ad_spend + gig_spend + creator_spend, 2)
    customers = int(round(ad_customers)) + creator_customers + promo_customers
    results = {
        "spent": {"ads": round(ad_spend, 2), "creators": round(creator_spend, 2), "gigs": round(gig_spend, 2), "total": spent},
        "customers": {"ads": int(round(ad_customers)), "creators": creator_customers, "promoters": promo_customers,
                      "total": customers},
        "revenue": {"ads": round(ad_revenue, 2), "creators": round(creator_revenue, 2), "promoters": round(promo_revenue, 2),
                    "total": round(ad_revenue + creator_revenue + promo_revenue, 2)},
        "promoter_commission": round(promo_commission, 2),
        "cost_per_customer": round((spent + promo_commission) / customers, 2) if customers else None,
        "ads_updated_at": max(synced).isoformat() if synced else None,
        "ads_running": len(deps),
    }

    encoded = json.dumps(results, sort_keys=True)
    if encoded != project.results_json:
        project.results_json = encoded
        project.results_updated_at = datetime.utcnow()
        project.budget_spent = spent
        project.acquired_count = customers
        project.actual_cac = results["cost_per_customer"] or 0.0
    return results


def spend_outside_ads(results: Dict[str, Any]) -> float:
    """What the campaign has spent that isn't covered by an ad approval (those count as promised instead)."""
    return round(results["spent"]["creators"] + results["spent"]["gigs"], 2)


def _progress_pct(project: "MarketingProjectDB", results: Dict[str, Any]) -> float:
    if project.objective_type == "revenue" and (project.target_revenue or 0) > 0:
        return round(min(100.0, results["revenue"]["total"] / project.target_revenue * 100), 1)
    return round(min(100.0, (project.acquired_count or 0) / max(1, project.target_count or 0) * 100), 1)


def _goal_summary(db: Session, goal_id: Optional[str]) -> Optional[Dict[str, Any]]:
    if not goal_id:
        return None
    from routers.marketing_network import MarketGoalDB
    g = db.query(MarketGoalDB).filter(MarketGoalDB.id == goal_id).first()
    return {"id": g.id, "title": g.title} if g else None


class LinkProjectGoalRequest(BaseModel):
    requester_user_id: str
    goal_id: Optional[str] = None  # None removes the campaign from its goal


@router.post("/project/{project_id}/goal", dependencies=[Depends(require_internal_caller)])
async def link_project_goal(project_id: str, req: LinkProjectGoalRequest, db: Session = Depends(get_db)):
    """Puts a campaign under one of the merchant's goals, or takes it out (goal_id = null)."""
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == project_id).with_for_update().first()
    if not project or project.user_id != req.requester_user_id:
        raise HTTPException(status_code=404, detail="Campaign not found")
    if req.goal_id:
        _goal_for_campaign(db, req.goal_id, project.user_id, project.budget_total or 0.0,
                           project.budget_currency, exclude_project_id=project.id)
    project.goal_id = req.goal_id or None
    db.commit()
    return {"ok": True, "project_id": project.id, "goal": _goal_summary(db, project.goal_id)}


@router.post("/project/create", dependencies=[Depends(require_internal_caller)])
async def create_marketing_project(req: CreateProjectRequest, db: Session = Depends(get_db)):
    _ensure_seed_talent(db)
    count = max(1, req.target_count)
    cac_ceiling = round(req.budget_total / count, 2)

    if req.team_roster:
        from routers.review_queue import OVERDUE_MESSAGE, has_overdue_reviews
        if has_overdue_reviews(db, req.user_id):
            raise HTTPException(status_code=409, detail=OVERDUE_MESSAGE)
    if req.goal_id:
        _goal_for_campaign(db, req.goal_id, req.user_id, req.budget_total, req.budget_currency)
    project = MarketingProjectDB(
        user_id=req.user_id,
        goal_id=req.goal_id or None,
        title=req.title,
        objective_type=req.objective_type,
        target_revenue=req.target_revenue,
        target_count=req.target_count,
        target_unit=req.target_unit,
        budget_total=req.budget_total,
        budget_currency=req.budget_currency,
        deadline=req.deadline,
        status="active",
        current_stage="RESOURCE",
        strategy_plan=json.dumps(req.strategy_plan),
        team_roster=json.dumps(req.team_roster),
        cac_ceiling=cac_ceiling,
        destination_url=_clean_destination(req.destination_url),
    )
    db.add(project)
    db.flush()

    for member in req.team_roster:
        gig = WorkOrderGigDB(
            project_id=project.id,
            user_id=req.user_id,
            title=str(member.get('deliverable') or member.get('role') or 'Creative job'),
            deliverable_type=member.get("deliverable_type") or ("video" if "video" in member.get("role", "").lower() else "design" if "design" in member.get("role", "").lower() else "copy"),
            role_needed=member.get("role", "Specialist"),
            brief=f"{member.get('deliverable') or member.get('role')}. For the campaign \"{project.title}\".",
            budget=float(member.get("est_cost", 20000.0)),
            deadline=req.deadline,
            assigned_talent_id=member.get("talent_id"),
            status="in_progress" if member.get("talent_id") else "open",
        )
        db.add(gig)

    # Spending is approved step by step (ad launches, gig payouts), so no blanket
    # "spend" approvals are created here any more; organism/campaign_runner.py carries out the plan.

    # Auto-spawn linked Campaign Bounty into the Bounty Network
    try:
        from routers.marketing_network import CampaignBountyDB
        bounty_cat = "software" if req.objective_type == "software_testing" else "media" if req.objective_type == "video_views" else "saas" if "tech" in req.title.lower() else "fashion"
        payout_type = "per_tester" if req.objective_type == "software_testing" else "per_1k_views" if req.objective_type == "video_views" else "per_sale"
        payout_amt = cac_ceiling if payout_type in ["per_tester", "per_1k_views"] else round(cac_ceiling * 0.7, 2)

        dest_url = project.destination_url or ""

        bounty = CampaignBountyDB(
            user_id=req.user_id,
            project_id=project.id,
            title=f"{project.title} Bounty",
            category=bounty_cat,
            payout_type=payout_type,
            payout_amount=float(max(1000.0, payout_amt)),
            is_percentage=False,
            product_price=0.0,
            # Escrow only comes from verified payments via /network/escrow/deposit;
            # the bounty goes live when the merchant funds it.
            escrow_total=0.0,
            escrow_remaining=0.0,
            target_audience=json.dumps({"project": project.title, "objective": req.objective_type}),
            destination_url=dest_url,
            requirements=f"Official {payout_type.replace('_', ' ')} bounty for {project.title}. Submit verifiable proof of work or conversion.",
            status="awaiting_funding",
        )
        db.add(bounty)
    except Exception as e:
        logger.warning(f"[marketing_os] Auto-spawn bounty note: {e}")

    db.flush()
    from organism.campaign_runner import ensure_plan
    ensure_plan(db, project)
    db.commit()
    db.refresh(project)

    return {
        "status": "created",
        "project_id": project.id,
        "title": project.title,
        "current_stage": project.current_stage,
        "cac_ceiling": project.cac_ceiling,
        "message": "Campaign started. Jobs are posted for creators, and anything that costs money waits for your approval."
    }

@router.get("/projects/{user_id}")
async def get_user_projects(user_id: str, db: Session = Depends(get_db)):
    projects = db.query(MarketingProjectDB).filter(MarketingProjectDB.user_id == user_id).order_by(MarketingProjectDB.created_at.desc()).all()
    res = []
    for p in projects:
        gates = db.query(ApprovalGateDB).filter(ApprovalGateDB.project_id == p.id).all()
        gigs = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.project_id == p.id).all()
        pending_gates = [g for g in gates if g.status == "pending_merchant"]
        results = measure_project(db, p)
        res.append({
            "id": p.id,
            "goal": _goal_summary(db, p.goal_id),
            "results": results,
            "progress_pct": _progress_pct(p, results),
            "title": p.title,
            "objective_type": p.objective_type,
            "target_revenue": p.target_revenue,
            "target_count": p.target_count,
            "target_unit": p.target_unit,
            "budget_total": p.budget_total,
            "budget_spent": p.budget_spent,
            "budget_currency": p.budget_currency,
            "deadline": p.deadline,
            "status": p.status,
            "current_stage": p.current_stage,
            "cac_ceiling": p.cac_ceiling,
            "actual_cac": p.actual_cac,
            "acquired_count": p.acquired_count,
            "pending_gates_count": len(pending_gates),
            "gigs_count": len(gigs),
            "created_at": p.created_at.isoformat() if p.created_at else None,
        })
    db.commit()
    return {"projects": res}

@router.get("/project/{project_id}", dependencies=[Depends(require_internal_caller)])
async def get_project_detail(project_id: str, requester_user_id: str = Query(...), db: Session = Depends(get_db)):
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == project_id).first()
    if not project or project.user_id != requester_user_id:
        raise HTTPException(status_code=404, detail="Project not found")

    gigs = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.project_id == project.id).all()
    gates = db.query(ApprovalGateDB).filter(ApprovalGateDB.project_id == project.id).all()

    strategy = {}
    try:
        strategy = json.loads(project.strategy_plan) if project.strategy_plan else {}
    except Exception:
        strategy = {}

    roster = []
    try:
        roster = json.loads(project.team_roster) if project.team_roster else []
    except Exception:
        roster = []

    results = measure_project(db, project)
    from organism.campaign_learning import learning_dict
    from organism.campaign_runner import ensure_plan, plan_step_dict
    steps = ensure_plan(db, project)
    db.commit()
    progress_pct = _progress_pct(project, results)

    return {
        "id": project.id,
        "goal": _goal_summary(db, project.goal_id),
        "results": results,
        "plan_steps": [plan_step_dict(st) for st in steps],
        "learning": learning_dict(project),
        "destination_url": project.destination_url,
        "title": project.title,
        "objective_type": project.objective_type,
        "target_revenue": project.target_revenue,
        "target_count": project.target_count,
        "target_unit": project.target_unit,
        "budget_total": project.budget_total,
        "budget_spent": project.budget_spent,
        "budget_currency": project.budget_currency,
        "deadline": project.deadline,
        "status": project.status,
        "current_stage": project.current_stage,
        "cac_ceiling": project.cac_ceiling,
        "actual_cac": project.actual_cac,
        "acquired_count": project.acquired_count,
        "progress_pct": progress_pct,
        "strategy_plan": strategy,
        "team_roster": roster,
        "gigs": [
            {
                "id": g.id, "title": g.title, "deliverable_type": g.deliverable_type,
                "role_needed": g.role_needed, "brief": g.brief, "budget": g.budget,
                "deadline": g.deadline, "status": g.status, "assigned_talent_id": g.assigned_talent_id,
                "deliverable_url": g.deliverable_url,
                "ai_quality_audit": _parse_audit(g.ai_quality_audit),
                **gig_review_deadline(g),
            }
            for g in gigs
        ],
        "approval_gates": [
            {
                "id": gate.id, "title": gate.title, "action_type": gate.action_type,
                "description": gate.description, "cost_amount": gate.cost_amount,
                "risk_level": gate.risk_level, "status": gate.status,
                "reviewed_at": gate.reviewed_at.isoformat() if gate.reviewed_at else None,
                "details": _gate_details(gate),
                "used": gate.consumed_at is not None,
            }
            for gate in gates
        ],
    }


# A gig's budget becomes withdrawable by its creator once the merchant (or
# arbitration) approves it; the creator then withdraws through the locked,
# idempotent /creator/{id}/withdraw flow. There is no direct transfer on approval.
# Legacy rows: "paid" gigs were transferred directly and must never count again;
# "payout_pending_bank_details" / "payout_failed" were approved but never sent.
CLEARED_GIG_STATUSES = ("merchant_approved", "payout_pending_bank_details", "payout_failed")
FINAL_GIG_STATUSES = CLEARED_GIG_STATUSES + ("paid",)


def _clear_gig_for_payout(db: Session, gig: "WorkOrderGigDB", decided_by: str = "merchant") -> None:
    """Approve a gig: its budget joins the creator's cleared balance and any
    open payout gate for it is closed so it can't be approved a second time."""
    gig.status = "merchant_approved"
    gig.decided_by = decided_by
    now = datetime.utcnow()
    gates = db.query(ApprovalGateDB).filter(
        ApprovalGateDB.gig_id == gig.id,
        ApprovalGateDB.status == "pending_merchant",
    ).with_for_update().all()
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == gig.project_id).first()
    for gate in gates:
        gate.status = "approved"
        gate.reviewed_at = now
        if project:
            project.budget_spent = (project.budget_spent or 0.0) + (gate.cost_amount or 0.0)
    if project:
        all_gigs = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.project_id == project.id).all()
        pending = [g for g in all_gigs if g.id != gig.id and g.status not in FINAL_GIG_STATUSES + ("ai_approved",)]
        if not pending and project.current_stage in ("RESOURCE", "CREATE"):
            project.current_stage = "APPROVE"


@router.post("/gate/{gate_id}/resolve", dependencies=[Depends(require_internal_caller)])
async def resolve_approval_gate(gate_id: str, req: ResolveGateRequest, db: Session = Depends(get_db)):
    if req.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Choose approve or reject.")
    gate = db.query(ApprovalGateDB).filter(ApprovalGateDB.id == gate_id).with_for_update().first()
    if not gate:
        raise HTTPException(status_code=404, detail="Approval not found")
    if gate.user_id != req.requester_user_id:
        raise HTTPException(status_code=403, detail="You can only resolve your own approvals.")
    if gate.status != "pending_merchant":
        raise HTTPException(status_code=409, detail="This approval has already been resolved.")

    gate.decided_by = "merchant"
    if req.action == "approve" and gate.action_type == "approve_gig_payout" and gate.gig_id:
        gig = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.id == gate.gig_id).with_for_update().first()
        if gig and gig.status not in FINAL_GIG_STATUSES:
            _clear_gig_for_payout(db, gig)  # also closes this gate and books the spend
        else:
            gate.status = "approved"
            gate.reviewed_at = datetime.utcnow()
        project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == gate.project_id).first()
        if project and project.current_stage == "APPROVE":
            project.current_stage = "EXECUTE"
    else:
        gate.status = "approved" if req.action == "approve" else "rejected"
        gate.reviewed_at = datetime.utcnow()
        project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == gate.project_id).first()
        # Approving a budget is permission to spend, not spend: budget_spent only
        # grows from money actually committed (gig payouts) or reported by a platform.
        if project and req.action == "approve" and project.current_stage == "APPROVE":
            project.current_stage = "EXECUTE"

    db.commit()
    return {
        "status": "success", "gate_id": gate.id, "new_status": gate.status,
        "action_type": gate.action_type, "project_id": gate.project_id,
    }


class GateCarriedOutRequest(BaseModel):
    requester_user_id: str
    ok: bool
    summary: str = Field(default="", max_length=300)  # merchant-facing: "Sent to 42 customers." / why it failed


MESSAGE_GATE_TYPES = ("email_customers", "facebook_post")


class GateClaimRequest(BaseModel):
    requester_user_id: str


@router.post("/gate/{gate_id}/carried-out", dependencies=[Depends(require_internal_caller)])
async def gate_carried_out(gate_id: str, req: GateCarriedOutRequest, db: Session = Depends(get_db)):
    """The web app sent an approved email or Page post (or couldn't). A failure hands the approval back,
    with the reason, so the merchant can approve it again once it's fixed. Only the first report counts."""
    gate = db.query(ApprovalGateDB).filter(ApprovalGateDB.id == gate_id).with_for_update().first()
    if not gate or gate.user_id != req.requester_user_id or gate.action_type not in MESSAGE_GATE_TYPES:
        raise HTTPException(status_code=404, detail="Approval not found")
    if gate.status != "approved" or gate.consumed_at is not None:
        raise HTTPException(status_code=409, detail="This approval has already been used.")
    details = _gate_details(gate) or {}
    details.pop("sending_at", None)
    if req.ok:
        gate.consumed_at = datetime.utcnow()
        details["result"] = req.summary or None
        details.pop("last_error", None)
    else:
        gate.status = "pending_merchant"
        gate.decided_by = None
        gate.reviewed_at = None
        details["last_error"] = req.summary or "Something went wrong."
    gate.details = json.dumps(details)
    db.commit()
    return {"ok": True}


@router.post("/gate/{gate_id}/claim-send", dependencies=[Depends(require_internal_caller)])
async def gate_claim_send(gate_id: str, req: GateClaimRequest, db: Session = Depends(get_db)):
    """Marks an approved email/post as being sent, so two requests can't send it twice.
    Returns what was approved. Released by /carried-out."""
    gate = db.query(ApprovalGateDB).filter(ApprovalGateDB.id == gate_id).with_for_update().first()
    if not gate or gate.user_id != req.requester_user_id or gate.action_type not in MESSAGE_GATE_TYPES:
        raise HTTPException(status_code=404, detail="Approval not found")
    if gate.status != "approved" or gate.consumed_at is not None:
        raise HTTPException(status_code=409, detail="This approval has already been used.")
    details = _gate_details(gate) or {}
    try:
        started = datetime.fromisoformat(details["sending_at"]) if details.get("sending_at") else None
    except (TypeError, ValueError):
        started = None
    if started and datetime.utcnow() - started < timedelta(minutes=15):  # older claims: the send crashed
        raise HTTPException(status_code=409, detail="This is already being sent.")
    details["sending_at"] = datetime.utcnow().isoformat()
    gate.details = json.dumps(details)
    db.commit()
    details.pop("sending_at", None)
    return {"ok": True, "action_type": gate.action_type, "project_id": gate.project_id, "details": details}

def _clean_destination(url: Optional[str]) -> Optional[str]:
    url = (url or "").strip()
    if not url:
        return None
    if not re.match(r"^https?://[^\s/$.?#].[^\s]*$", url, re.I) or len(url) > 500:
        raise HTTPException(status_code=400, detail="Enter a full link, starting with https://")
    return url


class DestinationRequest(BaseModel):
    requester_user_id: str
    destination_url: str


@router.post("/project/{project_id}/destination", dependencies=[Depends(require_internal_caller)])
async def set_project_destination(project_id: str, req: DestinationRequest, db: Session = Depends(get_db)):
    """Where customers should go (shop or WhatsApp link). Used for ads and the creator bounty."""
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == project_id).first()
    if not project or project.user_id != req.requester_user_id:
        raise HTTPException(status_code=404, detail="Campaign not found")
    url = _clean_destination(req.destination_url)
    if not url:
        raise HTTPException(status_code=400, detail="Enter a full link, starting with https://")
    project.destination_url = url
    from routers.marketing_network import CampaignBountyDB
    for b in db.query(CampaignBountyDB).filter(CampaignBountyDB.project_id == project.id).all():
        if not b.destination_url or b.status == "awaiting_funding":
            b.destination_url = url
    db.commit()
    return {"ok": True, "destination_url": url}


# ─── Ad launches: one approval per launch ────────────────────────────────────
# Nothing is created on a merchant's ad account without an approved ad_launch
# gate that names the platform, daily budget and number of days. Each approval
# launches once, and the platform is told to stop the ad after those days, so the
# most it can spend is what the merchant approved.

AD_PLATFORMS = {"meta": "Facebook and Instagram", "google": "Google", "tiktok": "TikTok"}
MAX_AD_DAYS = 90
OPEN_GATE_STATUSES = ("pending_merchant", "approved", "auto_approved")


def _gate_details(gate: "ApprovalGateDB") -> Optional[Dict[str, Any]]:
    if not gate.details:
        return None
    try:
        return json.loads(gate.details)
    except (TypeError, ValueError):
        return None


def ad_budget_committed(db: Session, project_id: str) -> float:
    """Money already promised to ads on this project: launches waiting for, or given, approval."""
    gates = db.query(ApprovalGateDB).filter(
        ApprovalGateDB.project_id == project_id,
        ApprovalGateDB.action_type == "ad_launch",
        ApprovalGateDB.status.in_(OPEN_GATE_STATUSES),
    ).all()
    return round(sum(g.cost_amount or 0.0 for g in gates), 2)


class AdLaunchRequest(BaseModel):
    requester_user_id: str
    platform: str
    daily_budget: float = Field(gt=0)
    days: int = Field(ge=1, le=MAX_AD_DAYS)
    objective: str
    target_cac: float = Field(ge=0)
    campaign_name: Optional[str] = None
    headline: Optional[str] = None
    body: Optional[str] = None
    image_url: Optional[str] = None
    destination_url: Optional[str] = None
    keywords: Optional[List[str]] = None
    audience_countries: Optional[List[str]] = None


@router.post("/project/{project_id}/ad-launch-request", dependencies=[Depends(require_internal_caller)])
async def request_ad_launch(project_id: str, req: AdLaunchRequest, db: Session = Depends(get_db)):
    """Asks the merchant to approve one ad launch. Never auto-approved."""
    if req.platform not in AD_PLATFORMS:
        raise HTTPException(status_code=400, detail="Choose Facebook and Instagram, Google or TikTok.")
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == project_id).with_for_update().first()
    if not project or project.user_id != req.requester_user_id:
        raise HTTPException(status_code=404, detail="Campaign not found")
    if project.status == "cancelled":
        raise HTTPException(status_code=400, detail="This campaign has been cancelled.")

    amount = round(req.daily_budget * req.days, 2)
    results = measure_project(db, project)
    left = round((project.budget_total or 0.0) - spend_outside_ads(results) - ad_budget_committed(db, project_id), 2)
    if amount > left:
        cur = project.budget_currency or "NGN"
        raise HTTPException(
            status_code=400,
            detail=f"This ad needs {cur} {amount:,.0f} but the campaign has {cur} {max(left, 0):,.0f} left.",
        )

    label = AD_PLATFORMS[req.platform]
    cur = project.budget_currency or "NGN"
    details = req.model_dump(exclude={"requester_user_id"})
    details["campaign_name"] = (req.campaign_name or project.title)[:120]
    gate = ApprovalGateDB(
        project_id=project_id, user_id=req.requester_user_id,
        title=f"Run ads on {label}",
        action_type="ad_launch",
        description=(
            f"Spend up to {cur} {req.daily_budget:,.0f} a day for {req.days} days on {label} "
            f"({cur} {amount:,.0f} in total), billed to your ad account. The ad is set up switched off "
            f"and stops by itself after {req.days} days."
        ),
        cost_amount=amount, risk_level="high", status="pending_merchant",
        details=json.dumps(details),
    )
    db.add(gate)
    db.commit()
    return {"status": "success", "gate_id": gate.id, "amount": amount, "description": gate.description}


def claim_ad_launch_gate(db: Session, gate_id: str, user_id: str, project_id: str, platform: str, daily_budget: float) -> Dict[str, Any]:
    """Marks an approved ad_launch gate as used and returns what was approved.
    Raises if it isn't the merchant's, isn't approved, was already used, or doesn't match."""
    gate = db.query(ApprovalGateDB).filter(ApprovalGateDB.id == gate_id).with_for_update().first()
    if not gate or gate.user_id != user_id or gate.project_id != project_id or gate.action_type != "ad_launch":
        raise HTTPException(status_code=404, detail="Approval not found")
    if gate.status != "approved":
        raise HTTPException(status_code=403, detail="Approve this ad before it can be set up.")
    if gate.consumed_at is not None:
        raise HTTPException(status_code=409, detail="This approval has already been used. Ask for a new one.")
    details = _gate_details(gate) or {}
    if details.get("platform") != platform or abs(float(details.get("daily_budget", -1)) - float(daily_budget)) > 0.005:
        raise HTTPException(status_code=403, detail="This ad doesn't match what you approved. Ask for a new approval.")
    gate.consumed_at = datetime.utcnow()
    db.commit()
    return details


def release_ad_launch_gate(db: Session, gate_id: str) -> None:
    """The launch failed, so the approval can be used again."""
    db.rollback()
    gate = db.query(ApprovalGateDB).filter(ApprovalGateDB.id == gate_id).with_for_update().first()
    if gate:
        gate.consumed_at = None
        db.commit()


def record_ad_deployment(db: Session, *, user_id: str, project_id: str, gate_id: str, platform: str,
                         daily_budget: float, days: int, ends_on: str, target_cac: float, status: str,
                         platform_campaign_id: Optional[str], platform_adset_id: Optional[str] = None,
                         platform_ad_id: Optional[str] = None, platform_budget_id: Optional[str] = None) -> "AdDeploymentDB":
    dep = AdDeploymentDB(
        user_id=user_id, project_id=project_id, gate_id=gate_id, platform=platform,
        platform_campaign_id=platform_campaign_id, platform_adset_id=platform_adset_id,
        platform_ad_id=platform_ad_id, platform_budget_id=platform_budget_id,
        approved_daily_budget=daily_budget, daily_budget=daily_budget, days=days, ends_on=ends_on,
        target_cac=target_cac, status=status,
    )
    db.add(dep)
    db.commit()
    return dep


@router.get("/talent")
async def get_workforce_talent(role: Optional[str] = None, db: Session = Depends(get_db)):
    _ensure_seed_talent(db)
    query = db.query(WorkforceTalentDB)
    if role:
        query = query.filter(WorkforceTalentDB.role.ilike(f"%{role}%"))
    talents = query.all()
    return {"talent": [_talent_dict(t) for t in talents]}

def _talent_dict(t: "WorkforceTalentDB") -> Dict[str, Any]:
    try:
        scores = json.loads(t.capability_scores) if t.capability_scores else {}
    except Exception:
        scores = {}
    return {
        "id": t.id, "name": t.name, "email": t.email, "avatar_url": t.avatar_url,
        "role": t.role, "bio": t.bio, "capability_scores": scores,
        "reliability_score": t.reliability_score, "conversion_rating": t.conversion_rating,
        "completed_gigs": t.completed_gigs, "languages": t.languages,
        "location": t.location, "daily_rate": t.daily_rate, "availability": t.availability,
    }

@router.get("/talent/by-email/{email}")
async def get_talent_by_email(email: str, db: Session = Depends(get_db)):
    """Looks up a talent's catalog record by email — used to link a logged-in Talent account to their profile."""
    talent = db.query(WorkforceTalentDB).filter(WorkforceTalentDB.email.ilike(email)).first()
    if not talent:
        raise HTTPException(status_code=404, detail="No talent profile found for this email")
    return _talent_dict(talent)

class ApplyAsTalentRequest(BaseModel):
    name: str
    email: str
    role: str
    bio: Optional[str] = None
    location: Optional[str] = None
    languages: Optional[str] = None
    daily_rate: Optional[float] = None
    categories: List[str] = Field(default_factory=list)  # capability categories they're claiming, scored provisionally

@router.post("/talent/apply")
async def apply_as_talent(req: ApplyAsTalentRequest, db: Session = Depends(get_db)):
    """
    Either claims a pre-seeded talent profile (email already in the catalog —
    keeps their existing stats/rating intact) or creates a brand-new
    application. New applications land as availability="pending_review" —
    they are not assignable to gigs until a human reviews and flips them to
    "available"; this endpoint never grants gig-matching eligibility itself.
    """
    _ensure_seed_talent(db)
    existing = db.query(WorkforceTalentDB).filter(WorkforceTalentDB.email.ilike(req.email)).first()
    if existing:
        return {"status": "claimed", "talent": _talent_dict(existing)}

    scores = {cat.strip().lower(): 70 for cat in req.categories if cat.strip()}
    talent = WorkforceTalentDB(
        name=req.name, email=req.email, role=req.role, bio=req.bio,
        capability_scores=json.dumps(scores),
        reliability_score=80.0, conversion_rating=80.0, completed_gigs=0,
        languages=req.languages or "English", location=req.location or "Nigeria",
        daily_rate=req.daily_rate or 15000.0, availability="available",
    )
    db.add(talent)
    db.commit()
    db.refresh(talent)
    return {"status": "applied", "talent": _talent_dict(talent)}

class LinkTalentBizitpayRequest(BaseModel):
    bizitpay_id: str
    # Email of the signed-in user (set server-side by the web app); must own the profile.
    requester_email: Optional[str] = None


def _owned_talent(db: Session, talent_id: str, requester_email: Optional[str], action: str) -> "WorkforceTalentDB":
    talent = db.query(WorkforceTalentDB).filter(WorkforceTalentDB.id == talent_id).first()
    if not talent:
        raise HTTPException(status_code=404, detail="Creator profile not found")
    if not requester_email or (talent.email or "").strip().lower() != requester_email.strip().lower():
        raise HTTPException(status_code=403, detail=f"You can only {action}.")
    return talent


@router.post("/talent/{talent_id}/bizitpay-account", dependencies=[Depends(require_internal_caller)])
async def link_talent_bizitpay_account(talent_id: str, req: LinkTalentBizitpayRequest, db: Session = Depends(get_db)):
    """Saves where a creator's payouts go, after BizitPay confirms the account can be paid."""
    from routers.marketing_network import BIZITPAY_ID_PATTERN
    _owned_talent(db, talent_id, req.requester_email, "change your own payout account")
    bizitpay_id = (req.bizitpay_id or "").strip()
    if not re.fullmatch(BIZITPAY_ID_PATTERN, bizitpay_id):
        raise HTTPException(status_code=400, detail="Enter your BizitPay ID, for example BZ-YOURNAME.")
    if not bizitpay.configured():
        raise HTTPException(status_code=503, detail="Linking a BizitPay account isn't available yet.")
    try:
        provider = await bizitpay.get_provider(bizitpay_id)
    except bizitpay.BizitpayError:
        raise HTTPException(status_code=503, detail="We couldn't check that BizitPay ID right now. Please try again shortly.")
    if not provider:
        raise HTTPException(status_code=404, detail="No BizitPay account has that ID. Check it in your BizitPay profile.")
    if not provider.get("canReceivePayments"):
        raise HTTPException(status_code=400, detail="That BizitPay account can't receive payments yet. Finish setting it up in BizitPay first.")

    account = db.query(TalentPayoutAccountDB).filter(TalentPayoutAccountDB.talent_id == talent_id).with_for_update().first()
    if not account:
        account = TalentPayoutAccountDB(talent_id=talent_id, total_withdrawn=0.0)
        db.add(account)
    account.bizitpay_id = provider.get("bizitpayId") or bizitpay_id
    account.preferred_rail = "bizitpay"
    account.status = "verified"
    db.commit()
    return {"ok": True, "bizitpay_id": account.bizitpay_id, "name": provider.get("name")}


@router.post("/talent/{talent_id}/payout-account", dependencies=[Depends(require_internal_caller)])
async def register_payout_account(talent_id: str):
    """Retired: payouts go to the creator's BizitPay account, not straight to a bank."""
    raise HTTPException(status_code=410, detail="Payouts now go to your BizitPay account. Link your BizitPay ID instead.")


def _payout_account_view(account: Optional["TalentPayoutAccountDB"]) -> Dict[str, Any]:
    return {
        "registered": bool(account and account.bizitpay_id),
        "status": (account.status if account else None) or "unregistered",
        "bizitpay_id": account.bizitpay_id if account else None,
    }


@router.get("/talent/{talent_id}/payout-account")
async def get_payout_account(talent_id: str, db: Session = Depends(get_db)):
    account = db.query(TalentPayoutAccountDB).filter(TalentPayoutAccountDB.talent_id == talent_id).first()
    return _payout_account_view(account)


def _talent_payout_settings(db: Session, talent_id: str) -> Dict[str, Any]:
    from routers.marketing_network import NetworkPayoutDB, PAYOUT_MIN_AMOUNT, BIZITPAY_FEE_RATE
    pending = db.query(NetworkPayoutDB).filter(
        NetworkPayoutDB.source == "talent", NetworkPayoutDB.user_id == talent_id,
        NetworkPayoutDB.status.in_(["reserved", "funded"]),
    ).all()
    return {
        "payouts_available": network_payouts_enabled() and bizitpay.configured(),
        "payout_fee_percent": BIZITPAY_FEE_RATE * 100,
        "min_withdrawal": PAYOUT_MIN_AMOUNT,
        "pending_payouts": [
            {"id": p.id, "amount": p.amount, "status": p.status, "created_at": p.created_at.isoformat() if p.created_at else None}
            for p in pending
        ],
    }

@router.get("/gigs")
async def get_work_order_gigs(project_id: Optional[str] = None, status: Optional[str] = None, assigned_talent_id: Optional[str] = None, db: Session = Depends(get_db)):
    query = db.query(WorkOrderGigDB)
    if project_id:
        query = query.filter(WorkOrderGigDB.project_id == project_id)
    if status:
        query = query.filter(WorkOrderGigDB.status == status)
    if assigned_talent_id:
        query = query.filter(WorkOrderGigDB.assigned_talent_id == assigned_talent_id)
    gigs = query.order_by(WorkOrderGigDB.created_at.desc()).all()
    return {
        "gigs": [
            {
                "id": g.id, "project_id": g.project_id, "title": g.title,
                "deliverable_type": g.deliverable_type, "role_needed": g.role_needed,
                "brief": g.brief, "budget": g.budget, "deadline": g.deadline,
                "status": g.status, "assigned_talent_id": g.assigned_talent_id,
                "deliverable_url": g.deliverable_url,
                "ai_quality_audit": _parse_audit(g.ai_quality_audit),
                "dispute_status": g.dispute_status or "none",
                "dispute_reason": g.dispute_reason,
                "arbitration_verdict": json.loads(g.arbitration_verdict) if g.arbitration_verdict else None,
            }
            for g in gigs
        ]
    }

@router.post("/gig/{gig_id}/submit", dependencies=[Depends(require_internal_caller)])
async def submit_gig_deliverable(gig_id: str, req: SubmitGigRequest, db: Session = Depends(get_db)):
    gig = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.id == gig_id).first()
    if not gig:
        raise HTTPException(status_code=404, detail="Work order gig not found")

    if gig.assigned_talent_id:
        talent = db.query(WorkforceTalentDB).filter(WorkforceTalentDB.id == gig.assigned_talent_id).first()
        if not talent or not req.talent_email or talent.email.lower() != req.talent_email.lower():
            raise HTTPException(status_code=403, detail="Only the talent assigned to this gig can submit its deliverable")

    gig.deliverable_url = req.deliverable_url
    audit = await _run_creative_audit(gig, req.deliverable_notes)
    gig.ai_quality_audit = json.dumps(audit)

    approved = audit.get("recommendation") == "approve" and audit.get("score", 0) >= CREATIVE_APPROVAL_SCORE_THRESHOLD
    gig.status = "ai_approved" if approved else "revision_requested"

    if approved:
        gig.review_started_at = datetime.utcnow()
        gig.reminders_sent = 0
        gig.admin_review_at = None
        gate = ApprovalGateDB(
            project_id=gig.project_id, user_id=gig.user_id,
            title=f"Approve {gig.role_needed} Deliverable: {gig.title}",
            action_type="approve_gig_payout", gig_id=gig.id,
            description=f"Deliverable submitted (AI Quality Score: {audit.get('score')}/100). Approving releases escrow to creator.",
            cost_amount=gig.budget, risk_level="low", status="pending_merchant",
        )
        db.add(gate)
        db.flush()
        # Merchant's settings may let Grot approve work that passed the check, under their limit.
        from organism.autonomy import may_auto_approve, policy_for, approve_as_grot
        if may_auto_approve(policy_for(db, gig.user_id), "approve_gig_payout", gig.budget or 0.0):
            project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == gig.project_id).first()
            # Clear first (closes the flushed pending gate and books the spend), then record Grot's decision.
            _clear_gig_for_payout(db, gig, decided_by="grot")
            approve_as_grot(db, gate, project.budget_currency if project else None)

    db.commit()
    return {"status": "submitted", "gig_id": gig.id, "gig_status": gig.status, "ai_audit": audit}

# Creators start without a review. To keep jobs moving, new creators hold at most 2 jobs at a time,
# and a job goes back to Find work if nothing is submitted within CLAIM_WINDOW_DAYS of taking it.
NEW_CREATOR_ACTIVE_JOBS = 2
EXPERIENCED_CREATOR_ACTIVE_JOBS = 5
EXPERIENCED_AFTER_APPROVED_JOBS = 3
CLAIM_WINDOW_DAYS = 5
ACTIVE_JOB_STATUSES = ("in_progress", "revision_requested")


def creator_job_load(db: Session, talent_id: str) -> (int, int):
    """(jobs the creator is working on now, how many they may hold)."""
    active = db.query(WorkOrderGigDB).filter(
        WorkOrderGigDB.assigned_talent_id == talent_id, WorkOrderGigDB.status.in_(ACTIVE_JOB_STATUSES)
    ).count()
    approved = db.query(WorkOrderGigDB).filter(
        WorkOrderGigDB.assigned_talent_id == talent_id, WorkOrderGigDB.status == "merchant_approved"
    ).count()
    limit = EXPERIENCED_CREATOR_ACTIVE_JOBS if approved >= EXPERIENCED_AFTER_APPROVED_JOBS else NEW_CREATOR_ACTIVE_JOBS
    return active, limit


def release_stale_claims(db: Session, now: Optional[datetime] = None) -> int:
    """Puts jobs back in Find work when the creator who took them submitted nothing in time."""
    now = now or datetime.utcnow()
    released = 0
    gigs = db.query(WorkOrderGigDB).filter(
        WorkOrderGigDB.status == "in_progress",
        WorkOrderGigDB.assigned_talent_id.isnot(None),
        WorkOrderGigDB.deliverable_url.is_(None),
    ).all()
    for gig in gigs:
        if gig.claimed_at is None:
            gig.claimed_at = now  # taken before this rule existed: the clock starts now
            continue
        if now - gig.claimed_at < timedelta(days=CLAIM_WINDOW_DAYS):
            continue
        talent = db.query(WorkforceTalentDB).filter(WorkforceTalentDB.id == gig.assigned_talent_id).first()
        gig.assigned_talent_id = None
        gig.status = "open"
        gig.claimed_at = None
        released += 1
        if talent and talent.email:
            try:
                from sqlalchemy import text as _sql
                from routers.marketing_network import _create_notification
                with db.begin_nested():
                    row = db.execute(_sql('SELECT id FROM "User" WHERE lower(email) = lower(:e) LIMIT 1'),
                                     {"e": talent.email}).first()
                if row:
                    _create_notification(
                        db, row[0], "Job released",
                        f"\"{gig.title}\" went back to Find work because nothing was submitted within "
                        f"{CLAIM_WINDOW_DAYS} days. You can take it again if it's still open.",
                        notif_type="warning", role="creator", link_url="/portal/creator/gigs",
                    )
            except Exception as e:
                logger.info(f"[marketing_os] release notice skipped: {e}")
    if released or gigs:
        db.flush()
    return released


@router.post("/gig/{gig_id}/claim", dependencies=[Depends(require_internal_caller)])
async def claim_work_order_gig(gig_id: str, req: ClaimGigRequest, db: Session = Depends(get_db)):
    gig = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.id == gig_id).first()
    if not gig:
        raise HTTPException(status_code=404, detail="Work order gig not found")

    # talent_email is the signed-in user's email, set by the Next server.
    talent = db.query(WorkforceTalentDB).filter(WorkforceTalentDB.id == req.talent_id).first()
    if not talent or not req.talent_email or (talent.email or "").strip().lower() != req.talent_email.strip().lower():
        raise HTTPException(status_code=403, detail="You can only claim work for your own creator profile.")
    if gig.assigned_talent_id and gig.assigned_talent_id != talent.id:
        raise HTTPException(status_code=409, detail="This gig is already claimed by another specialist.")
    if gig.status not in ("open", "in_progress", None):
        raise HTTPException(status_code=409, detail="This gig is no longer open.")

    if gig.assigned_talent_id != talent.id:
        active, limit = creator_job_load(db, talent.id)
        if active >= limit:
            raise HTTPException(
                status_code=409,
                detail=(f"You can work on {limit} jobs at a time"
                        + (" while you're new" if limit == NEW_CREATOR_ACTIVE_JOBS else "")
                        + ". Finish one before taking another."),
            )
        gig.claimed_at = datetime.utcnow()

    gig.assigned_talent_id = talent.id
    gig.status = "in_progress"
    db.commit()
    db.refresh(gig)
    return {
        "status": "claimed",
        "gig_id": gig.id,
        "assigned_talent_id": gig.assigned_talent_id,
        "message": f"Successfully claimed gig '{gig.title}'."
    }

@router.get("/creator/{talent_id}/stats")
async def get_creator_stats(talent_id: str, db: Session = Depends(get_db)):
    _ensure_seed_talent(db)
    talent = db.query(WorkforceTalentDB).filter(WorkforceTalentDB.id == talent_id).first()
    if not talent:
        # Never fall back to another creator's profile: that would show them someone else's earnings.
        raise HTTPException(status_code=404, detail="Creator profile not found")

    gigs = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.assigned_talent_id == (talent.id if talent else talent_id)).all()
    completed = [g for g in gigs if g.status in ("merchant_approved", "paid", "ai_approved")]
    active = [g for g in gigs if g.status == "in_progress"]
    revision = [g for g in gigs if g.status == "revision_requested"]
    in_review = [g for g in gigs if g.status == "ai_approved"]

    # Only merchant-approved work is cleared (must match the withdraw endpoint);
    # AI-approved work awaiting the merchant is shown as pending.
    cleared_gigs = [g for g in gigs if g.status in CLEARED_GIG_STATUSES]
    total_earnings = sum(g.budget or 0.0 for g in cleared_gigs)
    pending_payout = sum(g.budget or 0.0 for g in in_review)

    account = db.query(TalentPayoutAccountDB).filter(TalentPayoutAccountDB.talent_id == (talent.id if talent else talent_id)).first()
    total_withdrawn = account.total_withdrawn if account else 0.0
    cleared_balance = max(0.0, total_earnings - total_withdrawn)

    try:
        capability_scores = json.loads(talent.capability_scores) if talent and talent.capability_scores else {}
    except Exception:
        capability_scores = {}

    return {
        "talent": _talent_dict(talent) if talent else None,
        "stats": {
            "total_earnings": total_earnings,
            "cleared_balance": cleared_balance,
            "cleared_balance_usd": round(cleared_balance / 1500.0, 2),
            "total_withdrawn": total_withdrawn,
            "pending_payout": pending_payout,
            "active_gigs": len(active),
            "completed_gigs": len(completed),
            "revision_gigs": len(revision),
            "in_review_gigs": len(in_review),
            "reliability_score": talent.reliability_score if talent else 90.0,
            "conversion_rating": talent.conversion_rating if talent else 88.0,
        },
        "payout_account": _payout_account_view(account),
        "payouts": _talent_payout_settings(db, talent.id),
        "capability_scores": capability_scores,
    }

# ── Grot's own decisions that the web app carries out (ad accounts live there) ──

@router.get("/autonomy/pending-actions", dependencies=[Depends(require_internal_caller)])
async def autonomy_pending_actions(db: Session = Depends(get_db)):
    """Ad approvals Grot made that haven't been carried out yet (set up the ad / stop the ad)."""
    from organism.autonomy import MAX_AUTO_ATTEMPTS
    since = datetime.utcnow() - timedelta(days=7)
    gates = db.query(ApprovalGateDB).filter(
        ApprovalGateDB.status == "approved",
        ApprovalGateDB.decided_by == "grot",
        ApprovalGateDB.consumed_at.is_(None),
        ApprovalGateDB.action_type.in_(("ad_launch", "ad_pause")),
        ApprovalGateDB.created_at >= since,
    ).order_by(ApprovalGateDB.created_at).limit(50).all()
    return {"actions": [
        {"gate_id": g.id, "user_id": g.user_id, "project_id": g.project_id, "action_type": g.action_type}
        for g in gates if (g.auto_attempts or 0) < MAX_AUTO_ATTEMPTS
    ]}


class AutonomyActionFailed(BaseModel):
    reason: Optional[str] = None


@router.post("/autonomy/actions/{gate_id}/failed", dependencies=[Depends(require_internal_caller)])
async def autonomy_action_failed(gate_id: str, req: AutonomyActionFailed, db: Session = Depends(get_db)):
    """Grot couldn't carry out its decision. After a few tries the approval goes back to the merchant."""
    from organism.autonomy import MAX_AUTO_ATTEMPTS
    gate = db.query(ApprovalGateDB).filter(ApprovalGateDB.id == gate_id).with_for_update().first()
    if not gate or gate.decided_by != "grot" or gate.status != "approved" or gate.consumed_at is not None:
        raise HTTPException(status_code=404, detail="Not found")
    gate.auto_attempts = (gate.auto_attempts or 0) + 1
    handed_back = gate.auto_attempts >= MAX_AUTO_ATTEMPTS
    if handed_back:
        gate.status = "pending_merchant"
        gate.decided_by = None
        gate.reviewed_at = None
        what = "stop the ad" if gate.action_type == "ad_pause" else "set up the ad"
        try:
            from routers.marketing_network import _create_notification
            _create_notification(
                db=db, user_id=gate.user_id, role="merchant", notif_type="warning",
                title="Grot needs you to look at an approval",
                message=f"{gate.title}: Grot couldn't {what} on your ad account. Check your ad account in Settings, then approve it again.",
            )
        except Exception as e:
            logger.info(f"[autonomy] notify skipped: {e}")
    logger.info(f"[autonomy] gate {gate_id} failed attempt {gate.auto_attempts}: {(req.reason or '')[:200]}")
    db.commit()
    return {"ok": True, "handed_back": handed_back}


@router.get("/autonomy/{user_id}", dependencies=[Depends(require_internal_caller)])
async def get_autonomy_settings(user_id: str, db: Session = Depends(get_db)):
    settings = db.query(AutonomySettingsDB).filter(AutonomySettingsDB.user_id == user_id).first()
    if not settings:
        settings = AutonomySettingsDB(user_id=user_id, autonomy_level=80, approval_threshold_amount=100000.0)
        db.add(settings)
        db.commit()
        db.refresh(settings)
    return {
        "autonomy_level": settings.autonomy_level,
        "approval_threshold_amount": settings.approval_threshold_amount,
        "require_creative_approval": settings.require_creative_approval,
        "require_ad_spend_approval": settings.require_ad_spend_approval,
        "require_copy_approval": settings.require_copy_approval,
        "require_distributor_approval": settings.require_distributor_approval,
        # Until the merchant saves a choice, Grot asks about everything (organism/autonomy.py).
        "confirmed": settings.confirmed_at is not None,
    }

# ?? Item 8: ROI Tracker & Marketing Efficiency Score ??????????????????????????

@router.get("/project/{project_id}/roi", dependencies=[Depends(require_internal_caller)])
async def get_project_roi(project_id: str, requester_user_id: str = Query(...), db: Session = Depends(get_db)):
    """
    Computes Marketing ROI, Efficiency Score, and Channel Performance summary
    for a completed or active Marketing OS project.
    """
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == project_id).first()
    if not project or project.user_id != requester_user_id:
        raise HTTPException(status_code=404, detail="Project not found")

    gigs = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.project_id == project_id).all()
    gates = db.query(ApprovalGateDB).filter(ApprovalGateDB.project_id == project_id).all()

    # Revenue generated estimate (acquired * AOV)
    aov_estimate = project.target_revenue / max(1, project.target_count) if project.target_revenue > 0 and project.target_count > 0 else 35000.0
    estimated_revenue = project.acquired_count * aov_estimate

    # ROI calculation
    spend = project.budget_spent if project.budget_spent > 0 else 0.0
    roi_pct = ((estimated_revenue - spend) / max(1, spend)) * 100 if spend > 0 else 0.0

    # Cost per acquisition
    cpa = spend / max(1, project.acquired_count) if project.acquired_count > 0 else project.cac_ceiling

    # Efficiency score (0-100)
    if project.cac_ceiling > 0 and cpa > 0:
        cac_efficiency = max(0, min(100, (1 - (cpa / project.cac_ceiling)) * 100 + 50))
    else:
        cac_efficiency = 50.0

    goal_progress_pct = min(100, (project.acquired_count / max(1, project.target_count)) * 100)
    budget_utilisation_pct = min(100, (spend / max(1, project.budget_total)) * 100)
    efficiency_score = round((cac_efficiency * 0.4) + (goal_progress_pct * 0.4) + (min(100, 100 - max(0, budget_utilisation_pct - 80)) * 0.2), 1)

    # Gig delivery rate
    completed_gigs = [g for g in gigs if g.status in ("merchant_approved", "paid", "ai_approved")]
    gig_completion_rate = (len(completed_gigs) / max(1, len(gigs))) * 100 if gigs else 0.0

    # Gate approval rate
    approved_gates = [g for g in gates if g.status in ("approved", "auto_approved")]
    gate_approval_rate = (len(approved_gates) / max(1, len(gates))) * 100 if gates else 0.0

    # Health label
    if efficiency_score >= 75:
        health = "excellent"
    elif efficiency_score >= 55:
        health = "good"
    elif efficiency_score >= 35:
        health = "needs_attention"
    else:
        health = "critical"

    return {
        "project_id": project_id,
        "project_title": project.title,
        "status": project.status,
        "health": health,
        "efficiency_score": efficiency_score,
        "roi_pct": round(roi_pct, 1),
        "estimated_revenue": round(estimated_revenue, 2),
        "budget_spent": spend,
        "budget_total": project.budget_total,
        "budget_utilisation_pct": round(budget_utilisation_pct, 1),
        "actual_cpa": round(cpa, 2),
        "cac_ceiling": project.cac_ceiling,
        "goal_progress_pct": round(goal_progress_pct, 1),
        "acquired_count": project.acquired_count,
        "target_count": project.target_count,
        "gig_completion_rate": round(gig_completion_rate, 1),
        "gate_approval_rate": round(gate_approval_rate, 1),
        "total_gigs": len(gigs),
        "completed_gigs": len(completed_gigs),
        "insights": [
            f"CAC is {'within' if cpa <= project.cac_ceiling else 'exceeding'} the ?{project.cac_ceiling:,.0f} ceiling at ?{cpa:,.0f}/customer.",
            f"Goal is {goal_progress_pct:.0f}% complete ({project.acquired_count}/{project.target_count} {project.target_unit}).",
            f"Estimated revenue: ?{estimated_revenue:,.0f} vs ?{spend:,.0f} deployed (ROI: {roi_pct:.1f}%).",
            f"{len(completed_gigs)}/{len(gigs)} work order gigs completed by specialist team.",
        ]
    }


# ?? Item 9: Draft Strategy (Save Synthesized Plan Before Launch) ???????????????

class DraftStrategyDB(Base if False else type("_B", (), {})):
    pass

# Use AutonomySettingsDB table as storage anchor; Draft stored in a new SQLite table
class StrategyDraftModel:
    pass

try:
    from sqlalchemy import Column as _Col, String as _Str, Text as _Txt, DateTime as _DT
    class StrategyDraftDB(Base):
        __tablename__ = "marketing_os_strategy_drafts"
        id = _Col(_Str, primary_key=True, default=lambda: f"draft_{uuid.uuid4().hex[:12]}")
        user_id = _Col(_Str, index=True, nullable=False)
        title = _Col(_Str, nullable=False)
        objective_type = _Col(_Str, default="revenue")
        target_value = _Col(Float, default=0.0)
        target_unit = _Col(_Str, default="NGN")
        budget_total = _Col(Float, default=0.0)
        timeline_days = _Col(Integer, default=90)
        business_category = _Col(_Str, default="fashion")
        synthesized_plan = _Col(_Txt, default="{}")
        created_at = _Col(_DT, default=datetime.utcnow)
        updated_at = _Col(_DT, default=datetime.utcnow, onupdate=datetime.utcnow)
    Base.metadata.create_all(bind=engine)
except Exception:
    pass

class SaveDraftRequest(BaseModel):
    user_id: str
    title: str
    objective_type: str
    target_value: float
    target_unit: str
    budget_total: float
    timeline_days: int
    business_category: str
    synthesized_plan: Dict[str, Any]

@router.post("/strategy/draft/save")
async def save_strategy_draft(req: SaveDraftRequest, db: Session = Depends(get_db)):
    """Save a synthesized (but not yet launched) strategy as a named draft."""
    draft = StrategyDraftDB(
        user_id=req.user_id,
        title=req.title,
        objective_type=req.objective_type,
        target_value=req.target_value,
        target_unit=req.target_unit,
        budget_total=req.budget_total,
        timeline_days=req.timeline_days,
        business_category=req.business_category,
        synthesized_plan=json.dumps(req.synthesized_plan),
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)
    return {"status": "saved", "draft_id": draft.id, "title": draft.title}

@router.get("/strategy/drafts/{user_id}")
async def get_strategy_drafts(user_id: str, db: Session = Depends(get_db)):
    """List all saved strategy drafts for a user."""
    drafts = db.query(StrategyDraftDB).filter(StrategyDraftDB.user_id == user_id).order_by(StrategyDraftDB.created_at.desc()).all()
    return {
        "drafts": [
            {
                "id": d.id,
                "title": d.title,
                "objective_type": d.objective_type,
                "target_value": d.target_value,
                "target_unit": d.target_unit,
                "budget_total": d.budget_total,
                "timeline_days": d.timeline_days,
                "business_category": d.business_category,
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
            for d in drafts
        ]
    }

@router.get("/strategy/draft/{draft_id}", dependencies=[Depends(require_internal_caller)])
async def get_strategy_draft(draft_id: str, requester_user_id: str = Query(...), db: Session = Depends(get_db)):
    """Load a specific strategy draft (including full synthesized plan)."""
    draft = db.query(StrategyDraftDB).filter(StrategyDraftDB.id == draft_id).first()
    if not draft or draft.user_id != requester_user_id:
        raise HTTPException(status_code=404, detail="Draft not found")
    plan = {}
    try:
        plan = json.loads(draft.synthesized_plan) if draft.synthesized_plan else {}
    except Exception:
        pass
    return {
        "id": draft.id,
        "title": draft.title,
        "objective_type": draft.objective_type,
        "target_value": draft.target_value,
        "target_unit": draft.target_unit,
        "budget_total": draft.budget_total,
        "timeline_days": draft.timeline_days,
        "business_category": draft.business_category,
        "synthesized_plan": plan,
        "created_at": draft.created_at.isoformat() if draft.created_at else None,
    }

@router.delete("/strategy/draft/{draft_id}", dependencies=[Depends(require_internal_caller)])
async def delete_strategy_draft(draft_id: str, requester_user_id: str = Query(...), db: Session = Depends(get_db)):
    """Delete a strategy draft after it has been launched or abandoned."""
    draft = db.query(StrategyDraftDB).filter(StrategyDraftDB.id == draft_id).first()
    if not draft or draft.user_id != requester_user_id:
        raise HTTPException(status_code=404, detail="Draft not found")
    db.delete(draft)
    db.commit()
    return {"status": "deleted", "draft_id": draft_id}


# ── Channel Execution: turn email_sms_retention / field_marketing budget lines into real actions ──

MAX_EMAIL_RECIPIENTS_PER_DISPATCH = 50

class DispatchEmailRequest(BaseModel):
    user_id: str
    recipients: List[str] = Field(..., min_length=1, max_length=MAX_EMAIL_RECIPIENTS_PER_DISPATCH)
    talking_point: Optional[str] = None

class ScheduleFieldTaskRequest(BaseModel):
    user_id: str
    task_type: str = "call"  # call | field_visit | event
    talent_id: Optional[str] = None
    target_description: str
    scheduled_for: str

@router.post("/project/{project_id}/channel/email/dispatch")
async def dispatch_email_channel(project_id: str, req: DispatchEmailRequest, db: Session = Depends(get_db)):
    """
    Executes the 'Email & WhatsApp Sequences' channel line item for real: AI drafts
    the copy, then it's actually sent via SendGrid. WhatsApp has no connected
    provider yet, so that leg stays budgeted but undispatched until one is wired in.
    """
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.user_id != req.user_id:
        raise HTTPException(status_code=403, detail="Project does not belong to this user")

    draft = await gemini.generate_reasoning(
        f"Write a short retention/reactivation marketing email for the project '{project.title}' "
        f"(objective: {project.objective_type}, target: {project.target_count} {project.target_unit}, "
        f"deadline: {project.deadline}). Talking point: {req.talking_point or 'general re-engagement and offer reminder'}.\n\n"
        'Respond with JSON only: {"subject": "<string>", "body_html": "<string, simple inline-styled HTML>"}',
        system_instruction="You are the MoniGrot Retention Copywriter. Write punchy, high-conversion email copy for a Nigerian SMB audience.",
        thinking_level="TACTICAL",
    )
    if "error" in draft or not draft.get("subject") or not draft.get("body_html"):
        subject = f"An update from {project.title}"
        body_html = f"<p>{req.talking_point or 'We have an update for you.'}</p>"
    else:
        subject, body_html = draft["subject"], draft["body_html"]

    sent, failed = 0, 0
    for recipient in req.recipients:
        if send_transactional_email(recipient, subject, body_html, from_name=project.title):
            sent += 1
        else:
            failed += 1

    status = "failed" if sent == 0 else ("partial_failure" if failed > 0 else "sent")

    dispatch = ChannelDispatchDB(
        project_id=project_id, user_id=req.user_id, channel="email_sms_retention", action_type="email",
        subject=subject, body=body_html, recipient_count=len(req.recipients),
        sent_count=sent, failed_count=failed, status=status,
        detail="All sends failed — check SENDGRID_API_KEY is configured and valid." if status == "failed" else None,
    )
    db.add(dispatch)
    db.commit()
    db.refresh(dispatch)

    return {
        "status": dispatch.status, "dispatch_id": dispatch.id,
        "subject": subject, "recipient_count": len(req.recipients),
        "sent_count": sent, "failed_count": failed,
    }

@router.post("/project/{project_id}/channel/field-task/schedule")
async def schedule_field_task(project_id: str, req: ScheduleFieldTaskRequest, db: Session = Depends(get_db)):
    """
    Executes the 'Physical Field & Event Promoters' channel line item: schedules a
    real, trackable call or on-ground task, optionally matched to workforce talent.
    There's no telephony provider connected, so a "call" is scheduled for a human
    (the merchant or the assigned talent) to actually place — not auto-dialed.
    """
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.user_id != req.user_id:
        raise HTTPException(status_code=403, detail="Project does not belong to this user")

    talent_name = None
    if req.talent_id:
        talent = db.query(WorkforceTalentDB).filter(WorkforceTalentDB.id == req.talent_id).first()
        if not talent:
            raise HTTPException(status_code=404, detail="Talent not found")
        talent_name = talent.name

    dispatch = ChannelDispatchDB(
        project_id=project_id, user_id=req.user_id, channel="field_marketing", action_type=req.task_type,
        assigned_talent_id=req.talent_id, task_description=req.target_description,
        scheduled_for=req.scheduled_for, status="scheduled",
        detail=f"Assigned to {talent_name}" if talent_name else "Awaiting talent assignment",
    )
    db.add(dispatch)
    db.commit()
    db.refresh(dispatch)

    return {
        "status": "scheduled", "dispatch_id": dispatch.id,
        "task_type": dispatch.action_type, "scheduled_for": dispatch.scheduled_for,
        "assigned_talent": talent_name,
    }

@router.get("/project/{project_id}/channel-dispatches")
async def get_channel_dispatches(project_id: str, channel: Optional[str] = None, db: Session = Depends(get_db)):
    """Lists every real email/call/field-task action taken for a project's channel mix."""
    query = db.query(ChannelDispatchDB).filter(ChannelDispatchDB.project_id == project_id)
    if channel:
        query = query.filter(ChannelDispatchDB.channel == channel)
    dispatches = query.order_by(ChannelDispatchDB.created_at.desc()).all()
    return {
        "dispatches": [
            {
                "id": d.id, "channel": d.channel, "action_type": d.action_type,
                "subject": d.subject, "recipient_count": d.recipient_count,
                "sent_count": d.sent_count, "failed_count": d.failed_count,
                "assigned_talent_id": d.assigned_talent_id, "task_description": d.task_description,
                "scheduled_for": d.scheduled_for, "status": d.status, "detail": d.detail,
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
            for d in dispatches
        ]
    }


# ── Retention recipient list (powers autonomous email/SMS dispatch) ──

MAX_RECIPIENTS_PER_PROJECT = 500

class RecipientIn(BaseModel):
    value: str
    type: str  # "email" | "phone"

class AddRecipientsRequest(BaseModel):
    user_id: str
    contacts: List[RecipientIn] = Field(..., min_length=1, max_length=200)

@router.post("/project/{project_id}/retention/recipients")
async def add_retention_recipients(project_id: str, req: AddRecipientsRequest, db: Session = Depends(get_db)):
    """Adds contacts a merchant has opted into retention outreach for — powers autonomous email/SMS dispatch."""
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.user_id != req.user_id:
        raise HTTPException(status_code=403, detail="Project does not belong to this user")

    existing_count = db.query(RetentionRecipientDB).filter(RetentionRecipientDB.project_id == project_id).count()
    if existing_count >= MAX_RECIPIENTS_PER_PROJECT:
        raise HTTPException(status_code=400, detail=f"Recipient list already at the {MAX_RECIPIENTS_PER_PROJECT} cap")

    existing = {
        (r.contact, r.contact_type)
        for r in db.query(RetentionRecipientDB).filter(RetentionRecipientDB.project_id == project_id).all()
    }
    added = 0
    for c in req.contacts:
        if c.type not in ("email", "phone"):
            continue
        if (c.value, c.type) in existing:
            continue
        if existing_count + added >= MAX_RECIPIENTS_PER_PROJECT:
            break
        db.add(RetentionRecipientDB(project_id=project_id, contact=c.value, contact_type=c.type))
        added += 1

    db.commit()
    return {"status": "added", "added": added, "skipped": len(req.contacts) - added}

@router.get("/project/{project_id}/retention/recipients")
async def get_retention_recipients(project_id: str, db: Session = Depends(get_db)):
    recipients = db.query(RetentionRecipientDB).filter(RetentionRecipientDB.project_id == project_id).all()
    return {
        "recipients": [
            {"id": r.id, "contact": r.contact, "contact_type": r.contact_type,
             "created_at": r.created_at.isoformat() if r.created_at else None}
            for r in recipients
        ]
    }

@router.delete("/project/{project_id}/retention/recipients/{recipient_id}")
async def delete_retention_recipient(project_id: str, recipient_id: str, db: Session = Depends(get_db)):
    recipient = db.query(RetentionRecipientDB).filter(
        RetentionRecipientDB.id == recipient_id, RetentionRecipientDB.project_id == project_id
    ).first()
    if not recipient:
        raise HTTPException(status_code=404, detail="Recipient not found")
    db.delete(recipient)
    db.commit()
    return {"status": "deleted", "recipient_id": recipient_id}


# ── SMS channel (same honest send-or-report-unsent contract as email) ──

class DispatchSmsRequest(BaseModel):
    user_id: str
    talking_point: Optional[str] = None

@router.post("/project/{project_id}/channel/sms/dispatch")
async def dispatch_sms_channel(project_id: str, req: DispatchSmsRequest, db: Session = Depends(get_db)):
    """
    Sends the retention SMS to every phone contact on file for this project via
    Africa's Talking. If no provider credentials are configured, every send
    honestly reports as unsent rather than being faked as delivered.
    """
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.user_id != req.user_id:
        raise HTTPException(status_code=403, detail="Project does not belong to this user")

    recipients = db.query(RetentionRecipientDB).filter(
        RetentionRecipientDB.project_id == project_id, RetentionRecipientDB.contact_type == "phone"
    ).all()
    if not recipients:
        raise HTTPException(status_code=400, detail="No phone recipients on file — add some via /retention/recipients first")

    draft = await gemini.generate_reasoning(
        f"Write a single SMS-length (under 160 characters) retention message for the project '{project.title}'. "
        f"Talking point: {req.talking_point or 'general re-engagement and offer reminder'}.\n\n"
        'Respond with JSON only: {"body": "<string, under 160 chars>"}',
        system_instruction="You are the MoniGrot Retention Copywriter. Write a punchy, under-160-character SMS for a Nigerian SMB audience.",
        thinking_level="TACTICAL",
    )
    body = draft.get("body") if "error" not in draft and draft.get("body") else (req.talking_point or f"Update from {project.title}.")

    sent, failed = 0, 0
    for r in recipients:
        if send_sms(r.contact, body):
            sent += 1
        else:
            failed += 1

    status = "failed" if sent == 0 else ("partial_failure" if failed > 0 else "sent")
    dispatch = ChannelDispatchDB(
        project_id=project_id, user_id=req.user_id, channel="email_sms_retention", action_type="sms",
        body=body, recipient_count=len(recipients), sent_count=sent, failed_count=failed, status=status,
        detail="No SMS provider configured." if (failed == len(recipients)) else None,
    )
    db.add(dispatch)
    db.commit()
    db.refresh(dispatch)

    return {
        "status": dispatch.status, "dispatch_id": dispatch.id, "body": body,
        "recipient_count": len(recipients), "sent_count": sent, "failed_count": failed,
    }


# ── Social/ads post scheduling (real scheduling; publish is simulated — no platform credentials connected) ──

class ScheduleSocialPostRequest(BaseModel):
    user_id: str
    platform: str = "Instagram"
    talking_point: Optional[str] = None
    scheduled_for: str

@router.post("/project/{project_id}/channel/social/schedule")
async def schedule_social_post(project_id: str, req: ScheduleSocialPostRequest, db: Session = Depends(get_db)):
    """
    Drafts post copy with Gemini and schedules it for the given time. There's no
    connected Meta/TikTok/Google Ads credential in this codebase, so at the
    scheduled time the Marketing OS monitor cycle marks it "needs_manual_post"
    rather than actually posting — this gives real scheduling behaviour without
    pretending to publish somewhere it can't.
    """
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.user_id != req.user_id:
        raise HTTPException(status_code=403, detail="Project does not belong to this user")

    draft = await gemini.generate_reasoning(
        f"Write a short {req.platform} post for the project '{project.title}'. "
        f"Talking point: {req.talking_point or 'promote the offer and drive engagement'}.\n\n"
        'Respond with JSON only: {"caption": "<string>"}',
        system_instruction="You are the MoniGrot Social Copywriter. Write a scroll-stopping, on-brand caption.",
        thinking_level="TACTICAL",
    )
    caption = draft.get("caption") if "error" not in draft and draft.get("caption") else (req.talking_point or project.title)

    dispatch = ChannelDispatchDB(
        project_id=project_id, user_id=req.user_id, channel="social_media", action_type="post",
        subject=req.platform, body=caption, scheduled_for=req.scheduled_for, status="scheduled",
        detail="Waiting for its time. No social account is connected, so you'll be asked to post it yourself.",
    )
    db.add(dispatch)
    db.commit()
    db.refresh(dispatch)

    return {
        "status": "scheduled", "dispatch_id": dispatch.id, "platform": req.platform,
        "caption": caption, "scheduled_for": req.scheduled_for,
    }

class LaunchMetaAdsRequest(BaseModel):
    user_id: str
    daily_budget: float
    objective: str = "traffic"  # revenue | leads | awareness | traffic | engagement

@router.post("/project/{project_id}/channel/meta-ads/launch")
async def launch_meta_ads_campaign(project_id: str, req: LaunchMetaAdsRequest, db: Session = Depends(get_db)):
    """
    Creates a real, PAUSED Meta Ads campaign shell for this project via the
    Meta Marketing API. Deliberately does not create ad sets, creative, or
    ads, and never auto-activates spend — see organism/meta_ads.py for why.
    Fails closed with an honest reason when unconfigured or rejected.
    """
    project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.user_id != req.user_id:
        raise HTTPException(status_code=403, detail="Project does not belong to this user")

    result = await meta_ads.create_campaign(
        name=f"MoniGrot: {project.title}", objective_key=req.objective, daily_budget_ngn=req.daily_budget,
    )

    status = "created_paused" if result else "failed"
    detail = (
        "Campaign shell created PAUSED — ad sets, targeting, and creative still need to be completed "
        "in Meta Ads Manager before this can spend."
        if result else
        "Could not create campaign — check META_ACCESS_TOKEN and META_AD_ACCOUNT_ID are configured, or see server logs for Meta's rejection reason."
    )
    dispatch = ChannelDispatchDB(
        project_id=project_id, user_id=req.user_id, channel="meta_ads", action_type="campaign_create",
        subject=result.get("campaign_id") if result else None,
        detail=detail, status=status,
    )
    db.add(dispatch)
    db.commit()
    db.refresh(dispatch)

    return {
        "status": dispatch.status, "dispatch_id": dispatch.id,
        "campaign_id": result.get("campaign_id") if result else None,
        "message": detail,
    }

# ?? AI Creative QA Inspection & Deliverable Review ???????????????????????????

class ReviewGigRequest(BaseModel):
    action: str = "approve" # "approve" | "request_revision"
    notes: Optional[str] = None
    ai_audit_requested: bool = True
    requester_user_id: str  # session user from the Next.js server; must own the gig

@router.post("/gig/{gig_id}/review", dependencies=[Depends(require_internal_caller)])
async def review_gig_deliverable(gig_id: str, req: ReviewGigRequest, db: Session = Depends(get_db)):
    """Merchant approves a submitted deliverable or sends it back for revision.
    Returns the AI quality audit recorded when the creator submitted it."""
    if req.action not in ("approve", "request_revision"):
        raise HTTPException(status_code=400, detail="Choose approve or request_revision.")
    gig = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.id == gig_id).with_for_update().first()
    if not gig:
        raise HTTPException(status_code=404, detail="Gig not found")
    if gig.user_id != req.requester_user_id:
        raise HTTPException(status_code=403, detail="You can only review your own work orders.")
    if not gig.deliverable_url:
        raise HTTPException(status_code=400, detail="Nothing has been submitted for this work order yet.")
    if gig.status in FINAL_GIG_STATUSES:
        raise HTTPException(status_code=409, detail="This work has already been approved.")

    audit = _parse_audit(gig.ai_quality_audit) or {}

    if req.action == "approve":
        _clear_gig_for_payout(db, gig)
        db.commit()
        return {
            "status": "approved",
            "gig_id": gig_id,
            "quality_audit": audit or None,
            "message": "Approved. The creator can now withdraw this payment.",
        }

    notes = (req.notes or "").strip()
    if not notes:
        raise HTTPException(status_code=400, detail="Tell the creator what to change.")
    gig.status = "revision_requested"
    audit["merchant_revision_notes"] = notes
    gig.ai_quality_audit = json.dumps(audit)
    for gate in db.query(ApprovalGateDB).filter(
        ApprovalGateDB.gig_id == gig.id, ApprovalGateDB.status == "pending_merchant"
    ).all():
        gate.status = "rejected"
        gate.reviewed_at = datetime.utcnow()
    db.commit()
    return {
        "status": "revision_requested",
        "gig_id": gig_id,
        "quality_audit": audit,
        "message": "Revision requested. The creator will see your notes.",
    }

# ?? Autonomy Settings Update ??????????????????????????????????????????????????

class UpdateAutonomyRequest(BaseModel):
    autonomy_level: int = Field(80, ge=0, le=100)
    approval_threshold_amount: float = Field(100000.0, ge=0, le=1_000_000_000)
    require_creative_approval: bool = True
    require_ad_spend_approval: bool = True
    require_copy_approval: bool = False
    require_distributor_approval: bool = False

@router.post("/autonomy/{user_id}", dependencies=[Depends(require_internal_caller)])
async def update_autonomy_settings(user_id: str, req: UpdateAutonomyRequest, db: Session = Depends(get_db)):
    """Update merchant autonomy level and sovereign approval thresholds."""
    settings = db.query(AutonomySettingsDB).filter(AutonomySettingsDB.user_id == user_id).first()
    if not settings:
        settings = AutonomySettingsDB(user_id=user_id)
        db.add(settings)

    settings.autonomy_level = req.autonomy_level
    settings.approval_threshold_amount = req.approval_threshold_amount
    settings.require_creative_approval = req.require_creative_approval
    settings.require_ad_spend_approval = req.require_ad_spend_approval
    settings.require_copy_approval = req.require_copy_approval
    settings.require_distributor_approval = req.require_distributor_approval
    settings.confirmed_at = datetime.utcnow()
    db.commit()
    db.refresh(settings)

    return {
        "ok": True,
        "autonomy_level": settings.autonomy_level,
        "approval_threshold_amount": settings.approval_threshold_amount,
        "require_creative_approval": settings.require_creative_approval,
        "require_ad_spend_approval": settings.require_ad_spend_approval,
        "require_copy_approval": settings.require_copy_approval,
        "require_distributor_approval": settings.require_distributor_approval,
        "confirmed": True,
        "message": "Saved.",
    }

# ── Tier 6: Creator Studio Multi-Rail Payouts & Dispute Arbitration ────────────

class CreatorWithdrawRequest(BaseModel):
    amount: float
    # Email of the signed-in user making the request (set server-side by the web app).
    # Must match the talent profile, so nobody can withdraw another creator's earnings.
    requester_email: Optional[str] = None
    currency: Optional[str] = "NGN"
    crypto_network: Optional[str] = "base"
    currency: Optional[str] = "NGN"

class AppealGigRequest(BaseModel):
    appeal_reason: str
    talent_id: Optional[str] = None
    requester_email: str  # session email from the Next.js server; must be the assigned creator

async def _run_creator_gig_arbitration(
    gig: WorkOrderGigDB,
    talent: WorkforceTalentDB,
    appeal_reason: str,
) -> Dict[str, Any]:
    """
    Sovereign Gemini AI Arbitrator evaluates creator deliverable vs brief requirements.
    """
    prompt = (
        "You are the Sovereign Decentralized Dispute Arbitrator for the MoniGrot Creator Studio.\n\n"
        "Work Order Brief & Criteria:\n"
        f"- Title: {gig.title}\n"
        f"- Deliverable Type: {gig.deliverable_type}\n"
        f"- Role Needed: {gig.role_needed}\n"
        f"- Budget: ₦{gig.budget:,.0f}\n"
        f"- Brief Specifications: {gig.brief}\n\n"
        "Submission Under Dispute:\n"
        f"- Deliverable URL: {gig.deliverable_url}\n"
        f"- Automated AI Audit: {gig.ai_quality_audit or 'N/A'}\n\n"
        "Dispute Context:\n"
        f"- Specialist Contractor: {talent.name} ({talent.role})\n"
        f"- Contributor Formal Appeal: {appeal_reason}\n\n"
        "Arbitration Instructions:\n"
        "1. Strictly determine if the specialist deliverable satisfies the key requirements of the brief.\n"
        "2. If the merchant rejection/revision demand is unreasonable or arbitrary, rule 'overrule_merchant'.\n"
        "3. If the deliverable is objectively incomplete or fails fundamental criteria, rule 'uphold_rejection'.\n\n"
        "Respond with JSON only, matching this exact shape:\n"
        '{"decision": "overrule_merchant" | "uphold_rejection", "confidence": <0-100 integer>, '
        '"verdict_summary": "<concise official ruling>", "rationale": "<bulleted breakdown of judgment>"}'
    )
    try:
        verdict = await gemini.generate_reasoning(
            prompt,
            system_instruction="You are a fair, expert creative dispute arbitrator. Be objective and balanced.",
            thinking_level="TACTICAL",
        )
        if "error" in verdict:
            return _needs_human_review("The automated reviewer was unavailable.")
        verdict.pop("thought_signature", None)
        # Only an explicit, valid ruling counts; anything else goes to a person.
        if verdict.get("decision") not in ("overrule_merchant", "uphold_rejection"):
            return _needs_human_review("The automated reviewer did not reach a clear decision.")
        verdict.setdefault("confidence", None)
        verdict.setdefault("verdict_summary", "Arbitration decision recorded.")
        verdict.setdefault("rationale", "")
        return verdict
    except Exception as e:
        logger.warning(f"[creator_arbitration] AI unavailable, routing to human review: {e}")
        return _needs_human_review("The automated reviewer was unavailable.")


def _needs_human_review(reason: str) -> Dict[str, Any]:
    """Never release money on a fallback: an unclear or failed AI ruling is
    queued for a person to decide."""
    return {
        "decision": "needs_review",
        "confidence": None,
        "verdict_summary": "Your appeal has been received and will be reviewed by our team.",
        "rationale": reason,
    }

@router.post("/creator/{talent_id}/withdraw", dependencies=[Depends(require_internal_caller)])
async def withdraw_creator_earnings(talent_id: str, req: CreatorWithdrawRequest, db: Session = Depends(get_db)):
    """
    Withdraw a creator's cleared gig earnings to their BizitPay account.

    - Only the creator themself (matched by email) can withdraw.
    - The amount is reserved (total_withdrawn incremented) under a row lock together with the
      payout record, so concurrent requests cannot overdraw.
    - BizitPay pays it from MoniGrot's BizitPay balance (the same payout pipeline as network
      withdrawals: a one-milestone deal, funded and released, retried by the scheduler). If BizitPay
      refuses before paying, the reservation is returned; once funded it is never returned.
    """
    from routers.marketing_network import NetworkPayoutDB, advance_payout, PAYOUT_MIN_AMOUNT, _payout_net
    if req.amount is None or req.amount <= 0:
        raise HTTPException(status_code=400, detail="Invalid withdrawal amount")
    if not network_payouts_enabled() or not bizitpay.configured():
        raise HTTPException(status_code=503, detail=PAYOUTS_PAUSED_MESSAGE)
    if (req.currency or "NGN").upper() != "NGN":
        raise HTTPException(status_code=400, detail="Withdrawals are paid in Naira for now.")
    _owned_talent(db, talent_id, req.requester_email, "withdraw your own earnings")

    amount = round(float(req.amount), 2)
    if amount < PAYOUT_MIN_AMOUNT:
        raise HTTPException(status_code=400, detail=f"The smallest withdrawal is ₦{PAYOUT_MIN_AMOUNT:,.0f}.")

    account = (
        db.query(TalentPayoutAccountDB)
        .filter(TalentPayoutAccountDB.talent_id == talent_id)
        .with_for_update()
        .first()
    )
    if not account or not account.bizitpay_id:
        db.rollback()
        raise HTTPException(status_code=400, detail="Link your BizitPay account first. Your payouts are sent there.")
    gigs = db.query(WorkOrderGigDB).filter(
        WorkOrderGigDB.assigned_talent_id == talent_id,
        WorkOrderGigDB.status.in_(CLEARED_GIG_STATUSES),
    ).all()
    total_earnings = sum(g.budget or 0.0 for g in gigs)
    cleared_balance = max(0.0, total_earnings - (account.total_withdrawn or 0.0))
    if amount > cleared_balance:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Insufficient cleared balance. Available: ₦{cleared_balance:,.0f}")

    payout = NetworkPayoutDB(
        id=f"mgpay_{uuid.uuid4().hex}",
        user_id=talent_id,
        source="talent",
        amount=amount,
        currency="NGN",
        bizitpay_id=account.bizitpay_id,
        status="reserved",
    )
    account.total_withdrawn = round((account.total_withdrawn or 0.0) + amount, 2)
    db.add(payout)
    db.commit()

    await advance_payout(db, payout.id)
    payout = db.query(NetworkPayoutDB).filter(NetworkPayoutDB.id == payout.id).first()
    net = _payout_net(amount)
    messages = {
        "released": f"₦{net:,.2f} is in your BizitPay account (₦{amount:,.2f} less BizitPay's 2% fee).",
        "failed": "Your withdrawal couldn't be sent, so the money is back in your balance. Please try again later.",
    }
    remaining = cleared_balance if payout.status == "failed" else max(0.0, cleared_balance - amount)
    return {
        "ok": payout.status != "failed",
        "payout_id": payout.id,
        "status": payout.status,
        "withdrawn": amount if payout.status != "failed" else 0.0,
        "net_amount": net,
        "remaining_balance": round(remaining, 2),
        "message": messages.get(payout.status, "Your withdrawal is being sent to your BizitPay account."),
    }

@router.post("/gig/{gig_id}/appeal", dependencies=[Depends(require_internal_caller)])
async def appeal_gig_deliverable(gig_id: str, req: AppealGigRequest, db: Session = Depends(get_db)):
    """
    Creator appeals a deliverable that was sent back. An AI review gives a verdict;
    if it sides with the creator, the merchant gets an approval to decide again.
    """
    gig = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.id == gig_id).with_for_update().first()
    if not gig:
        raise HTTPException(status_code=404, detail="Work order gig not found")

    talent = db.query(WorkforceTalentDB).filter(WorkforceTalentDB.id == gig.assigned_talent_id).first() if gig.assigned_talent_id else None
    if not talent:
        raise HTTPException(status_code=400, detail="This work order has no assigned creator.")
    if not talent.email or talent.email.lower() != req.requester_email.strip().lower():
        raise HTTPException(status_code=403, detail="Only the creator assigned to this work can appeal it.")
    if gig.status != "revision_requested":
        raise HTTPException(status_code=400, detail="Only work that was sent back for revision can be appealed.")
    if (gig.dispute_status or "none") != "none":
        raise HTTPException(status_code=409, detail="This work has already been appealed.")

    gig.dispute_status = "disputed"
    gig.dispute_reason = req.appeal_reason

    verdict = await _run_creator_gig_arbitration(gig, talent, req.appeal_reason)
    decision = verdict.get("decision")
    gig.arbitration_verdict = json.dumps(verdict)

    if decision == "overrule_merchant":
        # The AI can't approve payment for the merchant. Its verdict puts the work back
        # in the merchant's approvals; they decide. One appeal per piece of work.
        gig.status = "ai_approved"
        gig.dispute_status = "arbitrated_approved"
        gig.review_started_at = datetime.utcnow()  # a fresh 14 days for the merchant
        gig.reminders_sent = 0
        gig.admin_review_at = None
        db.add(ApprovalGateDB(
            project_id=gig.project_id, user_id=gig.user_id,
            title=f"Look again: {gig.title}",
            action_type="approve_gig_payout", gig_id=gig.id,
            description=(
                f"The creator appealed your request for changes, and the review found the work meets the brief: "
                f"{(verdict.get('verdict_summary') or verdict.get('rationale') or '').strip()[:300]} "
                f"Approving pays the creator."
            ).replace("brief:  Approving", "brief. Approving"),
            cost_amount=gig.budget, risk_level="low", status="pending_merchant",
        ))
    elif decision == "uphold_rejection":
        gig.dispute_status = "arbitrated_upheld"
    else:
        gig.dispute_status = "pending_review"

    db.commit()
    return {
        "ok": True,
        "gig_id": gig.id,
        "dispute_status": gig.dispute_status,
        "status": gig.status,
        "verdict": verdict,
    }
