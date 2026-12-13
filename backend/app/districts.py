"""The districts the app knows, with a point in each for the weather."""

from dataclasses import dataclass


@dataclass(frozen=True)
class District:
    id: str
    names: dict[str, str]
    latitude: float
    longitude: float


DISTRICTS = {
    d.id: d
    for d in (
        District("bargarh", {"english": "Bargarh", "hindi": "बरगढ़"}, 21.3347, 83.6194),
        District("sambalpur", {"english": "Sambalpur", "hindi": "संबलपुर"}, 21.4669, 83.9812),
        District("koraput", {"english": "Koraput", "hindi": "कोरापुट"}, 18.8135, 82.7123),
    )
}
DEFAULT_DISTRICT = DISTRICTS["bargarh"]


def find_district(name: str | None) -> District:
    """The district called [name] in either language, or Bargarh for none or one
    we do not know."""
    wanted = (name or "").strip().lower()
    for district in DISTRICTS.values():
        if wanted == district.id or wanted == district.names["hindi"]:
            return district
    return DEFAULT_DISTRICT
