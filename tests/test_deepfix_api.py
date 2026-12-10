from fastapi.testclient import TestClient

from studio.server import app

client = TestClient(app)


def test_produce_payload_carries_resolution_and_captions():
    r = client.post("/api/produce", json={
        "topic": "How gravity works explained for beginners", "niche": "science explained",
        "target_minutes": 0.5, "resolution": "1920x1080",
        "captions": {"mode": "burned", "preset": "pop"}, "music": {"mood": "upbeat"}, "force": True})
    assert r.status_code == 200
    job = client.get(f"/api/jobs/{r.json()['job_id']}").json()
    assert job["payload"]["resolution"] == "1920x1080"
    assert job["payload"]["captions"]["preset"] == "pop"
    assert job["payload"]["music"]["mood"] == "upbeat"
    client.post(f"/api/jobs/{job['id']}/cancel")


def test_openrouter_connect_status_disconnect(monkeypatch):
    import studio.publishing as pub
    monkeypatch.setattr(pub, "keychain_set", lambda a, s: False)
    monkeypatch.setattr(pub, "keychain_get", lambda a: None)
    # dev-file fallback must be enabled for this test env (store is the app store)
    client.post("/api/features", json={"key": "DEV_TOKEN_FILE", "value": "1"})
    r = client.post("/api/openrouter/connect", json={"api_key": "sk-or-test"})
    assert r.status_code == 200 and r.json()["connected"] is True
    st = client.get("/api/openrouter/status").json()
    assert st["connected"] is True and "sk-or" not in str(st)
    m = client.post("/api/openrouter/model", json={"model_id": "google/gemma-4-31b-it:free"})
    assert m.json()["model"] == "google/gemma-4-31b-it:free"
    client.post("/api/openrouter/disconnect")
    assert client.get("/api/openrouter/status").json()["connected"] is False
    client.post("/api/features", json={"key": "DEV_TOKEN_FILE", "value": "0"})


def test_activity_endpoint():
    ev = client.get("/api/activity").json()
    assert isinstance(ev, list)


def test_music_library_endpoint():
    r = client.get("/api/music").json()
    assert "generated_moods" in r and "calm" in r["generated_moods"]
