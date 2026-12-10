from fastapi.testclient import TestClient

from studio.server import app

client = TestClient(app)


def test_health_and_hardware():
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True
    hw = client.get("/api/hardware").json()
    assert hw["tier"] in ("entry", "balanced", "professional", "studio")
    assert hw["total_ram_gb"] > 0


def test_models_and_settings_roundtrip():
    models = client.get("/api/models").json()
    assert any(m["id"] == "flux.2-klein-4b" for m in models)
    s = client.get("/api/settings").json()
    assert "STRICT_FREE_MODE" in s


def test_ui_served():
    r = client.get("/")
    assert r.status_code == 200
    assert "Autonomous YouTube Studio" in r.text
