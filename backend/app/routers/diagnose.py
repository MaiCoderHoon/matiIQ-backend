import base64
import json
import re
from typing import Any

import httpx
from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from config import settings

router = APIRouter(tags=["diagnose"])

_DIAGNOSIS_PROMPT = (
    "Analyze this crop leaf photo for disease. Reply with JSON only using keys: "
    '{"disease": "riceBlast", "confidence": 0.92, '
    '"treatment": {"product": "isoprothiolane40Ec", "mlPerLitre": 1.5}}. '
    "confidence must be between 0 and 1, mlPerLitre must be > 0."
)

_DEFAULT_KVK = {
    "names": {"english": "KVK Bargarh", "hindi": "KVK बरगढ़"},
    "phone": "06682-235238",
    "distanceKm": 24,
}


class TreatmentOut(BaseModel):
    product: str
    mlPerLitre: float = Field(..., gt=0)


class KvkOut(BaseModel):
    names: dict[str, str]
    phone: str
    distanceKm: int = Field(..., ge=0)


class DiagnosisOut(BaseModel):
    disease: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    treatment: TreatmentOut
    kvk: KvkOut


def _parse_json_payload(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if not match:
        raise ValueError("No JSON object in model response")
    return json.loads(match.group(0))


def _build_diagnosis(raw: dict[str, Any]) -> DiagnosisOut:
    treatment_raw = raw.get("treatment") or {}
    kvk_raw = raw.get("kvk") or _DEFAULT_KVK
    return DiagnosisOut(
        disease=str(raw.get("disease") or "riceBlast"),
        confidence=max(0.0, min(1.0, float(raw.get("confidence", 0.85)))),
        treatment=TreatmentOut(
            product=str(treatment_raw.get("product") or "isoprothiolane40Ec"),
            mlPerLitre=max(0.1, float(treatment_raw.get("mlPerLitre", 1.5))),
        ),
        kvk=KvkOut(**kvk_raw),
    )


async def diagnose_with_gemini(image_bytes: bytes, mime_type: str) -> dict[str, Any]:
    api_key = settings.require("GEMINI_API_KEY")
    b64 = base64.b64encode(image_bytes).decode("ascii")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={api_key}"
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": _DIAGNOSIS_PROMPT},
                    {"inline_data": {"mime_type": mime_type, "data": b64}},
                ]
            }
        ]
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    return _parse_json_payload(text)


async def diagnose_with_groq(image_bytes: bytes, mime_type: str) -> dict[str, Any]:
    api_key = settings.require("GROQ_API_KEY")
    b64 = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "model": "meta-llama/llama-4-scout-17b-16e-instruct",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _DIAGNOSIS_PROMPT},
                    {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}},
                ],
            }
        ],
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
    text = data["choices"][0]["message"]["content"]
    return _parse_json_payload(text)


@router.post("/diagnose", response_model=DiagnosisOut)
async def diagnose_crop(photo: UploadFile = File(...)) -> DiagnosisOut:
    """Diagnose a crop leaf photo using Gemini Flash with Groq as fallback."""
    image_bytes = await photo.read()
    if not image_bytes:
        raise HTTPException(status_code=400, detail="the photo is empty")

    mime_type = photo.content_type or "image/jpeg"
    for provider in (diagnose_with_gemini, diagnose_with_groq):
        try:
            raw = await provider(image_bytes, mime_type)
            return _build_diagnosis(raw)
        except Exception:
            continue

    raise HTTPException(status_code=503, detail="Diagnosis service unavailable")
