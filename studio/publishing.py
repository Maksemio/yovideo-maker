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
        return bool(self.client_id and load_token(self.store, "youtube-refresh-token"))

    def _access_token(self) -> str:
        rt = load_token(self.store, "youtube-refresh-token")
        if not rt:
            raise RuntimeError("YouTube not connected (no refresh token). Connect in Settings or keep simulator/export mode.")
        tok = refresh_access_token(self.client_id, self.client_secret, rt)
        return tok["access_token"]

    def publish(self, store, video: dict, visibility: str) -> dict:
        import httpx
        meta = video.get("metadata") or {}
        body = {"snippet": {"title": (video.get("title") or "Untitled")[:100],
                            "description": meta.get("description", ""),
                            "tags": meta.get("tags", []),
                            "categoryId": "27"},
                "status": {"privacyStatus": visibility, "selfDeclaredMadeForKids": False}}
        headers = {"Authorization": f"Bearer {self._access_token()}",
                   "Content-Type": "application/json", "X-Upload-Content-Type": "video/mp4"}
        with httpx.Client(timeout=60) as c:
            r = c.post("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                       json=body, headers=headers)
            r.raise_for_status()
            upload_url = r.headers["Location"]
            size = Path(video["path"]).stat().st_size
            data = Path(video["path"]).read_bytes()
            r2 = c.put(upload_url, content=data,
                       headers={"Content-Type": "video/mp4", "Content-Length": str(size)})
            r2.raise_for_status()
            ext = r2.json().get("id", "")
        pid = store.add_publish_record(video["id"], self.id, "uploaded", ext,
                                       f"https://youtu.be/{ext}" if ext else "", visibility, {"title": body["snippet"]["title"]})
        try:
            import time as _t
            store.update_video(video["id"], published_at=_t.time())
        except Exception:
            pass
        # custom thumbnail (best-effort; failure doesn't fail the upload)
        try:
            thumb = video.get("thumbnail_path")
            if ext and thumb and Path(thumb).exists():
                import httpx as _hx
                with _hx.Client(timeout=60) as c:
                    c.post(f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={ext}",
                           headers={"Authorization": f"Bearer {self._access_token()}"},
                           content=Path(thumb).read_bytes())
        except Exception:
            pass
        return {"record_id": pid, "external_id": ext, "status": "uploaded",
                "url": f"https://youtu.be/{ext}" if ext else ""}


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
