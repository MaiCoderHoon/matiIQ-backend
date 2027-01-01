"""An in-memory stand-in for Supabase, for demo mode and the tests.

Covers the parts of PostgREST the routers use, plus the two database rules they
lean on: a pool member must be a known user, and adding a member updates the
pool's total (see supabase/migrations/0004_match_app_models.sql).
"""

import re
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.errors import DatabaseError

Row = dict[str, Any]


def _matches(row: Row, column: str, condition: str) -> bool:
    operator, _, target = condition.partition(".")
    if operator == "ilike":
        # Case-insensitive; "*" is PostgREST's wildcard.
        pattern = re.compile(
            ".*".join(re.escape(part) for part in target.split("*")), re.IGNORECASE
        )
        return pattern.fullmatch(str(row.get(column))) is not None
    if operator == "in":
        return str(row.get(column)) in re.findall(r'"([^"]*)"', target)
    if operator == "not":
        return not _matches(row, column, target)
    if operator in ("lt", "gte"):
        value = str(row.get(column))
        return value < target if operator == "lt" else value >= target
    if operator != "eq":
        raise NotImplementedError(f"filter not supported in memory: {condition}")
    return str(row.get(column)) == target


class InMemoryDb:
    def __init__(self, tables: dict[str, list[Row]] | None = None) -> None:
        self.tables: dict[str, list[Row]] = deepcopy(tables or {})

    def _filter(self, table: str, params: dict[str, str]) -> list[Row]:
        rows = self.tables.setdefault(table, [])
        for key, value in params.items():
            if key in {"order", "limit", "offset", "select"}:
                continue
            if key == "or":
                clauses = [c.split(".", 1) for c in value.strip("()").split(",")]
                rows = [r for r in rows if any(_matches(r, c, v) for c, v in clauses)]
            else:
                rows = [r for r in rows if _matches(r, key, value)]
        return rows

    async def select(self, table: str, params: dict[str, str] | None = None) -> list[Row]:
        params = params or {}
        rows = list(self._filter(table, params))
        if "order" in params:
            column, _, direction = params["order"].partition(".")
            rows.sort(key=lambda r: str(r.get(column, "")), reverse=direction == "desc")
        rows = rows[int(params.get("offset", 0)) :]
        if "limit" in params:
            rows = rows[: int(params["limit"])]
        return deepcopy(rows)

    async def insert(self, table: str, payload: Row | list[Row]) -> list[Row]:
        added = []
        for item in payload if isinstance(payload, list) else [payload]:
            if table == "pool_members" and not any(
                u["id"] == item["user_id"] for u in self.tables.get("users", [])
            ):
                raise DatabaseError("pool_members_user_id_fkey", code="23503")
            row = {
                "id": str(uuid4()),
                "created_at": datetime.now(timezone.utc).isoformat(),
                **deepcopy(item),
            }
            self.tables.setdefault(table, []).append(row)
            added.append(deepcopy(row))
            if table == "pool_members":
                self._update_pool_total(row["pool_id"])
        return added

    async def delete(self, table: str, params: dict[str, str]) -> list[Row]:
        if not params:
            raise ValueError("delete needs a filter")
        gone = self._filter(table, params)
        self.tables[table] = [r for r in self.tables[table] if r not in gone]
        return deepcopy(gone)

    async def upsert(
        self,
        table: str,
        payload: Row | list[Row],
        *,
        on_conflict: str,
        ignore_existing: bool = False,
    ) -> None:
        keys = on_conflict.split(",")
        for item in payload if isinstance(payload, list) else [payload]:
            existing = next(
                (
                    r
                    for r in self.tables.setdefault(table, [])
                    if all(r.get(k) == item.get(k) for k in keys)
                ),
                None,
            )
            if existing is None:
                await self.insert(table, item)
            elif not ignore_existing:
                existing.update(deepcopy(item))

    def _update_pool_total(self, pool_id: str) -> None:
        total = sum(
            m["quantity_kg"] for m in self.tables["pool_members"] if m["pool_id"] == pool_id
        )
        for pool in self.tables.get("pools", []):
            if pool["id"] == pool_id:
                pool["quantity_kg"] = total
                pool["status"] = "full" if total >= pool.get("target_kg", 10000) else "open"
