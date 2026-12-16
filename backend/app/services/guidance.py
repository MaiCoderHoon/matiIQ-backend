"""General crop guidance from published Indian sources, for the chat agent.

The agent may quote only these numbers for fertilizer, water and pests. They
are the general recommendation: a soil test card gives the exact amount for
one field. No pesticide is named here, on purpose.
"""

from typing import Any

from app.services.market import Crop

_HA_PER_ACRE = 0.4047

# Nutrient share of the common fertilizers sold in India.
_UREA_N = 0.46
_DAP_N, _DAP_P = 0.18, 0.46
_MOP_K = 0.60


def _per_acre_products(n: float, p: float, k: float) -> dict[str, int]:
    """Urea, DAP and MOP per acre for an N:P2O5:K2O dose in kg per hectare."""
    n, p, k = (x * _HA_PER_ACRE for x in (n, p, k))
    dap = p / _DAP_P
    return {
        "urea_kg_per_acre": round((n - dap * _DAP_N) / _UREA_N),
        "dap_kg_per_acre": round(dap),
        "mop_kg_per_acre": round(k / _MOP_K),
    }


def _nutrients(n: int, p: int, k: int, when: str, when_hi: str, source: str) -> dict[str, Any]:
    return {
        "n_p2o5_k2o_kg_per_hectare": [n, p, k],
        **_per_acre_products(n, p, k),
        "when_to_apply": when,
        "when_to_apply_hindi": when_hi,
        "source": source,
    }


GUIDANCE: dict[Crop, dict[str, Any]] = {
    Crop.paddy: {
        "fertilizer": _nutrients(
            80, 40, 40,
            "All DAP and MOP at the last puddling, before transplanting. Urea in parts: "
            "some at transplanting, the rest at tillering and at panicle initiation.",
            "पूरा डीएपी और पोटाश (एमओपी) रोपाई से पहले आखिरी कदवा (लेव) के समय डालें। "
            "यूरिया को हिस्सों में डालें: थोड़ा रोपाई के समय, बाकी कल्ले निकलते समय और "
            "बाली बनना शुरू होने पर।",
            "Recommended dose for kharif rice in Odisha (80:40:40 kg/ha), as used by OUAT.",
        ),
        "water": {
            "advice": "Keep about 2 cm of water at transplanting and for the first 7 days. "
            "After that, flood to about 5 cm and let it soak in before watering again. "
            "Do not let the field dry at panicle initiation, booting, heading and "
            "flowering. Give the last irrigation about 15 days before harvest.",
            "advice_hindi": "रोपाई के समय और पहले 7 दिन लगभग 2 सेमी पानी रखें। उसके बाद "
            "लगभग 5 सेमी पानी भरें और सूखने के बाद ही फिर पानी दें। बाली बनने, गाभा, "
            "बाली निकलने और फूल आने के समय खेत सूखने न दें। कटाई से लगभग 15 दिन पहले "
            "आखिरी सिंचाई करें।",
            "water_depth_cm": [2, 5],
            "last_irrigation_days_before_harvest": 15,
            "source": "TNAU Agritech, water management for transplanted rice.",
        },
        "pests": {
            "stem borer": {
                "hindi_name": "तना छेदक",
                "act_when": "10% of tillers have dead hearts, or 2% of ears are white.",
                "without_spraying": "Clip the leaf tips of seedlings before transplanting to "
                "remove egg masses. Put up 3 pheromone traps per acre to watch for moths. "
                "Remove stubble after harvest.",
                "act_when_hindi": "जब 10% कल्लों में बीच की पत्ती सूख जाए (डेड हार्ट), या 2% "
                "बालियां सफ़ेद हो जाएं।",
                "without_spraying_hindi": "रोपाई से पहले पौध की पत्तियों के सिरे काट दें, ताकि "
                "अंडे हट जाएं। पतंगों पर नज़र रखने के लिए प्रति एकड़ 3 फेरोमोन ट्रैप लगाएं। "
                "कटाई के बाद खेत से ठूंठ हटा दें।",
            },
            "brown planthopper": {
                "hindi_name": "भूरा फुदका",
                "act_when": "5 to 10 hoppers per hill at the base of the plants.",
                "without_spraying": "Drain the field for a few days at a time instead of "
                "keeping water standing. Do not put on extra urea. Avoid planting too "
                "close, and leave gaps in the field for air.",
                "act_when_hindi": "जब पौधों के निचले हिस्से पर प्रति पौधा 5 से 10 फुदके दिखें।",
                "without_spraying_hindi": "खेत में लगातार पानी खड़ा न रखें, बीच-बीच में कुछ "
                "दिन पानी निकाल दें। ज़्यादा यूरिया न डालें। बहुत घनी रोपाई न करें और हवा के "
                "लिए खेत में रास्ते छोड़ें।",
            },
            "source": "ICAR-NRRI rice advisory and TNAU rice IPM thresholds.",
        },
    },
    Crop.wheat: {
        "fertilizer": _nutrients(
            150, 60, 40,
            "All DAP and MOP and one third of the urea at sowing. The rest of the urea "
            "in two equal parts, at the first and second irrigation.",
            "पूरा डीएपी, पूरा पोटाश और एक तिहाई यूरिया बुवाई के समय डालें। बाकी यूरिया दो "
            "बराबर हिस्सों में, पहली और दूसरी सिंचाई के समय डालें।",
            "ICAR-IIWBR wheat pocket guide, timely sown irrigated wheat in the eastern plains.",
        ),
        "water": {
            "advice": "Usually 4 to 6 irrigations. The most important is at crown root "
            "initiation, about 21 days after sowing. Then at about 45, 65, 85, 105 and "
            "120 days after sowing as water allows. Never skip the one at 21 days or at "
            "flowering.",
            "advice_hindi": "आमतौर पर 4 से 6 सिंचाई चाहिए। सबसे ज़रूरी पहली सिंचाई बुवाई के "
            "लगभग 21 दिन बाद है, जब ताज जड़ें निकलती हैं। फिर पानी हो तो लगभग 45, 65, 85, "
            "105 और 120 दिन पर। 21 दिन वाली और फूल आने के समय की सिंचाई कभी न छोड़ें।",
            "first_irrigation_days_after_sowing": 21,
            "source": "ICAR-IIWBR wheat pocket guide.",
        },
    },
    Crop.maize: {
        "fertilizer": _nutrients(
            120, 60, 60,
            "All DAP and MOP and a little urea at sowing. The rest of the urea in parts "
            "at about 10, 25 and 40 to 45 days after germination, and a last small part "
            "at grain filling.",
            "पूरा डीएपी, पूरा पोटाश और थोड़ा यूरिया बुवाई के समय डालें। बाकी यूरिया "
            "अंकुरण के लगभग 10, 25 और 40 से 45 दिन बाद हिस्सों में, और आखिरी थोड़ा हिस्सा "
            "दाना भरते समय डालें।",
            "ICAR AICRP Maize, Bhubaneswar centre (120:60:60 kg/ha).",
        ),
        "water": {
            "advice": "If rain fails, water at knee height (6 to 8 leaves), at flowering "
            "and at grain filling. A rabi crop usually needs 6 to 8 irrigations.",
            "advice_hindi": "बारिश न हो तो घुटने तक ऊंचाई (6 से 8 पत्ती) पर, फूल आने पर और "
            "दाना भरते समय पानी दें। रबी की फसल को आमतौर पर 6 से 8 सिंचाई चाहिए।",
            "source": "ICAR AICRP Maize, Bhubaneswar centre.",
        },
    },
}


def guidance_for(crops: list[Crop]) -> dict[str, Any]:
    return {crop.value: GUIDANCE[crop] for crop in crops or list(Crop)}
