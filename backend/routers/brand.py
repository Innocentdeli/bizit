from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from database.database import get_db
from database.models import Business
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
import re
import json

router = APIRouter()

class BrandSyncRequest(BaseModel):
    business_id: str
    business_name: str
    category: Optional[str] = "SaaS"
    tagline: Optional[str] = ""
    brand_tone: Optional[str] = "Authoritative"
    value_proposition: Optional[str] = ""
    sender_email: Optional[str] = ""
    sender_name: Optional[str] = ""
    primary_color: Optional[str] = "#2563eb"
    logo_url: Optional[str] = ""

class ExtractDNARequest(BaseModel):
    business_id: str
    business_name: Optional[str] = "My Brand"
    category: Optional[str] = "Commerce"
    website_url: Optional[str] = None
    raw_intake_text: Optional[str] = None

class GenerateCopyRequest(BaseModel):
    business_id: str
    channel: str
    trigger_term: str
    urgency_pct: float
    context: Optional[str] = ""

@router.post("/sync")
def sync_brand(req: BrandSyncRequest, db: Session = Depends(get_db)):
    biz = db.query(Business).filter(Business.id == req.business_id).first()
    if biz:
        biz.name = req.business_name
        biz.category = req.category or biz.category
        if req.value_proposition:
            biz.description = req.value_proposition
        if req.sender_email:
            biz.contact_email = req.sender_email
    else:
        biz = Business(
            id=req.business_id, name=req.business_name,
            category=req.category or "SaaS", location="Global",
            description=req.value_proposition or "",
            contact_email=req.sender_email or "",
            verified=True, rating=5.0, review_count=0,
            profile_views=0, search_appearances=0, leads=0,
            visibility_boost=1.0, subscription_tier="pro",
        )
        db.add(biz)

    biz.ai_agent_prompt = "TONE:{}|TAGLINE:{}|COLOR:{}|SENDER:{}".format(
        req.brand_tone, req.tagline, req.primary_color, req.sender_name)
    biz.ai_agent_enabled = True
    db.commit()
    return {"status": "synced", "business_id": req.business_id}

@router.get("/profile")
def get_brand_profile(business_id: str, db: Session = Depends(get_db)):
    biz = db.query(Business).filter(Business.id == business_id).first()
    if not biz:
        return {
            "business_name": "My Business", "category": "SaaS",
            "brand_tone": "Authoritative", "value_proposition": "",
            "sender_email": "",
            "prompt_injection": "You are writing as My Business. Keep output professional.",
        }
    brand_tone = "Authoritative"
    tagline = ""
    if biz.ai_agent_prompt:
        m = re.search(r"TONE:([^|]+)", biz.ai_agent_prompt)
        if m:
            brand_tone = m.group(1)
        m_tag = re.search(r"TAGLINE:([^|]+)", biz.ai_agent_prompt)
        if m_tag:
            tagline = m_tag.group(1)

    prompt_injection = (
        "You are writing as {}, a {} company. "
        "Core value: {}. Tone: {}. Keep all output aligned with this brand.".format(
            biz.name, biz.category,
            biz.description or "delivering exceptional growth results",
            brand_tone
        )
    )
    return {
        "business_name": biz.name, "category": biz.category, "brand_tone": brand_tone,
        "tagline": tagline,
        "value_proposition": biz.description or "", "sender_email": biz.contact_email or "",
        "prompt_injection": prompt_injection,
    }

@router.post("/extract-dna")
async def extract_brand_dna(req: ExtractDNARequest, db: Session = Depends(get_db)):
    """
    Pillar I.1: Brand Intelligence & DNA Synthesis Engine.
    Ingests brand inputs and executes deep cognitive analysis to construct a structured Brand DNA profile.
    """
    biz = db.query(Business).filter(Business.id == req.business_id).first()
    biz_name = (biz.name if biz and biz.name else None) or req.business_name or "Brand"
    category = (biz.category if biz and biz.category else None) or req.category or "Commerce"
    intake = req.raw_intake_text or (biz.description if biz else "") or f"Leading {category} company providing top-tier solutions."

    dna_result = None
    try:
        from cognitive_kernel.gemini_client import GeminiClient
        gemini = GeminiClient(model_name="gemini-2.5-flash")
        if gemini.api_key:
            prompt = (
                f"You are the DIMA Chief Brand Architect. Synthesize the complete Brand DNA for:\n"
                f"Brand Name: {biz_name}\n"
                f"Industry: {category}\n"
                f"Intake / Overview: {intake}\n"
                f"Website: {req.website_url or 'N/A'}\n\n"
                f"Return valid JSON strictly with this schema:\n"
                f"{{\n"
                f'  "voice_traits": ["Trait 1", "Trait 2", "Trait 3"],\n'
                f'  "tone_spectrum": {{"warmth": 0.85, "authority": 0.90, "energy": 0.80, "clarity": 0.95}},\n'
                f'  "tagline": "Compelling Magnetic Tagline",\n'
                f'  "value_propositions": ["Value Pillar 1", "Value Pillar 2", "Value Pillar 3"],\n'
                f'  "customer_personas": [\n'
                f'    {{"name": "Ideal Customer Avatar", "pain_point": "Key frustration", "desired_outcome": "Dream state"}}\n'
                f'  ],\n'
                f'  "differentiation_angles": ["Angle 1 vs incumbents", "Angle 2 vs incumbents"],\n'
                f'  "brand_archetype": "The Creator / The Sovereign / The Hero"\n'
                f"}}"
            )
            r = await gemini.generate_reasoning(prompt=prompt, thinking_level="FAST")
            if r and isinstance(r, dict) and "voice_traits" in r:
                dna_result = r
    except Exception as e:
        print(f"[EXTRACT_BRAND_DNA] Cognitive fallback: {e}")

    # Deterministic fallback when Gemini is offline or unkeyed
    if not dna_result:
        dna_result = {
            "voice_traits": ["Authoritative", "Empathetic", "Direct", "Results-Driven"],
            "tone_spectrum": {"warmth": 0.8, "authority": 0.9, "energy": 0.75, "clarity": 0.95},
            "tagline": f"Unstoppable Growth Architecture for {category}",
            "value_propositions": [
                f"Zero-waste distribution calibrated for {category} scale",
                "Trustless performance-backed economic efficiency",
                "Autonomous sovereign growth infrastructure without platform lock-in"
            ],
            "customer_personas": [
                {
                    "name": f"Discerning {category} Buyer",
                    "pain_point": "High acquisition costs, platform censorship, and inconsistent quality",
                    "desired_outcome": "Reliable, transparent, and direct brand access with verified outcomes"
                }
            ],
            "differentiation_angles": [
                "Direct peer-to-peer customer trust vs paid auction bidding",
                "Verifiable cryptographic attestation on every deliverable"
            ],
            "brand_archetype": "The Sovereign Innovator"
        }

    # Save to PostgreSQL
    if not biz:
        biz = Business(
            id=req.business_id, name=biz_name, category=category,
            location="Global", description=dna_result.get("tagline", ""),
            verified=True, rating=5.0, subscription_tier="pro"
        )
        db.add(biz)

    # Store serialized DNA manifest into ai_agent_prompt
    serialized_dna = json.dumps(dna_result)
    biz.ai_agent_prompt = f"BRAND_DNA:{serialized_dna}"
    biz.ai_agent_enabled = True
    db.commit()

    return {
        "ok": True,
        "business_id": req.business_id,
        "brand_dna": dna_result,
        "message": f"Brand DNA for '{biz_name}' synthesized and anchored to PostgreSQL."
    }

@router.get("/dna/{business_id}")
def get_brand_dna(business_id: str, db: Session = Depends(get_db)):
    """
    Retrieves the complete structured Brand DNA from PostgreSQL.
    """
    biz = db.query(Business).filter(Business.id == business_id).first()
    if not biz or not biz.ai_agent_prompt or "BRAND_DNA:" not in biz.ai_agent_prompt:
        return {
            "ok": False,
            "configured": False,
            "message": "Brand DNA not yet synthesized for this business. Run /brand/extract-dna to initialize."
        }

    try:
        dna_str = biz.ai_agent_prompt.split("BRAND_DNA:")[1]
        dna_data = json.loads(dna_str)
        return {
            "ok": True,
            "configured": True,
            "business_id": business_id,
            "business_name": biz.name,
            "category": biz.category,
            "brand_dna": dna_data,
        }
    except Exception as e:
        return {
            "ok": False,
            "configured": False,
            "error": str(e)
        }

@router.post("/generate-copy")
async def generate_copy(req: GenerateCopyRequest, db: Session = Depends(get_db)):
    biz = db.query(Business).filter(Business.id == req.business_id).first()
    business_name = biz.name if biz else "My Business"
    value_prop = biz.description if biz else ""
    brand_tone = "Authoritative"
    
    # Try reading from structured Brand DNA if available
    tagline = ""
    if biz and biz.ai_agent_prompt and "BRAND_DNA:" in biz.ai_agent_prompt:
        try:
            dna_obj = json.loads(biz.ai_agent_prompt.split("BRAND_DNA:")[1])
            brand_tone = ", ".join(dna_obj.get("voice_traits", ["Authoritative"]))
            tagline = dna_obj.get("tagline", "")
        except Exception:
            pass
    elif biz and biz.ai_agent_prompt:
        m = re.search(r"TONE:([^|]+)", biz.ai_agent_prompt)
        if m:
            brand_tone = m.group(1)

    subject_line = email_body = message_body = None
    ai_success = False
    try:
        from cognitive_kernel.gemini_client import GeminiClient
        gemini = GeminiClient(model_name="gemini-2.5-flash")
        if gemini.api_key:
            if req.channel == "email":
                prompt = (
                    f"Write as {business_name}. Tone: {brand_tone}. Surge: {req.trigger_term} +{req.urgency_pct:.0f}%. "
                    f"Tagline context: {tagline}. "
                    "Return JSON with subject_line and email_body (use {{first_name}}, {{company}})."
                )
            else:
                prompt = (
                    f"Write WhatsApp msg as {business_name}, max 280 chars, ends with question, uses {{first_name}}. "
                    f"Tone: {brand_tone}. Surge: {req.trigger_term} +{req.urgency_pct:.0f}%. JSON: {{\"message_body\": \"...\"}}"
                )
            r = await gemini.generate_reasoning(prompt=prompt, thinking_level="FAST")
            if r and isinstance(r, dict):
                if req.channel == "email" and r.get("subject_line") and r.get("email_body"):
                    subject_line, email_body, ai_success = r["subject_line"], r["email_body"], True
                elif req.channel == "whatsapp" and r.get("message_body"):
                    message_body, ai_success = r["message_body"], True
    except Exception as e:
        print(f"[BRAND_COPY] {e}")

    if not ai_success:
        if req.channel == "email":
            subject_line = f"{business_name}: {req.trigger_term} demand up +{req.urgency_pct:.0f}% - act now"
            email_body = (
                f"Hi {{first_name}},\n\n"
                f"Our market intelligence detected a {req.trigger_term} surge (+{req.urgency_pct:.0f}% this week).\n\n"
                f"{business_name} is positioned to help {{company}} capitalise on this window.\n\n"
                f"{('Our advantage: ' + value_prop) if value_prop else (tagline if tagline else 'Reply to activate your growth strategy.')}\n\n"
                f"Best regards,\n{business_name} Growth Team"
            )
        else:
            message_body = (
                f"Hi {{first_name}}, {business_name} here. "
                f"Spotted a {req.trigger_term} surge (+{req.urgency_pct:.0f}% this week). "
                f"Strong window for {{company}} - want the full breakdown? Reply YES."
            )

    return {
        "channel": req.channel,
        "subject_line": subject_line,
        "email_body": email_body,
        "message_body": message_body,
        "brand_name": business_name,
    }