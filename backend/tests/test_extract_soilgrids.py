from datetime import date

import pytest

from app.districts import DISTRICTS
from scripts.extract_soilgrids import SQL_FILE, soilgrids_sql, texture, to_row, top_soil

_FACTORS = {"phh2o": 10, "soc": 10, "clay": 10, "sand": 10}


def _answer(**values):
    """An answer of the SoilGrids API, with its three layers per property."""
    return {
        "properties": {
            "layers": [
                {
                    "name": name,
                    "unit_measure": {"d_factor": _FACTORS[name]},
                    "depths": [
                        {"label": label, "values": {"mean": mean}}
                        for label, mean in zip(("0-5cm", "5-15cm", "15-30cm"), means)
                    ],
                }
                for name, means in values.items()
            ]
        }
    }


def test_layers_are_weighted_by_thickness_and_units_converted() -> None:
    # The first point measured near Bargarh on 13 December 2026.
    point = top_soil(
        _answer(phh2o=(70, 71, 71), soc=(173, 130, 81), clay=(359, 365, 373), sand=(231, 232, 234))
    )
    assert point["phh2o"] == pytest.approx(7.083, abs=0.001)
    assert point["soc"] == pytest.approx(11.267, abs=0.001)
    assert to_row([point]) == {"ph": 7.1, "organic_carbon_percent": 1.13, "texture": "clay"}


def test_a_town_or_a_lake_has_no_soil() -> None:
    none = (None, None, None)
    assert top_soil(_answer(phh2o=none, soc=none, clay=none, sand=none)) is None


@pytest.mark.parametrize(
    ("clay", "sand", "expected"),
    [(36, 20, "clay"), (35, 20, "loam"), (17, 66, "sandy"), (18, 66, "loam"), (17, 65, "loam")],
)
def test_texture_classes(clay, sand, expected) -> None:
    assert texture(clay, sand) == expected


def test_the_sql_only_touches_what_soilgrids_knows() -> None:
    row = {"ph": 7.0, "organic_carbon_percent": 1.1, "texture": "clay"}
    sql = soilgrids_sql({"bargarh": row}, date(2026, 12, 13))
    assert "where district = 'bargarh';" in sql
    assert "_kg_ha" not in sql


def test_every_district_has_been_extracted() -> None:
    sql = SQL_FILE.read_text(encoding="utf-8")
    for district in DISTRICTS:
        assert f"where district = '{district}';" in sql, "run: python -m scripts.extract_soilgrids"
