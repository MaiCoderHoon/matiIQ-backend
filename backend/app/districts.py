"""Every district in India, with a point in each for the weather and distances.

The points in india_districts.json are the middle of each district, worked out
from public district maps, or the main town for the newest districts. Three districts also have soil values and a Hindi
name here.
"""

import json
import math
import re
from dataclasses import dataclass
from difflib import get_close_matches
from functools import lru_cache
from pathlib import Path

HOME_STATE = "Odisha"
# Roads are longer than a straight line by about this much.
_ROAD_FACTOR = 1.3


@dataclass(frozen=True, eq=False)
class District:
    # "bargarh" in Odisha, "pune, maharashtra" elsewhere, as in crop_prices.
    id: str
    names: dict[str, str]
    # None for a place we do not know.
    latitude: float | None
    longitude: float | None
    state: str = HOME_STATE

    @property
    def located(self) -> bool:
        return self.latitude is not None and self.longitude is not None


DISTRICTS = {
    d.id: d
    for d in (
        District("bargarh", {"english": "Bargarh", "hindi": "बरगढ़"}, 21.3347, 83.6194),
        District("sambalpur", {"english": "Sambalpur", "hindi": "संबलपुर"}, 21.4669, 83.9812),
        District("koraput", {"english": "Koraput", "hindi": "कोरापुट"}, 18.8135, 82.7123),
    )
}
DEFAULT_DISTRICT = DISTRICTS["bargarh"]


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower().replace("&", " and ")).strip()


# How the price source and older maps spell them.
_STATE_ALIASES = {
    "chattisgarh": "Chhattisgarh",
    "keralam": "Kerala",
    "orissa": "Odisha",
    "nct of delhi": "Delhi",
    "new delhi": "Delhi",
    "uttrakhand": "Uttarakhand",
    "uttaranchal": "Uttarakhand",
    "pondicherry": "Puducherry",
    "andaman and nicobar": "Andaman and Nicobar Islands",
    "dadra and nagar haveli": "Dadra and Nagar Haveli and Daman and Diu",
    "daman and diu": "Dadra and Nagar Haveli and Daman and Diu",
    "the dadra and nagar haveli and daman and diu": "Dadra and Nagar Haveli and Daman and Diu",
}
_DISTRICT_ALIASES = {
    "allahabad": "Prayagraj", "faizabad": "Ayodhya", "kheri lakhimpur": "Lakhimpur Kheri",
    "bangalore": "Bengaluru Urban", "bangalore rural": "Bengaluru Rural", "belgaum": "Belagavi",
    "bellary": "Ballari", "bijapur": "Vijayapura", "gulbarga": "Kalaburagi", "mysore": "Mysuru",
    "shimoga": "Shivamogga", "tumkur": "Tumakuru", "chikmagalur": "Chikkamagaluru",
    "mangalore": "Dakshina Kannada", "karwar": "Uttara Kannada", "gurgaon": "Gurugram",
    "mewat": "Nuh", "keonjhar": "Kendujhar", "sonepur": "Subarnapur", "bolangir": "Balangir",
    "khurda": "Khordha", "kadapa": "Y.S.R. Kadapa", "cuddapah": "Y.S.R. Kadapa",
    "nellore": "S.P.S. Nellore", "mohali": "S.A.S. Nagar", "ropar": "Rupnagar",
    "nawanshahr": "Shahid Bhagat Singh Nagar", "muktsar": "Sri Muktsar Sahib",
    "aurangabad": "Chhatrapati Sambhajinagar", "osmanabad": "Dharashiv",
    "ahmednagar": "Ahilyanagar", "hoshangabad": "Narmadapuram", "ramanagara": "Bengaluru South",
    "warangal rural": "Warangal", "warangal urban": "Hanumakonda", "karimganj": "Sribhumi",
    "east sikkim": "Gangtok", "north sikkim": "Mangan", "south sikkim": "Namchi",
    "west sikkim": "Gyalshing", "kanpur": "Kanpur Nagar", "lakhimpur": "Lakhimpur Kheri",
    "west district": "West Tripura", "cochin": "Ernakulam",
    "mahendragarh narnaul": "Mahendragarh", "mumbai suburban": "Mumbai",
    "calicut": "Kozhikode", "trivandrum": "Thiruvananthapuram", "alleppey": "Alappuzha",
    "trichur": "Thrissur", "palghat": "Palakkad", "burdwan": "Purba Bardhaman",
}


@lru_cache(maxsize=1)
def all_districts() -> tuple[District, ...]:
    path = Path(__file__).with_name("india_districts.json")
    places = []
    for state, districts in json.loads(path.read_text(encoding="utf-8")).items():
        for name, (latitude, longitude) in districts.items():
            key = name.lower() if state == HOME_STATE else f"{name}, {state}".lower()
            places.append(
                DISTRICTS.get(key) or District(key, {"english": name}, latitude, longitude, state)
            )
    return tuple(places)


@lru_cache(maxsize=1)
def _by_state() -> dict[str, dict[str, District]]:
    states: dict[str, dict[str, District]] = {}
    for place in all_districts():
        states.setdefault(place.state, {})[_plain(place.names["english"])] = place
    return states


@lru_cache(maxsize=512)
def find_state(name: str | None) -> str | None:
    wanted = _plain(name or "")
    if not wanted:
        return None
    if wanted in _STATE_ALIASES:
        return _STATE_ALIASES[wanted]
    return next((state for state in _by_state() if _plain(state) == wanted), None)


@lru_cache(maxsize=4096)
def match_district(name: str, state: str, guess: bool = True) -> District | None:
    """The district of [state] called [name], allowing for spelling unless
    [guess] is off."""
    places = _by_state().get(state, {})
    # "Kozhikode(Calicut)" and "Kaimur/Bhabhua" give a second name after the first.
    wanted = _plain(re.split(r"[(/]", name.strip())[0])
    if wanted in places:
        return places[wanted]
    alias = _plain(_DISTRICT_ALIASES.get(wanted, ""))
    if alias in places:
        return places[alias]
    if not guess:
        return None
    close = get_close_matches(wanted, places, n=1, cutoff=0.8)
    return places[close[0]] if close else None


def find_district(name: str | None, state: str | None = None) -> District:
    """The district called [name]. Bargarh when nothing is given. For a place
    we do not know, one with no position, so nothing about another place is
    shown as if it were the farmer's own."""
    text = (name or "").strip()
    if not text and not (state or "").strip():
        return DEFAULT_DISTRICT
    for district in DISTRICTS.values():
        if text == district.names["hindi"]:
            return district
    known = find_state(state)
    if state:
        found = match_district(text, known) if known and text else None
    else:
        # Older apps send only the district. Our own state's comes first.
        states = [HOME_STATE, *(s for s in _by_state() if s != HOME_STATE)]
        exact = (_by_state()[s].get(_plain(text)) for s in states)
        found = next((d for d in exact if d), None) or match_district(text, HOME_STATE)
    return found or District("", {"english": text or known or ""}, None, None, known or "")


def road_km(a: District, b: District) -> int:
    """About how far by road, from the middle of one district to the other."""
    if a.id == b.id or not (a.located and b.located):
        return 0
    lat1, lat2 = math.radians(a.latitude), math.radians(b.latitude)
    half_lat = (lat2 - lat1) / 2
    half_lon = math.radians(b.longitude - a.longitude) / 2
    h = math.sin(half_lat) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(half_lon) ** 2
    return round(2 * 6371 * math.asin(math.sqrt(h)) * _ROAD_FACTOR)


@lru_cache(maxsize=256)
def districts_near(place: District, within_km: int = 250, most: int = 40) -> tuple[District, ...]:
    """[place] and those around it, nearest first, across state borders."""
    near = [d for d in all_districts() if road_km(place, d) <= within_km]
    return tuple(sorted(near, key=lambda d: road_km(place, d))[:most])


def district_by_id(key: str) -> District | None:
    return _by_id().get(key)


@lru_cache(maxsize=1)
def _by_id() -> dict[str, District]:
    return {d.id: d for d in all_districts()}


# Odisha's districts as written in Odia.
_ODIA_NAMES = {
    "Angul": "ଅନୁଗୋଳ",
    "Balangir": "ବଲାଙ୍ଗୀର",
    "Balasore": "ବାଲେଶ୍ୱର",
    "Bargarh": "ବରଗଡ଼",
    "Bhadrak": "ଭଦ୍ରକ",
    "Boudh": "ବୌଦ୍ଧ",
    "Cuttack": "କଟକ",
    "Deogarh": "ଦେବଗଡ଼",
    "Dhenkanal": "ଢେଙ୍କାନାଳ",
    "Gajapati": "ଗଜପତି",
    "Ganjam": "ଗଞ୍ଜାମ",
    "Jagatsinghpur": "ଜଗତସିଂହପୁର",
    "Jajpur": "ଯାଜପୁର",
    "Jharsuguda": "ଝାରସୁଗୁଡ଼ା",
    "Kalahandi": "କଳାହାଣ୍ଡି",
    "Kandhamal": "କନ୍ଧମାଳ",
    "Kendrapara": "କେନ୍ଦ୍ରାପଡ଼ା",
    "Kendujhar": "କେନ୍ଦୁଝର",
    "Khordha": "ଖୋର୍ଦ୍ଧା",
    "Koraput": "କୋରାପୁଟ",
    "Malkangiri": "ମାଲକାନଗିରି",
    "Mayurbhanj": "ମୟୂରଭଞ୍ଜ",
    "Nabarangapur": "ନବରଙ୍ଗପୁର",
    "Nayagarh": "ନୟାଗଡ଼",
    "Nuapada": "ନୂଆପଡ଼ା",
    "Puri": "ପୁରୀ",
    "Rayagada": "ରାୟଗଡ଼ା",
    "Sambalpur": "ସମ୍ବଲପୁର",
    "Subarnapur": "ସୁବର୍ଣ୍ଣପୁର",
    "Sundargarh": "ସୁନ୍ଦରଗଡ଼",
}


def place_in_text(text: str) -> District | None:
    """The district a question names, such as "paddy price in Bareilly". The
    longest name wins, so "Sambalpur" beats a shorter name inside it. None when
    the text names no known place."""
    if not text.strip():
        return None
    padded = f" {_plain(text)} "
    best: District | None = None
    best_len = 0
    # Hindi names have no Latin letters, so they are matched as written.
    for district in all_districts():
        hindi = district.names.get("hindi", "")
        if hindi and hindi in text and district.state and len(hindi) > best_len:
            best, best_len = district, len(hindi)
    for district in all_districts():
        odia = _ODIA_NAMES.get(district.names["english"], "")
        if odia and odia in text and district.state == HOME_STATE and len(odia) > best_len:
            best, best_len = district, len(odia)
    names = [(d, _plain(d.names["english"])) for d in all_districts()]
    names += [(find_district(alias), _plain(alias)) for alias in _DISTRICT_ALIASES]
    for district, name in names:
        if name and len(name) > best_len and f" {name} " in padded and district.state:
            best, best_len = district, len(name)
    return best
