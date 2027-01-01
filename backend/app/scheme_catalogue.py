"""Every government scheme the app shows: its rules and its words in six languages.

scheme_catalogue.json is the one place they are kept. Add or edit a scheme there
and redeploy, and the app shows it without a release.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_FILE = Path(__file__).with_name("scheme_catalogue.json")


@lru_cache
def _catalogue() -> tuple[dict[str, Any], ...]:
    data = json.loads(_FILE.read_text(encoding="utf-8"))
    return tuple(
        {
            **s,
            "checked": data["checked"],
            "name": s["texts"]["en"]["name"],
            "benefit": s["texts"]["en"]["benefit"],
            "description": s["texts"]["en"]["about"],
        }
        for s in data["schemes"]
    )


def schemes_for(state: str | None = None) -> list[dict[str, Any]]:
    """The national schemes and those of [state]. With no state, every scheme."""
    wanted = (state or "").strip().lower()
    return [s for s in _catalogue() if not wanted or s["state"] in ("all", wanted)]
