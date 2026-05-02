"""Tests for the single-stage evaluator.

These verify that our physics matches both the spreadsheet's
classic case and known canonical KSP numbers.
"""

import math
import os
from pathlib import Path

import pytest

from app.ksp.catalog import build_catalog
from app.ksp.install_locator import find_install
from app.models.stage import EngineGroup, StageInput, TankGroup
from app.physics.stage_eval import evaluate_stage

KSP_PATH = os.environ.get("KSP_PATH")
INSTALL = Path(KSP_PATH) if KSP_PATH else find_install()
HAS_KSP = INSTALL is not None and (INSTALL / "GameData" / "Squad").is_dir()
ksp_only = pytest.mark.skipif(not HAS_KSP, reason="No KSP install found")


@pytest.fixture(scope="module")
def catalog():
    return build_catalog(INSTALL, use_cache=True)


@ksp_only
def test_lvt45_one_flt400_vacuum(catalog):
    """Spreadsheet parity: 1× LV-T45 + 1× FL-T400 + 1t payload, vacuum.

    Hand calc:
        wet = 1 (payload) + 1.5 (engine) + 0.25 (tank dry) + 2.0 (fuel) = 4.75
        dry+payload = 1 + 1.5 + 0.25 = 2.75
        dV = 320 * 9.80665 * ln(4.75 / 2.75) ≈ 1716 m/s
    """
    spec = StageInput(
        name="test",
        engines=[EngineGroup(engine_part_id="liquidEngine2_v2", count=1)],
        tanks=[TankGroup(tank_part_id="fuelTank", count=1)],
        payload_t=1.0,
        environment="vac",
        body="kerbin",
    )
    r = evaluate_stage(spec, catalog)
    assert r.wet_mass_t == pytest.approx(4.75)
    assert r.dry_mass_t == pytest.approx(1.75)
    assert r.fuel_mass_t == pytest.approx(2.0)
    assert r.isp_eff_s == pytest.approx(320)
    expected_dv = 320 * 9.80665 * math.log(4.75 / 2.75)
    assert r.dv_m_s == pytest.approx(expected_dv, rel=1e-4)


@ksp_only
def test_lvt45_atmosphere_isp(catalog):
    """At sea level, LV-T45 ISP drops to 250s."""
    spec = StageInput(
        name="test",
        engines=[EngineGroup(engine_part_id="liquidEngine2_v2", count=1)],
        tanks=[TankGroup(tank_part_id="fuelTank", count=1)],
        payload_t=1.0,
        environment="atm",
        body="kerbin",
    )
    r = evaluate_stage(spec, catalog)
    assert r.isp_eff_s == pytest.approx(250)


@ksp_only
def test_two_engines_thrust_doubles(catalog):
    """Two LV-T45s give 2× thrust and same effective ISP (same engine)."""
    one = StageInput(
        name="one",
        engines=[EngineGroup(engine_part_id="liquidEngine2_v2", count=1)],
        tanks=[TankGroup(tank_part_id="fuelTank", count=2)],
        payload_t=1.0,
        environment="vac",
    )
    two = StageInput(
        name="two",
        engines=[EngineGroup(engine_part_id="liquidEngine2_v2", count=2)],
        tanks=[TankGroup(tank_part_id="fuelTank", count=2)],
        payload_t=1.0,
        environment="vac",
    )
    r1 = evaluate_stage(one, catalog)
    r2 = evaluate_stage(two, catalog)
    assert r2.total_thrust_kn == pytest.approx(2 * r1.total_thrust_kn)
    assert r2.isp_eff_s == pytest.approx(r1.isp_eff_s)
    # Twice the engine mass means lower dV with same fuel.
    assert r2.dv_m_s < r1.dv_m_s


@ksp_only
def test_twr_sanity(catalog):
    """TWR at ignition < at burnout (mass drops); flagged when below min."""
    spec = StageInput(
        name="test",
        engines=[EngineGroup(engine_part_id="liquidEngine2_v2", count=1)],
        tanks=[TankGroup(tank_part_id="fuelTank", count=1)],
        payload_t=1.0,
        environment="atm_to_vac",
        body="kerbin",
        twr_min=1.3,
    )
    r = evaluate_stage(spec, catalog)
    assert r.twr_at_ignition < r.twr_at_burnout
    # 1× LV-T45 produces 215kN at vac but only 215×(250/320)≈168kN at sea level
    # (Isp scaling). For atm_to_vac stages we use sea-level thrust for TWR
    # — matches KSP's SLT — giving ≈3.6 TWR on a 4.75t wet stage.
    expected_atm_thrust = 215 * (250 / 320)
    assert r.twr_at_ignition == pytest.approx(expected_atm_thrust / (4.75 * 9.81), rel=1e-3)
    assert not r.warnings or "TWR" not in r.warnings[0]


@ksp_only
def test_twr_warning_when_underpowered(catalog):
    """Tiny engine with heavy payload triggers TWR warning."""
    spec = StageInput(
        name="test",
        engines=[EngineGroup(engine_part_id="microEngine_v2", count=1)],  # Spark
        tanks=[TankGroup(tank_part_id="fuelTank", count=1)],
        payload_t=20.0,  # way too heavy for a Spark
        environment="atm",
        body="kerbin",
        twr_min=1.0,
    )
    r = evaluate_stage(spec, catalog)
    assert r.twr_at_ignition < 1.0
    assert any("TWR" in w for w in r.warnings)


@ksp_only
def test_asparagus_dv_beats_serial_stack(catalog):
    """A center engine + asparagus boosters should give MORE dV than the same
    parts stacked serially (because outer pairs drop empty mid-burn)."""
    from app.models.stage import BoosterPair
    # Center: 1 Skipper + 4 Rockomax X200-16 tanks. Boosters: 3 pairs of
    # BACC Thumper SRBs (no separate tanks needed; SRB has built-in fuel).
    serial = StageInput(
        name="serial",
        engines=[EngineGroup(engine_part_id="engineLargeSkipper_v2", count=1),
                 EngineGroup(engine_part_id="solidBooster1-1", count=6)],  # 6 SRBs in same stage
        tanks=[TankGroup(tank_part_id="Rockomax16_BW", count=4)],
        payload_t=10.0,
        environment="atm_to_vac",
        body="kerbin",
    )
    asparagus = StageInput(
        name="asparagus",
        engines=[EngineGroup(engine_part_id="engineLargeSkipper_v2", count=1)],
        tanks=[TankGroup(tank_part_id="Rockomax16_BW", count=4)],
        boosters=[BoosterPair(engine_part_id="solidBooster1-1", pair_count=3, asparagus=True)],
        payload_t=10.0,
        environment="atm_to_vac",
        body="kerbin",
    )
    r_serial = evaluate_stage(serial, catalog)
    r_aspar = evaluate_stage(asparagus, catalog)
    # Both have same parts, same wet mass.
    assert r_serial.wet_mass_t == pytest.approx(r_aspar.wet_mass_t, rel=1e-3)
    # Asparagus burns through outer pairs first → drops them while still
    # in flight → final dV strictly larger.
    assert r_aspar.dv_m_s > r_serial.dv_m_s


@ksp_only
def test_srb_uses_builtin_fuel(catalog):
    """A BACC SRB stage uses its built-in solid fuel, ignoring external tanks."""
    spec = StageInput(
        name="srb",
        engines=[EngineGroup(engine_part_id="solidBooster1-1", count=1)],
        tanks=[],
        payload_t=2.0,
        environment="atm_to_vac",
        body="kerbin",
    )
    r = evaluate_stage(spec, catalog)
    # BACC: 820 SolidFuel × 0.0075 t/unit = 6.15t fuel.
    assert r.fuel_mass_t == pytest.approx(6.15)
    # Engine dry mass for BACC is 1.5t (the casing).
    assert r.dry_mass_t == pytest.approx(1.5)
