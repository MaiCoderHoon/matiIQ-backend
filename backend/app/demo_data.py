"""SAMPLE DATA for demo mode and for supabase/seed.sql.

The numbers match the BhoomiIQ app's own demo repositories. Prices, farmers,
pools, buyer offers and soil values are made up for the demo. The schemes are
real ones, but who can get them is simplified: farmers should confirm at a
Common Service Centre.

After a change here, run `python -m scripts.make_seed` to rewrite the seed file.
"""

from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import NAMESPACE_URL, uuid5

Row = dict[str, Any]


def _id(name: str) -> str:
    """The same id on every start, so a link to a demo pool keeps working."""
    return str(uuid5(NAMESPACE_URL, f"bhoomiiq-demo/{name}"))


def _names(english: str, hindi: str) -> dict[str, str]:
    return {"english": english, "hindi": hindi}


# name, hindi, district, km, rupees per quintal per km, storage rupees per
# quintal, fees in percent of the price
_MANDIS = [
    ("Attabira", "अटाबिरा", "bargarh", 18, 1.0, 3, 1.5),
    ("Bargarh", "बरगढ़", "bargarh", 42, 1.0, 5, 1.5),
    ("Padampur", "पद्मपुर", "bargarh", 64, 1.25, 8, 1.5),
    ("Sambalpur", "संबलपुर", "sambalpur", 80, 1.25, 10, 1.5),
    ("Jharsuguda", "झारसुगुड़ा", "jharsuguda", 96, 1.5, 12, 1.5),
]

# The government procurement centre near Bheden, as in the app's demo. It pays
# the minimum support price (MSP), charges no market fee, and the farmer
# registers first; payment can take a few days.
_PROCUREMENT = {
    "name": "Bargarh procurement centre",
    "district": "bargarh",
    "names": _names("Government procurement (MSP)", "सरकारी खरीद (एमएसपी)"),
    "distance_km": 12,
    "transport_cost_per_km": 1.0,
}

# Real MSPs, rupees per quintal. Paddy (common) for kharif 2026-27, Cabinet
# decision of 13 May 2026, the number the app uses. Only paddy is bought near
# Bheden, so wheat and maize have none here.
_MSP = [("paddy", "2026-27", 2441)]

# Bargarh prices, one a day, oldest first, today last.
_HISTORY = {
    "paddy": [
        2036, 2040, 2044, 2048, 2046, 2050, 2054, 2052, 2058, 2062, 2060,
        2066, 2064, 2070, 2068, 2072, 2076, 2074, 2078, 2080, 2078,
        2082, 2084, 2080, 2086, 2084, 2088, 2086, 2090, 2088, 2090,
    ],
    "wheat": [
        2296, 2300, 2304, 2301, 2308, 2312, 2309, 2316, 2320, 2318, 2324,
        2330, 2327, 2334, 2338, 2336, 2342, 2348, 2346, 2352, 2358,
        2356, 2364, 2370, 2384, 2396, 2410, 2422, 2436, 2444, 2450,
    ],
    "maize": [
        1994, 1990, 1986, 1992, 1988, 1984, 1990, 1986, 1982, 1988, 1984,
        1980, 1986, 1982, 1978, 1984, 1980, 1976, 1982, 1978, 1974,
        1970, 1952, 1930, 1918, 1906, 1894, 1884, 1876, 1868, 1860,
    ],
}
# Today's price at the other mandis.
_TODAY = {
    "paddy": {"Attabira": 2055, "Padampur": 2085, "Sambalpur": 2120, "Jharsuguda": 2100},
    "wheat": {"Attabira": 2430, "Padampur": 2470, "Sambalpur": 2530, "Jharsuguda": 2500},
    "maize": {"Attabira": 1845, "Padampur": 1875, "Sambalpur": 1890, "Jharsuguda": 1900},
}

# crop, village, hindi, target kg, offer paise, mandi paise, buyers, km,
# truck hire in rupees, rupees a quintal to carry it alone, members
_POOLS = [
    (
        "paddy", "Bheden", "भेडेन", 10000, 2150, 2010, 3, 0, 4500, 90,
        [
            (1800, "Ramesh Sahu", "रमेश साहू"),
            (1200, "Sunita Bhoi", "सुनीता भोई"),
            (900, "Kishore Nayak", "किशोर नायक"),
            (1500, "Laxmi Pradhan", "लक्ष्मी प्रधान"),
            (1000, "Dibakar Meher", "दिवाकर मेहर"),
        ],
    ),
    (
        "maize", "Sohela", "सोहेला", 8000, 1900, 1820, 2, 12, 3600, 85,
        [
            (1400, "Pramod Behera", "प्रमोद बेहरा"),
            (900, "Gita Naik", "गीता नाइक"),
            (1100, "Santosh Bag", "संतोष बाग"),
            (700, "Mamata Sahu", "ममता साहू"),
        ],
    ),
    (
        "wheat", "Bijepur", "बिजेपुर", 6000, None, None, 0, 9, 2400, 80,
        [
            (800, "Harihar Panda", "हरिहर पंडा"),
            (600, "Rina Meher", "रीना मेहर"),
            (500, "Bhagaban Sahu", "भगवान साहू"),
        ],
    ),
    (
        "paddy", "Attabira", "अटाबिरा", 10000, 2140, 2010, 2, 6, 3800, 80,
        [
            (3200, "Surendra Barik", "सुरेंद्र बारिक"),
            (2600, "Kamala Dash", "कमला दास"),
            (2400, "Trilochan Sahu", "त्रिलोचन साहू"),
            (1600, "Anita Majhi", "अनीता माझी"),
        ],
    ),
    (
        "maize", "Bhatli", "भटली", 5000, 1920, 1850, 1, 15, 2600, 70,
        [
            (1500, "Pitambar Das", "पीतांबर दास"),
            (1200, "Basanti Nag", "बसंती नाग"),
            (1300, "Jagannath Sahu", "जगन्नाथ साहू"),
            (1000, "Parbati Behera", "पार्वती बेहरा"),
        ],
    ),
]

# district, pH, organic carbon %, texture, N, P, K in kg per hectare
_SOIL = [
    ("bargarh", 6.6, 0.65, "clay", 230, 17, 190),
    ("sambalpur", 6.1, 0.45, "loam", 170, 13, 150),
    ("koraput", 5.3, 0.95, "sandy", 260, 9, 115),
]

_SCHEMES: list[Row] = [
    {
        "code": "pmKisan",
        "name": "PM-KISAN",
        "description": "Income support for farmer families who own farmland.",
        "benefit": "₹6,000 a year, paid in three parts to your bank account.",
        "eligibility": "Farmer families with farmland in their name.",
        "url": "https://pmkisan.gov.in",
    },
    {
        "code": "pmfby",
        "name": "Crop insurance (PMFBY)",
        "description": "Pays when a notified crop is lost to weather, pests or disease.",
        "benefit": "Covers crop loss from drought, flood, pests and disease. Low premium.",
        "eligibility": "Farmers growing a notified crop in a notified area.",
        "url": "https://pmfby.gov.in",
    },
    {
        "code": "kcc",
        "name": "Kisan Credit Card",
        "description": "A credit card for low-interest farm loans.",
        "benefit": "Farm loans at low interest. Apply at your bank.",
        "eligibility": "Farmers, tenant farmers and sharecroppers.",
        "url": None,
    },
    {
        "code": "soilHealthCard",
        "name": "Soil Health Card",
        "description": "A free report on the nutrients in your soil.",
        "benefit": "Free soil test with advice on fertiliser for your field.",
        "eligibility": "Every farmer.",
        "url": "https://soilhealth.dac.gov.in",
    },
    {
        "code": "kalia",
        "name": "KALIA (Odisha)",
        "description": "Helps small and marginal farmers in Odisha with farming costs.",
        "benefit": "Cash help for seed, fertiliser and other farm costs.",
        "eligibility": "Small and marginal farmers in Odisha, up to 2 hectares.",
        "state": "odisha",
        "max_land_hectares": 2,
        "url": "https://kalia.odisha.gov.in",
    },
    {
        "code": "oilseedsMission",
        "name": "Oilseeds Mission",
        "description": "Supports farmers who grow oilseed crops.",
        "benefit": "Help with good seed and farm inputs for groundnut and mustard.",
        "eligibility": "Farmers growing groundnut or mustard.",
        "crops": ["groundnut", "mustard"],
        "url": None,
    },
]


def demo_tables() -> dict[str, list[Row]]:
    """Every table, in an order that satisfies the foreign keys. Prices are
    dated back from today."""
    today = date.today()
    now = datetime.now(timezone.utc)
    district_of = {name: district for name, _, district, *_ in _MANDIS}

    def price(crop: str, mandi: str, rupees: int, days_ago: int) -> Row:
        return {
            "id": _id(f"price/{crop}/{mandi}/{days_ago}"),
            "crop": crop,
            "mandi": mandi,
            "district": district_of[mandi],
            "price_per_quintal": rupees,
            "date": (today - timedelta(days=days_ago)).isoformat(),
        }

    prices = [
        price(crop, "Bargarh", rupees, len(history) - 1 - i)
        for crop, history in _HISTORY.items()
        for i, rupees in enumerate(history)
    ] + [
        price(crop, mandi, rupees, 0)
        for crop, quotes in _TODAY.items()
        for mandi, rupees in quotes.items()
    ]

    users: list[Row] = []
    pools: list[Row] = []
    members: list[Row] = []
    for n, (crop, en, hi, target, offer, mandi, buyers, km, truck, solo, lots) in enumerate(
        _POOLS
    ):
        pool_id = _id(f"pool/{crop}/{en}")
        total = sum(kg for kg, _, _ in lots)
        pools.append(
            {
                "id": pool_id,
                "crop": crop,
                "quantity_kg": total,
                "status": "full" if total >= target else "open",
                "target_kg": target,
                "village_names": _names(en, hi),
                "offer_paise_per_kg": offer,
                "mandi_paise_per_kg": mandi,
                "buyer_count": buyers,
                "distance_km": km,
                "truck_cost_rupees": truck,
                "solo_rupees_per_quintal": solo,
                "created_at": (now - timedelta(hours=n + 1)).isoformat(),
            }
        )
        for kg, name_en, name_hi in lots:
            user_id = _id(f"user/{name_en}")
            users.append({"id": user_id, "phone": None, "district": "bargarh"})
            members.append(
                {
                    "id": _id(f"member/{en}/{name_en}"),
                    "pool_id": pool_id,
                    "user_id": user_id,
                    "quantity_kg": kg,
                    "names": _names(name_en, name_hi),
                }
            )

    return {
        "mandis": [
            {
                "id": _id(f"mandi/{name}"),
                "name": name,
                "district": district,
                "names": _names(name, hindi),
                "distance_km": km,
                "transport_cost_per_km": cost,
                "kind": "market",
                "storage_cost_per_quintal": storage,
                "fee_percent": fee,
            }
            for name, hindi, district, km, cost, storage, fee in _MANDIS
        ]
        + [
            {
                "id": _id(f"mandi/{_PROCUREMENT['name']}"),
                **_PROCUREMENT,
                "kind": "procurement",
                "storage_cost_per_quintal": 0,
                "fee_percent": 0,
            }
        ],
        "msp_prices": [
            {"crop": crop, "season": season, "price_per_quintal": price}
            for crop, season, price in _MSP
        ],
        "crop_prices": prices,
        "users": users,
        "pools": pools,
        "pool_members": members,
        "soil_profiles": [
            {
                "id": _id(f"soil/{district}"),
                "district": district,
                "ph": ph,
                "organic_carbon_percent": carbon,
                "texture": texture,
                "nitrogen_kg_ha": n,
                "phosphorus_kg_ha": p,
                "potassium_kg_ha": k,
            }
            for district, ph, carbon, texture, n, p, k in _SOIL
        ],
        "schemes": [
            {
                "id": _id(f"scheme/{scheme['code']}"),
                "state": "all",
                "crops": [],
                "max_land_hectares": None,
                **scheme,
            }
            for scheme in _SCHEMES
        ],
    }
