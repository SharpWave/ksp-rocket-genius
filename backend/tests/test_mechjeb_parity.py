"""MechJeb cross-check parity tests for evaluate_stage().

These tests assert that our `evaluate_stage()` produces dV / TWR numbers
within a small tolerance of what MechJeb / KER reports in-game for the
SAME configuration. Reference numbers come from in-game screenshots; new
craft-file-based tests parse a real `.craft` file and assert against
those screenshots.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

import pytest

from app.ksp.catalog import build_catalog
from app.ksp.craft_parser import extract_stage_payload, parse_craft_file
from app.ksp.install_locator import find_install
from app.models.stage import EngineGroup, StageInput, TankGroup
from app.physics.stage_eval import evaluate_stage

KSP_PATH = os.environ.get("KSP_PATH")
INSTALL = Path(KSP_PATH) if KSP_PATH else find_install()
HAS_KSP = INSTALL is not None and (INSTALL / "GameData" / "Squad").is_dir()
ksp_only = pytest.mark.skipif(not HAS_KSP, reason="No KSP install found")

# MechJeb / KER tolerance: dV typically agrees to ≤0.5%, TWR to ≤2%.
DV_REL_TOL = 0.01
TWR_REL_TOL = 0.02


@pytest.fixture(scope="module")
def catalog():
    return build_catalog(INSTALL, use_cache=True)


@ksp_only
def test_lvt45_flt400_vac_payload_1t(catalog):
    """Seed case (no MechJeb screenshot yet): LV-T45 + FL-T400 + 1t payload, vacuum.

    Hand calculation:
        wet_mass = 1.0 (payload) + 1.5 (engine) + 0.25 (FL-T400 dry) + 2.0 (fuel) = 4.75 t
        dry+payload = 2.75 t
        Isp_vac = 320 s
        dV = 320 * 9.80665 * ln(4.75 / 2.75) ≈ 1716 m/s
    """
    spec = StageInput(
        name="seed",
        engines=[EngineGroup(engine_part_id="liquidEngine2_v2", count=1)],
        tanks=[TankGroup(tank_part_id="fuelTank", count=1)],
        payload_t=1.0,
        environment="vac",
        body="kerbin",
    )
    r = evaluate_stage(spec, catalog)
    expected = 320 * 9.80665 * math.log(4.75 / 2.75)
    assert r.dv_m_s == pytest.approx(expected, rel=DV_REL_TOL)


# ---- Craft-file parity tests ---------------------------------------------
#
# These load a real `.craft` from the user's KSP saves directory and assert
# that evaluate_stage() reproduces the in-game MechJeb / KER numbers. Skipped
# automatically when the craft file isn't present (other dev machines).


def _craft_path(save: str, craft_name: str) -> Path | None:
    if INSTALL is None:
        return None
    p = INSTALL / "saves" / save / "Ships" / "VAB" / f"{craft_name}.craft"
    return p if p.exists() else None


_TEST_CRAFT_1 = _craft_path("C2", "test_craft_1")
craft_only_test_craft_1 = pytest.mark.skipif(
    _TEST_CRAFT_1 is None,
    reason="saves/C2/Ships/VAB/test_craft_1.craft not found",
)


SPARK_ID = "liquidEngineMini_v2"
FLT400_BUILTIN = "fuelTank"
ADAPTER_FL_A151L = "Size1p5_Size1_Adapter_01"
TANK_FL_TX220 = "Size1p5_Tank_01"


@ksp_only
@craft_only_test_craft_1
def test_craft_1_upper_stage_matches_mechjeb(catalog):
    """Spark + FL-T400 upper stage of test_craft_1 (KER 'Stage 2').

    In-game KER reported (vacuum):
      Start mass ~3.732t   Burned 2.000t   Vac dV ~2409 m/s   Thrust 20kN
    Upper-stage Spark has istg=2; lower-stage Sparks (istg=3) plus their
    plate (EP-18) and tanks (FL-A151L + FL-TX220) have already fallen
    away by the time the upper stage ignites — they're `is_dropped`.
    """
    craft = parse_craft_file(_TEST_CRAFT_1)
    dropped_part_ids = {SPARK_ID, "EnginePlate1p5", ADAPTER_FL_A151L, TANK_FL_TX220}
    sp = extract_stage_payload(
        craft, catalog,
        is_engine=lambda cp: cp.part_id == SPARK_ID and cp.istg == 2,
        is_tank=lambda cp: cp.part_id == FLT400_BUILTIN,
        # Lower-stage assembly drops at istg=3 / 4 → not present at upper-stage ignition.
        is_dropped=lambda cp: cp.istg in (3, 4) or (
            cp.part_id in {ADAPTER_FL_A151L, TANK_FL_TX220}
        ),
    )
    assert sp.missing_part_ids == [], f"unmapped parts: {sp.missing_part_ids}"
    assert sum(sp.engine_counts.values()) == 1, "expected exactly one upper-stage Spark"

    spec = StageInput(
        name="test_craft_1_upper",
        engines=[EngineGroup(engine_part_id=k, count=v) for k, v in sp.engine_counts.items()],
        tanks=[TankGroup(tank_part_id=k, count=v) for k, v in sp.tank_counts.items()],
        payload_t=sp.payload_t,
        environment="vac",
        body="kerbin",
    )
    r = evaluate_stage(spec, catalog)
    assert r.wet_mass_t == pytest.approx(3.732, abs=0.01)
    assert r.dv_m_s == pytest.approx(2409.0, rel=DV_REL_TOL)
    assert r.total_thrust_kn == pytest.approx(20.0, rel=1e-3)
    assert r.isp_eff_s == pytest.approx(320.0, rel=1e-3)


def _craft_has_lower_stage() -> bool:
    if _TEST_CRAFT_1 is None:
        return False
    txt = _TEST_CRAFT_1.read_text(errors="ignore")
    # Heuristic: lower stage uses the FL-A151L adapter (size1p5↔size1).
    return "Size1p5.Size1.Adapter.01" in txt or "Size1p5_Size1_Adapter_01" in txt


@ksp_only
@craft_only_test_craft_1
@pytest.mark.skipif(not _craft_has_lower_stage(), reason="craft is upper-stage-only")
def test_craft_1_lower_stage_matches_mechjeb(catalog):
    """2× Spark cluster (lower stage) of test_craft_1 (KER 'Stage 5').

    In-game KER reported (vacuum):
      Start mass ~8.744t   End mass ~4.645t   Burned 4.100t
      Vac dV ~1986 m/s   ISP 320s   Thrust 40kN   TWR(SL) 0.39
    Lower-stage Sparks have istg=3; their tanks (FL-A151L adapter +
    FL-TX220) have istg=1 (decouple later) but they're the propellant
    feed for the istg=3 Sparks. Everything else (upper stage + payload)
    rolls up as inert mass.
    """
    craft = parse_craft_file(_TEST_CRAFT_1)
    sp = extract_stage_payload(
        craft, catalog,
        is_engine=lambda cp: cp.part_id == SPARK_ID and cp.istg == 3,
        is_tank=lambda cp: cp.part_id in {ADAPTER_FL_A151L, TANK_FL_TX220},
    )
    assert sp.missing_part_ids == [], f"unmapped parts: {sp.missing_part_ids}"
    assert sum(sp.engine_counts.values()) == 2, "expected two lower-stage Sparks"

    spec = StageInput(
        name="test_craft_1_lower",
        engines=[EngineGroup(engine_part_id=k, count=v) for k, v in sp.engine_counts.items()],
        tanks=[TankGroup(tank_part_id=k, count=v) for k, v in sp.tank_counts.items()],
        payload_t=sp.payload_t,
        environment="vac",
        body="kerbin",
    )
    r = evaluate_stage(spec, catalog)
    assert r.wet_mass_t == pytest.approx(8.744, abs=0.015)
    assert r.dv_m_s == pytest.approx(1986.0, rel=DV_REL_TOL)
    assert r.total_thrust_kn == pytest.approx(40.0, rel=1e-3)
    assert r.isp_eff_s == pytest.approx(320.0, rel=1e-3)


# ---- Nerv (LF-only) on stock LFO tanks: dead weight vs drained Ox -------

NERV_ID = "nuclearEngine"
FLT400_ID = "fuelTank"     # FL-T400, 1.25m LFO


@ksp_only
def test_nerv_on_lfo_tank_full_oxidizer_counts_as_dead_weight(catalog):
    """1× Nerv + 1× FL-T400 (Ox NOT drained), payload 1t, vacuum.

    The 1.1t Oxidizer can't be burned by the Nerv but stays in the tank as
    dead weight. m_initial includes it; m_final still includes it. ΔV is
    much lower than the optimistic 'Ox drained' case.

    Hand calc:
      LF density = Ox density = 0.005 t/unit
      FL-T400: 180 LF (=0.9t) + 220 Ox (=1.1t), dry 0.25t, wet 2.25t
      Nerv mass = 3t, Isp_vac = 800s
      m_init = 1 + 3 + 0.25 + 0.9 + 1.1 = 6.25t
      m_final = m_init - 0.9 (LF burned) = 5.35t
      ΔV = 800 * 9.80665 * ln(6.25/5.35) ≈ 1221 m/s
    """
    spec = StageInput(
        name="nerv_dead_ox",
        engines=[EngineGroup(engine_part_id=NERV_ID, count=1)],
        tanks=[TankGroup(tank_part_id=FLT400_ID, count=1)],
        payload_t=1.0,
        environment="vac",
        body="kerbin",
        drain_unused_resources=False,
    )
    r = evaluate_stage(spec, catalog)
    expected = 800.0 * 9.80665 * math.log(6.25 / 5.35)
    assert r.wet_mass_t == pytest.approx(6.25, abs=0.005)
    assert r.dv_m_s == pytest.approx(expected, rel=DV_REL_TOL)


@ksp_only
def test_nerv_on_lfo_tank_drained_oxidizer(catalog):
    """1× Nerv + 1× FL-T400 with Ox drained pre-launch, payload 1t, vacuum.

    With Ox treated as drained, m_initial drops by 1.1t; the rocket flies
    much lighter and ΔV is close to what you'd get from a dedicated LF tank.
      m_init = 1 + 3 + 0.25 + 0.9 = 5.15t
      m_final = 5.15 - 0.9 = 4.25t
      ΔV = 800 * 9.80665 * ln(5.15/4.25) ≈ 1509 m/s
    """
    spec = StageInput(
        name="nerv_drained_ox",
        engines=[EngineGroup(engine_part_id=NERV_ID, count=1)],
        tanks=[TankGroup(tank_part_id=FLT400_ID, count=1)],
        payload_t=1.0,
        environment="vac",
        body="kerbin",
        drain_unused_resources=True,
    )
    r = evaluate_stage(spec, catalog)
    expected = 800.0 * 9.80665 * math.log(5.15 / 4.25)
    assert r.wet_mass_t == pytest.approx(5.15, abs=0.005)
    assert r.dv_m_s == pytest.approx(expected, rel=DV_REL_TOL)


# ---- Add MechJeb-screenshot cases below as the user supplies them. -------
#
# Template:
#
# @ksp_only
# def test_mechjeb_<scenario>(catalog):
#     spec = StageInput(
#         name="...",
#         engines=[EngineGroup(engine_part_id="...", count=N)],
#         tanks=[TankGroup(tank_part_id="...", count=N)],
#         payload_t=...,
#         environment="vac" | "atm" | "atm_to_vac",
#         body="kerbin",
#     )
#     r = evaluate_stage(spec, catalog)
#     mechjeb_dv = ...     # from screenshot
#     mechjeb_twr = ...    # from screenshot
#     assert r.dv_m_s == pytest.approx(mechjeb_dv, rel=DV_REL_TOL)
#     assert r.twr_at_ignition == pytest.approx(mechjeb_twr, rel=TWR_REL_TOL)
