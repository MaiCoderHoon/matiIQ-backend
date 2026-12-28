"""Times a few small data.gov.in requests to find what is slow.

Run from backend/:  python -m scripts.check_api
Never prints the key.
"""

import time

import httpx

from config import settings

DAILY = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"
HISTORY = "https://api.data.gov.in/resource/35985678-0d79-46b4-9ed6-6f13308a1d24"
PLACE = {
    "filters[State]": "Odisha",
    "filters[District]": "Bargarh",
    "filters[Commodity]": "Tomato",
}
RANGE = {"range[Arrival_Date][gte]": "2024-01-01", "range[Arrival_Date][lte]": "2026-12-22"}
TESTS = [
    ("1 today's prices, 1 row", DAILY, {"limit": 1}),
    ("2 history, 10 rows, no filters", HISTORY, {"limit": 10}),
    ("3 history, Bargarh tomato, 10 rows", HISTORY, {**PLACE, "limit": 10}),
    ("4 same + date range, 10 rows", HISTORY, {**PLACE, **RANGE, "limit": 10}),
    ("5 same + date range, 200 rows", HISTORY, {**PLACE, **RANGE, "limit": 200}),
]


def main() -> None:
    key = (settings.data_gov_api_key or "").strip()
    print(f"key loaded: {'yes, ' + str(len(key)) + ' characters' if key else 'NO, check backend/.env'}")
    with httpx.Client(timeout=httpx.Timeout(45.0, connect=15.0)) as client:
        for name, url, params in TESTS:
            start = time.time()
            try:
                resp = client.get(url, params={"api-key": key, "format": "json", **params})
                body = resp.json() if resp.status_code == 200 else {}
                result = (f"HTTP {resp.status_code}, total {body.get('total')}, "
                          f"got {len(body.get('records') or [])} rows")
            except Exception as error:  # noqa: BLE001 - show any failure, never the URL
                result = f"FAILED: {type(error).__name__}"
            print(f"{name:<38} {time.time() - start:5.1f} s   {result}", flush=True)


if __name__ == "__main__":
    main()
