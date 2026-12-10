from fastapi.testclient import TestClient

from studio.server import app

client = TestClient(app)


def test_features_toggle_roundtrip():
    f = client.get("/api/features").json()
    assert f["AUTO_UPLOAD"] in ("0", "1")
    r = client.post("/api/features", json={"key": "AUTO_UPLOAD", "value": "0"})
    assert r.json()["value"] == "0"
    client.post("/api/features", json={"key": "AUTO_UPLOAD", "value": "1"})


def test_competitor_create_and_research():
    r = client.post("/api/competitors", json={"name": "Test Rival", "channel_url": "https://youtube.com/@rivalUC1234567890123456789012"})
    assert r.status_code == 200
    rss = r.json()["rss_url"]
    assert "feeds/videos.xml" in rss
    rep = client.post("/api/research/report", json={"topic": "How gravity works explained for beginners",
                                                    "niche": "science explained", "queue": True})
    assert rep.status_code == 200
    body = rep.json()
    assert body["report"]["tier"] in ("heuristic", "rss-import", "api")
    assert body["idea_id"]
    ideas = client.get("/api/ideas").json()
    assert any(i["topic"].startswith("How gravity") for i in ideas)


def test_analytics_and_health_shapes():
    a = client.get("/api/analytics").json()
    assert "insights" in a and "videos" in a
    h = client.get("/api/health/full").json()
    assert h["counts"]["channels"] >= 1 and "benchmarks" in h
    assert client.get("/api/youtube/status").status_code == 200
    assert client.post("/api/youtube/auth-url", json={}).status_code in (400, 200)


def test_schedule_and_emergency_stop():
    s = client.post("/api/schedules", json={"kind": "research", "config": {"interval_hours": 24}, "enabled": True})
    assert s.status_code == 200
    scheds = client.get("/api/schedules").json()
    assert any(x["kind"] == "research" for x in scheds)
    assert client.post("/api/autopilot/emergency-stop").json()["autopilot"] == "stopped"


def test_frontend_has_all_views():
    html = client.get("/").text
    if 'id="root"' in html and "/assets/" in html:
        return  # React build served (views are client-rendered)
    for view in ["overview", "wizard", "studio", "queue", "research", "autopilot",
                 "videos", "analytics", "strategy", "models", "health", "settings"]:
        assert f'id="view-{view}"' in html, view
    assert "STRICT_FREE_MODE" in html
