"""HTTP-level tests of the FastAPI app."""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.ksp.install_locator import find_install
from app.main import app

KSP_PATH = os.environ.get("KSP_PATH")
INSTALL = Path(KSP_PATH) if KSP_PATH else find_install()
HAS_KSP = INSTALL is not None and (INSTALL / "GameData" / "Squad").is_dir()
ksp_only = pytest.mark.skipif(not HAS_KSP, reason="No KSP install found")

client = TestClient(app)


def test_health():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


@ksp_only
def test_parts_returns_catalog():
    r = client.get("/api/parts")
    assert r.status_code == 200
    body = r.json()
    assert len(body["engines"]) > 30
    assert len(body["tanks"]) > 20
    assert "LiquidFuel" in body["densities"]


@ksp_only
def test_evaluate_lvt45_flt400():
    payload = {
        "name": "test",
        "engines": [{"engine_part_id": "liquidEngine2_v2", "count": 1}],
        "tanks": [{"tank_part_id": "fuelTank", "count": 1}],
        "payload_t": 1.0,
        "environment": "vac",
        "body": "kerbin",
    }
    r = client.post("/api/evaluate", json=payload)
    assert r.status_code == 200
    body = r.json()
    assert body["dv_m_s"] == pytest.approx(1714, rel=1e-2)
    assert body["isp_eff_s"] == pytest.approx(320)


@ksp_only
def test_evaluate_unknown_engine_returns_404():
    payload = {
        "name": "bad",
        "engines": [{"engine_part_id": "doesNotExist", "count": 1}],
        "payload_t": 1.0,
    }
    r = client.post("/api/evaluate", json=payload)
    assert r.status_code == 404
