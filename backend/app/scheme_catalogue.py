"""The words and rules of each government scheme, in the app's six languages.

scheme_catalogue.json is the one place they are kept: edit it and redeploy, and
the app shows the new text without a release. It is laid over the database rows
by code, so an old row cannot show a scheme that has since changed.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_FILE = Path(__file__).with_name("scheme_catalogue.json")


@lru_cache
def _catalogue() -> dict[str, dict[str, Any]]:
    data = json.loads(_FILE.read_text(encoding="utf-8"))
    return {s["code"]: {**s, "checked": data["checked"]} for s in data["schemes"]}


def with_catalogue(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """[rows] with the catalogue's words and rules for every code it knows."""
    result = []
    for row in rows:
        entry = _catalogue().get(str(row.get("code")))
        if entry:
            english = entry["texts"]["en"]
            row = {
                **row,
                **{k: entry[k] for k in ("state", "crops", "max_land_hectares", "eligibility", "url", "texts", "checked")},
                "name": english["name"],
                "benefit": english["benefit"],
                "description": english["about"],
            }
        result.append(row)
    return result
