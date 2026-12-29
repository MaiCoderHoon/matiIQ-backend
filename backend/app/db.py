from functools import lru_cache
from typing import Any

import httpx

from app.errors import DatabaseError
from app.memory_db import InMemoryDb
from config import settings


class SupabaseClient:
    """Minimal async PostgREST client for Supabase."""

    def __init__(self, url: str, key: str) -> None:
        self.base_url = f"{url.rstrip('/')}/rest/v1"
        self.headers = {
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

    async def _request(
        self,
        method: str,
        table: str,
        *,
        params: dict[str, str] | None = None,
        payload: Any = None,
        prefer: str | None = None,
    ) -> list[dict[str, Any]]:
        headers = {**self.headers, **({"Prefer": prefer} if prefer else {})}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.request(
                    method,
                    f"{self.base_url}/{table}",
                    headers=headers,
                    params=params or {},
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise DatabaseError(f"could not reach the database: {type(exc).__name__}") from exc

        if resp.is_error:
            try:
                body = resp.json()
            except ValueError:
                body = {}
            if not isinstance(body, dict):
                body = {}
            raise DatabaseError(
                str(body.get("message") or f"database returned {resp.status_code}"),
                code=body.get("code"),
            )
        return resp.json() if resp.content else []

    async def select(
        self,
        table: str,
        params: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        return await self._request("GET", table, params=params)

    async def insert(
        self,
        table: str,
        payload: dict[str, Any] | list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        return await self._request(
            "POST", table, payload=payload, prefer="return=representation"
        )

    async def delete(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        """Delete the rows matching [params] and return them."""
        if not params:
            raise ValueError("delete needs a filter")
        return await self._request(
            "DELETE", table, params=params, prefer="return=representation"
        )

    async def prune(self, table: str, params: dict[str, str]) -> None:
        """Delete the rows matching [params], without reading them back."""
        if not params:
            raise ValueError("prune needs a filter")
        await self._request("DELETE", table, params=params, prefer="return=minimal")

    async def upsert(
        self,
        table: str,
        payload: dict[str, Any] | list[dict[str, Any]],
        *,
        on_conflict: str,
        ignore_existing: bool = False,
    ) -> None:
        """Insert rows; on a clash of the [on_conflict] columns, overwrite the
        stored row, or leave it alone with [ignore_existing]."""
        resolution = "ignore-duplicates" if ignore_existing else "merge-duplicates"
        await self._request(
            "POST",
            table,
            params={"on_conflict": on_conflict},
            payload=payload,
            prefer=f"resolution={resolution},return=minimal",
        )


Database = SupabaseClient | InMemoryDb


@lru_cache
def _demo_db() -> InMemoryDb:
    from app.demo_data import demo_tables, real_price_rows

    tables = demo_tables()
    if settings.demo_data == "real":
        tables["crop_prices"] = real_price_rows()
    return InMemoryDb(tables)


def data_source() -> str:
    """Where the data comes from: "demo", "supabase" or "missing". Real prices
    in demo mode still count as "demo", because the pools and soil are samples."""
    if settings.demo_data:
        return "demo"
    return "supabase" if settings.supabase_url and settings.supabase_key else "missing"


def get_db() -> Database:
    """FastAPI dependency returning the configured database."""
    source = data_source()
    if source == "demo":
        return _demo_db()
    if source == "missing":
        raise DatabaseError("SUPABASE_URL and SUPABASE_KEY are not set")
    return SupabaseClient(url=settings.supabase_url, key=settings.supabase_key)


def get_optional_db() -> Database | None:
    """Like [get_db], but None when no database is set up."""
    try:
        return get_db()
    except DatabaseError:
        return None
