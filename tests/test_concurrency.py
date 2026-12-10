"""F0 regression: the production log showed sqlite3.InterfaceError when the
dashboard polled API+media in parallel (one shared connection across threads).
This test hammers the app from many threads and also writes concurrently —
any 500 or 'database is locked'/'bad parameter' failure fails the suite.
"""
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from studio.server import app, store


def _client():
    return TestClient(app)


def test_parallel_reads_no_500():
    paths = ["/api/health", "/api/features", "/api/videos", "/api/jobs",
             "/api/hardware", "/api/competitors", "/api/ideas", "/api/analytics",
             "/api/health/full", "/api/models", "/api/benchmarks", "/"]

    def hit(i):
        with _client() as c:
            r = c.get(paths[i % len(paths)])
            return r.status_code

    with ThreadPoolExecutor(max_workers=12) as ex:
        codes = list(ex.map(hit, range(240)))
    assert all(c == 200 for c in codes), [c for c in codes if c != 200][:10]


def test_parallel_writes_no_errors():
    def write(i):
        store.set_feature(f"STRESS_{i}", "1")
        return store.get_setting(f"STRESS_{i}")

    with ThreadPoolExecutor(max_workers=10) as ex:
        vals = list(ex.map(write, range(60)))
    assert all(v == "1" for v in vals)


def test_existing_videos_media_serves():
    videos = store.list_videos(limit=50)
    if not videos:
        return  # fresh CI checkout: nothing rendered yet
    with _client() as c:
        for v in videos:
            if v.get("path"):
                r = c.get(f"/media/{v['id']}/final.mp4")
                assert r.status_code in (200, 206), (v["id"], r.status_code)
            if v.get("thumbnail_path"):
                r = c.get(f"/media/{v['id']}/thumbnail.png")
                assert r.status_code == 200, (v["id"], r.status_code)
