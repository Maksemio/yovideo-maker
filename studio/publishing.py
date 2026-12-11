"""Publishing operator (WS4) — OPTIONAL layer. Local production never depends
on it. Two providers behind one interface:
  - simulator: exercises the full publish codepath locally (default until
    the user connects YouTube). Writes a receipt record + JSON sidecar.
  - youtube  : OAuth (loopback, Desktop client) + resumable upload via the
    YouTube Data API. Tokens live in the macOS Keychain (`security` CLI),
    never in the repo/DB. Code-complete; live use needs YOUR Google client.

Toggles (Settings): AUTO_UPLOAD (default on per product decision, but only
*acts* once YouTube is connected + QC passes), VISIBILITY (private default).
"""
from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/yt-analytics.readonly"]
TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
KEYCHAIN_SERVICE = "autonomous-youtube-studio"


# -------------------------------------------------------------- keychain --
def keychain_set(account: str, secret: str) -> bool:
    try:
        r = subprocess.run(["security", "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE,
                            "-a", account, "-w", secret], capture_output=True, text=True, timeout=20)
        return r.returncode == 0
    except Exception:
        return False


def keychain_get(account: str) -> str | None:
    try:
        r = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE,
                            "-a", account, "-w"], capture_output=True, text=True, timeout=20)
        return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None
    except Exception:
        return None


def keychain_delete(account: str) -> bool:
    try:
        r = subprocess.run(["security", "delete-generic-password", "-s", KEYCHAIN_SERVICE,
                            "-a", account], capture_output=True, text=True, timeout=20)
        return r.returncode == 0
    except Exception:
        return False


def delete_token(store, account: str) -> None:
    keychain_delete(account)
    p = _dev_token_path(store)
    if p.exists():
        try:
            data = json.loads(p.read_text())
            data.pop(account, None)
            p.write_text(json.dumps(data))
        except Exception:
            pass


def _dev_token_path(store) -> Path:
    return store.data_dir / ".dev-tokens.json"


def save_token(store, account: str, secret: str, dev_fallback: bool = False) -> str:
    """Keychain first. Explicit dev_fallback writes a 0600 file in the data dir
    (gitignored) — only when the user opts in via settings DEV_TOKEN_FILE=1."""
    if keychain_set(account, secret):
        return "keychain"
    if dev_fallback:
        p = _dev_token_path(store)
        data = {}
        if p.exists():
            try:
                data = json.loads(p.read_text())
            except Exception:
                data = {}
        data[account] = secret
        p.write_text(json.dumps(data))
        p.chmod(0o600)
        return "dev-file-0600"
    raise RuntimeError("macOS Keychain unavailable and DEV_TOKEN_FILE=1 not set. Refusing plaintext storage.")


def load_token(store, account: str) -> str | None:
    v = keychain_get(account)
    if v:
        return v
    p = _dev_token_path(store)
    if p.exists():
        try:
            return json.loads(p.read_text()).get(account)
        except Exception:
            return None
    return None


# ------------------------------------------------------------------ OAuth --
def build_auth_url(client_id: str, redirect_uri: str = "http://127.0.0.1:8765/oauth/callback",
                   state: str | None = None) -> str:
    import urllib.parse
    params = {"client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
              "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent"}
    if state:
        params["state"] = state
    return f"{AUTH_URL}?{urllib.parse.urlencode(params)}"


def exchange_code(client_id: str, client_secret: str, code: str,
                  redirect_uri: str = "http://127.0.0.1:8765/oauth/callback") -> dict:
    import httpx
    with httpx.Client(timeout=30) as c:
        r = c.post(TOKEN_URL, data={"client_id": client_id, "client_secret": client_secret,
                                    "code": code, "grant_type": "authorization_code",
                                    "redirect_uri": redirect_uri})
        r.raise_for_status()
        return r.json()


def refresh_access_token(client_id: str, client_secret: str, refresh_token: str) -> dict:
    import httpx
    with httpx.Client(timeout=30) as c:
        r = c.post(TOKEN_URL, data={"client_id": client_id, "client_secret": client_secret,
                                    "refresh_token": refresh_token, "grant_type": "refresh_token"})
        r.raise_for_status()
        return r.json()


# --------------------------------------------------------------- providers -
class SimulatorProvider:
    id = "simulator"

    def publish(self, store, video: dict, visibility: str) -> dict:
        ext = f"sim-{uuid.uuid4().hex[:10]}"
        meta = video.get("metadata") or {}
        receipt = {"external_id": ext, "title": video.get("title"), "visibility": visibility,
                   "source_path": video.get("path"), "note": "simulated publish (no YouTube connection)"}
        if video.get("path"):
            sidecar = Path(video["path"]).with_name("publish_receipt.json")
            try:
                sidecar.write_text(json.dumps(receipt, indent=2))
            except Exception:
                pass
        pid = store.add_publish_record(video["id"], self.id, "simulated", ext, "", visibility, receipt)
        return {"record_id": pid, "external_id": ext, "status": "simulated", "url": ""}


class YouTubeProvider:
    id = "youtube"

    def __init__(self, store):
        self.store = store
        self.client_id = store.get_setting("GOOGLE_CLIENT_ID") or os.environ.get("GOOGLE_CLIENT_ID", "")
        self.client_secret = (load_token(store, "google-client-secret")
                              or store.get_setting("GOOGLE_CLIENT_SECRET")
                              or os.environ.get("GOOGLE_CLIENT_SECRET", ""))

    def connected(self) -> bool:
        if not (self.client_id and load_token(self.store, "youtube-refresh-token")):
            return False
        # validate (cached 10 min): a revoked token must not report "connected"
        import time as _t
        last_ok = float(self.store.get_setting("YT_TOKEN_VALIDATED_AT", "0") or 0)
        if _t.time() - last_ok < 600:
            return True
        try:
            self._access_token()
            self.store.set_setting("YT_TOKEN_VALIDATED_AT", str(_t.time()))
            return True
        except Exception:
            return False

    def _access_token(self) -> str:
        # cached until near expiry (refresh tokens exchange is not free of failure)
        import time as _t
        cached = self.store.get_setting("YT_ACCESS_TOKEN", "")
        exp = float(self.store.get_setting("YT_ACCESS_TOKEN_EXP", "0") or 0)
        if cached and _t.time() < exp - 60:
            return cached
        rt = load_token(self.store, "youtube-refresh-token")
        if not rt:
            raise RuntimeError("YouTube not connected (no refresh token). Connect in Settings or keep simulator/export mode.")
        tok = refresh_access_token(self.client_id, self.client_secret, rt)
        self.store.set_setting("YT_ACCESS_TOKEN", tok["access_token"])
        self.store.set_setting("YT_ACCESS_TOKEN_EXP", str(_t.time() + int(tok.get("expires_in", 3600))))
        return tok["access_token"]

    @staticmethod
    def _quota_add(store, units: int):
        """Daily YouTube quota estimate (default project limit ~10,000/day;
        an upload costs ~1,600 units, thumbnails/analytics far less)."""
        import datetime as _dt
        today = _dt.date.today().isoformat()
        if store.get_setting("YT_QUOTA_DATE", "") != today:
            store.set_setting("YT_QUOTA_DATE", today)
            store.set_setting("YT_QUOTA_UNITS", "0")
        cur = int(float(store.get_setting("YT_QUOTA_UNITS", "0") or 0))
        store.set_setting("YT_QUOTA_UNITS", str(cur + units))

    def fetch_analytics(self, days: int = 28) -> dict:
        """Real YouTube Analytics (channel totals, last `days`). Raises on failure."""
        import httpx, datetime as _dt
        end = _dt.date.today()
        start = end - _dt.timedelta(days=days)
        with httpx.Client(timeout=60) as c:
            r = c.get("https://youtubeanalytics.googleapis.com/v2/reports",
                      params={"ids": "channel==MINE", "startDate": start.isoformat(), "endDate": end.isoformat(),
                              "metrics": "views,estimatedMinutesWatched,averageViewDuration,subscribersGained"},
                      headers={"Authorization": f"Bearer {self._access_token()}"})
            r.raise_for_status()
            data = r.json()
        self._quota_add(self.store, 1)
        rows = data.get("rows") or []
        if rows:
            vals = rows[0]
            return {"views": vals[0], "estimated_minutes_watched": vals[1],
                    "avg_view_duration_sec": vals[2], "subscribers_gained": vals[3],
                    "days": days, "source": "youtube-analytics-api"}
        return {"source": "youtube-analytics-api", "days": days}

    def fetch_video_stats(self, video_ids: list[str]) -> dict:
        """Data API statistics for our published videos (views/likes/comments)."""
        import httpx
        out = {}
        for i in range(0, len(video_ids), 50):
            batch = video_ids[i:i + 50]
            with httpx.Client(timeout=60) as c:
                r = c.get("https://www.googleapis.com/youtube/v3/videos",
                          params={"part": "statistics", "id": ",".join(batch)},
                          headers={"Authorization": f"Bearer {self._access_token()}"})
                r.raise_for_status()
                for item in r.json().get("items", []):
                    st = item.get("statistics") or {}
                    out[item["id"]] = {"views": int(st.get("viewCount") or 0),
                                        "likes": int(st.get("likeCount") or 0),
                                        "comments": int(st.get("commentCount") or 0)}
        self._quota_add(self.store, len(video_ids) // 50 + 1)
        return out

    def publish(self, store, video: dict, visibility: str) -> dict:
        import httpx
        meta = video.get("metadata") or {}
        _cat_text = f"{video.get('title') or ''} {meta.get('description', '')} {meta.get('niche', '')}".lower()
        _cat_rules = [
            (("science", "space", "tech", "ai ", "physics", "coding", "program"), "28"),   # Science & Technology
            (("music", "song", "album", "band"), "10"),                                     # Music
            (("game", "gaming", "playthrough"), "20"),                                      # Gaming
            (("how to", "tutorial", "learn", "course", "explained"), "27"),                 # Education / Howto
            (("story", "mystery", "fiction", "film", "movie", "comic", "dark", "horror"), "24"),  # Entertainment
        ]
        _cat = meta.get("category_id") or "24"
        for _kws, _cid in _cat_rules:
            if any(k in _cat_text for k in _kws):
                _cat = _cid
                break
        body = {"snippet": {"title": (video.get("title") or "Untitled")[:100],
                            "description": meta.get("description", ""),
                            "tags": meta.get("tags", []),
                            "categoryId": str(_cat)},
                "status": {"privacyStatus": visibility, "selfDeclaredMadeForKids": False}}
        token = self._access_token()
        path = Path(video["path"])
        size = path.stat().st_size
        with httpx.Client(timeout=300) as c:
            r = c.post("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                       json=body, headers={"Authorization": f"Bearer {token}",
                                           "Content-Type": "application/json",
                                           "X-Upload-Content-Type": "video/mp4",
                                           "X-Upload-Content-Length": str(size)})
            r.raise_for_status()
            upload_url = r.headers["Location"]
            self._quota_add(store, 1600)
            # chunked resumable upload: 8MB ranges, resume query on failure
            chunk = 8 * 1024 * 1024
            offset = 0
            ext = ""
            data = path.read_bytes()
            while offset < size:
                end = min(size, offset + chunk)
                piece = data[offset:end]
                try:
                    r2 = c.put(upload_url, content=piece, headers={
                        "Content-Type": "video/mp4",
                        "Content-Range": f"bytes {offset}-{end - 1}/{size}"})
                except Exception:
                    # query resume status: server replies 308 + Range: bytes=0-<n>
                    q = c.put(upload_url, content=b"", headers={"Content-Range": f"bytes */{size}"})
                    rng = q.headers.get("Range", "")
                    if "=" in rng:
                        offset = int(rng.split("=")[1].split("-")[1]) + 1
                        continue
                    raise
                if r2.status_code in (200, 201):
                    ext = r2.json().get("id", "")
                    break
                if r2.status_code == 308:
                    rng = r2.headers.get("Range", "")
                    if "=" in rng:
                        offset = int(rng.split("=")[1].split("-")[1]) + 1
                    else:
                        offset = end
                    continue
                r2.raise_for_status()
        pid = store.add_publish_record(video["id"], self.id, "uploaded", ext,
                                       f"https://youtu.be/{ext}" if ext else "", visibility, {"title": body["snippet"]["title"]})
        try:
            import time as _t
            store.update_video(video["id"], published_at=_t.time())
        except Exception:
            pass
        # custom thumbnail — outcome RECORDED (never silently swallowed)
        thumb_result = "skipped"
        try:
            thumb = video.get("thumbnail_path")
            if ext and thumb and Path(thumb).exists():
                with httpx.Client(timeout=120) as c:
                    tr = c.post(f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={ext}",
                                headers={"Authorization": f"Bearer {self._access_token()}",
                                         "Content-Type": "image/png"},
                                content=Path(thumb).read_bytes())
                thumb_result = f"status {tr.status_code}"
                self._quota_add(store, 50)
        except Exception as e:
            thumb_result = f"failed: {type(e).__name__}"
        store.log_event("youtube_thumbnail", f"Thumbnail upload for {ext}: {thumb_result}",
                        video_id=video["id"], detail={"result": thumb_result})
        return {"record_id": pid, "external_id": ext, "status": "uploaded",
                "url": f"https://youtu.be/{ext}" if ext else "", "thumbnail": thumb_result}


def publish_video(store, video: dict) -> dict:
    """Respects toggles. AUTO_UPLOAD off -> returns skipped record.
    QC failure -> NEVER publishes (recorded as blocked).
    Idempotent: a video already uploaded/simulated returns the existing record."""
    auto = store.feature("AUTO_UPLOAD", "1") == "1"
    visibility = store.feature("VISIBILITY", "private")
    # dedup: never publish the same video twice (pipeline + autopilot both call this)
    for rec in store.list_publish_records(video["id"]):
        if rec["status"] in ("uploaded", "simulated"):
            return {"status": "already_published", "record_id": rec["id"],
                    "external_id": rec.get("external_id"), "url": rec.get("url")}
    meta = video.get("metadata") or {}
    # gate on the actual QC verdict + fact flags, not a self-reported boolean
    _qc = meta.get("qc") or {}
    _fc = meta.get("factcheck") or {}
    if _qc.get("verdict") != "pass" or _fc.get("flags") or meta.get("publish_ready") is False:
        pid = store.add_publish_record(video["id"], "gate", "blocked_qc", "", "", visibility,
                                       {"qc_verdict": _qc.get("verdict"), "fact_flags": len(_fc.get("flags") or [])})
        return {"status": "blocked_qc", "record_id": pid}
    if not auto:
        pid = store.add_publish_record(video["id"], "gate", "skipped_auto_upload_off", "", "", visibility, {})
        return {"status": "skipped_auto_upload_off", "record_id": pid}
    yt = YouTubeProvider(store)
    provider = yt if yt.connected() else SimulatorProvider()
    return provider.publish(store, video, visibility)
