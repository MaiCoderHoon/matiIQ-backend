"""Saves real answers of this API for the app's tests, so a change here that the
app cannot read fails a test there.

Run from backend/, with the app's repository cloned next to this one:
    python -m scripts.make_app_fixtures ../../matiIQ/app/test/fixtures/backend
"""

import json
import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.districts import DISTRICTS
from app.main import ai_rate_limiter, app
from app.routers import alerts, chat, diagnose, soil, weather
from app.services import agent
from app.services.crops import Season
from config import settings

FARMER = {"X-User-Id": "11111111-1111-4111-8111-111111111111"}


async def _weather(lat: float, lon: float) -> dict[str, Any]:
    return {
        "latitude": lat,
        "longitude": lon,
        "timezone": "Asia/Kolkata",
        "current": {"temperature_2m": 23.6, "weather_code": 2},
        "daily": {"precipitation_sum": [0, 70.5, 0], "temperature_2m_max": [28, 29, 30]},
    }


async def _transcribe(**_kwargs: Any) -> str:
    return "आज धान का भाव क्या है?"


def main(folder: Path) -> None:
    # Sample data, and no real service is called.
    settings.demo_data = True
    settings.groq_api_key = settings.gemini_api_key = None
    for module in (weather, alerts, agent, soil):
        module.fetch_open_meteo = _weather
    chat.transcribe_audio = _transcribe
    ai_rate_limiter.max_requests = 100
    client = TestClient(app)

    def save(name: str, response: Any) -> None:
        write(name, response.json())

    def write(name: str, answer: Any) -> None:
        text = json.dumps(answer, ensure_ascii=False, indent=1)
        (folder / f"{name}.json").write_text(text + "\n", encoding="utf-8", newline="\n")

    folder.mkdir(parents=True, exist_ok=True)
    save("status", client.get("/status"))
    save("mandi_paddy", client.get("/mandis/prices?crop=paddy"))
    save("soil_koraput", client.get("/soil/profile?district=koraput"))
    # Every answer in one file. The month must not matter, so no forecast fit.
    advice = {
        f"{district}_{season.value}": client.get(
            "/soil/advice", params={"district": district, "season": season.value}
        ).json()
        for district in DISTRICTS
        for season in Season
    }
    for answer in advice.values():
        answer.update(isCurrentSeason=False, forecast=None)
        for match in answer["matches"]:
            match["forecastFit"] = "unknown"
    write("crop_advice", advice)
    save("schemes", client.get("/schemes"))
    save("weather", client.get("/weather"))
    save("alerts", client.get("/alerts"))

    pools = client.get("/pools").json()
    bheden = next(p["id"] for p in pools if p["villageNames"]["english"] == "Bheden")
    for name in ("pool_joined", "pool_refused"):
        save(name, client.post(f"/pools/{bheden}/join", json={"quantityKg": 200}, headers=FARMER))
    save("pools", client.get("/pools"))

    question = {"text": "Should I sell my paddy now?", "language": "en"}
    save("chat_text", client.post("/chat/text", json=question))
    audio = {"audio": ("question.wav", b"sound", "audio/wav")}
    save("chat_voice", client.post("/chat/voice", files=audio, data={"language": "hi"}))

    # A clear photo, one that is fairly sure, and a blurred one.
    answers = {
        "riceBlast": {"scores": {"riceBlast": 0.96, "brownSpot": 0.04}, "photoQuality": "good"},
        "brownSpot": {"scores": {"brownSpot": 0.85, "riceBlast": 0.15}, "photoQuality": "good"},
        "unknown": {"scores": {"riceBlast": 0.9, "healthy": 0.1}, "photoQuality": "poor"},
    }
    for disease, answer in answers.items():

        async def model(_image: bytes, _type: str, answer: dict = answer) -> dict[str, Any]:
            return answer

        diagnose.diagnose_with_gemini = model
        photo = {"photo": ("leaf.jpg", b"photo", "image/jpeg")}
        save(f"diagnosis_{disease}", client.post("/diagnose", files=photo))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
