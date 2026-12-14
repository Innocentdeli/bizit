import httpx
import os
import json
import logging
import re
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

# One place for the model choice. Google retires model names (gemini-2.5-flash now returns 404
# "no longer available"), so the default and its fallbacks are configurable without a code change.
DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
FALLBACK_MODELS = [m.strip() for m in os.getenv("GEMINI_FALLBACK_MODELS", "gemini-3.5-flash,gemini-3.1-flash-lite").split(",") if m.strip()]
# Statuses where another model may still answer: retired/unknown model, rate limit, overload.
_TRY_NEXT = {404, 429, 500, 502, 503, 504}

class GeminiClient:
    """
    Sovereign Cognitive Engine powered by Gemini 1.5.
    Direct API implementation using httpx (SDK Fallback).
    """
    def __init__(self, api_key: Optional[str] = None, model_name: Optional[str] = None):
        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        self.model_name = model_name or DEFAULT_MODEL
        self.base_url = "https://generativelanguage.googleapis.com/v1beta/models"
        
        if not self.api_key:
            logger.warning("âš ï¸ [GEMINI] No API Key found. Client will operate in MOCK mode.")
        else:
            logger.info(f"âœ… [GEMINI] Sovereign AI online. Model: {self.model_name}")


    def _models(self) -> list:
        return list(dict.fromkeys([self.model_name, DEFAULT_MODEL, *FALLBACK_MODELS]))

    async def _post(self, payload: Dict[str, Any], timeout: float):
        """POST generateContent, falling through to the next model on retired/overloaded/rate-limited
        models and network errors. Returns (response | None, model). The key goes in a header, never
        the URL, so it cannot leak into exception messages or logs."""
        headers = {"Content-Type": "application/json", "x-goog-api-key": self.api_key}
        last = None
        for model in self._models():
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.post(f"{self.base_url}/{model}:generateContent", headers=headers, json=payload)
            except Exception as e:
                logger.warning("[GEMINI] request to %s failed (%s); trying next model", model, type(e).__name__)
                continue
            if response.status_code in _TRY_NEXT:
                logger.warning("[GEMINI] %s returned %s; trying next model", model, response.status_code)
                last = (response, model)
                continue
            return response, model
        if last:
            logger.error("[GEMINI] all models failed; last: %s %s", last[1], last[0].text[:300])
            return last
        return None, self.model_name

    async def generate(self, prompt: str) -> str:
        """Lightweight text generation for tactical tasks."""
        if not self.api_key:
            return "MACRO, RISK, FORECAST" # Mock fallback
            
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generation_config": {
                "temperature": 0.2,
                "max_output_tokens": 1024,
            },
            "safety_settings": [
                {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"}
            ]
        }
        
        try:
            response, model = await self._post(payload, 30.0)
            if response is None or response.status_code != 200:
                if response is not None:
                    logger.error(f"Gemini API Error {response.status_code} on {model}: {response.text[:300]}")
                return ""
            data = response.json()
            try:
                candidate = data['candidates'][0]
                if candidate.get('finishReason') != 'STOP' and candidate.get('finishReason') is not None:
                    logger.warning(f"Gemini Finish Reason: {candidate.get('finishReason')}")
                
                return candidate['content']['parts'][0]['text'].strip()
            except (KeyError, IndexError):
                logger.error(f"Gemini Unexpected Response Structure: {json.dumps(data)}")
                return ""
        except Exception as e:
            logger.error(f"Gemini Request Exception: {e}")
            return ""
        
    async def generate_multimodal(self, prompt: str, data_bytes: bytes, mime_type: str = "image/jpeg") -> str:
        """Multimodal generation for visual and audio intelligence."""
        if not self.api_key:
            return "MULTIMODAL_SIGNAL_MOCK: Extracted strategic intelligence."
            
        import base64
        encoded_data = base64.b64encode(data_bytes).decode('utf-8')
        
        payload = {
            "contents": [{
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": encoded_data
                        }
                    }
                ]
            }],
            "generation_config": {
                "temperature": 0.2,
                "max_output_tokens": 2048,
            },
            "safety_settings": [
                {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"}
            ]
        }
        
        try:
            response, model = await self._post(payload, 120.0)
            if response is None or response.status_code != 200:
                if response is not None:
                    logger.error(f"Gemini Multimodal Error {response.status_code} on {model}: {response.text[:300]}")
                return ""
            data = response.json()
            try:
                candidate = data['candidates'][0]
                if candidate.get('finishReason') != 'STOP' and candidate.get('finishReason') is not None:
                    logger.warning(f"Gemini Multimodal Finish Reason: {candidate.get('finishReason')}")
                
                return candidate['content']['parts'][0]['text'].strip()
            except (KeyError, IndexError):
                logger.error(f"Gemini Multimodal Unexpected Response: {json.dumps(data)}")
                return ""
        except Exception as e:
            logger.error(f"Gemini Multimodal Exception: {e}")
            return ""

    async def generate_reasoning(self, prompt: str, system_instruction: Optional[str] = None, thinking_level: str = "STRATEGIC") -> Dict[str, Any]:
        """
        Calls Gemini 2.5 Pro via REST API.
        Level 60 Sovereign Intelligence Logic.
        """
        if not self.api_key:
            logger.error("âŒ [GEMINI] API Key missing. Aborting reasoning synthesis.")
            return {"error": "GEMINI_API_KEY is missing. High-fidelity synthesis is unavailable."}
            
        temp = 0.2 if thinking_level == "TACTICAL" else 0.7
        thought_prefix = "[SOVEREIGN_REASONING_MODE]\nAnalyze this query with multi-step strategic foresight.\n\n"
        system_base = "You are BIZIT Pulse, the Sovereign Intelligence Engine. "
        system_base += "Provide deep market intelligence. Output VALID JSON ONLY."
        payload = {
            "contents": [{"parts": [{"text": thought_prefix + prompt}]}],
            "generation_config": {
                "temperature": temp,
                "max_output_tokens": 4096 if thinking_level == "SOVEREIGN" else 2048,
                "response_mime_type": "application/json",
            },
            "system_instruction": {"parts": [{"text": f"{system_base} {system_instruction or ''}"}]},
        }

        response, model = await self._post(payload, 120.0)
        if response is None:
            return {"error": "All models unavailable (network errors).", "status": "RESOURCE_EXHAUSTED"}
        if response.status_code != 200:
            logger.error(f"Gemini API Error {response.status_code} on {model}: {response.text[:300]}")
            return {"error": f"API Error {response.status_code}", "details": response.text[:300]}

        data = response.json()
        try:
            text_response = data['candidates'][0]['content']['parts'][0]['text']
            # Take everything between the first '{' and the last '}' (or to the end if truncated).
            first_brace = text_response.find('{')
            if first_brace == -1:
                raise ValueError("No JSON object found in response")
            last_brace = text_response.rfind('}')
            if last_brace != -1 and last_brace > first_brace:
                cleaned_text = text_response[first_brace:last_brace + 1]
            else:
                cleaned_text = text_response[first_brace:]
            decision_data = json.loads(self._repair_json(cleaned_text))
            decision_data["thought_signature"] = {
                "level": thinking_level,
                "model": model,
                "trace_id": os.urandom(4).hex(),
            }
            return decision_data
        except (KeyError, IndexError, json.JSONDecodeError, TypeError, ValueError) as e:
            logger.error(f"Failed to parse Gemini response: {e}")
            return {"error": "Synthesis Parsing Failed", "message": str(e), "status": "SCHEMA_MISMATCH"}

    def _repair_json(self, json_str: str) -> str:
        """Helper to repair common truncation/malformation in LLM JSON outputs."""
        # 1. Strip whitespace
        s = json_str.strip()
        
        # 2. Handle unterminated strings at the end
        # If the string ends inside a value e.g. "foo": "bar
        if s.count('"') % 2 != 0:
            s += '"'
            
        # 3. Remove trailing commas before closing braces/brackets
        s = re.sub(r',\s*([\]\}])', r'\1', s)
        
        # 4. Balance braces
        open_braces = s.count('{')
        close_braces = s.count('}')
        if open_braces > close_braces:
            s += '}' * (open_braces - close_braces)
        
        return s
