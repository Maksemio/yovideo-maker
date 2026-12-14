"""SQLite persistence: channels, jobs (durable/checkpointed), videos, assets,
experiments. Single-file DB = trivial backup/export. WAL for crash safety.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path


def default_data_dir() -> Path:
    env = os.environ.get("STUDIO_DATA_DIR")
    if env:
        return Path(env)
    home = Path.home()
    if os.name == "posix" and Path("/Library").exists():
        return Path("data")  # repo-local for dev; packaged app overrides via env
    return Path("data")


SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, niche TEXT DEFAULT '',
    language TEXT DEFAULT 'en', locked INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, channel_id TEXT NOT NULL REFERENCES channels(id),
    kind TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
    payload TEXT NOT NULL DEFAULT '{}', checkpoint TEXT NOT NULL DEFAULT '{}',
    idempotency_key TEXT UNIQUE, attempts INTEGER DEFAULT 0,
    error TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY, channel_id TEXT NOT NULL REFERENCES channels(id),
    job_id TEXT, title TEXT, topic TEXT, status TEXT NOT NULL DEFAULT 'draft',
    duration_sec REAL, path TEXT, thumbnail_path TEXT, quality_score REAL,
    metadata TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY, video_id TEXT NOT NULL REFERENCES videos(id),
    scene_index INTEGER, kind TEXT NOT NULL, path TEXT NOT NULL,
    provenance TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
    id TEXT PRIMARY KEY, video_id TEXT NOT NULL REFERENCES videos(id),
    performance_snapshot TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS experiments (
    id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, hypothesis TEXT,
    changed_variable TEXT, expected TEXT, observed TEXT, decision TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_benchmarks (
    id TEXT PRIMARY KEY, model_id TEXT NOT NULL, kind TEXT NOT NULL,
    ok INTEGER NOT NULL, metrics TEXT NOT NULL DEFAULT '{}',
    error TEXT, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS competitors (
    id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, name TEXT NOT NULL,
    channel_url TEXT DEFAULT '', rss_url TEXT DEFAULT '', source TEXT DEFAULT 'manual',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS competitor_videos (
    id TEXT PRIMARY KEY, competitor_id TEXT NOT NULL REFERENCES competitors(id),
    external_id TEXT NOT NULL, title TEXT DEFAULT '', url TEXT DEFAULT '',
    published_at TEXT DEFAULT '', raw TEXT NOT NULL DEFAULT '{}',
    first_seen REAL NOT NULL, last_seen REAL NOT NULL,
    UNIQUE(competitor_id, external_id)
);
CREATE TABLE IF NOT EXISTS competitor_snapshots (
    id TEXT PRIMARY KEY, competitor_video_id TEXT NOT NULL REFERENCES competitor_videos(id),
    views INTEGER DEFAULT 0, likes INTEGER DEFAULT 0, comments INTEGER DEFAULT 0,
    observed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS research_reports (
    id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, topic TEXT NOT NULL,
    tier TEXT NOT NULL, report TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS schedules (
    id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, kind TEXT NOT NULL,
    config TEXT NOT NULL DEFAULT '{}', enabled INTEGER DEFAULT 1,
    last_run_at REAL, created_at REAL NOT NULL, UNIQUE(channel_id, kind)
);
CREATE TABLE IF NOT EXISTS performance_snapshots (
    id TEXT PRIMARY KEY, video_id TEXT NOT NULL REFERENCES videos(id),
    checkpoint TEXT NOT NULL, metrics TEXT NOT NULL DEFAULT '{}',
    source TEXT NOT NULL DEFAULT 'manual-import', created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS publish_records (
    id TEXT PRIMARY KEY, video_id TEXT NOT NULL REFERENCES videos(id),
    provider TEXT NOT NULL, status TEXT NOT NULL, external_id TEXT DEFAULT '',
    url TEXT DEFAULT '', visibility TEXT DEFAULT 'private', detail TEXT DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ideas (
    id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, topic TEXT NOT NULL,
    score REAL, report TEXT NOT NULL DEFAULT '{}', status TEXT DEFAULT 'queued',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS activity_events (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, actor TEXT DEFAULT 'manual',
    channel_id TEXT, video_id TEXT, job_id TEXT, message TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS download_jobs (
    id TEXT PRIMARY KEY, model_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
    downloaded_gb REAL DEFAULT 0, size_gb REAL DEFAULT 0, error TEXT,
    created_at REAL NOT NULL, updated_at REAL NOT NULL
);
"""


class Store:
    """Thread-safe store: every thread gets its OWN SQLite connection
    (thread-local). A single shared connection corrupted under the web
    server's threadpool + autopilot + pipeline threads
    (sqlite3.InterfaceError in production logs). WAL + busy_timeout make
    concurrent readers/writers safe."""

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = (data_dir or default_data_dir()).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "studio.sqlite3"
        self._local = threading.local()
        conn = self._new_conn()
        conn.executescript(SCHEMA)
        conn.commit()
        self._local.conn = conn
        self._ensure_columns()

    def _new_conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path, timeout=30.0)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=30000")
        return c

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = self._new_conn()
            self._local.conn = c
        return c

    def _ensure_columns(self):
        """Additive migrations for existing DBs (fresh DBs already have SCHEMA)."""
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(channels)")}
        for name, ddl in [("brand_json", "TEXT DEFAULT '{}'"),
                          ("schedule_json", "TEXT DEFAULT '{}'"),
                          ("permissions_json", "TEXT DEFAULT '{}'")]:
            if name not in cols:
                self.conn.execute(f"ALTER TABLE channels ADD COLUMN {name} {ddl}")
        for _col, _ddl in (("video_id", "TEXT"), ("variant", "TEXT")):
            _cols = {r[1] for r in self.conn.execute("PRAGMA table_info(experiments)").fetchall()}
            if _col not in _cols:
                try:
                    self.conn.execute(f"ALTER TABLE experiments ADD COLUMN {_col} {_ddl}")
                except Exception:
                    pass
        vcols = {r["name"] for r in self.conn.execute("PRAGMA table_info(videos)")}
        if "published_at" not in vcols:
            self.conn.execute("ALTER TABLE videos ADD COLUMN published_at REAL")
        self.conn.commit()

    # -- settings ---------------------------------------------------------
    def get_setting(self, key: str, default=None):
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str):
        self.conn.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()

    @property
    def strict_free_mode(self) -> bool:
        return self.get_setting("STRICT_FREE_MODE", "1") == "1"

    # -- channels ---------------------------------------------------------
    def _chan(self, row) -> dict | None:
        """Normalize a channel row: *_json TEXT columns -> parsed objects.
        (Previously only update_channel parsed them; pipeline/UI reads got
        raw strings and brand settings were silently inert.)"""
        if not row:
            return None
        d = dict(row)
        for k in ("brand_json", "schedule_json", "permissions_json"):
            v = d.get(k)
            if isinstance(v, str):
                try:
                    d[k] = json.loads(v or "{}")
                except Exception:
                    d[k] = {}
            elif v is None:
                d[k] = {}
        return d

    def create_channel(self, name: str, niche: str = "", language: str = "en") -> dict:
        cid = uuid.uuid4().hex[:12]
        self.conn.execute(
            "INSERT INTO channels(id,name,niche,language,created_at) VALUES(?,?,?,?,?)",
            (cid, name, niche, language, time.time()),
        )
        self.conn.commit()
        return self.get_channel(cid)

    def get_channel(self, channel_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM channels WHERE id=?", (channel_id,)).fetchone()
        return self._chan(row)

    def list_channels(self) -> list[dict]:
        return [self._chan(r) for r in self.conn.execute("SELECT * FROM channels ORDER BY created_at")]

    def ensure_default_channel(self) -> dict:
        chans = self.list_channels()
        if chans:
            return chans[0]
        return self.create_channel("My Channel", niche="general knowledge", language="en")

    # -- jobs -------------------------------------------------------------
    def create_job(self, channel_id: str, kind: str, payload: dict, idempotency_key: str | None = None) -> dict:
        if idempotency_key:
            existing = self.conn.execute(
                "SELECT id FROM jobs WHERE idempotency_key=?", (idempotency_key,)).fetchone()
            if existing:
                _ex = self.get_job(existing["id"])
                if _ex and _ex.get("state") in ("cancelled", "failed", "paused"):
                    # Poison-pill guard: a dead job must never block its idea
                    # forever — reset to queued (checkpoint preserved for resume)
                    self.conn.execute(
                        "UPDATE jobs SET state='queued', error=NULL, updated_at=? WHERE id=?",
                        (time.time(), existing["id"]))
                    self.conn.commit()
                    _ex = self.get_job(existing["id"])
                return _ex  # idempotent: never poison-pill
        jid = uuid.uuid4().hex[:16]
        now = time.time()
        self.conn.execute(
            "INSERT INTO jobs(id,channel_id,kind,state,payload,idempotency_key,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (jid, channel_id, kind, "queued", json.dumps(payload), idempotency_key, now, now),
        )
        self.conn.commit()
        return self.get_job(jid)

    def get_job(self, job_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["payload"] = json.loads(d["payload"] or "{}")
        d["checkpoint"] = json.loads(d["checkpoint"] or "{}")
        return d

    def list_jobs(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d["payload"] or "{}")
            d["checkpoint"] = json.loads(d["checkpoint"] or "{}")
            out.append(d)
        return out

    def update_job(self, job_id: str, **kw):
        cols, vals = [], []
        for k, v in kw.items():
            if k in ("payload", "checkpoint"):
                v = json.dumps(v)
            cols.append(f"{k}=?")
            vals.append(v)
        cols.append("updated_at=?")
        vals.append(time.time())
        vals.append(job_id)
        self.conn.execute(f"UPDATE jobs SET {','.join(cols)} WHERE id=?", vals)
        self.conn.commit()

    def recover_interrupted(self) -> list[str]:
        """On startup: running -> queued (checkpoint preserved). Idempotent.
        Returns the recovered job ids (boot dispatch resumes ONLY these)."""
        ids = [r[0] for r in self.conn.execute("SELECT id FROM jobs WHERE state='running'").fetchall()]
        self.conn.execute(
            "UPDATE jobs SET state='queued', updated_at=? WHERE state='running'", (time.time(),)
        )
        self.conn.commit()
        return ids

    # -- videos / assets --------------------------------------------------
    def create_video(self, channel_id: str, job_id: str, topic: str, title: str = "") -> str:
        vid = uuid.uuid4().hex[:16]
        self.conn.execute(
            "INSERT INTO videos(id,channel_id,job_id,title,topic,status,created_at) VALUES(?,?,?,?,?,?,?)",
            (vid, channel_id, job_id, title, topic, "producing", time.time()),
        )
        self.conn.commit()
        return vid

    def update_video(self, video_id: str, **kw):
        cols, vals = [], []
        for k, v in kw.items():
            if k == "metadata":
                v = json.dumps(v)
            cols.append(f"{k}=?")
            vals.append(v)
        if cols:
            vals.append(video_id)
            self.conn.execute(f"UPDATE videos SET {','.join(cols)} WHERE id=?", vals)
            self.conn.commit()

    def get_video(self, video_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["metadata"] = json.loads(d["metadata"] or "{}")
        return d

    def list_videos(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM videos ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["metadata"] = json.loads(d["metadata"] or "{}")
            out.append(d)
        return out

    def add_asset(self, video_id: str, kind: str, path: str, scene_index: int | None = None, provenance: dict | None = None) -> str:
        aid = uuid.uuid4().hex[:16]
        self.conn.execute(
            "INSERT INTO assets(id,video_id,scene_index,kind,path,provenance,created_at) VALUES(?,?,?,?,?,?,?)",
            (aid, video_id, scene_index, kind, path, json.dumps(provenance or {}), time.time()),
        )
        self.conn.commit()
        return aid

    def list_assets(self, video_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM assets WHERE video_id=? ORDER BY scene_index, created_at", (video_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["provenance"] = json.loads(d["provenance"] or "{}")
            out.append(d)
        return out

    # -- benchmarks -------------------------------------------------------
    def record_benchmark(self, model_id: str, kind: str, ok: bool, metrics: dict | None = None, error: str | None = None) -> str:
        bid = uuid.uuid4().hex[:16]
        self.conn.execute(
            "INSERT INTO model_benchmarks(id,model_id,kind,ok,metrics,error,created_at) VALUES(?,?,?,?,?,?,?)",
            (bid, model_id, kind, 1 if ok else 0, json.dumps(metrics or {}), error, time.time()),
        )
        self.conn.commit()
        return bid

    def latest_benchmarks(self) -> dict[str, dict]:
        """model_id -> latest benchmark row."""
        rows = self.conn.execute(
            "SELECT * FROM model_benchmarks ORDER BY created_at DESC").fetchall()
        out: dict[str, dict] = {}
        for r in rows:
            d = dict(r)
            if d["model_id"] not in out:
                d["metrics"] = json.loads(d["metrics"] or "{}")
                out[d["model_id"]] = d
        return out

    # -- channel identity extensions --------------------------------------
    def update_channel(self, channel_id: str, **kw):
        cols, vals = [], []
        for k, v in kw.items():
            if k.endswith("_json") and isinstance(v, (dict, list)):
                v = json.dumps(v)
            cols.append(f"{k}=?")
            vals.append(v)
        if cols:
            vals.append(channel_id)
            self.conn.execute(f"UPDATE channels SET {','.join(cols)} WHERE id=?", vals)
            self.conn.commit()
        return self.get_channel(channel_id)

    # -- feature settings (toggles) ---------------------------------------
    def feature(self, key: str, default: str) -> str:
        return self.get_setting(key, default)

    def set_feature(self, key: str, value: str):
        self.set_setting(key, value)

    # -- competitors / research -------------------------------------------
    def add_competitor(self, channel_id: str, name: str, channel_url: str = "", rss_url: str = "", source: str = "manual") -> dict:
        cid = uuid.uuid4().hex[:16]
        self.conn.execute(
            "INSERT INTO competitors(id,channel_id,name,channel_url,rss_url,source,created_at) VALUES(?,?,?,?,?,?,?)",
            (cid, channel_id, name, channel_url, rss_url, source, time.time()))
        self.conn.commit()
        return self.get_competitor(cid)

    def get_competitor(self, cid: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM competitors WHERE id=?", (cid,)).fetchone()
        return dict(r) if r else None

    def list_competitors(self, channel_id: str | None = None) -> list[dict]:
        if channel_id:
            rows = self.conn.execute("SELECT * FROM competitors WHERE channel_id=? ORDER BY created_at", (channel_id,)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM competitors ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    _METRIC_KEYS = ("views", "likes", "comments", "duration_sec", "tags", "ctr_percent", "velocity_per_day")

    def upsert_competitor_video(self, competitor_id: str, external_id: str, title: str = "", url: str = "", published_at: str = "", raw: dict | None = None) -> None:
        """Merge-not-clobber: an RSS poll (title-only raw) must never erase
        API/CSV metrics already stored for this video."""
        now = time.time()
        new_raw = dict(raw or {})
        existing = self.conn.execute(
            "SELECT raw FROM competitor_videos WHERE competitor_id=? AND external_id=?",
            (competitor_id, external_id)).fetchone()
        if existing:
            try:
                old_raw = json.loads(existing[0] or "{}")
            except Exception:
                old_raw = {}
            for k in self._METRIC_KEYS:
                if k not in new_raw and old_raw.get(k) is not None:
                    new_raw[k] = old_raw[k]
        self.conn.execute(
            "INSERT INTO competitor_videos(id,competitor_id,external_id,title,url,published_at,raw,first_seen,last_seen) "
            "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(competitor_id,external_id) DO UPDATE SET "
            "title=excluded.title, url=excluded.url, published_at=excluded.published_at, raw=excluded.raw, last_seen=excluded.last_seen",
            (uuid.uuid4().hex[:16], competitor_id, external_id, title, url, published_at, json.dumps(new_raw), now, now))
        self.conn.commit()

    def add_competitor_snapshot(self, competitor_id: str, external_id: str, views: int, likes: int = 0, comments: int = 0) -> None:
        row = self.conn.execute("SELECT id FROM competitor_videos WHERE competitor_id=? AND external_id=?",
                                (competitor_id, external_id)).fetchone()
        if not row:
            return
        self.conn.execute(
            "INSERT INTO competitor_snapshots(id,competitor_video_id,views,likes,comments,observed_at) VALUES(?,?,?,?,?,?)",
            (uuid.uuid4().hex[:16], row[0], int(views or 0), int(likes or 0), int(comments or 0), time.time()))
        self.conn.commit()

    def competitor_video_velocity(self, competitor_video_row_id: str) -> float | None:
        """Views/day growth between first and last observation (None if <2 obs)."""
        rows = self.conn.execute(
            "SELECT views,observed_at FROM competitor_snapshots WHERE competitor_video_id=? ORDER BY observed_at",
            (competitor_video_row_id,)).fetchall()
        if len(rows) < 2:
            return None
        (v0, t0), (v1, t1) = rows[0], rows[-1]
        days = (t1 - t0) / 86400.0
        return (v1 - v0) / days if days > 0.05 else None

    def list_competitor_videos(self, channel_id: str | None = None, limit: int = 200) -> list[dict]:
        if channel_id:
            rows = self.conn.execute(
                "SELECT cv.* FROM competitor_videos cv JOIN competitors c ON c.id=cv.competitor_id "
                "WHERE c.channel_id=? ORDER BY cv.published_at DESC, cv.last_seen DESC LIMIT ?", (channel_id, limit)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM competitor_videos ORDER BY published_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["raw"] = json.loads(d["raw"] or "{}")
            except Exception:
                d["raw"] = {}
            out.append(d)
        return out

    def add_research_report(self, channel_id: str, topic: str, tier: str, report: dict) -> str:
        rid = uuid.uuid4().hex[:16]
        self.conn.execute("INSERT INTO research_reports(id,channel_id,topic,tier,report,created_at) VALUES(?,?,?,?,?,?)",
                          (rid, channel_id, topic, tier, json.dumps(report), time.time()))
        self.conn.commit()
        return rid

    def list_research_reports(self, channel_id: str | None = None, limit: int = 50) -> list[dict]:
        q = "SELECT * FROM research_reports" + (" WHERE channel_id=?" if channel_id else "") + " ORDER BY created_at DESC LIMIT ?"
        args = ([channel_id] if channel_id else []) + [limit]
        out = []
        for r in self.conn.execute(q, args):
            d = dict(r)
            try:
                d["report"] = json.loads(d["report"] or "{}")
            except Exception:
                d["report"] = {}
            out.append(d)
        return out

    def add_idea(self, channel_id: str, topic: str, score: float | None, report: dict) -> str:
        iid = uuid.uuid4().hex[:16]
        self.conn.execute("INSERT INTO ideas(id,channel_id,topic,score,report,status,created_at) VALUES(?,?,?,?,?,?,?)",
                          (iid, channel_id, topic, score, json.dumps(report), "queued", time.time()))
        self.conn.commit()
        return iid

    def list_ideas(self, channel_id: str | None = None, limit: int = 100) -> list[dict]:
        q = "SELECT * FROM ideas" + (" WHERE channel_id=?" if channel_id else "") + " ORDER BY score DESC, created_at DESC LIMIT ?"
        args = ([channel_id] if channel_id else []) + [limit]
        out = []
        for r in self.conn.execute(q, args):
            d = dict(r)
            try:
                d["report"] = json.loads(d["report"] or "{}")
            except Exception:
                d["report"] = {}
            out.append(d)
        return out

    def update_idea_status(self, idea_id: str, status: str):
        self.conn.execute("UPDATE ideas SET status=? WHERE id=?", (status, idea_id))
        self.conn.commit()

    # -- schedules ---------------------------------------------------------
    def upsert_schedule(self, channel_id: str, kind: str, config: dict, enabled: bool = True,
                        reset_run: bool = False) -> dict:
        row = self.conn.execute("SELECT id FROM schedules WHERE channel_id=? AND kind=?", (channel_id, kind)).fetchone()
        if row:
            if reset_run:
                # User edited the schedule: forget the old last_run_at so the
                # NEW time applies immediately (previously a stale timestamp
                # kept it "not due" for a full old interval).
                self.conn.execute("UPDATE schedules SET config=?, enabled=?, last_run_at=NULL WHERE id=?",
                                  (json.dumps(config), 1 if enabled else 0, row["id"]))
            else:
                self.conn.execute("UPDATE schedules SET config=?, enabled=? WHERE id=?",
                                  (json.dumps(config), 1 if enabled else 0, row["id"]))
            sid = row["id"]
        else:
            sid = uuid.uuid4().hex[:16]
            self.conn.execute("INSERT INTO schedules(id,channel_id,kind,config,enabled,created_at) VALUES(?,?,?,?,?,?)",
                              (sid, channel_id, kind, json.dumps(config), 1 if enabled else 0, time.time()))
        self.conn.commit()
        return self.get_schedule(sid)

    def get_schedule(self, sid: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM schedules WHERE id=?", (sid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["config"] = json.loads(d["config"] or "{}")
        d["enabled"] = bool(d["enabled"])
        return d

    def cleanup_orphan_schedules(self) -> int:
        """Delete schedule rows whose channel no longer exists (stale-id writes
        from before channel resolution was symmetric). Returns count removed."""
        cur = self.conn.execute(
            "DELETE FROM schedules WHERE channel_id NOT IN (SELECT id FROM channels)")
        self.conn.commit()
        return cur.rowcount

    def list_schedules(self, channel_id: str | None = None) -> list[dict]:
        rows = (self.conn.execute("SELECT * FROM schedules WHERE channel_id=?", (channel_id,)).fetchall()
                if channel_id else self.conn.execute("SELECT * FROM schedules").fetchall())
        out = []
        for r in rows:
            d = dict(r)
            d["config"] = json.loads(d["config"] or "{}")
            d["enabled"] = bool(d["enabled"])
            out.append(d)
        return out

    def touch_schedule(self, sid: str):
        self.conn.execute("UPDATE schedules SET last_run_at=? WHERE id=?", (time.time(), sid))
        self.conn.commit()

    # -- snapshots / experiments / publish --------------------------------
    def add_snapshot(self, video_id: str, checkpoint: str, metrics: dict, source: str = "manual-import") -> str:
        sid = uuid.uuid4().hex[:16]
        self.conn.execute("INSERT INTO performance_snapshots(id,video_id,checkpoint,metrics,source,created_at) VALUES(?,?,?,?,?,?)",
                          (sid, video_id, checkpoint, json.dumps(metrics), source, time.time()))
        self.conn.commit()
        return sid

    def update_snapshot_metrics(self, video_id: str, checkpoint: str, merge: dict) -> bool:
        """Merge fresh metrics (e.g. CTR once Analytics unlocks) into an
        existing checkpoint instead of leaving it permanently blank."""
        row = self.conn.execute(
            "SELECT metrics FROM performance_snapshots WHERE video_id=? AND checkpoint=?",
            (video_id, checkpoint)).fetchone()
        if not row:
            return False
        try:
            cur = json.loads(row[0] or "{}")
        except Exception:
            cur = {}
        cur.update({k: v for k, v in (merge or {}).items() if v is not None})
        self.conn.execute("UPDATE performance_snapshots SET metrics=? WHERE video_id=? AND checkpoint=?",
                          (json.dumps(cur), video_id, checkpoint))
        self.conn.commit()
        return True

    def list_snapshots(self, video_id: str | None = None) -> list[dict]:
        rows = (self.conn.execute("SELECT * FROM performance_snapshots WHERE video_id=? ORDER BY created_at", (video_id,)).fetchall()
                if video_id else self.conn.execute("SELECT * FROM performance_snapshots ORDER BY created_at DESC LIMIT 200").fetchall())
        out = []
        for r in rows:
            d = dict(r)
            d["metrics"] = json.loads(d["metrics"] or "{}")
            out.append(d)
        return out

    def add_experiment(self, channel_id: str, hypothesis: str, changed_variable: str = "", expected: str = "",
                         video_id: str | None = None, variant: str | None = None) -> str:
        eid = uuid.uuid4().hex[:16]
        self.conn.execute("INSERT INTO experiments(id,channel_id,hypothesis,changed_variable,expected,video_id,variant,created_at) VALUES(?,?,?,?,?,?,?,?)",
                          (eid, channel_id, hypothesis, changed_variable, expected, video_id, variant, time.time()))
        self.conn.commit()
        return eid

    def list_experiments(self, channel_id: str | None = None) -> list[dict]:
        rows = (self.conn.execute("SELECT * FROM experiments WHERE channel_id=? ORDER BY created_at DESC", (channel_id,)).fetchall()
                if channel_id else self.conn.execute("SELECT * FROM experiments ORDER BY created_at DESC LIMIT 100").fetchall())
        return [dict(r) for r in rows]

    def update_experiment(self, eid: str, **kw):
        cols = [f"{k}=?" for k in kw]
        if cols:
            self.conn.execute(f"UPDATE experiments SET {','.join(cols)} WHERE id=?", list(kw.values()) + [eid])
            self.conn.commit()

    def add_publish_record(self, video_id: str, provider: str, status: str, external_id: str = "", url: str = "", visibility: str = "private", detail: dict | None = None) -> str:
        pid = uuid.uuid4().hex[:16]
        self.conn.execute("INSERT INTO publish_records(id,video_id,provider,status,external_id,url,visibility,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                          (pid, video_id, provider, status, external_id, url, visibility, json.dumps(detail or {}), time.time()))
        self.conn.commit()
        return pid

    def list_publish_records(self, video_id: str | None = None) -> list[dict]:
        rows = (self.conn.execute("SELECT * FROM publish_records WHERE video_id=? ORDER BY created_at DESC", (video_id,)).fetchall()
                if video_id else self.conn.execute("SELECT * FROM publish_records ORDER BY created_at DESC LIMIT 100").fetchall())
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d["detail"] or "{}")
            out.append(d)
        return out

    # -- activity / download jobs ------------------------------------------
    def log_event(self, kind: str, message: str, actor: str = "manual", channel_id: str | None = None,
                  video_id: str | None = None, job_id: str | None = None, detail: dict | None = None) -> str:
        eid = uuid.uuid4().hex[:16]
        self.conn.execute(
            "INSERT INTO activity_events(id,kind,actor,channel_id,video_id,job_id,message,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (eid, kind, actor, channel_id, video_id, job_id, message, json.dumps(detail or {}), time.time()))
        self.conn.commit()
        return eid

    def list_events(self, limit: int = 100) -> list[dict]:
        out = []
        for r in self.conn.execute("SELECT * FROM activity_events ORDER BY created_at DESC LIMIT ?", (limit,)):
            d = dict(r)
            try:
                d["detail"] = json.loads(d["detail"] or "{}")
            except Exception:
                d["detail"] = {}
            out.append(d)
        return out

    def upsert_download_job(self, job_id: str, model_id: str, status: str, downloaded_gb: float = 0.0,
                            size_gb: float = 0.0, error: str | None = None):
        now = time.time()
        self.conn.execute(
            "INSERT INTO download_jobs(id,model_id,status,downloaded_gb,size_gb,error,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status, "
            "downloaded_gb=excluded.downloaded_gb, size_gb=excluded.size_gb, error=excluded.error, updated_at=excluded.updated_at",
            (job_id, model_id, status, downloaded_gb, size_gb, error, now, now))
        self.conn.commit()

    def list_download_jobs_db(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM download_jobs ORDER BY created_at DESC LIMIT ?", (limit,))]
