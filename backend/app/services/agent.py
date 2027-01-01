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
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.db import Database
from app.districts import District
from app.scheme_catalogue import schemes_for
from app.services.crops import CROP_NAMES, SEASON_NAMES, CropAdvice, advise_crops
from app.services.llm import LLMUnavailableError, generate_reply
from app.services.market import (
    PLACES_OR,
    Crop,
    CropMarket,
    SupportPrice,
    Verdict,
    is_current,
    load_market,
    rank_by_net_price,
    sell_verdict,
    national_msp,
    support_price,
)
from app.services.soil import soil_for
from app.services.weather import fetch_open_meteo

logger = logging.getLogger(__name__)

# The Government of India's free helpline for farmers.
KISAN_CALL_CENTRE = "1800-180-1551"

_RAIN_DAYS = 3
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
        "ରୋଗ", "ପୋକ", "କୀଟ", "ଦାଗ", "ହଳଦିଆ", "ପତ୍ର", "ଔଷଧ", "রোগ", "পোকা", "తెగులు", "పురుగు", "फवारणी",
    ),
    "sell": (
        "sell", "selling", "wait", "hold", "store", "bechna", "bechu", "bechun", "beche",
        "bech", "becho", "बेच", "बिक्री", "रुक", "रोक",
        "ବିକ୍ରି", "ବିକ୍ରୟ", "ବିକି", "ବିକନ୍ତୁ", "ବିକୁ", "বিক্রি", "అమ్మ", "विकू", "विक्री",
    ),
    "price": (
        "price", "prices", "rate", "rates", "mandi", "market", "bhav", "bhaav", "daam", "dam",
        "kimat", "भाव", "कीमत", "दाम", "रेट", "मंडी", "मण्डी", "ଦାମ", "ଦର କେତେ", "ମଣ୍ଡି", "দাম", "ధర", "किंमत",
    ),
    "weather": (
        "weather", "rain", "rains", "raining", "temperature", "forecast", "hot", "cold",
        "mausam", "barish", "baarish", "मौसम", "बारिश", "वर्षा", "तापमान", "गर्मी", "ठंड",
        "ବର୍ଷା", "ପାଗ", "ତାପମାତ୍ରା", "বৃষ্টি", "আবহাওয়া", "వర్షం", "వాతావరణ", "पाऊस", "हवामान",
    ),
    "schemes": (
        "scheme", "schemes", "subsidy", "loan", "insurance", "government", "kisan credit",
        "yojana", "bima", "karz", "sarkari", "योजना", "सब्सिडी", "लोन", "कर्ज", "बीमा", "सरकार",
        "ଯୋଜନା", "ସବସିଡି", "ଋଣ", "ବୀମା", "ସରକାର",
    ),
    "soil": (
        "soil", "fertiliser", "fertilizer", "grow", "sow", "sowing", "plant", "mitti", "khad",
        "मिट्टी", "मिटटी", "खाद", "उर्वरक", "बुवाई", "बोना", "उगा",
        "ମାଟି", "ବୁଣି", "ଲଗାଇ", "କେଉଁ ଫସଲ", "କି ଫସଲ",
    ),
}

_NAMED_DISEASES = ("blast", "blight", "brown spot", "ब्लास्ट", "झुलसा", "भूरा धब्बा", "भूरे धब्बे")

_CROPS: dict[Crop, tuple[str, ...]] = {
    Crop.paddy: ("paddy", "rice", "dhan", "dhaan", "chawal", "धान", "चावल", "ଧାନ", "ধান", "వరి", "भात"),
    Crop.wheat: ("wheat", "gehu", "gehun", "गेहूं", "गेहू", "ଗହମ", "গম", "గోధుమ", "गहू"),
    Crop.maize: ("maize", "corn", "makka", "makai", "मक्का", "मकई", "ମକା", "ভুট্টা", "మొక్కజొన్న", "मका"),
    Crop.tomato: (
        "tomato", "tomatoes", "tamatar", "tamater", "टमाटर", "ଟମାଟ", "ବିଲାତି ବାଇଗଣ", "টমেটো", "টম্যাটো",
        "టమాట", "టమోటా", "टोमॅटो",
    ),
    # Bengali has two ways to type the third letter of its word.
    Crop.onion: (
        "onion", "onions", "pyaz", "pyaaz", "pyaj", "pyaaj", "piyaz", "प्याज", "ପିଆଜ", "পেঁয়াজ",
        "পেঁ\u09dfাজ", "ఉల్లి", "कांदा", "कांद्या",
    ),
}
_CROP_NAMES = {
    Crop.paddy: {"en": "Paddy", "hi": "धान", "or": "ଧାନ"},
    Crop.wheat: {"en": "Wheat", "hi": "गेहूं", "or": "ଗହମ"},
    Crop.maize: {"en": "Maize", "hi": "मक्का", "or": "ମକା"},
    Crop.tomato: {"en": "Tomato", "hi": "टमाटर", "or": "ଟମାଟ"},
    Crop.onion: {"en": "Onion", "hi": "प्याज", "or": "ପିଆଜ"},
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
_RULE_LANGUAGES = ("en", "hi", "or")
# The languages whose words for money and medicine is_grounded knows well.
_WELL_KNOWN_LANGUAGES = ("en", "hi")


_SYSTEM_PROMPT = """\
You are BhoomiIQ, a farming assistant for small farmers in India. Your answer is
read aloud, so use 2 to 4 short, simple sentences. No lists, no markdown, no emoji.

Reply in {language}.

Use ONLY the facts below. Rules:
- Never state a price, distance, date, weather value or scheme benefit that is
  not in the facts. Do not do sums with them. If the facts do not answer the
  question, say you do not have that information.
- Advice to sell or hold must match "verdict" in the facts, with its reason.
  The verdict is about the price at "at_mandi". "best_mandis" is ranked by what
  is left after transport: for a farmer who sells now, name the first one.
- "government_paddy_rate" is what the government pays registered farmers in
  Odisha for common paddy. When it is there, tell the farmer not to sell paddy
  for less, and to ask their PACS about registration and their selling date.
- "central_paddy_msp" is the central government's MSP for common paddy. Call it
  the MSP. Never say that the state is buying now or that it pays a bonus: tell
  the farmer to ask the nearest procurement centre about both, and to do so
  before selling if "mandi_pays_less" is true. Always say the amount with this.
- A price is only for the mandi it is from. Name "at_mandi" with its price, and
  write mandi names as they are in the facts. "best_mandis" can be far away: say
  how many km, and never call one the nearest.
- If "price_date" is before "today", say which day the price is from. Never call
  it today's price.
- When asked what to grow, name only crops from "suggested_crops", and tell the
  farmer to get their soil tested at the KVK before sowing.
- Never name a pesticide or a dose. For a sick crop, tell the farmer to ask the
  nearest KVK or the Kisan Call Centre ({helpline}) before spraying. If they do
  not know the disease yet, tell them to photograph the leaf in Crop Doctor first.
- If rain is coming, say so when it matters for spraying, harvest or drying.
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
    # The government's paddy rate, when the question is about it.
    support: SupportPrice | None = None
    # The central MSP for paddy, in states whose own rate is not known.
    msp: int | None = None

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
    if re.search(r"[\u0b00-\u0b7f]", text):
        return "or"
    return "hi" if re.search(r"[ऀ-ॿ]", text) else "en"


async def _gather_facts(
    question: str,
    intent: str | None,
    crops: list[Crop],
    district: District,
    db: Database | None,
    seconds: float | None = None,
) -> Facts:
    """Read what the question needs. A source that fails, or takes longer than
    [seconds], is left out, so a weather outage does not stop a price answer."""

    async def attempt(name: str, work: Any) -> Any:
        try:
            return await asyncio.wait_for(work, seconds)
        except Exception as exc:
            logger.warning("agent: no %s: %s", name, type(exc).__name__)
            return None

    async def nothing() -> None:
        return None

    wants_market = intent in (None, "price", "sell")
    market_jobs = [
        attempt(f"{crop.value} prices", load_market(db, crop, district))
        for crop in (crops or list(Crop))
        if db is not None and wants_market
    ]
    weather_job = (
        attempt("weather", fetch_open_meteo(district.latitude, district.longitude))
        if district.located
        else nothing()
    )
    # SoilGrids is slow, so it is asked only when the question is about soil.
    soil_job = (
        attempt("soil", soil_for(db, district, fetch=intent == "soil"))
        if db is not None and intent in (None, "soil")
        else nothing()
    )
    weather, soil, *markets = await asyncio.gather(weather_job, soil_job, *market_jobs)
    return Facts(
        district=district,
        # An old price is worse than none: a farmer would take it as today's.
        markets=[m for m in markets if m and is_current(m, date.today())],
        weather=weather,
        soil=soil,
        # A state's own schemes are only for the people who live there.
        schemes=schemes_for(district.state) if intent in (None, "schemes") else [],
        support=support_price(Crop.paddy, date.today(), district.state)
        if wants_market and (not crops or Crop.paddy in crops)
        else None,
        msp=national_msp(Crop.paddy, date.today(), district.state)
        if wants_market and Crop.paddy in crops
        else None,
    )


def _rain_mm(weather: dict[str, Any] | None) -> float | None:
    """Rain expected today and the next two days, or None when not known."""
    days = ((weather or {}).get("daily") or {}).get("precipitation_sum") or []
    known = [d for d in days[:_RAIN_DAYS] if d is not None]
    return round(sum(known), 1) if known else None


def _below_msp(facts: Facts) -> bool:
    paddy = next((m for m in facts.markets if m.crop is Crop.paddy), None)
    return bool(facts.msp and paddy and paddy.history[-1] < facts.msp)


def _verdict(market: CropMarket, facts: Facts) -> Verdict | None:
    """The sell advice, or None for paddy while the government is buying or when
    the mandi pays less than the MSP: the government's rate decides then, not
    how the mandi price compares with last month."""
    if market.crop is Crop.paddy and (facts.support or _below_msp(facts)):
        return None
    return sell_verdict(market.history, market.historyDays)


def facts_for_prompt(facts: Facts) -> dict[str, Any]:
    result: dict[str, Any] = {
        "today": date.today().isoformat(),
        "district": facts.district.names["english"],
        "state": facts.district.state,
    }
    if facts.support:
        result["government_paddy_rate"] = {
            "rupees_per_quintal": facts.support.rate,
            "of_which_msp": facts.support.msp,
            "buying_until": facts.support.ends.isoformat(),
        }
    if facts.msp:
        result["central_paddy_msp"] = {
            "rupees_per_quintal": facts.msp,
            "state_bonus": "not known",
            "state_buying_now": "not known",
            "mandi_pays_less": _below_msp(facts),
        }
    if facts.markets:
        result["markets"] = []
        for market in facts.markets:
            verdict = _verdict(market, facts)
            result["markets"].append(
                {
                    "crop": market.crop.value,
                    "price_rupees_per_quintal": market.history[-1],
                    "price_date": market.asOf.isoformat(),
                    "at_mandi": market.referenceMandi.names,
                    "verdict": verdict.model_dump() if verdict else None,
                    "best_mandis": [
                        {
                            "mandi": q.mandi.names,
                            "price": q.price,
                            "distance_km": q.mandi.distanceKm,
                            "left_after_transport": round(q.net_price),
                        }
                        for q in rank_by_net_price(market.quotes)[:3]
                    ],
                }
            )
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
            ][:_RAIN_DAYS],
        }
    if facts.soil:
        result["soil"] = {
            k: facts.soil.get(k)
            for k in ("ph", "organic_carbon_percent", "texture")
        }
    if advice := facts.crops:
        result["suggested_crops"] = {
            "season": SEASON_NAMES[advice.season]["en"],
            "best_first": [m.crop.value for m in advice.matches],
            "wait_to_sow_because_of_heavy_rain": bool(
                advice.forecast and advice.forecast.heavyRainSoon
            ),
        }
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
    if _DOSE.search(reply):
        return False
    strict = language not in _WELL_KNOWN_LANGUAGES
    if strict and _DRAFT_DOSE.search(reply):
        return False
    known = {
        int(n.replace(",", "").split(".")[0])
        for n in re.findall(_NUMBER, json.dumps(facts, ensure_ascii=False))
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
        for n in re.findall(_NUMBER, json.dumps(facts)):
            exact = float(n.replace(",", ""))
            allowed |= {exact, float(int(exact)), float(round(exact))}
        for n in re.findall(_NUMBER, reply):
            if float(n.replace(",", "")) not in allowed:
                return False
    return True


# The facts rank mandis by what is left after transport, so this is made up.
_NEAREST_MANDI = re.compile(
    r"(?:nearest|closest|best nearby) (?:mandi|market)|(?:निकटतम|नज़दीकी|नजदीकी) मंडी", re.IGNORECASE
)


def _says(reply: str, amount: int) -> bool:
    """Whether [reply] has the number [amount], in any digits."""
    return any(int(n.replace(",", "")) == amount for n in re.findall(r"\d[\d,]*", reply))


def _rupees(amount: float) -> str:
    return f"₹{round(amount):,}"


def _name(names: dict[str, str], language: str) -> str:
    key = {"hi": "hindi", "or": "odia"}.get(language, "english")
    english = names.get("english") or ""
    if language == "or":
        return PLACES_OR.get(english, english)
    return names.get(key) or english


_MONTHS_HI = (
    "जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून",
    "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर",
)


_MONTHS = {
    "en": (
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ),
    "hi": _MONTHS_HI,
    "or": (
        "ଜାନୁଆରୀ", "ଫେବୃଆରୀ", "ମାର୍ଚ୍ଚ", "ଅପ୍ରେଲ", "ମଇ", "ଜୁନ",
        "ଜୁଲାଇ", "ଅଗଷ୍ଟ", "ସେପ୍ଟେମ୍ବର", "ଅକ୍ଟୋବର", "ନଭେମ୍ବର", "ଡିସେମ୍ବର",
    ),
    "bn": (
        "জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন",
        "জুলাই", "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর", "ডিসেম্বর",
    ),
    "te": (
        "జనవరి", "ఫిబ్రవరి", "మార్చి", "ఏప్రిల్", "మే", "జూన్",
        "జూలై", "ఆగస్టు", "సెప్టెంబర్", "అక్టోబర్", "నవంబర్", "డిసెంబర్",
    ),
    "mr": (
        "जानेवारी", "फेब्रुवारी", "मार्च", "एप्रिल", "मे", "जून",
        "जुलै", "ऑगस्ट", "सप्टेंबर", "ऑक्टोबर", "नोव्हेंबर", "डिसेंबर",
    ),
}

_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def _spoken_dates(text: str, language: str) -> str:
    """[text] with dates like 2026-12-28 written as "28 December", which the
    phone can read out. Models copy the facts' dates as they are."""
    months = _MONTHS.get(language, _MONTHS["en"])

    def spoken(match: re.Match[str]) -> str:
        try:
            day = date(*map(int, match.groups()))
        except ValueError:
            return match.group(0)
        return f"{day.day} {months[day.month - 1]}"

    return _ISO_DATE.sub(spoken, text)


def _market_sentence(market: CropMarket, language: str, *, advised_to_wait: bool = False) -> str:
    """The price and the mandi that leaves the most. After advice to wait, that
    mandi is for a farmer who cannot."""
    crop = _CROP_NAMES[market.crop][language]
    price, mandi = _rupees(market.history[-1]), _name(market.referenceMandi.names, language)
    if market.asOf < date.today():
        day = f"{market.asOf.day} {_MONTHS[language][market.asOf.month - 1]}"
        text = {
            "en": f"{crop} was {price} per quintal at {mandi} mandi on {day}.",
            "hi": f"{day} को {mandi} मंडी में {crop} का भाव {price} प्रति क्विंटल था।",
            "or": f"{day} ରେ {mandi} ମଣ୍ଡିରେ {crop}ର ଦାମ କ୍ୱିଣ୍ଟାଲ ପ୍ରତି {price} ଥିଲା।",
        }[language]
    else:
        text = {
            "en": f"{crop} is {price} per quintal at {mandi} mandi.",
            "hi": f"{mandi} मंडी में {crop} का भाव {price} प्रति क्विंटल है।",
            "or": f"{mandi} ମଣ୍ଡିରେ {crop}ର ଦାମ କ୍ୱିଣ୍ଟାଲ ପ୍ରତି {price} ଅଛି।",
        }[language]
    ranked = rank_by_net_price(market.quotes)
    if not ranked:
        return text
    best = ranked[0]
    place, net, km = _name(best.mandi.names, language), _rupees(best.net_price), best.mandi.distanceKm
    if advised_to_wait:
        return text + {
            "en": f" If you need to sell now, you keep the most at {place} after transport: {net} per quintal, {km} km away.",
            "hi": f" अगर अभी बेचना हो, तो ढुलाई का खर्च निकालकर सबसे ज़्यादा {place} मंडी में मिलेगा: {net} प्रति क्विंटल, {km} किमी दूर।",
            "or": f" ଯଦି ଏବେ ବିକିବାକୁ ପଡ଼େ, ପରିବହନ ଖର୍ଚ୍ଚ ବାଦ ଦେଇ ସବୁଠାରୁ ଅଧିକ {place} ମଣ୍ଡିରେ ମିଳିବ: କ୍ୱିଣ୍ଟାଲ ପ୍ରତି {net}, {km} କିମି ଦୂରରେ।",
        }[language]
    return text + {
        "en": f" After transport you keep the most at {place}: {net} per quintal, {km} km away.",
        "hi": f" ढुलाई का खर्च निकालकर सबसे ज़्यादा {place} मंडी में मिलेगा: {net} प्रति क्विंटल, {km} किमी दूर।",
        "or": f" ପରିବହନ ଖର୍ଚ୍ଚ ବାଦ ଦେଇ ସବୁଠାରୁ ଅଧିକ {place} ମଣ୍ଡିରେ ମିଳିବ: କ୍ୱିଣ୍ଟାଲ ପ୍ରତି {net}, {km} କିମି ଦୂରରେ।",
    }[language]


def _support_sentence(support: SupportPrice, language: str) -> str:
    rate, end = _rupees(support.rate), support.ends
    if language == "hi":
        return (
            f"ओडिशा में सरकार साधारण धान {rate} प्रति क्विंटल पर खरीदती है, जिसमें MSP और राज्य की सहायता दोनों हैं। "
            f"खरीद {end.day} {_MONTHS_HI[end.month - 1]} तक है और पंजीकृत किसानों के लिए है। इससे कम में न बेचें। "
            "पंजीकरण और बेचने की तारीख अपने PACS में पूछें।"
        )
    if language == "or":
        return (
            f"ଓଡ଼ିଶାରେ ସରକାର ସାଧାରଣ ଧାନ କ୍ୱିଣ୍ଟାଲ ପ୍ରତି {rate} ରେ କିଣନ୍ତି। ଏଥିରେ MSP ଏବଂ ରାଜ୍ୟ ସହାୟତା ଦୁଇଟି ଯାକ ଅଛି। "
            f"ପଞ୍ଜୀକୃତ ଚାଷୀଙ୍କଠାରୁ {end.day} {_MONTHS['or'][end.month - 1]} ପର୍ଯ୍ୟନ୍ତ କିଣାଯିବ। ଏହାଠାରୁ କମରେ ବିକନ୍ତୁ ନାହିଁ। "
            "ପଞ୍ଜୀକରଣ ଏବଂ ବିକିବା ତାରିଖ ବିଷୟରେ ଆପଣଙ୍କ PACS ରେ ପଚାରନ୍ତୁ।"
        )
    return (
        f"The government in Odisha buys common paddy at {rate} per quintal, which is the MSP and the state's "
        f"assistance together. It buys from registered farmers until {end.day} {end:%B}. Do not sell for less. "
        "Ask your PACS about registration and your selling date."
    )


def _msp_sentence(facts: Facts, language: str) -> str:
    rate = _rupees(facts.msp)
    text = {
        "en": f"The central government's support price (MSP) for common paddy is {rate} per quintal this season. "
        "Your state may add a bonus. Ask the nearest procurement centre about that and whether it is buying now.",
        "hi": f"इस सीज़न साधारण धान का केंद्र सरकार का समर्थन मूल्य (MSP) {rate} प्रति क्विंटल है। "
        "आपका राज्य इस पर बोनस दे सकता है। बोनस और अभी खरीद चल रही है या नहीं, यह नज़दीकी खरीद केंद्र में पूछें।",
        "or": f"ଏହି ଋତୁରେ ସାଧାରଣ ଧାନର କେନ୍ଦ୍ର ସରକାରଙ୍କ ସହାୟକ ମୂଲ୍ୟ (MSP) କ୍ୱିଣ୍ଟାଲ ପ୍ରତି {rate}। "
        "ଆପଣଙ୍କ ରାଜ୍ୟ ଏହା ଉପରେ ବୋନସ୍ ଦେଇପାରେ। ବୋନସ୍ ଏବଂ ଏବେ କିଣାଯାଉଛି କି ନାହିଁ, ନିକଟସ୍ଥ କ୍ରୟ କେନ୍ଦ୍ରରେ ପଚାରନ୍ତୁ।",
    }[language]
    if not _below_msp(facts):
        return text
    return text + {
        "en": " The mandi pays less than the MSP, so ask there before you sell.",
        "hi": " मंडी का भाव MSP से कम है, इसलिए बेचने से पहले वहां ज़रूर पूछें।",
        "or": " ମଣ୍ଡି ଦାମ MSP ଠାରୁ କମ ଅଛି, ତେଣୁ ବିକିବା ପୂର୍ବରୁ ସେଠାରେ ପଚାରନ୍ତୁ।",
    }[language]


_VERDICTS = {
    "low": {
        "en": "The price at {mandi} is well below its usual level there, and such dips often recover "
        "within a week, so you can wait a few days if your crop will keep.",
        "hi": "{mandi} में भाव वहां के सामान्य भाव से काफ़ी कम है, और ऐसी गिरावट अक्सर हफ़्ते भर में सुधर जाती है, "
        "इसलिए फसल ख़राब न हो तो कुछ दिन रुक सकते हैं।",
        "or": "{mandi} ରେ ଦାମ ସେଠାକାର ସାଧାରଣ ଦାମଠାରୁ ବହୁତ କମ ଅଛି। ଏପରି ଦାମ ଅନେକ ସମୟରେ ସପ୍ତାହକ ଭିତରେ ସୁଧୁରିଯାଏ, "
        "ତେଣୁ ଫସଲ ନଷ୍ଟ ନ ହେଲେ କିଛି ଦିନ ଅପେକ୍ଷା କରିପାରିବେ।",
    },
    "normal": {
        "en": "The price is close to its usual level, and waiting is not likely to pay more, so this is a good time to sell.",
        "hi": "भाव अपने सामान्य स्तर के पास है और रुकने से ज़्यादा मिलने की संभावना कम है, इसलिए अभी बेचना ठीक है।",
        "or": "ଦାମ ସାଧାରଣ ସ୍ତର ପାଖରେ ଅଛି, ଅପେକ୍ଷା କଲେ ଅଧିକ ମିଳିବା ସମ୍ଭାବନା କମ, ତେଣୁ ଏବେ ବିକିବା ଠିକ୍।",
    },
    "high": {
        "en": "The price is well above its usual level, so this is a good time to sell before it settles back.",
        "hi": "भाव सामान्य से काफ़ी ऊपर है, इसलिए वापस गिरने से पहले अभी बेचना अच्छा है।",
        "or": "ଦାମ ସାଧାରଣ ଠାରୁ ବହୁତ ଅଧିକ ଅଛି, ତେଣୁ ଦାମ କମିବା ପୂର୍ବରୁ ଏବେ ବିକିବା ଭଲ।",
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
        "or": "ସ୍ପ୍ରେ କରିବା ପୂର୍ବରୁ ନିକଟସ୍ଥ KVK କୁ ପଚାରନ୍ତୁ, କେଉଁ ଔଷଧ ଏବଂ କେତେ ଦେବେ। "
        f"କିମ୍ବା କିଷାନ କଲ୍ ସେଣ୍ଟରକୁ ମାଗଣାରେ ଫୋନ୍ କରନ୍ତୁ: {KISAN_CALL_CENTRE}। "
        "ସନ୍ଧ୍ୟାରେ କିମ୍ବା ସକାଳୁ ସ୍ପ୍ରେ କରନ୍ତୁ, ବର୍ଷା ପୂର୍ବରୁ ନୁହେଁ।",
    },
    "disease": {
        "en": "Take a clear photo of the sick leaf in Crop Doctor. Do not spray until your nearest "
        f"KVK confirms the problem. You can also call the Kisan Call Centre free on {KISAN_CALL_CENTRE}.",
        "hi": "फसल डॉक्टर में बीमार पत्ते की साफ़ फ़ोटो लें। जब तक नज़दीकी KVK पुष्टि न करे, छिड़काव न करें। "
        f"किसान कॉल सेंटर पर मुफ़्त फ़ोन भी कर सकते हैं: {KISAN_CALL_CENTRE}।",
        "or": "ଫସଲ ଡାକ୍ତରରେ ରୋଗୀ ପତ୍ରର ସ୍ପଷ୍ଟ ଫଟୋ ନିଅନ୍ତୁ। ନିକଟସ୍ଥ KVK ନିଶ୍ଚିତ ନ କରିବା ପର୍ଯ୍ୟନ୍ତ ସ୍ପ୍ରେ କରନ୍ତୁ ନାହିଁ। "
        f"କିଷାନ କଲ୍ ସେଣ୍ଟରକୁ ମାଗଣାରେ ଫୋନ୍ ମଧ୍ୟ କରିପାରିବେ: {KISAN_CALL_CENTRE}।",
    },
    "no_prices": {
        "en": "I do not have today's prices for that right now. Please ask again in a while.",
        "hi": "अभी मेरे पास इसका आज का भाव नहीं है। कृपया थोड़ी देर बाद पूछें।",
        "or": "ଏବେ ମୋ ପାଖରେ ଏହାର ଆଜିର ଦାମ ନାହିଁ। ଦୟାକରି କିଛି ସମୟ ପରେ ପଚାରନ୍ତୁ।",
    },
    "no_weather": {
        "en": "I could not get the weather just now. Please ask again in a while.",
        "hi": "अभी मौसम की जानकारी नहीं मिल पाई। कृपया थोड़ी देर बाद पूछें।",
        "or": "ଏବେ ପାଣିପାଗ ସୂଚନା ମିଳିଲା ନାହିଁ। ଦୟାକରି କିଛି ସମୟ ପରେ ପଚାରନ୍ତୁ।",
    },
    "rain": {
        "en": " Put off spraying and keep your harvest covered.",
        "hi": " छिड़काव टाल दें और कटी फसल ढककर रखें।",
        "or": " ଏବେ ସ୍ପ୍ରେ କରନ୍ତୁ ନାହିଁ ଏବଂ କଟା ଫସଲ ଘୋଡ଼ାଇ ରଖନ୍ତୁ।",
    },
    "help": {
        "en": "I can help with mandi prices, when to sell, the weather, your soil, government schemes "
        "and crop problems. Try asking: what is the price of paddy today?",
        "hi": "मैं मंडी भाव, कब बेचें, मौसम, मिट्टी, सरकारी योजनाओं और फसल की बीमारी में मदद कर सकता हूं। "
        "पूछकर देखें: आज धान का भाव क्या है?",
        "or": "ମୁଁ ମଣ୍ଡି ଦାମ, କେବେ ବିକିବେ, ପାଣିପାଗ, ମାଟି, ସରକାରୀ ଯୋଜନା ଏବଂ ଫସଲ ରୋଗ ବିଷୟରେ ସାହାଯ୍ୟ କରିପାରିବି। "
        "ପଚାରି ଦେଖନ୍ତୁ: ଆଜି ଧାନର ଦାମ କେତେ?",
    },
}
_TEXTURES = {
    "hi": {"sandy": "बलुई", "loam": "दोमट", "clay": "चिकनी"},
    "or": {"sandy": "ବାଲିଆ", "loam": "ଦୋରସା", "clay": "ଚିକିଟା"},
}


def _weather_sentence(facts: Facts, language: str) -> str:
    daily = (facts.weather or {}).get("daily") or {}
    highs = [h for h in (daily.get("temperature_2m_max") or [])[:_RAIN_DAYS] if h is not None]
    rain = _rain_mm(facts.weather)
    if not highs or rain is None:
        return _FIXED["no_weather"][language]
    place, high = _name(facts.district.names, language), round(max(highs))
    text = {
        "en": f"In {place} the next three days reach {high}°C, with about {rain:g} mm of rain.",
        "hi": f"{place} में अगले तीन दिन तापमान {high}°C तक रहेगा और लगभग {rain:g} मिमी बारिश हो सकती है।",
        "or": f"{place}ରେ ଆସନ୍ତା ତିନି ଦିନ ତାପମାତ୍ରା {high}°C ପର୍ଯ୍ୟନ୍ତ ରହିବ ଏବଂ ପାଖାପାଖି {rain:g} ମିମି ବର୍ଷା ହୋଇପାରେ।",
    }[language]
    return text + (_FIXED["rain"][language] if rain >= _RAIN_MATTERS_MM else "")


def rule_answer(question: str, intent: str | None, facts: Facts, language: str) -> str:
    """The facts in fixed sentences, for when no model answer can be used."""
    if intent == "disease":
        # A farmer who comes from Crop Doctor already has the name, and must
        # not be sent back there.
        named = _count(_normalise(question), _NAMED_DISEASES)
        return _FIXED["named_disease" if named else "disease"][language]
    if intent in ("price", "sell"):
        if not facts.markets and not facts.support:
            missing = _FIXED["no_prices"][language]
            return f"{_msp_sentence(facts, language)} {missing}" if facts.msp else missing
        sentences = [_support_sentence(facts.support, language)] if facts.support else []
        for market in facts.markets:
            verdict = _verdict(market, facts)
            advise = intent == "sell" and verdict is not None and len(facts.markets) == 1
            if advise:
                mandi = _name(market.referenceMandi.names, language)
                sentences.append(_VERDICTS[verdict.reason][language].format(mandi=mandi))
            wait = advise and verdict.action == "hold"
            sentences.append(_market_sentence(market, language, advised_to_wait=wait))
        if facts.msp:
            sentences.append(_msp_sentence(facts, language))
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
                f"{place} की मिट्टी आमतौर पर {_TEXTURES['hi'].get(texture, texture)} है और उसका pH {ph} है। "
                + (
                    f"{season} के मौसम में इसके लिए सही फसलें: {names}। "
                    if names
                    else "सही फसलें मिट्टी और फसल सलाहकार में देखें। "
                )
                + ("अगले तीन दिन भारी बारिश हो सकती है, इसलिए अभी बुवाई न करें। " if wait else "")
                + "बोने से पहले KVK में मिट्टी की जांच करा लें।"
            )
        if language == "or":
            return (
                f"{place}ର ମାଟି ସାଧାରଣତଃ {_TEXTURES['or'].get(texture, texture)} ଏବଂ ଏହାର pH {ph}। "
                + (
                    f"{season} ଋତୁରେ ଏଥିପାଇଁ ଉପଯୁକ୍ତ ଫସଲ: {names}। "
                    if names
                    else "ଉପଯୁକ୍ତ ଫସଲ ମାଟି ଓ ଫସଲ ପରାମର୍ଶରେ ଦେଖନ୍ତୁ। "
                )
                + ("ଆସନ୍ତା ତିନି ଦିନରେ ପ୍ରବଳ ବର୍ଷା ହୋଇପାରେ, ତେଣୁ ଏବେ ବୁଣନ୍ତୁ ନାହିଁ। " if wait else "")
                + "ବୁଣିବା ପୂର୍ବରୁ KVK ରେ ନିଜ ମାଟି ପରୀକ୍ଷା କରାନ୍ତୁ।"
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
        if language == "or":
            return (
                f"ଏହି ଯୋଜନାଗୁଡ଼ିକ ଦେଖନ୍ତୁ: {names}। ଆପଣ କେଉଁଥିପାଇଁ ଯୋଗ୍ୟ, ତାହା ଆପର ଯୋଜନା ଖୋଜନ୍ତୁ ରେ ଦେଖନ୍ତୁ "
                "ଏବଂ ନିକଟସ୍ଥ କମନ୍ ସର୍ଭିସ୍ ସେଣ୍ଟରରେ ନିଶ୍ଚିତ କରନ୍ତୁ।"
            )
        return (
            f"Schemes to look at: {names}. Open Govt Schemes to see which ones fit you, and confirm "
            "at your nearest Common Service Centre."
        )
    return _FIXED["help"][language]


async def answer(
    question: str,
    *,
    language: str,
    district: District,
    db: Database | None,
    seconds: float | None = None,
) -> AgentReply:
    """Answer [question] in [language], one of _LANGUAGES.

    With [seconds] the answer comes within that time: half of it at most goes to
    the facts, and a model that is not done by the end is not waited for."""
    deadline = None if seconds is None else asyncio.get_running_loop().time() + seconds
    intent = detect_intent(question)
    crops = detect_crops(question)
    facts = await _gather_facts(
        question, intent, crops, district, db, seconds and seconds / 2
    )
    prompt_facts = facts_for_prompt(facts)
    verdict_crop = (
        facts.markets[0].crop
        if intent in ("price", "sell") and len(crops) == 1 and facts.markets
        else None
    )

    # While the government buys paddy its rate is the answer. A model has
    # replied "I do not have that information" to this, so a reply without
    # the rate is not used. In Odia it has said so about other crops too.
    must_say = None
    mandi: dict[str, str] = {}
    if intent in ("price", "sell") and language in _RULE_LANGUAGES:
        if facts.support and crops == [Crop.paddy]:
            must_say = facts.support.rate
        elif verdict_crop:
            must_say = facts.markets[0].history[-1]
            mandi = facts.markets[0].referenceMandi.names
    try:
        async with asyncio.timeout_at(deadline):
            reply = await generate_reply(
                question,
                system_prompt=_SYSTEM_PROMPT.format(
                    language=_LANGUAGES[language],
                    helpline=KISAN_CALL_CENTRE,
                    facts=json.dumps(prompt_facts, ensure_ascii=False),
                ),
            )
        usable = must_say is None or _says(reply.text, must_say)
        if mandi:
            # Without its mandi a price reads as the one in the farmer's own town.
            named = any(n and n.lower() in reply.text.lower() for n in mandi.values())
            usable = usable and named and not _NEAREST_MANDI.search(reply.text)
        if usable and is_grounded(reply.text, prompt_facts, language):
            text = _spoken_dates(reply.text, language)
            wants_msp = facts.msp and intent in ("price", "sell") and language in _RULE_LANGUAGES
            if wants_msp and not _says(text, facts.msp):
                text = f"{text} {_msp_sentence(facts, language)}"
            return AgentReply(text, language, reply.provider, verdict_crop)
        logger.warning("agent: dropped a %s answer that was not in the facts", reply.provider)
    except LLMUnavailableError:
        pass
    except TimeoutError:
        logger.warning("agent: the model took too long")
    if language not in _RULE_LANGUAGES:
        language = "en"
    return AgentReply(
        rule_answer(question, intent, facts, language), language, "rules", verdict_crop
    )
