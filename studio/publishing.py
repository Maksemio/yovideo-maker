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
import logging
import os
import subprocess
import uuid
from pathlib import Path

logger = logging.getLogger("yovideo.publishing")


class AnalyticsBlocked(RuntimeError):
    """YouTube Analytics API unavailable (403): user must enable the API in
    Google Cloud Console and reconnect. Surfaced loudly, never swallowed."""
    pass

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


def youtube_category_id(text: str, meta_category=None) -> str:
    """YouTube category for a video. Fiction/story markers win FIRST (a sci-fi
    story is Entertainment 24, not Science & Tech 28); explicit metadata wins
    over everything."""
    if meta_category:
        return str(meta_category)
    t = (text or "").lower()
    rules = [
        (("story", "stories", "fiction", "fictional", "film", "movie", "comic",
          "dark", "horror", "mystery", "tale", "novel"), "24"),
        (("music", "song", "album", "band"), "10"),
        (("game", "gaming", "playthrough"), "20"),
        (("how to", "tutorial", "learn", "course", "explained"), "27"),
        (("science", "space", "tech", "ai ", "physics", "coding", "program"), "28"),
    ]
    for kws, cid in rules:
        if any(k in t for k in kws):
            return cid
    return "24"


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
    def _quota_day() -> str:
        """YouTube quota resets at midnight Pacific — match Google exactly."""
        try:
            from zoneinfo import ZoneInfo
            import datetime as _dt
            return _dt.datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
        except Exception:
            import datetime as _dt
            return _dt.date.today().isoformat()

    @staticmethod
    def _quota_add(store, units: int):
        """Daily YouTube quota estimate (default project limit ~10,000/day;
        an upload costs ~1,600 units, thumbnails/analytics far less)."""
        today = YouTubeProvider._quota_day()
        if store.get_setting("YT_QUOTA_DATE", "") != today:
            store.set_setting("YT_QUOTA_DATE", today)
            store.set_setting("YT_QUOTA_UNITS", "0")
        cur = int(float(store.get_setting("YT_QUOTA_UNITS", "0") or 0))
        store.set_setting("YT_QUOTA_UNITS", str(cur + units))

    @staticmethod
    def quota_today(store) -> int:
        if store.get_setting("YT_QUOTA_DATE", "") != YouTubeProvider._quota_day():
            return 0
        return int(float(store.get_setting("YT_QUOTA_UNITS", "0") or 0))

    @staticmethod
    def quota_ok(store, needed_units: int, cap: int = 9500) -> bool:
        """Governor: never spend the upload reserve on research. The daily
        project quota defaults to ~10,000 units; uploads cost 1,600."""
        return YouTubeProvider.quota_today(store) + needed_units <= cap

    def own_channel_id(self) -> str:
        import httpx
        with httpx.Client(timeout=30) as c:
            r = c.get("https://www.googleapis.com/youtube/v3/channels?part=id&mine=true",
                      headers={"Authorization": f"Bearer {self._access_token()}"})
            r.raise_for_status()
            items = r.json().get("items") or []
            return items[0]["id"] if items else ""

    def search_channels(self, query: str, max_results: int = 10) -> list[dict]:
        """search.list (100 units): candidate channels for a niche query."""
        import httpx
        with httpx.Client(timeout=30) as c:
            r = c.get("https://www.googleapis.com/youtube/v3/search",
                      params={"part": "snippet", "type": "channel", "q": query,
                              "maxResults": max_results, "order": "viewCount"},
                      headers={"Authorization": f"Bearer {self._access_token()}"})
            r.raise_for_status()
            out = []
            for it in r.json().get("items", []):
                cid = (it.get("id") or {}).get("channelId")
                if cid:
                    out.append({"channel_id": cid, "title": (it.get("snippet") or {}).get("channelTitle", "")})
        self._quota_add(self.store, 100)
        return out

    def channel_stats(self, channel_ids: list[str]) -> dict:
        """channels.list (1 unit): subscribers, uploads playlist, total views."""
        import httpx
        out = {}
        for i in range(0, len(channel_ids), 50):
            batch = channel_ids[i:i + 50]
            with httpx.Client(timeout=30) as c:
                r = c.get("https://www.googleapis.com/youtube/v3/channels",
                          params={"part": "snippet,statistics,contentDetails", "id": ",".join(batch)},
                          headers={"Authorization": f"Bearer {self._access_token()}"})
                r.raise_for_status()
                for item in r.json().get("items", []):
                    st = item.get("statistics") or {}
                    out[item["id"]] = {
                        "title": (item.get("snippet") or {}).get("title", ""),
                        "subscribers": int(st.get("subscriberCount") or 0),
                        "view_count": int(st.get("viewCount") or 0),
                        "video_count": int(st.get("videoCount") or 0),
                        "uploads_playlist": ((item.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads", ""),
                    }
        self._quota_add(self.store, 1)
        return out

    def fetch_uploads(self, uploads_playlist: str, max_results: int = 20) -> list[str]:
        import httpx
        with httpx.Client(timeout=30) as c:
            r = c.get("https://www.googleapis.com/youtube/v3/playlistItems",
                      params={"part": "contentDetails", "playlistId": uploads_playlist, "maxResults": max_results},
                      headers={"Authorization": f"Bearer {self._access_token()}"})
            r.raise_for_status()
            return [it["contentDetails"]["videoId"] for it in r.json().get("items", []) if (it.get("contentDetails") or {}).get("videoId")]
        self._quota_add(self.store, 1)

    def fetch_public_video_stats(self, video_ids: list[str]) -> dict:
        """Competitor/any public video stats (1 unit/call): views, likes,
        comments, duration ISO8601, publishedAt, tags, title."""
        import httpx
        out = {}
        for i in range(0, len(video_ids), 50):
            batch = video_ids[i:i + 50]
            if not batch:
                continue
            with httpx.Client(timeout=60) as c:
                r = c.get("https://www.googleapis.com/youtube/v3/videos",
                          params={"part": "statistics,snippet,contentDetails", "id": ",".join(batch)},
                          headers={"Authorization": f"Bearer {self._access_token()}"})
                r.raise_for_status()
                for item in r.json().get("items", []):
                    st = item.get("statistics") or {}
                    sn = item.get("snippet") or {}
                    out[item["id"]] = {"title": sn.get("title", ""),
                                       "views": int(st.get("viewCount") or 0),
                                       "likes": int(st.get("likeCount") or 0),
                                       "comments": int(st.get("commentCount") or 0),
                                       "duration": (item.get("contentDetails") or {}).get("duration", ""),
                                       "published_at": sn.get("publishedAt", ""),
                                       "tags": sn.get("tags") or []}
        self._quota_add(self.store, max(0, (len(video_ids) + 49) // 50))
        return out

    def fetch_own_video_analytics(self, external_id: str, days: int = 30) -> dict:
        """Per-video Analytics (1 unit): views, impressions, CTR, avg view
        duration, watch minutes, likes/comments/shares, subs gained — ALL
        the metrics YouTube Studio exposes for one video. Raises
        AnalyticsBlocked on 403 so callers can surface the fix loudly
        instead of silently storing ctr=None forever."""
        import httpx, datetime as _dt
        end = _dt.date.today()
        start = end - _dt.timedelta(days=days)
        try:
            with httpx.Client(timeout=60) as c:
                r = c.get("https://youtubeanalytics.googleapis.com/v2/reports",
                          params={"ids": "channel==MINE", "startDate": start.isoformat(), "endDate": end.isoformat(),
                                  "filters": f"video=={external_id}",
                                  # NOTE: impressions/impressionsCTR were removed from the
                                  # Analytics API (400 unknown identifier) — CTR is no longer
                                  # fetchable via API; AVD + engagement metrics still are.
                                  "metrics": "views,likes,comments,shares,estimatedMinutesWatched,averageViewDuration,"
                                             "subscribersGained,subscribersLost"},
                          headers={"Authorization": f"Bearer {self._access_token()}"})
                if r.status_code == 403:
                    _body = r.text or ""
                    import re as _re4
                    _url = _re4.search(r"https://console\.developers\.google\.com/\S+", _body)
                    if "has not been used in project" in _body or "disabled" in _body.lower():
                        raise AnalyticsBlocked(
                            "YouTube Analytics API is NOT enabled in your Google project. "
                            f"Enable it (30 seconds): {_url.group(0) if _url else 'console.cloud.google.com/apis/library/youtubeanalytics.googleapis.com'} "
                            "— then it works automatically, no reconnect needed for the API itself.")
                    raise AnalyticsBlocked(
                        "YouTube Analytics permission denied (token lacks yt-analytics.readonly scope). "
                        "Fix: Settings → YouTube → Disconnect + Reconnect to grant the scope.")
                r.raise_for_status()
                rows = r.json().get("rows") or []
        except AnalyticsBlocked:
            raise
        except Exception as e:
            logger.warning("own-video analytics failed for %s: %s", external_id, e)
            return {}
        self._quota_add(self.store, 1)
        if not rows:
            return {}
        v = rows[0]
        _pad = list(v) + [0] * (9 - len(v))
        return {"views": _pad[0], "likes": _pad[1], "comments": _pad[2], "shares": _pad[3],
                "estimated_minutes_watched": _pad[4], "avg_view_duration_sec": float(_pad[5]),
                "subscribers_gained": _pad[6] if len(_pad) > 6 else 0,
                "subscribers_lost": _pad[7] if len(_pad) > 7 else 0}

    def fetch_traffic_sources(self, days: int = 28) -> dict:
        """Channel traffic-source split (1 unit): which surfaces bring views
        (suggested/browse/search/external) — teaches title vs SEO emphasis."""
        import httpx, datetime as _dt
        end = _dt.date.today()
        start = end - _dt.timedelta(days=days)
        try:
            with httpx.Client(timeout=60) as c:
                r = c.get("https://youtubeanalytics.googleapis.com/v2/reports",
                          params={"ids": "channel==MINE", "startDate": start.isoformat(), "endDate": end.isoformat(),
                                  "dimensions": "insightTrafficSourceType",
                                  "metrics": "views,estimatedMinutesWatched"},
                          headers={"Authorization": f"Bearer {self._access_token()}"})
                if r.status_code == 403:
                    raise AnalyticsBlocked("YouTube Analytics API is not enabled in your Google project (see Dashboard → Channel intelligence for the enable link).")
                r.raise_for_status()
                rows = r.json().get("rows") or []
        except AnalyticsBlocked:
            raise
        except Exception as e:
            logger.warning("traffic sources fetch failed: %s", e)
            return {}
        self._quota_add(self.store, 1)
        total = sum(float(r[1]) for r in rows) or 1.0
        return {str(r[0]): {"views": r[1], "watch_pct": round(100 * float(r[1]) / total, 1)} for r in rows}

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
        _cat = youtube_category_id(f"{video.get('title') or ''} {meta.get('description', '')} {meta.get('niche', '')}",
                                   meta.get("category_id"))
        body = {"snippet": {"title": (video.get("title") or "Untitled")[:100],
                            "description": meta.get("description", ""),
                            "tags": meta.get("tags", []),
                            "categoryId": str(_cat)},
                "status": {"privacyStatus": visibility, "selfDeclaredMadeForKids": False}}
        token = self._access_token()
        path = Path(video["path"])
        size = path.stat().st_size
        logger.info("YouTube upload starting: %s (%.1f MB, category %s, %s)", body["snippet"]["title"][:60], size / 1e6, _cat, visibility)
        store.log_event("youtube_upload_start",
                        f"Uploading '{body['snippet']['title'][:60]}' ({size / 1e6:.0f} MB, {visibility})",
                        video_id=video["id"], actor="autopilot")

        def _resume_offset(headers):
            rng = headers.get("Range", "") or ""
            if "=" in rng and "-" in rng.split("=", 1)[1]:
                try:
                    return int(rng.split("=", 1)[1].split("-")[1].split("/")[0]) + 1
                except Exception:
                    return None
            return None

        ext = ""
        with httpx.Client(timeout=httpx.Timeout(300.0, connect=30.0)) as c:
            r = c.post("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                       json=body, headers={"Authorization": f"Bearer {token}",
                                           "Content-Type": "application/json",
                                           "X-Upload-Content-Type": "video/mp4",
                                           "X-Upload-Content-Length": str(size)})
            r.raise_for_status()
            upload_url = r.headers["Location"]
            self._quota_add(store, 1600)
            # chunked resumable upload: 8MB ranges streamed from disk, resume
            # query on failure, hard retry cap (was: whole file in RAM,
            # unbounded silent loop that could hang a cycle forever).
            chunk = 8 * 1024 * 1024
            offset = 0
            failures = 0
            last_pct = -1
            with open(path, "rb") as fh:
                while offset < size:
                    end = min(size, offset + chunk)
                    fh.seek(offset)
                    piece = fh.read(end - offset)
                    try:
                        r2 = c.put(upload_url, content=piece, headers={
                            "Content-Type": "video/mp4",
                            "Content-Range": f"bytes {offset}-{end - 1}/{size}"})
                    except Exception as e:
                        failures += 1
                        if failures > 6:
                            raise RuntimeError(f"upload failed after {failures} tries at {offset}/{size} bytes: {e}")
                        logger.warning("upload chunk failed (%s), querying resume position…", e)
                        q = c.put(upload_url, content=b"", headers={
                            "Content-Range": f"bytes */{size}"})
                        if q.status_code in (200, 201):
                            ext = q.json().get("id", "")
                            break
                        _n = _resume_offset(q.headers)
                        offset = _n if _n is not None else offset
                        continue
                    failures = 0
                    if r2.status_code in (200, 201):
                        ext = r2.json().get("id", "")
                        break
                    if r2.status_code == 308:
                        _n = _resume_offset(r2.headers)
                        offset = _n if _n is not None else end
                        _pct = int(offset / size * 100) if size else 100
                        if _pct != last_pct and (_pct % 10 == 0 or _pct == 100):
                            logger.info("upload progress %d%% (%d/%d bytes)", _pct, offset, size)
                            last_pct = _pct
                        continue
                    r2.raise_for_status()
            if not ext:
                # All bytes sent but no id captured (final response lost or a
                # 308 carrying a full Range): ask YouTube for upload status.
                try:
                    q = c.put(upload_url, content=b"", headers={"Content-Range": f"bytes */{size}"})
                    if q.status_code in (200, 201):
                        ext = q.json().get("id", "")
                        logger.info("upload finalized via status query: %s", ext)
                    else:
                        logger.warning("upload status query returned %s (no video id)", q.status_code)
                except Exception as e:
                    logger.warning("upload status query failed: %s", e)

        pid = store.add_publish_record(video["id"], self.id, "uploaded", ext,
                                       f"https://youtu.be/{ext}" if ext else "", visibility,
                                       {"title": body["snippet"]["title"], "category_id": str(_cat),
                                        "tags": (meta.get("tags") or [])[:8], "thumbnail": "pending"})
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
        # surface the thumbnail outcome ON the publish record (Library badge),
        # not only buried in Activity
        try:
            _rec = next((r for r in store.list_publish_records(video["id"]) if r["id"] == pid), None)
            if _rec:
                _detail = {**(_rec.get("detail") or {}), "thumbnail": thumb_result}
                store.conn.execute("UPDATE publish_records SET detail=? WHERE id=?", (json.dumps(_detail), pid))
                store.conn.commit()
        except Exception:
            logger.exception("failed to persist thumbnail outcome on publish record")
        store.log_event("youtube_thumbnail", f"Thumbnail upload for {ext}: {thumb_result}",
                        video_id=video["id"], detail={"result": thumb_result})
        return {"record_id": pid, "external_id": ext, "status": "uploaded",
                "url": f"https://youtu.be/{ext}" if ext else "", "thumbnail": thumb_result}


def upload_custom_thumbnail(store, video: dict, external_id: str) -> str:
    """(Re)push the local custom thumbnail to an existing YouTube video.
    Used after channel verification — publish dedup otherwise blocks retry.
    Returns a status string recorded on the publish record."""
    import httpx
    thumb = video.get("thumbnail_path")
    if not ext_ok(external_id):
        return "failed: no external video id"
    if not thumb or not Path(thumb).exists():
        return "failed: no local thumbnail file"
    mime = "image/jpeg" if str(thumb).lower().endswith((".jpg", ".jpeg")) else "image/png"
    try:
        yt = YouTubeProvider(store)
        with httpx.Client(timeout=120) as c:
            tr = c.post(f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={external_id}",
                        headers={"Authorization": f"Bearer {yt._access_token()}", "Content-Type": mime},
                        content=Path(thumb).read_bytes())
        result = f"status {tr.status_code}"
        if tr.status_code >= 400:
            result += f": {tr.text[:160]}"
    except Exception as e:
        result = f"failed: {type(e).__name__}: {str(e)[:120]}"
    try:
        rec = next((r for r in store.list_publish_records(video["id"]) if r.get("external_id") == external_id), None)
        if rec:
            detail = {**(rec.get("detail") or {}), "thumbnail": result}
            store.conn.execute("UPDATE publish_records SET detail=? WHERE id=?", (json.dumps(detail), rec["id"]))
            store.conn.commit()
    except Exception:
        logger.exception("failed to persist thumbnail retry result")
    store.log_event("youtube_thumbnail", f"Thumbnail upload for {external_id}: {result}",
                    video_id=video["id"], detail={"result": result})
    return result


def ext_ok(ext) -> bool:
    return bool(ext and len(str(ext)) >= 6)


import threading as _th_pub
_PUBLISH_LOCK = _th_pub.Lock()


def publish_video(store, video: dict) -> dict:
    """Serialized: pipeline + autopilot + outbox + manual calls can never
    double-upload the same video (check-then-upload race closed)."""
    with _PUBLISH_LOCK:
        return _publish_video_locked(store, video)


def _gate_record(store, video, status, visibility, detail, event=None, msg=None):
    """Gate records are deduped: if the latest record for this video is the
    same gate status within 1h, return it instead of spamming records/events."""
    import time as _t
    recs = store.list_publish_records(video["id"])
    if recs and recs[0]["status"] == status and (_t.time() - float(recs[0].get("created_at") or 0)) < 3600:
        return {"status": status, "record_id": recs[0]["id"]}
    pid = store.add_publish_record(video["id"], "gate", status, "", "", visibility, detail)
    if event:
        store.log_event(event, msg or status, video_id=video["id"], actor="autopilot")
    return {"status": status, "record_id": pid}


def _publish_video_locked(store, video: dict) -> dict:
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
        return _gate_record(store, video, "blocked_qc", visibility,
                            {"qc_verdict": _qc.get("verdict"), "fact_flags": len(_fc.get("flags") or [])})
    if not auto:
        return _gate_record(store, video, "skipped_auto_upload_off", visibility, {})
    yt = YouTubeProvider(store)
    _has_token = bool(yt.client_id and load_token(store, "youtube-refresh-token"))
    if _has_token and not yt.connected():
        # Auth is DEAD (revoked/expired) — never silently downgrade to the
        # simulator and mark the video "published" (that excluded it forever).
        return _gate_record(store, video, "blocked_auth", visibility,
                            {"note": "YouTube token rejected — reconnect in Settings → YouTube. Video is NOT published."},
                            event="publish_blocked_auth",
                            msg="Publish blocked: YouTube authorization dead — reconnect required (video NOT published, NOT simulated)")
    if yt.connected() and not YouTubeProvider.quota_ok(store, 1650):
        return _gate_record(store, video, "blocked_quota", visibility,
                            {"quota_today": YouTubeProvider.quota_today(store), "needed": 1650,
                             "note": "daily YouTube quota nearly exhausted — publish reserved, will retry after reset (midnight Pacific)"},
                            event="publish_blocked_quota",
                            msg="Publish blocked: daily YouTube quota reserve reached")
    provider = yt if yt.connected() else SimulatorProvider()
    return provider.publish(store, video, visibility)
