from copy import deepcopy
from typing import Any
from uuid import uuid4

import pytest

from app.main import app, rate_limiter


class FakeSupabaseClient:
    """In-memory PostgREST stand-in for route tests."""

    def __init__(self, tables: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = deepcopy(tables or {})

    async def select(
        self,
        table: str,
        params: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        rows = [deepcopy(r) for r in self.tables.get(table, [])]
        params = params or {}
        for key, value in params.items():
            if key in {"order", "limit"}:
                continue
            if key == "or":
                # Support simple "(state.eq.x,state.eq.all)" filter used in /schemes.
                inner = value.strip("()")
                clauses = inner.split(",")
                matched = []
                for row in rows:
                    for clause in clauses:
                        col, op, target = clause.split(".", 2)
                        if op == "eq" and str(row.get(col, "")).lower() == target.lower():
                            matched.append(row)
                            break
                rows = matched
            elif value.startswith("eq."):
                target = value[3:]
                rows = [r for r in rows if str(r.get(key, "")) == target]

        if "order" in params:
            col, _, direction = params["order"].partition(".")
            rows.sort(key=lambda r: str(r.get(col, "")), reverse=(direction == "desc"))
        if "limit" in params:
            rows = rows[: int(params["limit"])]
        return rows

    async def insert(
        self,
        table: str,
        payload: dict[str, Any] | list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        items = payload if isinstance(payload, list) else [payload]
        inserted: list[dict[str, Any]] = []
        bucket = self.tables.setdefault(table, [])
        for item in items:
            row = deepcopy(item)
            row.setdefault("id", str(uuid4()))
            bucket.append(row)
            inserted.append(deepcopy(row))
        return inserted

    async def update(
        self,
        table: str,
        payload: dict[str, Any],
        params: dict[str, str],
    ) -> list[dict[str, Any]]:
        updated: list[dict[str, Any]] = []
        for row in self.tables.get(table, []):
            matches = all(
                str(row.get(k, "")) == v[3:]
                for k, v in params.items()
                if v.startswith("eq.")
            )
            if matches:
                row.update(deepcopy(payload))
                updated.append(deepcopy(row))
        return updated


@pytest.fixture(autouse=True)
def _reset_app_state():
    rate_limiter.max_requests = 60
    rate_limiter.window_seconds = 60
    rate_limiter.reset()
    yield
    app.dependency_overrides.clear()
    rate_limiter.max_requests = 60
    rate_limiter.window_seconds = 60
    rate_limiter.reset()
