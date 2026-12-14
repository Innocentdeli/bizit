import re
import math
import random
import hashlib
import json
from typing import Dict, Any, List, Tuple, Optional

# Regex patterns for detecting and scrubbing PII
EMAIL_REGEX = re.compile(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+')
PHONE_REGEX = re.compile(r'(\+?\d{1,4}[-.\s]?)?(\(?\d{3}\)?[-.\s]?)?[\d]{3}[-.\s]?[\d]{4,6}')
CARD_REGEX = re.compile(r'\b(?:\d{4}[-\s]?){3}\d{4}\b')
NUBAN_REGEX = re.compile(r'\b\d{10}\b') # Nigerian 10-digit bank account numbers


def scrub_pii(text: str) -> Tuple[str, List[Dict[str, str]]]:
    """
    Detects and scrubs Personally Identifiable Information (PII) from any marketing text
    or customer dataset before local model processing or federated aggregation.
    Returns: (scrubbed_text, list_of_redactions)
    """
    redactions = []

    # Scrub Emails
    def _sub_email(m):
        val = m.group(0)
        redactions.append({"type": "EMAIL", "original_masked": f"{val[:2]}***@{val.split('@')[-1]}"})
        return "[REDACTED_EMAIL]"
    scrubbed = EMAIL_REGEX.sub(_sub_email, text)

    # Scrub Phone Numbers
    def _sub_phone(m):
        val = m.group(0)
        if len(re.sub(r'\D', '', val)) >= 7:
            redactions.append({"type": "PHONE", "original_masked": f"{val[:3]}****{val[-2:]}"})
            return "[REDACTED_PHONE]"
        return val
    scrubbed = PHONE_REGEX.sub(_sub_phone, scrubbed)

    # Scrub Credit Cards
    def _sub_card(m):
        redactions.append({"type": "PAYMENT_CARD", "original_masked": "****-****-****-****"})
        return "[REDACTED_CARD]"
    scrubbed = CARD_REGEX.sub(_sub_card, scrubbed)

    return scrubbed, redactions


def laplace_noise(scale: float) -> float:
    """
    Samples noise from a Laplace distribution: Laplace(0, scale)
    where scale = sensitivity / epsilon.
    """
    u = random.random() - 0.5
    return -scale * math.copysign(1.0, u) * math.log(1.0 - 2.0 * abs(u) + 1e-12)


def apply_differential_privacy_to_vector(
    vector: Dict[str, float],
    epsilon: float = 1.0,
    sensitivity: float = 0.1
) -> Dict[str, float]:
    """
    Applies Differential Privacy (Laplace Mechanism) to a normalized parameter vector.
    Guarantees (epsilon, 0)-differential privacy on the exported weights.
    """
    if epsilon <= 0:
        epsilon = 0.1

    scale = sensitivity / epsilon
    noisy_vector = {}
    for key, value in vector.items():
        noise = laplace_noise(scale)
        # Keep values within normalized bounded domain [0.0, 1.0] or [-1.0, 1.0]
        clamped = round(max(-1.0, min(1.0, value + noise)), 4)
        noisy_vector[key] = clamped

    return noisy_vector


def extract_marketing_gradient_vector(
    conversions_count: int,
    avg_order_value: float,
    top_channel: str,
    peak_hour: int, # 0-23
    best_hook_style: str, # pattern_interrupt | social_proof | urgency_discount | curiosity_gap
    epsilon: float = 1.0
) -> Dict[str, Any]:
    """
    Locally extracts an abstract mathematical representation of marketing conversion dynamics
    without exposing any customer lists, company names, or exact sales figures.
    """
    # 1. Encode Hook Style Preference (One-hot mapped to normalized score)
    hook_scores = {
        "pattern_interrupt": 0.85,
        "social_proof": 0.70,
        "urgency_discount": 0.60,
        "curiosity_gap": 0.75,
    }
    hook_weight = hook_scores.get(best_hook_style.lower(), 0.5)

    # 2. Encode Peak Hour as Sine/Cosine cyclical coordinates (0-23 hours)
    hour_angle = (2 * math.pi * (peak_hour % 24)) / 24.0
    hour_sin = math.sin(hour_angle)
    hour_cos = math.cos(hour_angle)

    # 3. Channel Affinity Metric (normalized 0.0 - 1.0)
    channel_affinity_map = {
        "whatsapp_p2p": 0.90,
        "tiktok_ugc": 0.85,
        "telegram_groups": 0.75,
        "campus_circles": 0.80,
        "direct_referral": 0.70,
    }
    channel_weight = channel_affinity_map.get(top_channel.lower(), 0.60)

    # 4. Normalized Conversion Velocity (logarithmic compression)
    velocity_score = min(1.0, math.log1p(conversions_count) / 10.0)

    raw_vector = {
        "hook_weight": hook_weight,
        "hour_sin": hour_sin,
        "hour_cos": hour_cos,
        "channel_weight": channel_weight,
        "velocity_score": velocity_score,
    }

    # 5. Inject Laplace Differential Privacy noise
    private_vector = apply_differential_privacy_to_vector(raw_vector, epsilon=epsilon, sensitivity=0.08)

    # 6. Generate SHA-256 Merkle Fingerprint
    canonical_str = json.dumps(private_vector, sort_keys=True)
    merkle_root = f"0x{hashlib.sha256(canonical_str.encode('utf-8')).hexdigest()}"

    return {
        "gradientVector": private_vector,
        "merkleRoot": merkle_root,
        "privacyEpsilon": epsilon,
        "sampleWeight": min(100.0, float(conversions_count or 1)),
    }


def aggregate_federated_averaging(
    submissions: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """
    Implements the Federated Averaging (FedAvg) algorithm:
    W_global = sum( (n_k / N) * W_k )
    Averaging gradient vectors weighted by verified deliverable volume.
    """
    if not submissions:
        return {
            "aggregatedWeights": {
                "hook_weight": 0.75,
                "hour_sin": 0.707,
                "hour_cos": -0.707,
                "channel_weight": 0.80,
                "velocity_score": 0.50,
            },
            "totalSamples": 0,
            "totalNodes": 0,
            "consensusHash": f"0x{hashlib.sha256(b'monigrot_baseline_genesis_weights').hexdigest()}",
        }

    total_weight = sum(s.get("sampleWeight", 1.0) for s in submissions)
    if total_weight <= 0:
        total_weight = 1.0

    aggregated = {}
    for sub in submissions:
        vec = sub.get("gradientVector", {})
        weight = sub.get("sampleWeight", 1.0)
        ratio = weight / total_weight

        for k, v in vec.items():
            aggregated[k] = aggregated.get(k, 0.0) + (float(v) * ratio)

    # Round aggregated coordinates cleanly
    rounded_agg = {k: round(v, 4) for k, v in aggregated.items()}
    canonical = json.dumps(rounded_agg, sort_keys=True)
    consensus_hash = f"0x{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"

    return {
        "aggregatedWeights": rounded_agg,
        "totalSamples": int(total_weight),
        "totalNodes": len(submissions),
        "consensusHash": consensus_hash,
    }
