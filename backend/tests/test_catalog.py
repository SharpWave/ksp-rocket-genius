"""Catalog integration tests against the real KSP install.

Skipped automatically when no KSP install can be located.
"""

import os
from pathlib import Path

import pytest

from app.ksp.catalog import build_catalog
from app.ksp.install_locator import find_install

KSP_PATH = os.environ.get("KSP_PATH")
INSTALL = Path(KSP_PATH) if KSP_PATH else find_install()
HAS_KSP = INSTALL is not None and (INSTALL / "GameData" / "Squad").is_dir()
ksp_only = pytest.mark.skipif(not HAS_KSP, reason="No KSP install found")


@pytest.fixture(scope="module")
def catalog():
    return build_catalog(INSTALL, use_cache=True)


@ksp_only
def test_lvt45_stats(catalog):
    """LV-T45 numbers must match the spreadsheet exactly."""
    e = next((e for e in catalog.engines if e.part_id == "liquidEngine2_v2"), None)
    assert e is not None, "LV-T45 (liquidEngine2_v2) missing"
    assert e.mass_t == 1.5
    assert e.cost == 1200
    mode = e.modes[0]
    assert mode.max_thrust_kn == 215
    assert mode.isp_at(0.0) == 320
    assert mode.isp_at(1.0) == 250
    assert mode.engine_kind == "LiquidFuel"
    assert "LV-T45" in e.title


@ksp_only
def test_flt400_stats(catalog):
    """FL-T400 must show dry=0.25, wet=2.25, ratio 1/9."""
    t = next((t for t in catalog.tanks if t.part_id == "fuelTank"), None)
    assert t is not None
    assert t.dry_mass_t == 0.25
    assert t.capacities == {"LiquidFuel": 180.0, "Oxidizer": 220.0}
    wet = t.wet_mass_t(catalog.densities)
    assert wet == pytest.approx(2.25)
    assert t.dry_mass_t / wet == pytest.approx(1 / 9, rel=1e-3)


@ksp_only
def test_rapier_multimode(catalog):
    """RAPIER must have two modes: AirBreathing and ClosedCycle."""
    e = next((e for e in catalog.engines if e.part_id == "RAPIER"), None)
    assert e is not None
    mode_ids = sorted(m.mode_id for m in e.modes)
    assert mode_ids == ["AirBreathing", "ClosedCycle"]
    air = next(m for m in e.modes if m.mode_id == "AirBreathing")
    closed = next(m for m in e.modes if m.mode_id == "ClosedCycle")
    assert air.is_air_breathing
    assert not closed.is_air_breathing
    assert closed.max_thrust_kn == 180
    assert closed.isp_at(0.0) == 305
    assert closed.isp_at(1.0) == 275


@ksp_only
def test_bacc_srb(catalog):
    """BACC Thumper has built-in SolidFuel and is throttle-locked."""
    e = next((e for e in catalog.engines if e.part_id == "solidBooster1-1"), None)
    assert e is not None
    assert e.builtin_fuel.get("SolidFuel") == 820
    mode = e.modes[0]
    assert mode.engine_kind == "SolidBooster"
    assert mode.throttle_locked is True


@ksp_only
def test_no_duplicate_part_ids(catalog):
    """Catalog must dedupe by part_id."""
    eng_ids = [e.part_id for e in catalog.engines]
    tank_ids = [t.part_id for t in catalog.tanks]
    assert len(eng_ids) == len(set(eng_ids))
    assert len(tank_ids) == len(set(tank_ids))


@ksp_only
def test_resource_densities(catalog):
    """Stock resource densities must match published values."""
    d = catalog.densities
    assert d["LiquidFuel"] == pytest.approx(0.005)
    assert d["Oxidizer"] == pytest.approx(0.005)
    assert d["SolidFuel"] == pytest.approx(0.0075)
    assert d["MonoPropellant"] == pytest.approx(0.004)


@ksp_only
def test_engine_isp_interpolation(catalog):
    """ISP between curve keys interpolates linearly."""
    e = next(e for e in catalog.engines if e.part_id == "liquidEngine2_v2")
    mode = e.modes[0]
    # LV-T45: key = 0 320, key = 1 250  →  midpoint at 0.5 atm should be 285.
    assert mode.isp_at(0.5) == pytest.approx(285)


@ksp_only
def test_no_command_pods_in_tanks(catalog):
    """Command pods carry MonoPropellant but are not 'tanks' for our purposes."""
    pod_ids = {"mk1-3pod", "Mark1Cockpit", "cupola"}
    tank_ids = {t.part_id for t in catalog.tanks}
    assert not (pod_ids & tank_ids)
