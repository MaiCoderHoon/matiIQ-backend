"""The farm agent behind the voice chat.

1. Work out what the question is about (price, selling, weather, soil, schemes,
   a sick crop).
2. Read the facts for it from the database and the weather service.
3. Let the language model word an answer from those facts only.
4. Check the answer: a rupee amount that is not in the facts, or a spray dose,
   means the model made it up, and the answer is thrown away.
5. With no usable model answer, say the same facts with fixed sentences.

A farmer may act on what this says, so it must never invent a number.
"""

import asyncio
import json
import logging
import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.db import Database
from app.districts import District
from app.services.crops import CROP_NAMES, SEASON_NAMES, CropAdvice, advise_crops
from app.services.guidance import guidance_for
from app.services.llm import LLMUnavailableError, generate_reply
from app.services.market import (
    Crop,
    CropMarket,
    MandiQuote,
    load_market,
    rank_by_net_price,
    round_half_up,
    sell_verdict,
)
from app.services.weather import fetch_open_meteo

logger = logging.getLogger(__name__)

# The Government of India's free helpline for farmers.
KISAN_CALL_CENTRE = "1800-180-1551"

_RAIN_DAYS = 3
# Days of forecast the model sees: all that Open-Meteo sends by default, so a
# question about "next week" can be answered.
_FORECAST_DAYS = 7
_RAIN_MATTERS_MM = 5

# English, Hindi in both scripts, then a few sure words of Odia, Bengali, Telugu
# and Marathi. A question with none of these still gets every fact.
_INTENTS: dict[str, tuple[str, ...]] = {
    # First match wins a tie, so the riskiest subject comes first.
    "disease": (
        "disease", "sick", "spot", "spots", "yellow", "leaf", "leaves", "pest", "pests",
        "insect", "insects", "blast", "blight", "spray", "spraying", "pesticide",
        "fungicide", "medicine", "dose", "dawa", "dawai", "rog", "keeda", "patta", "patte",
        "बीमारी", "रोग", "पीले", "पीला", "पत्ते", "पत्ती", "पत्तियां", "धब्ब", "कीट", "कीड",
        "ब्लास्ट", "झुलसा", "दवा", "छिडक", "स्प्रे",
        "borer", "hopper", "planthopper", "bph", "तना छेदक", "भूरा फुदका", "फुदका",
        "ରୋଗ", "ପୋକ", "রোগ", "পোকা", "తెగులు", "పురుగు", "फवारणी",
    ),
    "sell": (
        "sell", "selling", "wait", "hold", "store", "bechna", "bechu", "bechun", "beche",
        "bech", "becho", "बेच", "बिक्री", "रुक", "रोक",
        "ବିକ୍ରି", "বিক্রি", "అమ్మ", "विकू", "विक्री",
    ),
    "price": (
        "price", "prices", "rate", "rates", "mandi", "market", "bhav", "bhaav", "daam", "dam",
        "kimat", "भाव", "कीमत", "दाम", "रेट", "मंडी", "मण्डी", "ଦାମ", "দাম", "ధర", "किंमत",
    ),
    "weather": (
        "weather", "rain", "rains", "raining", "temperature", "forecast", "hot", "cold",
        "mausam", "barish", "baarish", "मौसम", "बारिश", "वर्षा", "तापमान", "गर्मी", "ठंड",
        "ବର୍ଷା", "ପାଣିପାଗ", "বৃষ্টি", "আবহাওয়া", "వర్షం", "వాతావరణ", "पाऊस", "हवामान",
    ),
    "water": (
        "water", "irrigation", "irrigate", "irrigating", "flood", "sinchai", "paani", "pani",
        "पानी", "सिंचाई", "ପାଣି", "জল", "సాగునీ", "पाणी",
    ),
    "schemes": (
        "scheme", "schemes", "subsidy", "loan", "insurance", "government", "kisan credit",
        "yojana", "bima", "karz", "sarkari", "योजना", "सब्सिडी", "लोन", "कर्ज", "बीमा", "सरकार",
    ),
    "soil": (
        "soil", "fertiliser", "fertilizer", "grow", "sow", "sowing", "plant", "mitti", "khad",
        "urea", "dap", "potash", "mop", "npk", "nitrogen",
        "मिट्टी", "मिटटी", "खाद", "उर्वरक", "बुवाई", "बोना", "उगा", "यूरिया", "डीएपी", "पोटाश",
    ),
}

_NAMED_DISEASES = ("blast", "blight", "brown spot", "ब्लास्ट", "झुलसा", "भूरा धब्बा", "भूरे धब्बे")

_CROPS: dict[Crop, tuple[str, ...]] = {
    Crop.paddy: ("paddy", "rice", "dhan", "dhaan", "chawal", "धान", "चावल", "ଧାନ", "ধান", "వరి", "भात"),
    Crop.wheat: ("wheat", "gehu", "gehun", "गेहूं", "गेहू", "ଗହମ", "গম", "గోధుమ", "गहू"),
    Crop.maize: ("maize", "corn", "makka", "makai", "मक्का", "मकई", "ମକା", "ভুট্টা", "మొక్కజొన్న", "मका"),
}
_CROP_NAMES = {
    Crop.paddy: {"en": "Paddy", "hi": "धान"},
    Crop.wheat: {"en": "Wheat", "hi": "गेहूं"},
    Crop.maize: {"en": "Maize", "hi": "मक्का"},
}

# How the model is told to write each of the app's languages.
_LANGUAGES = {
    "en": "simple English",
    "hi": "simple Hindi, in Devanagari script",
    "or": "simple Odia, in Odia script",
    "bn": "simple Bengali, in Bengali script",
    "te": "simple Telugu, in Telugu script",
    "mr": "simple Marathi, in Devanagari script",
}
# The languages the fixed sentences are written in. The rest fall back to
# English, as the app does.
_RULE_LANGUAGES = ("en", "hi")

_SYSTEM_PROMPT = """\
You are BhoomiIQ, a farming assistant for small farmers in India. Your answer is
read aloud, so use 2 to 4 short, simple sentences. No lists, no markdown, no emoji.

Reply in {language}.

Use ONLY the facts below. Rules:
- Never state a price, distance, date, weather value or scheme benefit that is
  not in the facts. Do not do sums with them. If the facts do not answer the
  question, say you do not have that information.
- Advice to sell or hold must match "verdict" in the facts, with its reason.
  "best_mandis" is ranked by "take_home": what the farmer keeps per quintal
  after transport, storage and market fees.
- "government_procurement", when there, is the government centre paying the
  minimum support price (MSP). If its "take_home" is higher, say so, and that
  the farmer must register first and payment can take a few days.
- "forecast_7_days" is a rough range for the price a week ahead, not a promise.
- When asked what to grow, name only crops from "suggested_crops", and tell the
  farmer to get their soil tested at the KVK before sowing.
- Fertilizer amounts, water levels and pest limits may come only from
  "guidance". Say it is the general recommendation, and that a soil test card
  from the KVK gives the exact amount for their field. Prefer the per acre
  amounts of urea, DAP and MOP. When replying in Hindi, use the "_hindi" texts
  and "hindi_name" of the guidance, as they are written.
- Never name a pesticide or a spray dose. For a pest in "guidance" (an insect,
  not a disease), say when it needs action and the steps without spraying. For a sick crop, tell
  the farmer to ask the nearest KVK or the Kisan Call Centre ({helpline}) before
  spraying. If they do not know the disease yet, tell them to photograph the
  leaf in Crop Doctor first.
- If rain is coming, say so when it matters for spraying, harvest or drying.
- "weather.next_days" is the whole forecast. Asked about days past its last
  date, give what it says for the days it has and say the forecast does not
  reach further.
- For a question that is not about farming, say you can only help with farming.

FACTS (JSON):
{facts}
"""


@dataclass
class AgentReply:
    text: str
    # The language [text] is in, which can be English when another was asked for.
    language: str
    provider: str
    # Set when the answer is about selling this crop, so the app can show its
    # price card under the answer.
    verdict_crop: Crop | None = None


@dataclass
class Facts:
    district: District
    markets: list[CropMarket] = field(default_factory=list)
    weather: dict[str, Any] | None = None
    soil: dict[str, Any] | None = None
    schemes: list[dict[str, Any]] = field(default_factory=list)
    guidance: dict[str, Any] | None = None

    @property
    def crops(self) -> CropAdvice | None:
        """What suits this soil in the current season."""
        if not self.soil:
            return None
        return advise_crops(self.soil, today=date.today(), weather=self.weather)


def _normalise(text: str) -> str:
    """Lower case, with the Hindi spellings that differ only in chandrabindu or
    nukta folded together."""
    return text.lower().replace("ँ", "ं").replace("़", "")


def _count(text: str, keywords: tuple[str, ...]) -> int:
    words = set(re.findall(r"[a-z]+", text))
    return sum(
        # English matches whole words ("rate" is not in "strategy"). Hindi and
        # phrases match anywhere, so one stem covers its endings.
        (k in words) if k.isascii() and " " not in k else (_normalise(k) in text)
        for k in keywords
    )


def detect_intent(question: str) -> str | None:
    text = _normalise(question)
    scores = {intent: _count(text, keywords) for intent, keywords in _INTENTS.items()}
    best = max(scores, key=lambda intent: scores[intent])
    return best if scores[best] else None


def detect_crops(question: str) -> list[Crop]:
    text = _normalise(question)
    return [crop for crop, keywords in _CROPS.items() if _count(text, keywords)]


def detect_language(text: str) -> str:
    return "hi" if re.search(r"[ऀ-ॿ]", text) else "en"


async def _gather_facts(
    question: str, intent: str | None, crops: list[Crop], district: District, db: Database | None
) -> Facts:
    """Read what the question needs. A source that fails is left out, so a
    weather outage does not stop a price answer."""

    async def attempt(name: str, work: Any) -> Any:
        try:
            return await work
        except Exception as exc:
            logger.warning("agent: no %s: %s", name, type(exc).__name__)
            return None

    async def nothing() -> None:
        return None

    wants_market = intent in (None, "price", "sell")
    market_jobs = [
        attempt(f"{crop.value} prices", load_market(db, crop))
        for crop in (crops or list(Crop))
        if db is not None and wants_market
    ]
    weather_job = attempt("weather", fetch_open_meteo(district.latitude, district.longitude))
    soil_job = (
        attempt(
            "soil", db.select("soil_profiles", {"district": f"eq.{district.id}", "limit": "1"})
        )
        if db is not None and intent in (None, "soil")
        else nothing()
    )
    schemes_job = (
        attempt("schemes", db.select("schemes", {"order": "name.asc"}))
        if db is not None and intent in (None, "schemes")
        else nothing()
    )
    weather, soil, schemes, *markets = await asyncio.gather(
        weather_job, soil_job, schemes_job, *market_jobs
    )
    return Facts(
        district=district,
        markets=[m for m in markets if m],
        weather=weather,
        soil=soil[0] if soil else None,
        schemes=schemes or [],
        guidance=guidance_for(crops) if _wants_guidance(question, intent, crops) else None,
    )


def _wants_guidance(question: str, intent: str | None, crops: list[Crop]) -> bool:
    """A question about a crop the guidance does not cover, such as groundnut,
    gets no guidance, so it is never answered with another crop's figures."""
    if intent not in (None, "soil", "water", "disease"):
        return False
    return bool(crops) or not _OTHER_CROPS.search(question)


def _rain_mm(weather: dict[str, Any] | None) -> float | None:
    """Rain expected today and the next two days, or None when not known."""
    days = ((weather or {}).get("daily") or {}).get("precipitation_sum") or []
    known = [d for d in days[:_RAIN_DAYS] if d is not None]
    return round(sum(known), 1) if known else None


def facts_for_prompt(facts: Facts) -> dict[str, Any]:
    result: dict[str, Any] = {
        "today": date.today().isoformat(),
        "district": facts.district.names["english"],
    }
    if facts.markets:
        result["markets"] = []
        for market in facts.markets:
            verdict = sell_verdict(market.history)
            result["markets"].append(
                {
                    "crop": market.crop.value,
                    "price_rupees_per_quintal": market.history[-1],
                    "at_mandi": market.referenceMandi.names,
                    "verdict": verdict.model_dump() if verdict else None,
                    "best_mandis": [
                        {
                            "mandi": q.mandi.names,
                            "price": q.price,
                            "distance_km": q.mandi.distanceKm,
                            "take_home": round_half_up(q.net_price),
                        }
                        for q in rank_by_net_price(market.quotes)[:3]
                    ],
                }
            )
            entry = result["markets"][-1]
            if market.procurement:
                entry["government_procurement"] = {
                    "msp": market.procurement.price,
                    "distance_km": market.procurement.mandi.distanceKm,
                    "take_home": round_half_up(market.procurement.net_price),
                }
            if market.forecast:
                entry["forecast_7_days"] = {
                    "expected": market.forecast.expected,
                    "low": market.forecast.low,
                    "high": market.forecast.high,
                }
    if facts.weather:
        daily = facts.weather.get("daily") or {}
        result["weather"] = {
            "now_celsius": (facts.weather.get("current") or {}).get("temperature_2m"),
            "next_days": [
                {"date": d, "max_celsius": hi, "min_celsius": lo, "rain_mm": rain}
                for d, hi, lo, rain in zip(
                    daily.get("time") or [],
                    daily.get("temperature_2m_max") or [],
                    daily.get("temperature_2m_min") or [],
                    daily.get("precipitation_sum") or [],
                )
            ][:_FORECAST_DAYS],
        }
    if facts.soil:
        result["soil"] = {
            k: facts.soil.get(k)
            for k in (
                "ph", "organic_carbon_percent", "texture",
                "nitrogen_kg_ha", "phosphorus_kg_ha", "potassium_kg_ha",
            )
        }
    if advice := facts.crops:
        result["suggested_crops"] = {
            "season": SEASON_NAMES[advice.season]["en"],
            "best_first": [m.crop.value for m in advice.matches],
            "wait_to_sow_because_of_heavy_rain": bool(
                advice.forecast and advice.forecast.heavyRainSoon
            ),
        }
    if facts.guidance:
        result["guidance"] = facts.guidance
    if facts.schemes:
        result["schemes"] = [
            {k: s.get(k) for k in ("name", "benefit", "eligibility", "state")}
            for s in facts.schemes
        ]
    return result


_NUMBER = r"\d[\d,]*(?:\.\d+)?"

# No \b next to Hindi words: many end in a vowel sign, which Python does not
# count as part of a word.
_RUPEES = re.compile(
    r"(?:₹|\brs\.?|\binr\b|रुपये|रुपए|रु\.?)\s*([\d,]+)|([\d,]+)\s*(?:rupees?\b|/-|रुप|रु|(?:per|a|/)\s*quintal|प्रति\s*क्विंटल)",
    re.IGNORECASE,
)
_DOSE = re.compile(
    r"\d[\d.]*\s*(?:ml|millilit\w*|lit(?:re|er)s?|gm|grams?|kg|g|मिली|मि\.?ली|लीटर|ग्राम|किलो)\S*"
    r"\s*(?:(?:per|a|in|for|each|every)\b|/|प्रति|हर|में)",
    re.IGNORECASE,
)


_KG = re.compile(
    r"(\d[\d,]*)(?:\.\d+)?\s*(?:kg\b|kgs\b|kilo|किलो|कि\.?ग्रा|କିଲୋ|କି\.?ଗ୍ରା|কেজি|কিলো|కిలో|కేజీ)",
    re.IGNORECASE,
)

# The words that name each fertilizer, with the guidance figure each one may
# be quoted with: the per acre amount of the product, or the per hectare
# amount of the nutrient (its place in N:P2O5:K2O). Potash is said for both
# MOP and K2O, so the unit after the number decides.
_FERTILIZERS: tuple[tuple[re.Pattern[str], str | None, int | None], ...] = (
    (re.compile(r"\burea\b|यूरिया|ୟୁରିଆ|ইউরিয়া|యూరియా", re.I), "urea_kg_per_acre", None),
    (
        re.compile(r"\bdap\b|di-?ammonium|डीएपी|डी\.ए\.पी|ଡିଏପି|ডিএপি|డీఏపీ", re.I),
        "dap_kg_per_acre",
        None,
    ),
    (re.compile(r"\bmop\b|muriate|एमओपी|ଏମଓପି|এমওপি|ఎంఓపీ", re.I), "mop_kg_per_acre", None),
    (re.compile(r"potash|पोटाश|ପଟାସ|পটাশ|పొటాష్", re.I), "mop_kg_per_acre", 2),
    (re.compile(r"\bk2o\b|potassium|पोटैशियम", re.I), None, 2),
    (re.compile(r"nitrogen|नाइट्रोजन|ନାଇଟ୍ରୋଜେନ|নাইট্রোজেন|నత్రజని", re.I), None, 0),
    (re.compile(r"phosph|\bp2o5\b|फॉस्फ|फास्फ", re.I), None, 1),
)
_CROP_WORDS = {
    "paddy": re.compile(r"paddy|\brice\b|धान|चावल|ଧାନ|ধান|వరి", re.I),
    "wheat": re.compile(r"wheat|गेहूं|गेहूँ|ଗହମ|গম|గోధుమ", re.I),
    "maize": re.compile(r"maize|\bcorn\b|मक्का|मकई|ମକା|ভুট্টা|మొక్కజొన్న", re.I),
}
# Crops the guidance has no figures for. An amount said with one of these is
# never checked against another crop's figure.
_OTHER_CROPS = re.compile(
    r"groundnut|peanut|mustard|chickpea|\bgram\b|moong|\bmung\b|\burad\b|\barhar\b|\btur\b"
    r"|lentil|pulses?\b|potato|sugarcane|cotton|soya|jute|millet|ragi|onion|tomato"
    r"|vegetable|banana|mango|मूंगफली|मूँगफली|सरसों|चना|मूंग|मूँग|उड़द|अरहर|मसूर|दाल|आलू"
    r"|गन्ना|कपास|सोयाबीन|बाजरा|रागी|प्याज|टमाटर|सब्ज|केला|आम\b"
    r"|ଚିନାବାଦାମ|ସୋରିଷ|ମୁଗ|ବିରି|ଆଳୁ|ଆଖୁ|କପା|ପିଆଜ|ଟମାଟୋ|ପରିବା"
    r"|চিনাবাদাম|সরিষা|সর্ষে|মুগ|ছোলা|আলু|আখ|তুলা|পাট|পেঁয়াজ|টমেটো|সবজি"
    r"|వేరుశెనగ|వేరుశనగ|ఆవాలు|పెసర|శనగ|బంగాళ|చెరకు|పత్తి|ఉల్లి|టమాట|కూరగాయ",
    re.I,
)
_ACRE = re.compile(r"\bacres?\b|एकड़|एकड|ଏକର|একর|ఎకరా|ఎకరం", re.I)
_HECTARE = re.compile(r"hectares?\b|\bha\b|हेक्टेयर|हेक्टर|ହେକ୍ଟର|হেক্টর|హెక్టా", re.I)
# Any other measure an amount can be "per": a smaller piece of land, a plant,
# a litre of water, a bag. None of these is in the guidance.
_OTHER_UNIT = re.compile(
    r"guntha|gunta|bigha|biswa|\bcents?\b|decimal|kanal|marla|katha|kattha|\bsq\b|square"
    r"|\bm2\b|plants?\b|hills?\b|trees?\b|seedlings?\b|lit(?:re|er)s?\b|\bl\b|\bml\b|tank"
    r"|pump|drum|bucket|bags?\b|sacks?\b|gunny|गुंठा|गुंठे|बीघा|बिस्वा|कट्ठा|डिसमिल|वर्ग"
    r"|पौध|पौधे|पेड़|लीटर|लिटर|टंकी|बोरी|बोरा|थैल|ଗୁଣ୍ଠ|ଡିସିମିଲ|ଗଛ|ଲିଟର|ବସ୍ତା"
    r"|বিঘা|কাঠা|শতক|গাছ|লিটার|বস্তা|గుంట|సెంట|మొక్క|లీటర|బస్తా",
    re.I,
)
_SENTENCE_END = re.compile(r"[।!?;\n]|\.(?!\d)")
_RATIO = re.compile(r"(\d+)\s*:\s*(\d+)\s*:\s*(\d+)")
# The model is asked for 2 to 4 short sentences. A reply far past that is not
# checked at all: it is dropped, so a reply that repeats an amount thousands of
# times cannot keep the server busy.
_MAX_REPLY_CHARS = 2000
_MAX_KG_AMOUNTS = 30

_Hit = tuple[int, int, Any]


def _hits(patterns: dict[Any, re.Pattern[str]], text: str) -> list[_Hit]:
    """Where each pattern's words are in [text], by start."""
    return sorted(
        (found.start(), found.end(), key)
        for key, pattern in patterns.items()
        for found in pattern.finditer(text)
    )


class _Places:
    """The words of [patterns] found once in a reply, so each amount looks them
    up instead of reading the whole reply again."""

    def __init__(self, patterns: dict[Any, re.Pattern[str]], text: str) -> None:
        self.by_start = _hits(patterns, text)
        self.starts = [start for start, _, _ in self.by_start]
        self.by_end = sorted(self.by_start, key=lambda hit: hit[1])
        self.ends = [end for _, end, _ in self.by_end]

    def nearest(self, first: int, last: int, start: int, end: int) -> list[Any]:
        """The keys in text[first:last] whose words come closest to text[start:end]."""
        inside = self.by_start[bisect_left(self.starts, first) : bisect_left(self.starts, last)]
        hits = sorted(
            (max(s - end, start - e, 0), key) for s, e, key in inside if e <= last
        )
        return [key for distance, key in hits if distance == hits[0][0]]

    def named_before(self, before: int) -> list[Any]:
        """The keys whose words end last before [before], so a later sentence
        such as "Give 57 kg per acre" can lean on "Use urea." before it."""
        i = bisect_right(self.ends, before)
        if not i:
            return []
        last = self.ends[i - 1]
        return [key for _, end, key in self.by_end[bisect_left(self.ends, last) : i]]

    def last_before(self, first: int, start: int) -> Any:
        """The key whose words end last in text[first:start]."""
        i = bisect_right(self.ends, start)
        return self.by_end[i - 1][2] if i and self.by_end[i - 1][0] >= first else None


def _rounded(amount: int) -> set[int]:
    """The amount and the way people round it, so "about 55 kg" or "about 60 kg"
    for 57 kg is kept too."""
    return {amount, int(amount / 5 + 0.5) * 5, int(amount / 10 + 0.5) * 10}


def _kg_amounts_are_guided(reply: str, guidance: dict[str, Any]) -> bool:
    """True when every amount in kilograms is the guidance figure for the
    fertilizer, crop and unit it is said with, such as 57 kg of urea per acre
    for paddy. Anything that cannot be matched that way is refused: an amount
    per guntha, per plant or per litre, an amount with no unit, an amount for a
    crop the guidance does not cover, or one whose crop is unclear. The
    fertilizer and crop are looked for in the same sentence first, then in the
    sentences before it."""
    fertilizer = {
        crop: guide["fertilizer"] for crop, guide in guidance.items() if "fertilizer" in guide
    }
    ratios = list(_RATIO.finditer(reply))
    # A whole N:P2O5:K2O dose is checked on its own, so its last number is not
    # read again as an amount on its own.
    blanked = _RATIO.sub(lambda m: " " * len(m.group(0)), reply)
    amounts = list(_KG.finditer(blanked))
    if not ratios and not amounts:
        return True
    if len(amounts) > _MAX_KG_AMOUNTS:
        return False
    ends = [0, *(m.end() for m in _SENTENCE_END.finditer(reply)), len(reply)]
    products = _Places({i: pattern for i, (pattern, _, _) in enumerate(_FERTILIZERS)}, reply)
    crop_words = _Places({**_CROP_WORDS, None: _OTHER_CROPS}, reply)
    units = _Places({"acre": _ACRE, "hectare": _HECTARE, None: _OTHER_UNIT}, reply)

    def sentence(start: int, end: int) -> tuple[int, int]:
        return ends[bisect_right(ends, start) - 1], ends[bisect_left(ends, end)]

    def unit(first: int, last: int, start: int, end: int) -> str | None:
        """"acre" or "hectare" when that is what the amount is per. The first
        measure after the amount counts, as in "57 kg urea and 35 kg DAP per
        acre", or else the one before it, as in "प्रति एकड़ 57 किलो"."""
        i = bisect_left(units.starts, end)
        if i < len(units.starts) and units.starts[i] < last:
            return units.by_start[i][2]
        return units.last_before(first, start)

    def crops_for(first: int, last: int, start: int, end: int) -> list[str] | None:
        named = crop_words.nearest(first, last, start, end) or crop_words.named_before(first)
        if not named:
            # Unclear which crop: fine only when the guidance has one.
            return list(fertilizer) if len(fertilizer) == 1 else None
        if any(crop not in fertilizer for crop in named):
            return None
        return named

    for ratio in ratios:
        first, last = sentence(ratio.start(), ratio.end())
        crops = crops_for(first, last, ratio.start(), ratio.end())
        if crops is None or unit(first, last, ratio.start(), ratio.end()) != "hectare":
            return False
        said = [int(n) for n in ratio.groups()]
        if not any(fertilizer[crop]["n_p2o5_k2o_kg_per_hectare"] == said for crop in crops):
            return False
    for match in amounts:
        start, end = match.start(), match.end()
        first, last = sentence(start, end)
        named = products.nearest(first, last, start, end) or products.named_before(first)
        crops = crops_for(first, last, start, end)
        per = unit(first, last, start, end)
        if not named or crops is None or per is None:
            return False
        allowed = set()
        for crop in crops:
            for i in named:
                _, acre_key, hectare_index = _FERTILIZERS[i]
                if per == "hectare" and hectare_index is not None:
                    allowed |= _rounded(
                        fertilizer[crop]["n_p2o5_k2o_kg_per_hectare"][hectare_index]
                    )
                elif per == "acre" and acre_key:
                    allowed |= _rounded(fertilizer[crop][acre_key])
        if int(match.group(1).replace(",", "")) not in allowed:
            return False
    return True


# An amount of medicine in the app's draft languages. "Millimetre" starts
# differently in each, so rain is not caught.
_DRAFT_DOSE = re.compile(
    r"\d[\d.]*\s*(?:ml\b|g\b|gm\b|मिल[िी](?!मी)|मि\.?ली|लिटर|लीटर|ग्र[ाॅ]म|মিলি(?!মি)|লিটার|গ্রাম"
    r"|మి\.?\s*లీ|మిల్లీ(?!మీ)|లీటర|గ్రా|ମିଲି(?!ମି)|ମି\.?\s*ଲି|ଲିଟର|ଗ୍ରାମ)",
    re.IGNORECASE,
)


def is_grounded(reply: str, facts: dict[str, Any], language: str = "en") -> bool:
    """False when [reply] has a rupee amount the facts do not, or a dose.

    The words around a number are only known well for English and Hindi, so in
    any other language every number has to be in the facts."""
    # Any amount in kilograms must be the one the guidance gives for that
    # fertilizer and crop, so the model can quote "57 kg of urea per acre" for
    # paddy but not make one up.
    if len(reply) > _MAX_REPLY_CHARS:
        return False
    if not _kg_amounts_are_guided(reply, facts.get("guidance") or {}):
        return False
    # Every other dose, such as ml of a spray, is made up.
    for match in _DOSE.finditer(reply):
        if not _KG.match(match.group(0)):
            return False
    strict = language not in _RULE_LANGUAGES
    if strict and _DRAFT_DOSE.search(reply):
        return False
    # A fertilizer amount in the guidance is never a price, so "Urea costs ₹111
    # a bag" is not let through by 111 kg of urea for wheat.
    priced = {k: v for k, v in facts.items() if k != "guidance"}
    known = {
        int(n.replace(",", "").split(".")[0])
        for n in re.findall(_NUMBER, json.dumps(priced, ensure_ascii=False))
    }
    for match in _RUPEES.finditer(reply):
        digits = (match.group(1) or match.group(2)).replace(",", "")
        # int() also reads Hindi digits.
        if digits and int(digits) not in known:
            return False
    if strict:
        allowed = {float(n) for n in re.findall(r"\d+", KISAN_CALL_CENTRE)}
        # Counting, as in "the next 3 days".
        allowed |= set(range(8))
        # Without ensure_ascii=False, Hindi text turns into \u escapes full of
        # digits, and a number such as 930 (from \u0930) would be let through.
        for n in re.findall(_NUMBER, json.dumps(facts, ensure_ascii=False)):
            exact = float(n.replace(",", ""))
            allowed |= {exact, float(int(exact)), float(round(exact))}
        for n in re.findall(_NUMBER, reply):
            if float(n.replace(",", "")) not in allowed:
                return False
    return True


def _rupees(amount: float) -> str:
    # Halves round up, as in the app, so both say the same rupee.
    return f"₹{round_half_up(amount):,}"


def _name(names: dict[str, str], language: str) -> str:
    return (names.get("hindi") if language == "hi" else None) or names.get("english") or ""


def _market_sentence(market: CropMarket, language: str) -> str:
    crop = _CROP_NAMES[market.crop][language]
    price, mandi = _rupees(market.history[-1]), _name(market.referenceMandi.names, language)
    text = (
        f"{mandi} मंडी में {crop} का भाव {price} प्रति क्विंटल है।"
        if language == "hi"
        else f"{crop} is {price} per quintal at {mandi} mandi."
    )
    ranked = rank_by_net_price(market.quotes)
    if ranked:
        best = ranked[0]
        place, net, km = (
            _name(best.mandi.names, language),
            _rupees(best.net_price),
            best.mandi.distanceKm,
        )
        text += (
            f" ढुलाई, भंडारण और मंडी शुल्क निकालकर सबसे ज़्यादा {place} मंडी में मिलेगा:"
            f" {net} प्रति क्विंटल, {km} किमी दूर।"
            if language == "hi"
            else f" After transport, storage and fees you keep the most at {place}:"
            f" {net} per quintal, {km} km away."
        )
    if market.procurement and (
        not ranked or market.procurement.net_price > ranked[0].net_price
    ):
        text += " " + _procurement_sentence(market.procurement, language)
    return text


def _procurement_sentence(quote: MandiQuote, language: str) -> str:
    """The government's MSP purchase, for when it beats every mandi."""
    msp, net, km = _rupees(quote.price), _rupees(quote.net_price), quote.mandi.distanceKm
    if language == "hi":
        return (
            f"सरकारी खरीद केंद्र एमएसपी {msp} देता है, ढुलाई के बाद {net} प्रति क्विंटल बचेंगे,"
            f" {km} किमी दूर। पहले पंजीकरण कराना होता है और भुगतान में कुछ दिन लग सकते हैं।"
        )
    return (
        f"The government procurement centre pays the MSP of {msp}, so you keep {net}"
        f" per quintal after transport, {km} km away. You must register first, and"
        " payment can take a few days."
    )


_VERDICTS = {
    "rising": {
        "en": "The price has been rising this week, so you can wait a few days if you can store it safely.",
        "hi": "इस हफ़्ते भाव बढ़ रहा है, इसलिए सुरक्षित रख सकें तो कुछ दिन रुक सकते हैं।",
    },
    "steady": {
        "en": "The price is steady this week, so this is a good time to sell.",
        "hi": "इस हफ़्ते भाव स्थिर है, इसलिए अभी बेचना ठीक है।",
    },
    "falling": {
        "en": "The price is falling, so it is better to sell now.",
        "hi": "भाव गिर रहा है, इसलिए अभी बेचना बेहतर है।",
    },
}
_FIXED = {
    "named_disease": {
        "en": "Ask your nearest KVK which medicine to use and how much, before you spray. Or call the "
        f"Kisan Call Centre free on {KISAN_CALL_CENTRE}. Spray only in the evening or early morning, "
        "and not before rain.",
        "hi": "छिड़काव से पहले नज़दीकी KVK से पूछें कि कौन सी दवा और कितनी डालनी है। "
        f"या किसान कॉल सेंटर पर मुफ़्त फ़ोन करें: {KISAN_CALL_CENTRE}। "
        "छिड़काव शाम को या सुबह जल्दी करें, बारिश से पहले नहीं।",
    },
    "disease": {
        "en": "Take a clear photo of the sick leaf in Crop Doctor. Do not spray until your nearest "
        f"KVK confirms the problem. You can also call the Kisan Call Centre free on {KISAN_CALL_CENTRE}.",
        "hi": "फसल डॉक्टर में बीमार पत्ते की साफ़ फ़ोटो लें। जब तक नज़दीकी KVK पुष्टि न करे, छिड़काव न करें। "
        f"किसान कॉल सेंटर पर मुफ़्त फ़ोन भी कर सकते हैं: {KISAN_CALL_CENTRE}।",
    },
    "no_prices": {
        "en": "I do not have today's prices for that right now. Please ask again in a while.",
        "hi": "अभी मेरे पास इसका आज का भाव नहीं है। कृपया थोड़ी देर बाद पूछें।",
    },
    "no_weather": {
        "en": "I could not get the weather just now. Please ask again in a while.",
        "hi": "अभी मौसम की जानकारी नहीं मिल पाई। कृपया थोड़ी देर बाद पूछें।",
    },
    "rain": {
        "en": " Put off spraying and keep your harvest covered.",
        "hi": " छिड़काव टाल दें और कटी फसल ढककर रखें।",
    },
    "help": {
        "en": "I can help with mandi prices, when to sell, the weather, your soil, government schemes "
        "and crop problems. Try asking: what is the price of paddy today?",
        "hi": "मैं मंडी भाव, कब बेचें, मौसम, मिट्टी, सरकारी योजनाओं और फसल की बीमारी में मदद कर सकता हूं। "
        "पूछकर देखें: आज धान का भाव क्या है?",
    },
}
_TEXTURES = {"sandy": "बलुई", "loam": "दोमट", "clay": "चिकनी"}


def _weather_sentence(facts: Facts, language: str) -> str:
    daily = (facts.weather or {}).get("daily") or {}
    highs = [h for h in (daily.get("temperature_2m_max") or [])[:_RAIN_DAYS] if h is not None]
    rain = _rain_mm(facts.weather)
    if not highs or rain is None:
        return _FIXED["no_weather"][language]
    place, high = _name(facts.district.names, language), round(max(highs))
    text = (
        f"{place} में अगले तीन दिन तापमान {high}°C तक रहेगा और लगभग {rain:g} मिमी बारिश हो सकती है।"
        if language == "hi"
        else f"In {place} the next three days reach {high}°C, with about {rain:g} mm of rain."
    )
    return text + (_FIXED["rain"][language] if rain >= _RAIN_MATTERS_MM else "")


def rule_answer(question: str, intent: str | None, facts: Facts, language: str) -> str:
    """The facts in fixed sentences, for when no model answer can be used."""
    if intent == "disease":
        # A farmer who comes from Crop Doctor already has the name, and must
        # not be sent back there.
        named = _count(_normalise(question), _NAMED_DISEASES)
        return _FIXED["named_disease" if named else "disease"][language]
    if intent in ("price", "sell"):
        if not facts.markets:
            return _FIXED["no_prices"][language]
        sentences = []
        for market in facts.markets:
            verdict = sell_verdict(market.history)
            if intent == "sell" and verdict and len(facts.markets) == 1:
                sentences.append(_VERDICTS[verdict.reason][language])
            sentences.append(_market_sentence(market, language))
        rain = _rain_mm(facts.weather)
        if intent == "sell" and rain is not None and rain >= _RAIN_MATTERS_MM:
            sentences.append(_weather_sentence(facts, language))
        return " ".join(sentences)
    if intent == "weather":
        return _weather_sentence(facts, language)
    if intent == "soil" and facts.soil:
        place, ph, texture = (
            _name(facts.district.names, language),
            facts.soil.get("ph"),
            str(facts.soil.get("texture")),
        )
        advice = facts.crops
        names = ", ".join(CROP_NAMES[m.crop][language] for m in advice.matches)
        season = SEASON_NAMES[advice.season][language]
        wait = advice.forecast is not None and advice.forecast.heavyRainSoon
        if language == "hi":
            return (
                f"{place} की मिट्टी आमतौर पर {_TEXTURES.get(texture, texture)} है और उसका pH {ph} है। "
                + (
                    f"{season} के मौसम में इसके लिए सही फसलें: {names}। "
                    if names
                    else "सही फसलें मिट्टी और फसल सलाहकार में देखें। "
                )
                + ("अगले तीन दिन भारी बारिश हो सकती है, इसलिए अभी बुवाई न करें। " if wait else "")
                + "बोने से पहले KVK में मिट्टी की जांच करा लें।"
            )
        return (
            f"Soil in {place} is mostly {texture} with a pH of {ph}. "
            + (
                f"Crops that suit it this {season} season: {names}. "
                if names
                else "Open Soil Advisor for the crops that suit it. "
            )
            + ("Heavy rain is likely in the next three days, so wait before sowing. " if wait else "")
            + "Get your own soil tested at your KVK before you sow."
        )
    if intent == "schemes" and facts.schemes:
        names = ", ".join(str(s["name"]) for s in facts.schemes)
        if language == "hi":
            return (
                f"इन योजनाओं के बारे में देखें: {names}। आप किसके पात्र हैं, यह सरकारी योजनाएं में देखें "
                "और नज़दीकी कॉमन सर्विस सेंटर पर पुष्टि करें।"
            )
        return (
            f"Schemes to look at: {names}. Open Govt Schemes to see which ones fit you, and confirm "
            "at your nearest Common Service Centre."
        )
    return _FIXED["help"][language]


async def answer(
    question: str, *, language: str, district: District, db: Database | None
) -> AgentReply:
    """Answer [question] in [language], one of _LANGUAGES."""
    intent = detect_intent(question)
    crops = detect_crops(question)
    facts = await _gather_facts(question, intent, crops, district, db)
    prompt_facts = facts_for_prompt(facts)
    verdict_crop = (
        facts.markets[0].crop
        if intent in ("price", "sell") and len(crops) == 1 and facts.markets
        else None
    )

    try:
        reply = await generate_reply(
            question,
            system_prompt=_SYSTEM_PROMPT.format(
                language=_LANGUAGES[language],
                helpline=KISAN_CALL_CENTRE,
                facts=json.dumps(prompt_facts, ensure_ascii=False),
            ),
        )
        if is_grounded(reply.text, prompt_facts, language):
            return AgentReply(reply.text, language, reply.provider, verdict_crop)
        logger.warning("agent: dropped a %s answer that was not in the facts", reply.provider)
    except LLMUnavailableError:
        pass
    if language not in _RULE_LANGUAGES:
        language = "en"
    return AgentReply(
        rule_answer(question, intent, facts, language), language, "rules", verdict_crop
    )
