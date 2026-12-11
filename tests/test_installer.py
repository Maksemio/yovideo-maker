import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from studio.server import app
from studio.tiers import tier_for_ram, tier_plan, MODELS_BY_ID

client = TestClient(app)
ROOT = Path(__file__).resolve().parent.parent


def test_tier_boundaries():
    assert tier_for_ram(8) == "entry"
    assert tier_for_ram(16) == "entry"
    assert tier_for_ram(24) == "balanced"
    assert tier_for_ram(28) == "balanced"
    assert tier_for_ram(32) == "professional"
    assert tier_for_ram(40) == "professional"
    assert tier_for_ram(48) == "studio"
    assert tier_for_ram(128) == "studio"


def test_tier_plans_consistent():
    for tier in ("entry", "balanced", "studio"):
        p = tier_plan(tier)
        assert p["models"] and p["total_gb"] > 0
        assert all(m["id"] in MODELS_BY_ID for m in p["models"])
    # FLUX only on professional/studio tiers
    assert "flux.2-klein-4b" in [m["id"] for m in tier_plan("studio")["models"]]
    assert "flux.2-klein-4b" not in [m["id"] for m in tier_plan("entry")["models"]]


def test_tiers_endpoint():
    r = client.get("/api/tiers").json()
    assert r["detected_tier"] in ("entry", "balanced", "professional", "studio")
    assert len(r["plans"]) == 4


def test_installer_dry_run():
    out = subprocess.run(["bash", str(ROOT / "install.sh"), "--dry-run", "--no-launch"],
                         capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert out.returncode == 0
    assert "dry-run" in out.stdout
    assert "setup:" in out.stdout  # new pretty installer summary line
    assert "YoVideo Maker" in out.stdout


def test_niche_discovery_auto_seeds():
    r = client.post("/api/research/niche-discovery", json={"seeds": [], "niche": "science explained"})
    assert r.status_code == 200
    assert len(r.json()) >= 1  # auto-derived seeds when none supplied
