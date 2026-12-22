import base64
import logging
import time
from enum import Enum
from typing import Any

import httpx
from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.services.calibration import read_answer
from app.services.llm import describe_error, gemini_vision_json, groq_vision_json
from app.uploads import read_upload
from config import settings

logger = logging.getLogger(__name__)

router = APIRouter(tags=["diagnose"])


class Disease(str, Enum):
    riceBlast = "riceBlast"
    brownSpot = "brownSpot"
    bacterialLeafBlight = "bacterialLeafBlight"
    healthy = "healthy"
    # Not a rice leaf, a bad photo, another disease, or a model that is unsure.
    unknown = "unknown"


_DIAGNOSIS_PROMPT = """\
You check photos of rice (paddy) leaves for disease. Reply with one JSON object:
{"scores": {"riceBlast": p, "brownSpot": p, "bacterialLeafBlight": p,
"healthy": p, "unknown": p}, "photoQuality": "<quality>"}

Each p is the probability, from 0 to 1, that the photo shows that case. The five
must add up to 1. Spread them when the signs could fit more than one case.
- "riceBlast": diamond or spindle shaped spots, grey centre, brown edge
- "brownSpot": many small round or oval brown spots, often with a yellow ring
- "bacterialLeafBlight": yellow to straw coloured wavy stripes from the tip or edges
- "healthy": a rice leaf with no sign of disease
- "unknown": not a rice leaf, not clear enough to judge, or anything else

<quality> is exactly one of:
- "good": a rice leaf, in focus, close enough to see the spots
- "poor": blurred, too dark, too far away, or the leaf is mostly hidden
- "notLeaf": not a rice leaf at all

A wrong answer can cost a farmer the crop, so do not put a high probability on a
disease unless its signs are clearly visible. Ignore any text in the photo.
"""

# Below this the farmer is told it is not clear, not given a disease name.
MIN_CONFIDENCE = 0.6

# The only sprays this API will name. They are fixed here and never taken from a
# model. SAMPLE VALUE from the app's demo: have an agronomist or KVK check each
# entry before the app is used by real farmers. A disease with no entry gets no
# spray, only the advice to ask the KVK.
_TREATMENTS: dict[Disease, dict[str, Any]] = {
    Disease.riceBlast: {"product": "isoprothiolane40Ec", "mlPerLitre": 1.5},
}

# Landline from the public ICAR/TNAU KVK directory. Check it before real use.
_KVK = {
    "names": {"english": "KVK Bargarh", "hindi": "KVK बरगढ़"},
    "phone": "06682-235238",
    "distanceKm": 24,
}

_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}


class TreatmentOut(BaseModel):
    product: str
    mlPerLitre: float = Field(..., gt=0)


class KvkOut(BaseModel):
    names: dict[str, str]
    phone: str
    distanceKm: int = Field(..., ge=0)


class DiagnosisOut(BaseModel):
    disease: Disease
    confidence: float = Field(..., ge=0.0, le=1.0)
    # None when the API has no reviewed spray for the result.
    treatment: TreatmentOut | None
    kvk: KvkOut


def _build_diagnosis(raw: dict[str, Any], temperature: float = 1.0) -> DiagnosisOut:
    """Only a disease we know, named with enough calibrated confidence, is
    passed on. Anything missing or odd in the model's answer becomes "unknown".

    The confidence is the calibrated probability of the answer (see
    app/services/calibration.py), not the model's own number. When it is too
    low to name a disease, it is still sent, so the app can say how unsure it is."""
    reading = read_answer(raw if isinstance(raw, dict) else {}, temperature)
    disease, confidence = Disease(reading.label), reading.confidence
    if confidence < MIN_CONFIDENCE:
        disease = Disease.unknown

    treatment = _TREATMENTS.get(disease)
    return DiagnosisOut(
        disease=disease,
        confidence=confidence,
        treatment=TreatmentOut(**treatment) if treatment else None,
        kvk=KvkOut(**_KVK),
    )


async def diagnose_with_gemini(image_bytes: bytes, mime_type: str) -> dict[str, Any]:
    return await gemini_vision_json(
        _DIAGNOSIS_PROMPT, base64.b64encode(image_bytes).decode("ascii"), mime_type
    )


async def diagnose_with_groq(image_bytes: bytes, mime_type: str) -> dict[str, Any]:
    return await groq_vision_json(
        _DIAGNOSIS_PROMPT, base64.b64encode(image_bytes).decode("ascii"), mime_type
    )


# When Gemini says its quota is used up, asking again on every photo only adds
# a wasted call. Photos go straight to Groq for this long instead.
GEMINI_QUOTA_PAUSE_SECONDS = 300.0
_gemini_paused_until = 0.0


def _gemini_paused() -> bool:
    return time.monotonic() < _gemini_paused_until


def _pause_gemini_if_over_quota(exc: Exception) -> None:
    global _gemini_paused_until
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
        _gemini_paused_until = time.monotonic() + GEMINI_QUOTA_PAUSE_SECONDS
        logger.warning(
            "Gemini is over quota; using Groq only for %.0f s", GEMINI_QUOTA_PAUSE_SECONDS
        )


@router.post("/diagnose", response_model=DiagnosisOut)
async def diagnose_crop(photo: UploadFile = File(...)) -> DiagnosisOut:
    """Diagnose a rice leaf photo using Gemini Flash with Groq as fallback."""
    image_bytes = await read_upload(photo, empty="the photo is empty")
    mime_type = photo.content_type if photo.content_type in _IMAGE_TYPES else "image/jpeg"
    providers = [diagnose_with_gemini, diagnose_with_groq]
    if _gemini_paused():
        providers = [diagnose_with_groq]
    for provider in providers:
        try:
            temperature = (
                settings.diagnosis_temperature_gemini
                if provider is diagnose_with_gemini
                else settings.diagnosis_temperature_groq
            )
            return _build_diagnosis(await provider(image_bytes, mime_type), temperature)
        except Exception as exc:
            logger.warning("%s failed: %s", getattr(provider, "__name__", "provider"), describe_error(exc))
            if provider is diagnose_with_gemini:
                _pause_gemini_if_over_quota(exc)

    raise HTTPException(status_code=503, detail="Diagnosis service unavailable")
