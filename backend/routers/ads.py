"""
Closed-Loop Ad Publishing Router
Proxies Meta Marketing API, Google Ads API, and TikTok Ads API.
All platform secrets stay server-side. The Next.js frontend never
touches the ad platform APIs directly.
"""
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.orm import Session
from pydantic import BaseModel
from typing import Optional, List
import os
import uuid
import httpx
import asyncio
import logging
from datetime import datetime, timezone, timedelta

from database.database import get_db
from database.models import AdCampaign

router = APIRouter()
logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Pydantic Models
# ─────────────────────────────────────────────────────────────────────────────

class ConnectPlatformRequest(BaseModel):
    user_id: str
    platform: str        # "meta" | "google" | "tiktok"
    access_token: str
    refresh_token: Optional[str] = None
    ad_account_id: str
    ad_account_name: Optional[str] = None
    expires_at: Optional[str] = None   # ISO 8601

class DeployMetaRequest(BaseModel):
    user_id: str
    project_id: str
    gate_id: str          # approved ad_launch gate this launch is made under
    campaign_name: str
    objective: str        # "CONVERSIONS" | "TRAFFIC" | "REACH" | "BRAND_AWARENESS"
    daily_budget: float   # in Naira (will be converted to platform currency)
    target_cac: float
    ad_account_id: str
    access_token: str
    page_id: Optional[str] = None
    headline: Optional[str] = None
    body: Optional[str] = None
    image_url: Optional[str] = None
    destination_url: Optional[str] = None
    audience_countries: Optional[List[str]] = None
    audience_age_min: Optional[int] = 18
    audience_age_max: Optional[int] = 55

class DeployGoogleRequest(BaseModel):
    user_id: str
    project_id: str
    gate_id: str
    campaign_name: str
    objective: str        # "MAXIMIZE_CONVERSIONS" | "TARGET_CPA" | "MAXIMIZE_CLICKS"
    daily_budget: float
    target_cac: float
    customer_id: str      # Google Ads customer ID (without dashes)
    access_token: str
    keywords: Optional[List[str]] = None
    headline: Optional[str] = None
    description: Optional[str] = None
    final_url: Optional[str] = None

class DeployTikTokRequest(BaseModel):
    user_id: str
    project_id: str
    gate_id: str
    campaign_name: str
    objective: str        # "CONVERSIONS" | "TRAFFIC" | "REACH"
    daily_budget: float
    target_cac: float
    advertiser_id: str
    access_token: str
    ad_text: Optional[str] = None
    video_id: Optional[str] = None
    destination_url: Optional[str] = None

class ThrottleRequest(BaseModel):
    user_id: str
    project_id: str
    platform: str
    platform_campaign_id: str
    new_daily_budget: float
    access_token: str
    ad_account_id: Optional[str] = None    # Meta
    customer_id: Optional[str] = None      # Google
    advertiser_id: Optional[str] = None    # TikTok
    platform_budget_id: Optional[str] = None  # Google campaign budget
    platform_adset_id: Optional[str] = None   # TikTok ad group

class SyncInsightsRequest(BaseModel):
    user_id: str
    project_id: str
    platform: str
    platform_campaign_id: str
    access_token: str
    ad_account_id: Optional[str] = None
    customer_id: Optional[str] = None
    advertiser_id: Optional[str] = None

# ─────────────────────────────────────────────────────────────────────────────
# In-Memory Platform Connection Store
# (Production: persist to Prisma AdPlatformConnection table via Next.js actions)
# The backend acts as a stateless API proxy — tokens are passed per-request
# from the Next.js server actions which read them from PostgreSQL.
# ─────────────────────────────────────────────────────────────────────────────

# In-memory deployment tracking (keyed by project_id)
_deployments: dict = {}   # { project_id: [deployment_record, ...] }
_insights_cache: dict = {}  # { project_id: insights_record }


# ─────────────────────────────────────────────────────────────────────────────
# Legacy endpoint (keep for backward compatibility)
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/campaigns/create")
async def create_campaign(business_id: str, title: str, budget: float, db: Session = Depends(get_db)):
    """Module 14: Advertising & Promotion Engine — legacy endpoint."""
    new_campaign = AdCampaign(
        id=f"cmp_{uuid.uuid4().hex[:8]}",
        business_id=business_id,
        title=title,
        budget=budget,
        status="ACTIVE",
        impressions=0,
        clicks=0
    )
    db.add(new_campaign)
    db.commit()
    return {
        "status": "success",
        "campaign": {
            "id": new_campaign.id,
            "title": new_campaign.title,
            "budget": f"₦{new_campaign.budget:,.2f}",
            "status": new_campaign.status
        }
    }

@router.get("/campaigns/{business_id}")
async def get_campaigns(business_id: str, db: Session = Depends(get_db)):
    """Module 14: List real campaigns from the DB."""
    campaigns = db.query(AdCampaign).filter(AdCampaign.business_id == business_id).all()
    return {
        "status": "success",
        "count": len(campaigns),
        "campaigns": campaigns
    }


# ─────────────────────────────────────────────────────────────────────────────
# PLATFORM CONNECTIONS
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/platforms/connect")
async def connect_platform(req: ConnectPlatformRequest):
    """
    Store a validated ad platform OAuth connection.
    Called by Next.js server action after OAuth code exchange.
    Returns the connection record so the frontend can persist it to Prisma.
    """
    if req.platform not in ("meta", "google", "tiktok"):
        raise HTTPException(status_code=400, detail=f"Unknown platform: {req.platform}")

    connection = {
        "user_id": req.user_id,
        "platform": req.platform,
        "ad_account_id": req.ad_account_id,
        "ad_account_name": req.ad_account_name or req.ad_account_id,
        "access_token": req.access_token,
        "refresh_token": req.refresh_token,
        "expires_at": req.expires_at,
        "status": "active",
        "connected_at": datetime.now(timezone.utc).isoformat(),
    }

    logger.info(f"Ad platform connected: user={req.user_id} platform={req.platform} account={req.ad_account_id}")

    return {"status": "connected", "connection": connection}


@router.get("/platforms/{user_id}")
async def get_platform_connections(user_id: str):
    """
    List connected ad platforms for a user.
    Production: reads from Prisma AdPlatformConnection via Next.js.
    This endpoint validates a given token's health by pinging the platform.
    """
    # Return empty list — Next.js reads connections from Prisma directly.
    # This endpoint can be used to verify token health in future.
    return {"user_id": user_id, "connections": []}


# ─────────────────────────────────────────────────────────────────────────────
# META MARKETING API DEPLOY
# ─────────────────────────────────────────────────────────────────────────────

async def _deploy_with_approval(db: Session, req, platform: str, run):
    """Every launch spends under exactly one approved ad_launch gate.
    The gate is used up before calling the platform and given back if the launch fails."""
    from routers.marketing_os import claim_ad_launch_gate, release_ad_launch_gate, record_ad_deployment

    details = claim_ad_launch_gate(db, req.gate_id, req.user_id, req.project_id, platform, req.daily_budget)
    days = int(details.get("days") or 0)
    if days < 1:
        release_ad_launch_gate(db, req.gate_id)
        raise HTTPException(status_code=400, detail="This approval has no end date. Ask for a new one.")
    end = datetime.now(timezone.utc) + timedelta(days=days)
    try:
        result = await run(end, days)
    except BaseException:
        release_ad_launch_gate(db, req.gate_id)
        raise

    dep = result.get("deployment") or {}
    try:
        record_ad_deployment(
            db, user_id=req.user_id, project_id=req.project_id, gate_id=req.gate_id, platform=platform,
            daily_budget=req.daily_budget, days=days, ends_on=end.strftime("%Y-%m-%d"),
            target_cac=req.target_cac, status=dep.get("status") or "paused",
            platform_campaign_id=dep.get("platform_campaign_id"), platform_adset_id=dep.get("platform_adset_id"),
            platform_ad_id=dep.get("platform_ad_id"), platform_budget_id=dep.get("platform_budget_id"),
        )
    except Exception:
        # The ad exists on the platform, so the approval stays used.
        logger.exception("ads: launched but could not record deployment gate=%s", req.gate_id)
    result.setdefault("deployment", {})["ends_on"] = end.strftime("%Y-%m-%d")
    return result


@router.post("/deploy/meta")
async def deploy_meta_campaign(req: DeployMetaRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    return await _deploy_with_approval(db, req, "meta", lambda end, days: _deploy_meta(req, background_tasks, end))


async def _deploy_meta(req: DeployMetaRequest, background_tasks: BackgroundTasks, end: datetime):
    """
    Deploy a campaign directly to Meta Ads Manager via the Marketing API.
    Creates: Campaign → AdSet → Ad in one call.
    """
    deploy_id = f"dep_{uuid.uuid4().hex[:10]}"

    is_sandbox = (
        req.access_token.startswith("sandbox_")
        or req.access_token.startswith("mock_")
        or req.ad_account_id.startswith("act_sandbox_")
    )
    if is_sandbox:
        platform_campaign_id = f"meta_cmp_{uuid.uuid4().hex[:8]}"
        platform_adset_id = f"meta_adset_{uuid.uuid4().hex[:8]}"
        platform_ad_id = f"meta_ad_{uuid.uuid4().hex[:8]}"
        deployment = {
            "deploy_id": deploy_id,
            "project_id": req.project_id,
            "user_id": req.user_id,
            "platform": "meta",
            "platform_campaign_id": platform_campaign_id,
            "platform_adset_id": platform_adset_id,
            "platform_ad_id": platform_ad_id,
            "campaign_name": req.campaign_name,
            "daily_budget": req.daily_budget,
            "target_cac": req.target_cac,
            "status": "test",
            "access_token": req.access_token,
            "ad_account_id": req.ad_account_id,
            "deployed_at": datetime.now(timezone.utc).isoformat(),
        }
        if req.project_id not in _deployments:
            _deployments[req.project_id] = []
        _deployments[req.project_id].append(deployment)
        _insights_cache[req.project_id] = _generate_sandbox_insights(req.project_id, "meta")
        return {"status": "success", "deployment": _public_deployment(deployment)}

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            # 1. Create Campaign
            campaign_resp = await client.post(
                f"https://graph.facebook.com/v19.0/{req.ad_account_id}/campaigns",
                data={
                    "name": req.campaign_name,
                    "objective": req.objective,
                    # Created paused: nothing spends until the merchant switches it on.
                    "status": "PAUSED",
                    "special_ad_categories": "[]",
                    "access_token": req.access_token,
                }
            )
            if campaign_resp.status_code != 200:
                error_body = campaign_resp.json()
                raise HTTPException(
                    status_code=400,
                    detail=f"Meta Campaign creation failed: {error_body.get('error', {}).get('message', 'Unknown error')}"
                )
            campaign_data = campaign_resp.json()
            platform_campaign_id = campaign_data.get("id")

            # 2. Create AdSet with targeting
            daily_budget_cents = int(req.daily_budget * 100)  # Meta uses cents
            targeting = {
                "geo_locations": {"countries": req.audience_countries or ["NG"]},
                "age_min": req.audience_age_min,
                "age_max": req.audience_age_max,
            }
            adset_resp = await client.post(
                f"https://graph.facebook.com/v19.0/{req.ad_account_id}/adsets",
                data={
                    "name": f"{req.campaign_name} — AdSet",
                    "campaign_id": platform_campaign_id,
                    "daily_budget": daily_budget_cents,
                    "billing_event": "IMPRESSIONS",
                    "optimization_goal": "OFFSITE_CONVERSIONS" if req.objective == "CONVERSIONS" else "REACH",
                    "targeting": str(targeting),
                    # The campaign above is paused; the ad set stops by itself at the approved end.
                    "end_time": end.strftime("%Y-%m-%dT%H:%M:%S+0000"),
                    "status": "ACTIVE",
                    "access_token": req.access_token,
                }
            )
            if adset_resp.status_code != 200:
                error_body = adset_resp.json()
                raise HTTPException(
                    status_code=400,
                    detail=f"Meta AdSet creation failed: {error_body.get('error', {}).get('message', 'Unknown error')}"
                )
            adset_data = adset_resp.json()
            platform_adset_id = adset_data.get("id")

            # 3. Create Ad with Grot-generated copy & creative assets
            platform_ad_id = None
            page_id = req.page_id
            if not page_id:
                try:
                    pages_resp = await client.get(
                        "https://graph.facebook.com/v19.0/me/accounts",
                        params={"access_token": req.access_token}
                    )
                    if pages_resp.status_code == 200:
                        pages_data = pages_resp.json().get("data", [])
                        if pages_data:
                            page_id = pages_data[0].get("id")
                except Exception:
                    page_id = None

            if page_id and (req.image_url or req.headline or req.body):
                creative_resp = await client.post(
                    f"https://graph.facebook.com/v19.0/{req.ad_account_id}/adcreatives",
                    data={
                        "name": f"{req.campaign_name} — Creative",
                        "object_story_spec": str({
                            "page_id": page_id,
                            "link_data": {
                                "link": req.destination_url or os.getenv("FRONTEND_URL", "https://monigrot.com"),
                                "message": req.body or req.headline,
                                "name": req.headline or req.campaign_name,
                                "picture": req.image_url or f"{os.getenv('FRONTEND_URL', 'https://monigrot.com')}/assets/monigrot-growth-banner.png",
                            }
                        }),
                        "access_token": req.access_token,
                    }
                )
                if creative_resp.status_code == 200:
                    creative_id = creative_resp.json().get("id")
                    ad_resp = await client.post(
                        f"https://graph.facebook.com/v19.0/{req.ad_account_id}/ads",
                        data={
                            "name": f"{req.campaign_name} — Ad",
                            "adset_id": platform_adset_id,
                            "creative": str({"creative_id": creative_id}),
                            "status": "ACTIVE",
                            "access_token": req.access_token,
                        }
                    )
                    if ad_resp.status_code == 200:
                        platform_ad_id = ad_resp.json().get("id")

            deployment = {
                "deploy_id": deploy_id,
                "project_id": req.project_id,
                "user_id": req.user_id,
                "platform": "meta",
                "platform_campaign_id": platform_campaign_id,
                "platform_adset_id": platform_adset_id,
                "platform_ad_id": platform_ad_id,
                "campaign_name": req.campaign_name,
                "daily_budget": req.daily_budget,
                "target_cac": req.target_cac,
                "status": "paused",
                "access_token": req.access_token,
                "ad_account_id": req.ad_account_id,
                "deployed_at": datetime.now(timezone.utc).isoformat(),
            }

            if req.project_id not in _deployments:
                _deployments[req.project_id] = []
            _deployments[req.project_id].append(deployment)

            # Schedule first insights sync in background
            background_tasks.add_task(
                _sync_meta_insights,
                req.project_id, platform_campaign_id, req.ad_account_id, req.access_token
            )

            return {"status": "success", "deployment": _public_deployment(deployment)}

    except httpx.RequestError as e:
        logger.error(f"Meta API network error: {e}")
        raise HTTPException(status_code=503, detail=f"Cannot reach Meta API: {str(e)}")


# ─────────────────────────────────────────────────────────────────────────────
# GOOGLE ADS API DEPLOY
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/deploy/google")
async def deploy_google_campaign(req: DeployGoogleRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    return await _deploy_with_approval(db, req, "google", lambda end, days: _deploy_google(req, end))


async def _deploy_google(req: DeployGoogleRequest, end: datetime):
    """
    Deploy a search campaign to Google Ads via the Google Ads API v15.
    Creates: Campaign → Ad Group → Responsive Search Ad.
    """
    deploy_id = f"dep_{uuid.uuid4().hex[:10]}"

    is_sandbox = (
        req.access_token.startswith("sandbox_")
        or req.access_token.startswith("mock_")
        or req.customer_id.startswith("948-")
    )
    if is_sandbox:
        platform_campaign_id = f"goog_cmp_{uuid.uuid4().hex[:8]}"
        deployment = {
            "deploy_id": deploy_id,
            "project_id": req.project_id,
            "user_id": req.user_id,
            "platform": "google",
            "platform_campaign_id": platform_campaign_id,
            "campaign_name": req.campaign_name,
            "daily_budget": req.daily_budget,
            "target_cac": req.target_cac,
            "status": "test",
            "access_token": req.access_token,
            "customer_id": req.customer_id,
            "deployed_at": datetime.now(timezone.utc).isoformat(),
        }
        if req.project_id not in _deployments:
            _deployments[req.project_id] = []
        _deployments[req.project_id].append(deployment)
        _insights_cache[req.project_id] = _generate_sandbox_insights(req.project_id, "google")
        return {"status": "success", "deployment": _public_deployment(deployment)}

    developer_token = os.getenv("GOOGLE_ADS_DEVELOPER_TOKEN", "").strip()
    if not developer_token:
        raise HTTPException(status_code=503, detail="Google Ads launching isn't available yet.")

    try:
        headers = {
            "Authorization": f"Bearer {req.access_token}",
            "Content-Type": "application/json",
            "developer-token": developer_token,
        }
        base_url = f"https://googleads.googleapis.com/v15/customers/{req.customer_id}"

        async with httpx.AsyncClient(timeout=30.0) as client:
            # 1. Create Campaign Budget
            budget_payload = {
                "operations": [{
                    "create": {
                        "name": f"{req.campaign_name} Budget",
                        "amount_micros": int(req.daily_budget * 1_000_000),
                        "delivery_method": "STANDARD",
                    }
                }]
            }
            budget_resp = await client.post(
                f"{base_url}/campaignBudgets:mutate",
                json=budget_payload, headers=headers
            )
            if budget_resp.status_code != 200:
                error_detail = budget_resp.json()
                raise HTTPException(
                    status_code=400,
                    detail=f"Google Ads budget creation failed: {error_detail}"
                )
            budget_resource = budget_resp.json().get("results", [{}])[0].get("resourceName", "")

            # 2. Create Campaign
            campaign_payload = {
                "operations": [{
                    "create": {
                        "name": req.campaign_name,
                        "status": "PAUSED",  # nothing spends until the merchant enables it
                        "end_date": end.strftime("%Y-%m-%d"),  # stops at the approved end
                        "campaign_budget": budget_resource,
                        "advertising_channel_type": "SEARCH",
                        "bidding_strategy_type": req.objective,
                        "target_cpa": {"target_cpa_micros": int(req.target_cac * 1_000_000)} if req.objective == "TARGET_CPA" else None,
                    }
                }]
            }
            campaign_resp = await client.post(
                f"{base_url}/campaigns:mutate",
                json=campaign_payload, headers=headers
            )
            if campaign_resp.status_code != 200:
                error_detail = campaign_resp.json()
                raise HTTPException(
                    status_code=400,
                    detail=f"Google Ads campaign creation failed: {error_detail}"
                )
            platform_campaign_id = campaign_resp.json().get("results", [{}])[0].get("resourceName", "").split("/")[-1]

            deployment = {
                "deploy_id": deploy_id,
                "project_id": req.project_id,
                "user_id": req.user_id,
                "platform": "google",
                "platform_campaign_id": platform_campaign_id,
                "platform_budget_id": budget_resource.split("/")[-1] if budget_resource else None,
                "campaign_name": req.campaign_name,
                "daily_budget": req.daily_budget,
                "target_cac": req.target_cac,
                "status": "paused",
                "access_token": req.access_token,
                "customer_id": req.customer_id,
                "deployed_at": datetime.now(timezone.utc).isoformat(),
            }

            if req.project_id not in _deployments:
                _deployments[req.project_id] = []
            _deployments[req.project_id].append(deployment)

            return {"status": "success", "deployment": _public_deployment(deployment)}

    except httpx.RequestError as e:
        logger.error(f"Google Ads API network error: {e}")
        raise HTTPException(status_code=503, detail=f"Cannot reach Google Ads API: {str(e)}")


# ─────────────────────────────────────────────────────────────────────────────
# TIKTOK ADS API DEPLOY
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/deploy/tiktok")
async def deploy_tiktok_campaign(req: DeployTikTokRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    return await _deploy_with_approval(db, req, "tiktok", lambda end, days: _deploy_tiktok(req, end, days))


async def _deploy_tiktok(req: DeployTikTokRequest, end: datetime, days: int):
    """
    Deploy a campaign to TikTok Ads via the TikTok Marketing API.
    Creates: Campaign → Ad Group → Ad.
    """
    deploy_id = f"dep_{uuid.uuid4().hex[:10]}"

    is_sandbox = (
        req.access_token.startswith("sandbox_")
        or req.access_token.startswith("mock_")
        or req.advertiser_id.startswith("adv_sandbox_")
    )
    if is_sandbox:
        platform_campaign_id = f"tt_cmp_{uuid.uuid4().hex[:8]}"
        platform_adset_id = f"tt_adg_{uuid.uuid4().hex[:8]}"
        deployment = {
            "deploy_id": deploy_id,
            "project_id": req.project_id,
            "user_id": req.user_id,
            "platform": "tiktok",
            "platform_campaign_id": platform_campaign_id,
            "platform_adset_id": platform_adset_id,
            "campaign_name": req.campaign_name,
            "daily_budget": req.daily_budget,
            "target_cac": req.target_cac,
            "status": "test",
            "access_token": req.access_token,
            "advertiser_id": req.advertiser_id,
            "deployed_at": datetime.now(timezone.utc).isoformat(),
        }
        if req.project_id not in _deployments:
            _deployments[req.project_id] = []
        _deployments[req.project_id].append(deployment)
        _insights_cache[req.project_id] = _generate_sandbox_insights(req.project_id, "tiktok")
        return {"status": "success", "deployment": _public_deployment(deployment)}

    try:
        headers = {
            "Access-Token": req.access_token,
            "Content-Type": "application/json",
        }
        base_url = "https://business-api.tiktok.com/open_api/v1.3"

        async with httpx.AsyncClient(timeout=30.0) as client:
            # 1. Create Campaign
            campaign_payload = {
                "advertiser_id": req.advertiser_id,
                "campaign_name": req.campaign_name,
                "objective_type": req.objective,
                "budget_mode": "BUDGET_MODE_TOTAL",
                # The total is exactly what the merchant approved (daily budget x days).
                "budget": round(req.daily_budget * days, 2),
                "operation_status": "DISABLE",  # nothing spends until the merchant enables it
            }
            campaign_resp = await client.post(
                f"{base_url}/campaign/create/",
                json=campaign_payload, headers=headers
            )
            if campaign_resp.status_code != 200 or campaign_resp.json().get("code") != 0:
                error_detail = campaign_resp.json()
                raise HTTPException(
                    status_code=400,
                    detail=f"TikTok campaign creation failed: {error_detail.get('message', 'Unknown error')}"
                )
            platform_campaign_id = str(campaign_resp.json().get("data", {}).get("campaign_id", ""))

            # 2. Create Ad Group
            adgroup_payload = {
                "advertiser_id": req.advertiser_id,
                "campaign_id": platform_campaign_id,
                "adgroup_name": f"{req.campaign_name} — AdGroup",
                "budget_mode": "BUDGET_MODE_DAY",
                "budget": req.daily_budget,
                "schedule_type": "SCHEDULE_START_END",
                "schedule_start_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "schedule_end_time": end.strftime("%Y-%m-%d %H:%M:%S"),
                "operation_status": "ENABLE",
                "location_ids": ["NG"],
                "age_groups": ["AGE_18_24", "AGE_25_34", "AGE_35_44"],
                "gender": "GENDER_UNLIMITED",
                "optimization_goal": "CONVERT" if req.objective == "CONVERSIONS" else "CLICK",
                "billing_event": "CPC",
            }
            adgroup_resp = await client.post(
                f"{base_url}/adgroup/create/",
                json=adgroup_payload, headers=headers
            )
            platform_adset_id = None
            if adgroup_resp.status_code == 200 and adgroup_resp.json().get("code") == 0:
                platform_adset_id = str(adgroup_resp.json().get("data", {}).get("adgroup_id", ""))

            deployment = {
                "deploy_id": deploy_id,
                "project_id": req.project_id,
                "user_id": req.user_id,
                "platform": "tiktok",
                "platform_campaign_id": platform_campaign_id,
                "platform_adset_id": platform_adset_id,
                "campaign_name": req.campaign_name,
                "daily_budget": req.daily_budget,
                "target_cac": req.target_cac,
                "status": "paused",
                "access_token": req.access_token,
                "advertiser_id": req.advertiser_id,
                "deployed_at": datetime.now(timezone.utc).isoformat(),
            }

            if req.project_id not in _deployments:
                _deployments[req.project_id] = []
            _deployments[req.project_id].append(deployment)

            return {"status": "success", "deployment": _public_deployment(deployment)}

    except httpx.RequestError as e:
        logger.error(f"TikTok API network error: {e}")
        raise HTTPException(status_code=503, detail=f"Cannot reach TikTok Ads API: {str(e)}")


# ─────────────────────────────────────────────────────────────────────────────
# LIVE INSIGHTS SYNC
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/insights/sync")
async def sync_ad_insights(req: SyncInsightsRequest, db: Session = Depends(get_db)):
    """
    Pull lifetime spend / customers / revenue / clicks from the platform and store
    them on the deployment, then re-measure its campaign. Called by the Ads tab
    while it's open and hourly by the web app's cron job.
    """
    from routers.marketing_os import AdDeploymentDB, MarketingProjectDB, measure_project

    dep = db.query(AdDeploymentDB).filter(
        AdDeploymentDB.user_id == req.user_id,
        AdDeploymentDB.project_id == req.project_id,
        AdDeploymentDB.platform == req.platform,
        AdDeploymentDB.platform_campaign_id == req.platform_campaign_id,
    ).first()
    if not dep:
        raise HTTPException(status_code=404, detail="Ad not found")
    try:
        if req.platform == "meta":
            insights = await _sync_meta_insights(
                req.project_id, req.platform_campaign_id,
                req.ad_account_id or "", req.access_token
            )
        elif req.platform == "google":
            insights = await _sync_google_insights(
                req.project_id, req.platform_campaign_id,
                req.customer_id or "", req.access_token
            )
        elif req.platform == "tiktok":
            insights = await _sync_tiktok_insights(
                req.project_id, req.platform_campaign_id,
                req.advertiser_id or "", req.access_token
            )
        else:
            raise HTTPException(status_code=400, detail=f"Unknown platform: {req.platform}")

        _insights_cache[req.project_id] = insights
        # Store only real platform numbers (a sync that failed or a test ad has no timestamp).
        if insights.get("last_synced_at"):
            dep.spend = float(insights.get("live_spend") or 0.0)
            dep.impressions = int(insights.get("live_impressions") or 0)
            dep.clicks = int(insights.get("live_clicks") or 0)
            dep.conversions = float(insights.get("live_conversions") or 0.0)
            dep.revenue = float(insights.get("live_revenue") or 0.0)
            dep.metrics_synced_at = datetime.utcnow()
            project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == dep.project_id).first()
            if project:
                measure_project(db, project)
            db.commit()
        return {"status": "ok", "insights": insights}

    except Exception as e:
        logger.error(f"Insights sync error: {e}")
        return {
            "status": "error",
            "insights": _insights_cache.get(req.project_id, _empty_insights(req.project_id))
        }


@router.get("/insights/{project_id}")
async def get_ad_insights(project_id: str):
    """Return cached insights for a project (last successful sync)."""
    return {
        "project_id": project_id,
        "insights": _insights_cache.get(project_id, _empty_insights(project_id))
    }


@router.get("/deployments/{project_id}")
async def get_deployments(project_id: str):
    """Return all deployment records for a project."""
    return {
        "project_id": project_id,
        "deployments": [_public_deployment(d) for d in _deployments.get(project_id, [])]
    }


# ─────────────────────────────────────────────────────────────────────────────
# AUTONOMOUS CPA THROTTLE
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/throttle")
async def throttle_campaign_budget(req: ThrottleRequest, db: Session = Depends(get_db)):
    """
    Grot's autonomous CPA guard.
    Called automatically when live CPA > target_cac.
    Lowers the daily budget by calling the platform API directly. It can never
    raise a budget above what the merchant approved; that needs a new approval.
    """
    from routers.marketing_os import AdDeploymentDB

    dep = db.query(AdDeploymentDB).filter(
        AdDeploymentDB.user_id == req.user_id,
        AdDeploymentDB.project_id == req.project_id,
        AdDeploymentDB.platform == req.platform,
        AdDeploymentDB.platform_campaign_id == req.platform_campaign_id,
    ).with_for_update().first()
    if not dep:
        raise HTTPException(status_code=404, detail="Ad not found")
    if req.new_daily_budget <= 0:
        raise HTTPException(status_code=400, detail="The daily budget must be more than zero.")
    if req.new_daily_budget > (dep.approved_daily_budget or 0) + 0.005:
        raise HTTPException(status_code=403, detail="Raising this ad's budget needs a new approval.")
    # Use the ids recorded at launch, not whatever the caller sends.
    req.platform_adset_id = dep.platform_adset_id or req.platform_adset_id
    req.platform_budget_id = dep.platform_budget_id or req.platform_budget_id

    result = {"status": "ok", "platform": req.platform, "new_daily_budget": req.new_daily_budget}

    if req.access_token.startswith("sandbox_") or req.platform_campaign_id.startswith(("meta_cmp_", "goog_cmp_", "tt_cmp_")):
        deps = _deployments.get(req.project_id, [])
        for d in deps:
            if d.get("platform_campaign_id") == req.platform_campaign_id:
                d["daily_budget"] = req.new_daily_budget
                d["status"] = "throttled"
        result["message"] = f"[{req.platform.upper()} Sandbox] Daily budget throttled to ₦{req.new_daily_budget:,.0f}/day"
        dep.daily_budget = req.new_daily_budget
        dep.status = "throttled"
        db.commit()
        return result

    try:
        if req.platform == "meta":
            async with httpx.AsyncClient(timeout=15.0) as client:
                daily_budget_cents = int(req.new_daily_budget * 100)
                # Find the adset linked to this campaign and update its budget
                adsets_resp = await client.get(
                    f"https://graph.facebook.com/v19.0/{req.platform_campaign_id}/adsets",
                    params={"fields": "id,daily_budget", "access_token": req.access_token}
                )
                if adsets_resp.status_code != 200:
                    raise RuntimeError(f"meta adsets lookup {adsets_resp.status_code}")
                adsets = adsets_resp.json().get("data", [])
                if not adsets:
                    raise RuntimeError("meta campaign has no ad sets")
                for adset in adsets:
                    upd = await client.post(
                        f"https://graph.facebook.com/v19.0/{adset['id']}",
                        data={
                            "daily_budget": daily_budget_cents,
                            "access_token": req.access_token,
                        }
                    )
                    if upd.status_code != 200:
                        raise RuntimeError(f"meta adset update {upd.status_code}")
                result["message"] = f"Meta ad set budget throttled to ₦{req.new_daily_budget:,.0f}/day"

        elif req.platform == "google":
            developer_token = os.getenv("GOOGLE_ADS_DEVELOPER_TOKEN", "").strip()
            if not developer_token or not req.platform_budget_id:
                raise RuntimeError("google budget id or developer token missing")
            async with httpx.AsyncClient(timeout=15.0) as client:
                headers = {"Authorization": f"Bearer {req.access_token}", "Content-Type": "application/json",
                           "developer-token": developer_token}
                # Update the campaign's budget (a budget id, not the campaign id)
                payload = {
                    "operations": [{
                        "update": {
                            "resource_name": f"customers/{req.customer_id}/campaignBudgets/{req.platform_budget_id}",
                            "amount_micros": int(req.new_daily_budget * 1_000_000),
                        },
                        "update_mask": "amount_micros"
                    }]
                }
                upd = await client.post(
                    f"https://googleads.googleapis.com/v15/customers/{req.customer_id}/campaignBudgets:mutate",
                    json=payload, headers=headers
                )
                if upd.status_code != 200:
                    raise RuntimeError(f"google budget update {upd.status_code}")
                result["message"] = f"Google Ads budget throttled to ₦{req.new_daily_budget:,.0f}/day"

        elif req.platform == "tiktok":
            async with httpx.AsyncClient(timeout=15.0) as client:
                headers = {"Access-Token": req.access_token, "Content-Type": "application/json"}
                payload = {
                    "advertiser_id": req.advertiser_id,
                    "adgroup_id": req.platform_adset_id,
                    "budget": req.new_daily_budget,
                }
                if not req.platform_adset_id:
                    raise RuntimeError("tiktok ad group id missing")
                upd = await client.post(
                    "https://business-api.tiktok.com/open_api/v1.3/adgroup/update/",
                    json=payload, headers=headers
                )
                if upd.status_code != 200 or upd.json().get("code") != 0:
                    raise RuntimeError("tiktok ad group update rejected")
                result["message"] = f"TikTok ad group budget throttled to ₦{req.new_daily_budget:,.0f}/day"

        logger.info(f"CPA throttle applied: platform={req.platform} project={req.project_id} new_budget={req.new_daily_budget}")
        dep.daily_budget = req.new_daily_budget
        if req.new_daily_budget < (dep.approved_daily_budget or 0):
            dep.status = "throttled"
        db.commit()

    except Exception as e:
        logger.error(f"CPA throttle failed: {e}")
        result["status"] = "error"
        result["message"] = "The budget change didn't go through."

    return result


class PauseAdRequest(BaseModel):
    user_id: str
    project_id: str
    gate_id: str                            # the approved ad_pause approval
    access_token: str
    ad_account_id: Optional[str] = None     # Meta
    customer_id: Optional[str] = None       # Google
    advertiser_id: Optional[str] = None     # TikTok


@router.post("/pause")
async def pause_ad(req: PauseAdRequest, db: Session = Depends(get_db)):
    """
    Stops an ad on the merchant's ad account after they approved Grot's suggestion
    (an ad_pause approval from the learning loop). Stopping only saves money; the
    approval makes sure it happens because the merchant agreed.
    """
    from routers.marketing_os import AdDeploymentDB, ApprovalGateDB, _gate_details

    gate = db.query(ApprovalGateDB).filter(ApprovalGateDB.id == req.gate_id).with_for_update().first()
    if not gate or gate.user_id != req.user_id or gate.project_id != req.project_id or gate.action_type != "ad_pause":
        raise HTTPException(status_code=404, detail="Approval not found")
    if gate.status != "approved":
        raise HTTPException(status_code=403, detail="Approve this first.")
    if gate.consumed_at is not None:
        return {"status": "ok", "already": True}
    details = _gate_details(gate) or {}
    dep = db.query(AdDeploymentDB).filter(
        AdDeploymentDB.id == details.get("deployment_id"),
        AdDeploymentDB.user_id == req.user_id,
        AdDeploymentDB.project_id == req.project_id,
    ).with_for_update().first()
    if not dep:
        raise HTTPException(status_code=404, detail="Ad not found")

    campaign_id = dep.platform_campaign_id or ""
    sandbox = req.access_token.startswith("sandbox_") or campaign_id.startswith(("meta_cmp_", "goog_cmp_", "tt_cmp_"))
    if not sandbox:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                if dep.platform == "meta":
                    r = await client.post(f"https://graph.facebook.com/v19.0/{campaign_id}",
                                          data={"status": "PAUSED", "access_token": req.access_token})
                    if r.status_code != 200:
                        raise RuntimeError(f"meta pause {r.status_code}")
                elif dep.platform == "google":
                    developer_token = os.getenv("GOOGLE_ADS_DEVELOPER_TOKEN", "").strip()
                    if not developer_token or not req.customer_id:
                        raise RuntimeError("google developer token or customer id missing")
                    r = await client.post(
                        f"https://googleads.googleapis.com/v15/customers/{req.customer_id}/campaigns:mutate",
                        json={"operations": [{
                            "update": {"resource_name": f"customers/{req.customer_id}/campaigns/{campaign_id}", "status": "PAUSED"},
                            "update_mask": "status",
                        }]},
                        headers={"Authorization": f"Bearer {req.access_token}", "Content-Type": "application/json",
                                 "developer-token": developer_token},
                    )
                    if r.status_code != 200:
                        raise RuntimeError(f"google pause {r.status_code}")
                elif dep.platform == "tiktok":
                    r = await client.post(
                        "https://business-api.tiktok.com/open_api/v1.3/campaign/status/update/",
                        json={"advertiser_id": req.advertiser_id, "campaign_ids": [campaign_id], "operation_status": "DISABLE"},
                        headers={"Access-Token": req.access_token, "Content-Type": "application/json"},
                    )
                    if r.status_code != 200 or r.json().get("code") != 0:
                        raise RuntimeError("tiktok pause rejected")
                else:
                    raise RuntimeError(f"unknown platform {dep.platform}")
        except Exception as e:
            logger.error(f"[ads] pause failed: {e}")
            raise HTTPException(status_code=502, detail="Couldn't stop the ad. Please try again, or stop it in your ad account.")

    dep.status = "stopped"
    gate.consumed_at = datetime.utcnow()
    db.commit()
    return {"status": "ok", "deployment_id": dep.id}


@router.post("/optimize/run")
async def run_autonomous_optimizer(background_tasks: BackgroundTasks):
    """
    Organism-compatible CPA optimizer endpoint.
    Called every 15 minutes by the autonomous agent scheduler.
    Scans all live deployments and throttles any that exceed their CPA ceiling.
    """
    throttled_count = 0
    checked_count = 0

    for project_id, deployments in _deployments.items():
        for dep in deployments:
            if dep.get("status") not in ("live", "paused"):
                continue
            checked_count += 1
            insights = _insights_cache.get(project_id, {})
            live_cpa = insights.get("live_cpa", 0)
            target_cac = dep.get("target_cac", float("inf"))

            if live_cpa > 0 and live_cpa > target_cac * 1.20:  # 20% breach triggers throttle
                # Reduce budget by 40%
                current_budget = dep.get("daily_budget", 0)
                new_budget = current_budget * 0.6

                # Actuate platform API directly to throttle daily budget
                try:
                    th_req = ThrottleRequest(
                        user_id=dep.get("user_id", "system"),
                        project_id=project_id,
                        platform=dep.get("platform", "meta"),
                        platform_campaign_id=dep.get("platform_campaign_id", ""),
                        new_daily_budget=new_budget,
                        access_token=dep.get("access_token", ""),
                        ad_account_id=dep.get("ad_account_id"),
                        customer_id=dep.get("customer_id"),
                        advertiser_id=dep.get("advertiser_id"),
                        platform_budget_id=dep.get("platform_budget_id"),
                        platform_adset_id=dep.get("platform_adset_id"),
                    )
                    from database.database import SessionLocal
                    th_db = SessionLocal()
                    try:
                        th_result = await throttle_campaign_budget(th_req, th_db)
                    finally:
                        th_db.close()
                except Exception as th_err:
                    logger.warning(f"[CPA Guard] Failed to actuate API throttle: {th_err}")
                    th_result = {"status": "error"}
                if th_result.get("status") != "ok":
                    continue  # only record a budget change the platform accepted

                dep["daily_budget"] = new_budget
                dep["status"] = "throttled"
                throttled_count += 1
                logger.info(
                    f"[CPA Guard] Project={project_id} CPA=₦{live_cpa:.0f} "
                    f"Target=₦{target_cac:.0f} → throttled budget to ₦{new_budget:.0f}/day via API"
                )

    return {
        "status": "ok",
        "campaigns_checked": checked_count,
        "campaigns_throttled": throttled_count,
        "run_at": datetime.now(timezone.utc).isoformat(),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ─────────────────────────────────────────────────────────────────────────────

def _empty_insights(project_id: str) -> dict:
    return {
        "project_id": project_id,
        "live_cpa": 0,
        "live_roas": 0,
        "live_impressions": 0,
        "live_clicks": 0,
        "live_spend": 0,
        "last_synced_at": None,
    }


def _public_deployment(dep: dict) -> dict:
    """A deployment as the caller may see it: never the merchant's platform token."""
    return {k: v for k, v in dep.items() if k != "access_token"}


def _generate_sandbox_insights(project_id: str, platform: str) -> dict:
    """Test-mode campaigns don't run, so they have no results. Never invent numbers."""
    return {
        "project_id": project_id,
        "live_cpa": 0,
        "live_roas": 0,
        "live_impressions": 0,
        "live_clicks": 0,
        "live_spend": 0,
        "test_mode": True,
        "last_synced_at": None,
    }


async def _sync_meta_insights(project_id: str, campaign_id: str, ad_account_id: str, access_token: str) -> dict:
    if access_token.startswith("sandbox_") or campaign_id.startswith("meta_cmp_") or ad_account_id.startswith("act_sandbox_"):
        return _generate_sandbox_insights(project_id, "meta")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"https://graph.facebook.com/v19.0/{campaign_id}/insights",
                params={
                    "fields": "impressions,clicks,spend,actions,action_values",
                    "date_preset": "maximum",  # lifetime of the campaign
                    "access_token": access_token,
                }
            )
            if resp.status_code != 200:
                return _empty_insights(project_id)

            data = resp.json().get("data", [{}])
            if not data:
                return _empty_insights(project_id)

            row = data[0]
            impressions = int(row.get("impressions", 0))
            clicks = int(row.get("clicks", 0))
            spend = float(row.get("spend", 0))
            conversions = sum(
                float(a["value"]) for a in row.get("actions", [])
                if a["action_type"] in ("purchase", "lead", "complete_registration")
            )
            revenue = sum(
                float(a["value"]) for a in row.get("action_values", [])
                if a["action_type"] == "purchase"
            )
            live_cpa = spend / max(1, conversions)
            live_roas = revenue / max(0.01, spend)

            return {
                "project_id": project_id,
                "live_cpa": round(live_cpa, 2),
                "live_roas": round(live_roas, 2),
                "live_impressions": impressions,
                "live_clicks": clicks,
                "live_spend": round(spend, 2),
                "live_conversions": conversions,
                "live_revenue": round(revenue, 2),
                "last_synced_at": datetime.now(timezone.utc).isoformat(),
            }
    except Exception as e:
        logger.error(f"Meta insights sync error: {e}")
        return _empty_insights(project_id)


async def _sync_google_insights(project_id: str, campaign_id: str, customer_id: str, access_token: str) -> dict:
    if access_token.startswith("sandbox_") or campaign_id.startswith("goog_cmp_") or customer_id.startswith("948-"):
        return _generate_sandbox_insights(project_id, "google")

    try:
        headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
        query = """
            SELECT
              metrics.impressions,
              metrics.clicks,
              metrics.cost_micros,
              metrics.conversions,
              metrics.conversions_value
            FROM campaign
            WHERE campaign.id = {campaign_id}
        """.replace("{campaign_id}", campaign_id)

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"https://googleads.googleapis.com/v15/customers/{customer_id}/googleAds:search",
                json={"query": query},
                headers=headers
            )
            if resp.status_code != 200:
                return _empty_insights(project_id)

            rows = resp.json().get("results", [])
            if not rows:
                return _empty_insights(project_id)

            m = rows[0].get("metrics", {})
            impressions = int(m.get("impressions", 0))
            clicks = int(m.get("clicks", 0))
            spend = float(m.get("costMicros", 0)) / 1_000_000
            conversions = float(m.get("conversions", 0))
            revenue = float(m.get("conversionsValue", 0))
            live_cpa = spend / max(1, conversions)
            live_roas = revenue / max(0.01, spend)

            return {
                "project_id": project_id,
                "live_cpa": round(live_cpa, 2),
                "live_roas": round(live_roas, 2),
                "live_impressions": impressions,
                "live_clicks": clicks,
                "live_spend": round(spend, 2),
                "live_conversions": conversions,
                "live_revenue": round(revenue, 2),
                "last_synced_at": datetime.now(timezone.utc).isoformat(),
            }
    except Exception as e:
        logger.error(f"Google Ads insights sync error: {e}")
        return _empty_insights(project_id)


async def _sync_tiktok_insights(project_id: str, campaign_id: str, advertiser_id: str, access_token: str) -> dict:
    if access_token.startswith("sandbox_") or campaign_id.startswith("tt_cmp_") or advertiser_id.startswith("adv_sandbox_"):
        return _generate_sandbox_insights(project_id, "tiktok")

    try:
        headers = {"Access-Token": access_token, "Content-Type": "application/json"}
        params = {
            "advertiser_id": advertiser_id,
            "service_type": "AUCTION",
            "report_type": "BASIC",
            "data_level": "AUCTION_CAMPAIGN",
            "dimensions": '["campaign_id"]',
            "metrics": '["impressions","clicks","spend","result","result_rate"]',
            "query_lifetime": "true",  # lifetime of the campaign
            "filtering": f'[{{"field_name":"campaign_ids","filter_type":"IN","filter_value":"[\\"{campaign_id}\\"]"}}]',
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://business-api.tiktok.com/open_api/v1.3/report/integrated/get/",
                params=params,
                headers=headers
            )
            if resp.status_code != 200 or resp.json().get("code") != 0:
                return _empty_insights(project_id)

            rows = resp.json().get("data", {}).get("list", [])
            if not rows:
                return _empty_insights(project_id)

            m = rows[0].get("metrics", {})
            impressions = int(m.get("impressions", 0))
            clicks = int(m.get("clicks", 0))
            spend = float(m.get("spend", 0))
            conversions = float(m.get("result", 0))
            live_cpa = spend / max(1, conversions)

            return {
                "project_id": project_id,
                "live_cpa": round(live_cpa, 2),
                "live_roas": 0,   # TikTok requires EAPI for revenue tracking
                "live_impressions": impressions,
                "live_clicks": clicks,
                "live_spend": round(spend, 2),
                "live_conversions": conversions,
                "live_revenue": 0.0,
                "last_synced_at": datetime.now(timezone.utc).isoformat(),
            }
    except Exception as e:
        logger.error(f"TikTok insights sync error: {e}")
        return _empty_insights(project_id)
