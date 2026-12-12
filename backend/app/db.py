from typing import Any

import httpx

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

    async def select(
        self,
        table: str,
        params: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{self.base_url}/{table}",
                headers=self.headers,
                params=params or {},
            )
            resp.raise_for_status()
            return resp.json()

    async def insert(
        self,
        table: str,
        payload: dict[str, Any] | list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        headers = {**self.headers, "Prefer": "return=representation"}
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{self.base_url}/{table}",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            return resp.json()

    async def update(
        self,
        table: str,
        payload: dict[str, Any],
        params: dict[str, str],
    ) -> list[dict[str, Any]]:
        headers = {**self.headers, "Prefer": "return=representation"}
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.patch(
                f"{self.base_url}/{table}",
                headers=headers,
                params=params,
                json=payload,
            )
            resp.raise_for_status()
            return resp.json()


def get_db() -> SupabaseClient:
    """FastAPI dependency returning a configured Supabase client."""
    return SupabaseClient(
        url=settings.require("SUPABASE_URL"),
        key=settings.require("SUPABASE_KEY"),
    )
