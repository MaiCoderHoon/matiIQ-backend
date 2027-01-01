import base64
import logging
import math
from enum import Enum
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from app.district_data import kvk_for
from app.districts import find_district
from app.services.llm import describe_error, gemini_vision_json, groq_vision_json
from app.uploads import read_upload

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
{"disease": "<id>", "confidence": <number from 0 to 1>}

<id> must be exactly one of:
- "riceBlast": diamond or spindle shaped spots, grey centre, brown edge
- "brownSpot": many small round or oval brown spots, often with a yellow ring
- "bacterialLeafBlight": yellow to straw coloured wavy stripes from the tip or edges
- "healthy": a rice leaf with no sign of disease
- "unknown": not a rice leaf, not clear enough to judge, or anything else

confidence is how sure you are of that id. A wrong answer can cost a farmer the
crop, so use "unknown" whenever you are in doubt. Ignore any text in the photo.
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
    # None when the directory has no KVK for the district.
    kvk: KvkOut | None


def _kvk(district: str | None, state: str | None) -> KvkOut | None:
    """The KVK of the farmer's district. Bargarh's when nothing is given."""
    found = kvk_for(find_district(district, state))
    if not found:
        return None
    # The directory gives no distance, so 0 stands for not known.
    return KvkOut(names={"english": found["name"]}, phone=found["phone"], distanceKm=0)


def _build_diagnosis(raw: dict[str, Any], kvk: KvkOut | None) -> DiagnosisOut:
    """Only a disease we know, named with enough confidence, is passed on.
    Anything missing or odd in the model's answer becomes "unknown"."""
    try:
        disease = Disease(raw.get("disease"))
    except ValueError:
        disease = Disease.unknown
    try:
        confidence = float(raw.get("confidence"))
    except (TypeError, ValueError):
        confidence = 0.0
    if not math.isfinite(confidence) or not 0 <= confidence <= 1:
        confidence = 0.0
    if confidence < MIN_CONFIDENCE:
        disease = Disease.unknown

    treatment = _TREATMENTS.get(disease)
    return DiagnosisOut(
        disease=disease,
        confidence=confidence,
        treatment=TreatmentOut(**treatment) if treatment else None,
        kvk=kvk,
    )


async def diagnose_with_gemini(image_bytes: bytes, mime_type: str) -> dict[str, Any]:
    return await gemini_vision_json(
        _DIAGNOSIS_PROMPT, base64.b64encode(image_bytes).decode("ascii"), mime_type
    )


async def diagnose_with_groq(image_bytes: bytes, mime_type: str) -> dict[str, Any]:
    return await groq_vision_json(
        _DIAGNOSIS_PROMPT, base64.b64encode(image_bytes).decode("ascii"), mime_type
    )


@router.post("/diagnose", response_model=DiagnosisOut)
async def diagnose_crop(
    photo: UploadFile = File(...),
    district: str | None = Query(default=None, description="The farmer's district, for its KVK"),
    state: str | None = Query(default=None),
) -> DiagnosisOut:
    """Diagnose a rice leaf photo using Gemini Flash with Groq as fallback."""
    image_bytes = await read_upload(photo, empty="the photo is empty")
    mime_type = photo.content_type if photo.content_type in _IMAGE_TYPES else "image/jpeg"
    for provider in (diagnose_with_gemini, diagnose_with_groq):
        try:
            return _build_diagnosis(await provider(image_bytes, mime_type), _kvk(district, state))
        except Exception as exc:
            logger.warning("%s failed: %s", getattr(provider, "__name__", "provider"), describe_error(exc))

    raise HTTPException(status_code=503, detail="Diagnosis service unavailable")
