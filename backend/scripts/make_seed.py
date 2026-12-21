"""Writes supabase/seed.sql from app/demo_data.py.

Run from backend/:  python -m scripts.make_seed
"""

import json
from datetime import date
from pathlib import Path
from typing import Any

from app.demo_data import demo_tables

SEED_FILE = Path(__file__).resolve().parents[2] / "supabase" / "seed.sql"

_HEADER = """\
-- SAMPLE DATA for trying the backend on a new Supabase project. Not real prices,
-- farmers or soil tests. Written by backend/scripts/make_seed.py: do not edit.
-- Safe to run more than once: rows that are already there are left alone, but
-- for the columns that later migrations added, which are filled in.
"""

# Columns added after the first seed, refreshed on rows that are already there,
# with the columns that identify a row.
_REFRESH: dict[str, tuple[str, list[str]]] = {
    "mandis": ("id", ["kind", "storage_cost_per_quintal", "fee_percent"]),
    "pools": ("id", ["truck_cost_rupees", "solo_rupees_per_quintal"]),
    "msp_prices": ("crop, season", ["price_per_quintal"]),
}


def _literal(column: str, value: Any) -> str:
    if value is None:
        return "null"
    if column == "date":
        # Relative, so the prices are always up to date when the file is run.
        return f"current_date - {(date.today() - date.fromisoformat(value)).days}"
    if isinstance(value, dict):
        return "'" + json.dumps(value, ensure_ascii=False).replace("'", "''") + "'::jsonb"
    if isinstance(value, list):
        return "array[" + ", ".join(_literal("", v) for v in value) + "]::text[]"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def seed_sql() -> str:
    parts = [_HEADER]
    for table, rows in demo_tables().items():
        # The database sets created_at, and adds up quantity_kg and status from
        # the members as they are inserted.
        skip = {"created_at"} | ({"quantity_kg", "status"} if table == "pools" else set())
        columns = [c for c in rows[0] if c not in skip]
        values = ",\n".join(
            "    (" + ", ".join(_literal(c, row[c]) for c in columns) + ")" for row in rows
        )
        if table in _REFRESH:
            key, refreshed = _REFRESH[table]
            sets = ", ".join(f"{c} = excluded.{c}" for c in refreshed)
            conflict = f"on conflict ({key}) do update set {sets};\n"
        else:
            conflict = "on conflict do nothing;\n"
        parts.append(f"insert into {table} ({', '.join(columns)}) values\n{values}\n{conflict}")
    return "\n".join(parts)


if __name__ == "__main__":
    SEED_FILE.write_text(seed_sql(), encoding="utf-8", newline="\n")
    print(f"wrote {SEED_FILE}")
