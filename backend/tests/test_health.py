import pytest
from fastapi.testclient import TestClient

from app.main import app
from config import Settings, settings


def test_health() -> None:
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_health_whatsapp_calling_is_off_when_unset() -> None:
    response = TestClient(app).get("/health")
    assert response.json() == {"status": "ok", "whatsapp_calling": False}


@pytest.mark.parametrize("value", ["true", "TRUE", "True", "1"])
def test_health_whatsapp_calling_is_on(monkeypatch, value: str) -> None:
    monkeypatch.setattr(settings, "whatsapp_calling_enabled", value)
    response = TestClient(app).get("/health")
    assert response.json() == {"status": "ok", "whatsapp_calling": True}


@pytest.mark.parametrize("value", ["false", "0", "yes", "on", "enabled", "2", ""])
def test_health_whatsapp_calling_is_off_for_any_other_value(
    monkeypatch, value: str
) -> None:
    monkeypatch.setattr(settings, "whatsapp_calling_enabled", value)
    assert TestClient(app).get("/health").json()["whatsapp_calling"] is False


def test_whatsapp_calling_reads_the_environment_variable(monkeypatch) -> None:
    monkeypatch.setenv("WHATSAPP_CALLING_ENABLED", "true")
    assert Settings(_env_file=None).whatsapp_calling is True
    monkeypatch.delenv("WHATSAPP_CALLING_ENABLED")
    assert Settings(_env_file=None).whatsapp_calling is False
