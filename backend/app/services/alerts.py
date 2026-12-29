"""Alerts worked out from the forecast and the price history."""

from datetime import date

from pydantic import BaseModel

from app.districts import HOME_STATE
from app.services.market import MOVE_PERCENT, PLACES_OR, CropMarket, is_current, sell_verdict, support_price

# India Meteorological Department classes for rain in one day, in millimetres.
MODERATE_RAIN_MM = 15.6
HEAVY_RAIN_MM = 64.5
HOT_DAY_CELSIUS = 40

_CROPS = {
    "paddy": ("Paddy", "धान", "ଧାନ"),
    "wheat": ("Wheat", "गेहूं", "ଗହମ"),
    "maize": ("Maize", "मक्का", "ମକା"),
    "tomato": ("Tomato", "टमाटर", "ଟମାଟ"),
    "onion": ("Onion", "प्याज", "ପିଆଜ"),
}
_DAYS = (("today", "आज", "ଆଜି"), ("tomorrow", "कल", "କାଲି"), ("in 2 days", "2 दिन बाद", "2 ଦିନ ପରେ"))


class AlertOut(BaseModel):
    kind: str  # "weather" or "price"
    titles: dict[str, str]
    bodies: dict[str, str]
    # How old the news is. The forecast is always fresh; a price alert is as
    # old as its last price.
    hoursAgo: int


def weather_alerts(daily: dict) -> list[AlertOut]:
    """At most one rain alert (the first wet day) and one heat alert, looking
    three days ahead."""
    alerts = []
    for (en, hi, od), rain in zip(_DAYS, daily.get("precipitation_sum") or []):
        if rain is None or rain < MODERATE_RAIN_MM:
            continue
        heavy = rain >= HEAVY_RAIN_MM
        alerts.append(
            AlertOut(
                kind="weather",
                titles={
                    "english": f"{'Heavy rain' if heavy else 'Rain'} likely {en}",
                    "hindi": f"{hi} {'भारी ' if heavy else ''}बारिश की संभावना",
                    "odia": f"{od} {'ପ୍ରବଳ ' if heavy else ''}ବର୍ଷା ହେବାର ସମ୍ଭାବନା",
                },
                bodies={
                    "english": f"About {rain:g} mm is forecast. Keep harvested crop covered and put off spraying.",
                    "hindi": f"लगभग {rain:g} मिमी बारिश का अनुमान है। कटी फ़सल ढककर रखें और छिड़काव टाल दें।",
                    "odia": f"ପାଖାପାଖି {rain:g} ମିମି ବର୍ଷାର ଅନୁମାନ ଅଛି। କଟା ଫସଲ ଘୋଡ଼ାଇ ରଖନ୍ତୁ ଏବଂ ସ୍ପ୍ରେ କରନ୍ତୁ ନାହିଁ।",
                },
                hoursAgo=0,
            )
        )
        break
    highs = [h for h in (daily.get("temperature_2m_max") or [])[:3] if h is not None]
    if highs and max(highs) >= HOT_DAY_CELSIUS:
        high = round(max(highs))
        alerts.append(
            AlertOut(
                kind="weather",
                titles={"english": "Very hot afternoons ahead", "hindi": "दोपहर में तेज़ गर्मी होगी", "odia": "ଦିନବେଳା ପ୍ରବଳ ଗରମ ହେବ"},
                bodies={
                    "english": f"Up to {high}°C in the next 3 days. Water your crops early in the morning or in the evening.",
                    "hindi": f"अगले 3 दिन तापमान {high}°C तक जा सकता है। फ़सल को सुबह जल्दी या शाम को पानी दें।",
                    "odia": f"ଆସନ୍ତା 3 ଦିନରେ ତାପମାତ୍ରା {high}°C ପର୍ଯ୍ୟନ୍ତ ଯାଇପାରେ। ଫସଲକୁ ସକାଳୁ କିମ୍ବା ସନ୍ଧ୍ୟାରେ ପାଣି ଦିଅନ୍ତୁ।",
                },
                hoursAgo=0,
            )
        )
    return alerts


def price_alert(market: CropMarket, today: date, state: str = HOME_STATE) -> AlertOut | None:
    """A crop whose price moved 2% or more in a week, or is far from its usual
    level. The advice comes from the 30-day rule, not from the week's move: a
    price that rose this week is not more likely to keep rising."""
    if support_price(market.crop, today, state):
        return None  # the government's rate matters then, not the mandi's moves
    verdict = sell_verdict(market.history, market.historyDays)
    if verdict is None or not is_current(market, today):
        return None
    moved = abs(verdict.week_change_percent) >= MOVE_PERCENT
    if not moved and verdict.reason == "normal":
        return None
    en, hi, od = _CROPS[market.crop.value]
    mandi_en = market.referenceMandi.names.get("english", "")
    mandi_hi = market.referenceMandi.names.get("hindi", mandi_en)
    mandi_od = PLACES_OR.get(mandi_en, mandi_en)
    percent, price = abs(verdict.week_change_percent), market.history[-1]
    rising = verdict.week_change_percent > 0
    if moved:
        title_en = f"{en} price is {'rising' if rising else 'falling'}"
        title_hi = f"{hi} का दाम {'बढ़' if rising else 'गिर'} रहा है"
        move_en = f"{'Up' if rising else 'Down'} {percent}% this week to ₹{price:,} per quintal at {mandi_en}. "
        title_od = f"{od}ର ଦାମ {'ବଢ଼ୁଛି' if rising else 'କମୁଛି'}"
        move_od = f"ଏହି ସପ୍ତାହରେ {percent}% {'ବଢ଼ି' if rising else 'କମି'} {mandi_od} ମଣ୍ଡିରେ କ୍ୱିଣ୍ଟାଲ ପ୍ରତି ₹{price:,}। "
        move_hi = f"इस हफ़्ते {percent}% {'बढ़कर' if rising else 'गिरकर'} {mandi_hi} में ₹{price:,} प्रति क्विंटल। "
    else:
        low = verdict.reason == "low"
        title_en = f"{en} price is {'unusually low' if low else 'unusually high'}"
        title_hi = f"{hi} का दाम {'सामान्य से कम' if low else 'सामान्य से ज़्यादा'} है"
        move_en = f"₹{price:,} per quintal at {mandi_en}. "
        title_od = f"{od}ର ଦାମ {'ସାଧାରଣଠାରୁ କମ' if low else 'ସାଧାରଣଠାରୁ ଅଧିକ'}"
        move_od = f"{mandi_od} ମଣ୍ଡିରେ କ୍ୱିଣ୍ଟାଲ ପ୍ରତି ₹{price:,}। "
        move_hi = f"{mandi_hi} में ₹{price:,} प्रति क्विंटल। "
    advice = {
        "low": ("It is well below its usual level and often recovers, so waiting a few days may pay more.",
                "यह सामान्य से काफ़ी कम है और अक्सर सुधर जाता है, इसलिए कुछ दिन रुकना फ़ायदेमंद हो सकता है।",
                "ଏହା ସାଧାରଣ ଦାମଠାରୁ ବହୁତ କମ ଅଛି ଏବଂ ଅନେକ ସମୟରେ ସୁଧୁରିଯାଏ, ତେଣୁ କିଛି ଦିନ ଅପେକ୍ଷା କଲେ ଅଧିକ ମିଳିପାରେ।"),
        "normal": ("Waiting is not likely to pay more, so selling now is fine.",
                   "रुकने से ज़्यादा मिलने की संभावना कम है, इसलिए अभी बेचना ठीक है।",
                   "ଅପେକ୍ଷା କଲେ ଅଧିକ ମିଳିବା ସମ୍ଭାବନା କମ, ତେଣୁ ଏବେ ବିକିବା ଠିକ୍।"),
        "high": ("It is well above its usual level, so this is a good time to sell.",
                 "यह सामान्य से काफ़ी ऊपर है, इसलिए अभी बेचना अच्छा है।",
                 "ଏହା ସାଧାରଣ ଦାମଠାରୁ ବହୁତ ଅଧିକ ଅଛି, ତେଣୁ ଏବେ ବିକିବା ଭଲ।"),
    }[verdict.reason]
    return AlertOut(
        kind="price",
        titles={"english": title_en, "hindi": title_hi, "odia": title_od},
        bodies={"english": move_en + advice[0], "hindi": move_hi + advice[1], "odia": move_od + advice[2]},
        hoursAgo=max(0, (today - market.asOf).days) * 24,
    )
