"""User notifications: macOS Notification Center (best-effort, never raises)."""
from __future__ import annotations

import subprocess


def notify(title: str, message: str) -> None:
    try:
        script = f'display notification "{message}" with title "{title}"'
        script = script.replace('"', "'")
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10)
    except Exception:
        pass
