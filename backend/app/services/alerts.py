"""Alerts worked out from the forecast and the price history."""

from datetime import date

from pydantic import BaseModel

from app.services.market import CropMarket, sell_verdict

# India Meteorological Department classes for rain in one day, in millimetres.
MODERATE_RAIN_MM = 15.6
HEAVY_RAIN_MM = 64.5
HOT_DAY_CELSIUS = 40

_CROPS = {
    "paddy": ("Paddy", "धान"),
    "wheat": ("Wheat", "गेहूं"),
    "maize": ("Maize", "मक्का"),
}
_DAYS = (("today", "आज"), ("tomorrow", "कल"), ("in 2 days", "2 दिन बाद"))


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
    for (en, hi), rain in zip(_DAYS, daily.get("precipitation_sum") or []):
        if rain is None or rain < MODERATE_RAIN_MM:
            continue
        heavy = rain >= HEAVY_RAIN_MM
        alerts.append(
            AlertOut(
                kind="weather",
                titles={
                    "english": f"{'Heavy rain' if heavy else 'Rain'} likely {en}",
                    "hindi": f"{hi} {'भारी ' if heavy else ''}बारिश की संभावना",
                },
                bodies={
                    "english": f"About {rain:g} mm is forecast. Keep harvested crop covered and put off spraying.",
                    "hindi": f"लगभग {rain:g} मिमी बारिश का अनुमान है। कटी फ़सल ढककर रखें और छिड़काव टाल दें।",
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
                titles={"english": "Very hot afternoons ahead", "hindi": "दोपहर में तेज़ गर्मी होगी"},
                bodies={
                    "english": f"Up to {high}°C in the next 3 days. Water your crops early in the morning or in the evening.",
                    "hindi": f"अगले 3 दिन तापमान {high}°C तक जा सकता है। फ़सल को सुबह जल्दी या शाम को पानी दें।",
                },
                hoursAgo=0,
            )
        )
    return alerts


def price_alert(market: CropMarket, today: date) -> AlertOut | None:
    """A crop whose price moved 2% or more in a week. Steady is not news."""
    verdict = sell_verdict(market.history)
    if verdict is None or verdict.reason == "steady":
        return None
    en, hi = _CROPS[market.crop.value]
    mandi_en = market.referenceMandi.names.get("english", "")
    mandi_hi = market.referenceMandi.names.get("hindi", mandi_en)
    percent, price = abs(verdict.week_change_percent), market.history[-1]
    rising = verdict.reason == "rising"
    return AlertOut(
        kind="price",
        titles={
            "english": f"{en} price is {'rising' if rising else 'falling'}",
            "hindi": f"{hi} का दाम {'बढ़' if rising else 'गिर'} रहा है",
        },
        bodies={
            "english": f"{'Up' if rising else 'Down'} {percent}% this week to ₹{price:,} per quintal at {mandi_en}. "
            + ("Waiting a few days may pay more." if rising else "Selling now is safer than waiting."),
            "hindi": f"इस हफ़्ते {percent}% {'बढ़कर' if rising else 'गिरकर'} {mandi_hi} में ₹{price:,} प्रति क्विंटल। "
            + ("कुछ दिन रुकना फ़ायदेमंद हो सकता है।" if rising else "रुकने से अभी बेचना बेहतर है।"),
        },
        hoursAgo=max(0, (today - market.asOf).days) * 24,
    )
