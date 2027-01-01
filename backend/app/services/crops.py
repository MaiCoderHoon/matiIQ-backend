"""Which crops suit a district this season, worked out from fixed rules.

The soil score follows the app's `suitability.dart` and `crop_requirements.dart`
exactly, so the two never disagree: a test in the app compares them. On top of
it, this checks the forecast, which the app does not have.
"""

from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.services.alerts import HEAVY_RAIN_MM

MINIMUM_SCORE = 0.7
MAX_SUGGESTIONS = 3
# A value outside a crop's range scores 0 once it is this far outside, as a
# fraction of the range's width.
_MISS_TOLERANCE = 0.5
# Fewer days than this say too little about the season.
_MIN_FORECAST_DAYS = 3


class Season(str, Enum):
    kharif = "kharif"
    rabi = "rabi"
    zaid = "zaid"


class SoilCrop(str, Enum):
    paddy = "paddy"
    maize = "maize"
    groundnut = "groundnut"
    wheat = "wheat"
    mustard = "mustard"
    chickpea = "chickpea"
    moong = "moong"


CROP_NAMES = {
    SoilCrop.paddy: {"en": "paddy", "hi": "धान", "or": "ଧାନ"},
    SoilCrop.maize: {"en": "maize", "hi": "मक्का", "or": "ମକା"},
    SoilCrop.groundnut: {"en": "groundnut", "hi": "मूंगफली", "or": "ଚିନାବାଦାମ"},
    SoilCrop.wheat: {"en": "wheat", "hi": "गेहूं", "or": "ଗହମ"},
    SoilCrop.mustard: {"en": "mustard", "hi": "सरसों", "or": "ସୋରିଷ"},
    SoilCrop.chickpea: {"en": "chickpea", "hi": "चना", "or": "ବୁଟ"},
    SoilCrop.moong: {"en": "moong", "hi": "मूंग", "or": "ମୁଗ"},
}
SEASON_NAMES = {
    Season.kharif: {"en": "kharif (monsoon)", "hi": "खरीफ़", "or": "ଖରିଫ"},
    Season.rabi: {"en": "rabi (winter)", "hi": "रबी", "or": "ରବି"},
    Season.zaid: {"en": "zaid (summer)", "hi": "ज़ायद", "or": "ଜାଇଦ"},
}

Range = tuple[float, float]


@dataclass(frozen=True)
class Requirement:
    crop: SoilCrop
    season: Season
    ph: Range
    carbon: Range
    nitrogen: Range
    phosphorus: Range
    potassium: Range
    textures: frozenset[str]
    # Coldest and hottest average day the crop can grow in, in Celsius.
    temperature: Range


def _crop(crop, season, ph, carbon, n, p, k, textures, temperature) -> Requirement:
    return Requirement(
        SoilCrop(crop), Season(season), ph, carbon, n, p, k, frozenset(textures.split()), temperature
    )


# Temperatures are TMIN and TMAX from the FAO EcoCrop database. The soil ranges
# are the app's SAMPLE values: have an agronomist check them before real use.
REQUIREMENTS = (
    _crop("paddy", "kharif", (5.5, 7.0), (0.5, 1.5), (180, 350), (10, 30), (120, 300), "clay loam", (10, 36)),
    _crop("maize", "kharif", (5.8, 7.5), (0.5, 1.5), (200, 350), (15, 35), (150, 300), "loam", (10, 47)),
    _crop("groundnut", "kharif", (5.5, 7.0), (0.4, 1.0), (100, 250), (10, 25), (100, 180), "sandy loam", (10, 45)),
    _crop("wheat", "rabi", (6.0, 7.5), (0.5, 1.2), (200, 320), (15, 35), (150, 300), "loam clay", (5, 27)),
    _crop("mustard", "rabi", (6.0, 7.8), (0.4, 1.0), (120, 260), (10, 25), (100, 250), "sandy loam", (7, 40)),
    _crop("chickpea", "rabi", (6.0, 8.0), (0.4, 1.0), (80, 200), (12, 30), (120, 280), "loam clay", (7, 35)),
    _crop("moong", "zaid", (6.0, 7.5), (0.4, 1.0), (80, 220), (10, 25), (100, 250), "loam sandy", (8, 40)),
)

_TEXTURE_ORDER = ("sandy", "loam", "clay")


class SuitabilityReason(BaseModel):
    """The soil value that holds a crop back most."""

    factor: Literal["ph", "organicCarbon", "nitrogen", "phosphorus", "potassium", "texture"]
    miss: Literal["low", "high", "notSuited"]


class CropMatch(BaseModel):
    crop: SoilCrop
    # How well the soil suits the crop. The forecast does not change it.
    score: float = Field(..., ge=0, le=1)
    # None when every soil value is inside what the crop needs.
    reason: SuitabilityReason | None
    # Whether the coming week is too hot or cold for the crop. Such a crop is
    # listed after the others. "unknown" without a forecast, and for a season
    # other than the current one.
    forecastFit: Literal["good", "tooHot", "tooCold", "unknown"]


class ForecastSummary(BaseModel):
    averageCelsius: float
    rainMm: float
    # Heavy rain within three days can wash seed away: wait before sowing.
    heavyRainSoon: bool


class CropAdvice(BaseModel):
    season: Season
    isCurrentSeason: bool
    status: Literal["ranked", "noCropsForSeason", "noMatch"]
    matches: list[CropMatch]
    forecast: ForecastSummary | None


def season_on(day: date) -> Season:
    """The usual sowing and growing months in eastern India."""
    if 6 <= day.month <= 10:
        return Season.kharif
    return Season.zaid if day.month in (4, 5) else Season.rabi


def summarise_forecast(weather: dict[str, Any] | None) -> ForecastSummary | None:
    daily = (weather or {}).get("daily") or {}
    days = [
        (high + low) / 2
        for high, low in zip(daily.get("temperature_2m_max") or [], daily.get("temperature_2m_min") or [])
        if high is not None and low is not None
    ]
    if len(days) < _MIN_FORECAST_DAYS:
        return None
    rain = daily.get("precipitation_sum") or []
    return ForecastSummary(
        averageCelsius=round(sum(days) / len(days), 1),
        rainMm=round(sum(r for r in rain if r is not None), 1),
        heavyRainSoon=any(r is not None and r >= HEAVY_RAIN_MM for r in rain[:3]),
    )


def _range_fit(value: float, wanted: Range) -> tuple[float, str | None]:
    low, high = wanted
    if low <= value <= high:
        return 1.0, None
    distance = low - value if value < low else value - high
    score = max(0.0, 1 - distance / ((high - low) * _MISS_TOLERANCE))
    return score, "low" if value < low else "high"


def _texture_fit(texture: str, liked: frozenset[str]) -> tuple[float, str | None]:
    if texture in liked:
        return 1.0, None
    here = _TEXTURE_ORDER.index(texture)
    nearest = min(abs(_TEXTURE_ORDER.index(t) - here) for t in liked)
    return (0.5 if nearest == 1 else 0.0), "notSuited"


def _forecast_fit(need: Requirement, forecast: ForecastSummary | None) -> str:
    if forecast is None:
        return "unknown"
    coldest, hottest = need.temperature
    if forecast.averageCelsius < coldest:
        return "tooCold"
    return "tooHot" if forecast.averageCelsius > hottest else "good"


def _score(
    soil: dict[str, Any], need: Requirement, forecast: ForecastSummary | None
) -> CropMatch | None:
    fits = [
        ("ph", *_range_fit(float(soil["ph"]), need.ph)),
        ("organicCarbon", *_range_fit(float(soil["organic_carbon_percent"]), need.carbon)),
        # Scored only where measured, as the app does.
        *(
            (factor, *_range_fit(float(soil[key]), wanted))
            for factor, key, wanted in (
                ("nitrogen", "nitrogen_kg_ha", need.nitrogen),
                ("phosphorus", "phosphorus_kg_ha", need.phosphorus),
                ("potassium", "potassium_kg_ha", need.potassium),
            )
            if soil.get(key) is not None
        ),
        ("texture", *_texture_fit(str(soil["texture"]), need.textures)),
    ]
    score = sum(fit for _, fit, _ in fits) / len(fits)
    if score < MINIMUM_SCORE or any(fit == 0 for _, fit, _ in fits):
        return None
    factor, _, miss = min(fits, key=lambda f: f[1])
    return CropMatch(
        crop=need.crop,
        score=score,
        reason=SuitabilityReason(factor=factor, miss=miss) if miss else None,
        forecastFit=_forecast_fit(need, forecast),
    )


def advise_crops(
    soil: dict[str, Any],
    *,
    today: date,
    season: Season | None = None,
    weather: dict[str, Any] | None = None,
) -> CropAdvice:
    """The best crops for [soil] in [season] or the current one."""
    current = season_on(today)
    season = season or current
    # This week's weather says nothing about another season.
    forecast = summarise_forecast(weather) if season == current else None
    needs = [r for r in REQUIREMENTS if r.season == season]
    matches = [m for r in needs if (m := _score(soil, r, forecast))]
    order = list(SoilCrop)
    matches.sort(
        key=lambda m: (m.forecastFit in ("tooHot", "tooCold"), -m.score, order.index(m.crop))
    )
    return CropAdvice(
        season=season,
        isCurrentSeason=season == current,
        status="ranked" if matches else "noMatch" if needs else "noCropsForSeason",
        matches=matches[:MAX_SUGGESTIONS],
        forecast=forecast,
    )
