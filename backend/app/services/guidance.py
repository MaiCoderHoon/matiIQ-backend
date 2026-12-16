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


def _nutrients(n: int, p: int, k: int, when: str, source: str) -> dict[str, Any]:
    return {
        "n_p2o5_k2o_kg_per_hectare": [n, p, k],
        **_per_acre_products(n, p, k),
        "when_to_apply": when,
        "source": source,
    }


GUIDANCE: dict[Crop, dict[str, Any]] = {
    Crop.paddy: {
        "fertilizer": _nutrients(
            80, 40, 40,
            "All DAP and MOP at the last puddling, before transplanting. Urea in parts: "
            "some at transplanting, the rest at tillering and at panicle initiation.",
            "Recommended dose for kharif rice in Odisha (80:40:40 kg/ha), as used by OUAT.",
        ),
        "water": {
            "advice": "Keep about 2 cm of water at transplanting and for the first 7 days. "
            "After that, flood to about 5 cm and let it soak in before watering again. "
            "Do not let the field dry at panicle initiation, booting, heading and "
            "flowering. Give the last irrigation about 15 days before harvest.",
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
            },
            "brown planthopper": {
                "hindi_name": "भूरा फुदका",
                "act_when": "5 to 10 hoppers per hill at the base of the plants.",
                "without_spraying": "Drain the field for a few days at a time instead of "
                "keeping water standing. Do not put on extra urea. Avoid planting too "
                "close, and leave gaps in the field for air.",
            },
            "source": "ICAR-NRRI rice advisory and TNAU rice IPM thresholds.",
        },
    },
    Crop.wheat: {
        "fertilizer": _nutrients(
            150, 60, 40,
            "All DAP and MOP and one third of the urea at sowing. The rest of the urea "
            "in two equal parts, at the first and second irrigation.",
            "ICAR-IIWBR wheat pocket guide, timely sown irrigated wheat in the eastern plains.",
        ),
        "water": {
            "advice": "Usually 4 to 6 irrigations. The most important is at crown root "
            "initiation, about 21 days after sowing. Then at about 45, 65, 85, 105 and "
            "120 days after sowing as water allows. Never skip the one at 21 days or at "
            "flowering.",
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
            "ICAR AICRP Maize, Bhubaneswar centre (120:60:60 kg/ha).",
        ),
        "water": {
            "advice": "If rain fails, water at knee height (6 to 8 leaves), at flowering "
            "and at grain filling. A rabi crop usually needs 6 to 8 irrigations.",
            "source": "ICAR AICRP Maize, Bhubaneswar centre.",
        },
    },
}


def guidance_for(crops: list[Crop]) -> dict[str, Any]:
    return {crop.value: GUIDANCE[crop] for crop in crops or list(Crop)}
