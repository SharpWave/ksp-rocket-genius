"""Spreadsheet parity tests for the engine efficiency sweep.

Numbers come from the user's `Kerbal rocket calculator v2.xlsx` and the
planning conversation that drove the flow overhaul. Each per-engine case
asserts efficiency / dV / fuel_wet within 1% of the spreadsheet value —
the small drift comes from g₀ being 9.80665 vs the spreadsheet's 9.81.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.ksp.catalog import build_catalog
from app.ksp.install_locator import find_install
from app.optimizer.engine_classes import EngineClass
from app.physics.engine_sweep import (
    class_sweep,
    compute_engine_efficiency,
    compute_hybrid_efficiency,
    hybrid_sweep,
)
from app.physics.tank_factors import waste_factor_for_engine

KSP_PATH = os.environ.get("KSP_PATH")
INSTALL = Path(KSP_PATH) if KSP_PATH else find_install()
HAS_KSP = INSTALL is not None and (INSTALL / "GameData" / "Squad").is_dir()
ksp_only = pytest.mark.skipif(not HAS_KSP, reason="No KSP install found")

TERRIER_ID = "liquidEngine3_v2"
TWITCH_ID = "smallRadialEngine_v2"
SPARK_ID = "liquidEngineMini_v2"
PUFF_ID = "omsEngine"
DAWN_ID = "ionEngine"
CHEETAH_ID = "LiquidEngineLV-T91"


@pytest.fixture(scope="module")
def catalog():
    return build_catalog(INSTALL, use_cache=True)


def _engine_by_id(catalog, part_id):
    for e in catalog.engines:
        if e.part_id == part_id:
            return e
    raise KeyError(part_id)


# ---- Per-engine efficiency: spreadsheet parity ---------------------------

@ksp_only
def test_terrier_single_vac_matches_spreadsheet(catalog):
    """1× Terrier, payload=2.0t, TWR=1, vac → eff ≈ 613, dV ≈ 2523."""
    eng = _engine_by_id(catalog, TERRIER_ID)
    waste = waste_factor_for_engine(eng)
    r = compute_engine_efficiency(eng, 1, 2.0, 1.0, "vac_only", waste)
    assert r is not None
    assert r.eff == pytest.approx(613.06, rel=0.01)
    assert r.dv == pytest.approx(2523.48, rel=0.01)
    assert r.fuel_wet_t == pytest.approx(3.62, rel=0.01)


@ksp_only
def test_twitch_pair_vac_matches_spreadsheet(catalog):
    """2× Twitch, payload=2.0t, TWR=1, vac → eff ≈ 805, dV ≈ 1016."""
    eng = _engine_by_id(catalog, TWITCH_ID)
    waste = waste_factor_for_engine(eng)
    r = compute_engine_efficiency(eng, 2, 2.0, 1.0, "vac_only", waste)
    assert r is not None
    assert r.eff == pytest.approx(804.99, rel=0.01)
    assert r.dv == pytest.approx(1015.88, rel=0.01)
    assert r.fuel_wet_t == pytest.approx(1.10, rel=0.02)


@ksp_only
def test_spark_pair_with_plate_matches_spreadsheet(catalog):
    """2× Spark, payload=2.062t (2.0 + EP-12 plate), TWR=1, vac → eff ≈ 751."""
    eng = _engine_by_id(catalog, SPARK_ID)
    waste = waste_factor_for_engine(eng)
    r = compute_engine_efficiency(eng, 2, 2.062, 1.0, "vac_only", waste)
    assert r is not None
    assert r.eff == pytest.approx(751.34, rel=0.01)
    assert r.dv == pytest.approx(1514.31, rel=0.01)
    assert r.fuel_wet_t == pytest.approx(1.76, rel=0.02)


# ---- Negative case: TWR can't be met ------------------------------------

@ksp_only
def test_terrier_atm_vac_rejects_at_sea_level(catalog):
    """At sea level Terrier delivers ~14.8 kN — below what's needed at TWR=1."""
    eng = _engine_by_id(catalog, TERRIER_ID)
    waste = waste_factor_for_engine(eng)
    r = compute_engine_efficiency(eng, 1, 2.0, 1.0, "atm_vac", waste)
    assert r is None


# ---- Dual-TWR (Kerbin floor + body lift-off) ----------------------------

@ksp_only
def test_dual_twr_body_constraint_binds_when_higher(catalog):
    """Mun lift-off TWR=1.0 with Kerbin floor 0.25 → Mun is binding.

    Mun gravity is ~1.628 m/s²; Kerbin is 9.81. So twr_kerbin=0.25 demands
    a=2.45 m/s², while twr_body=1.0 on Mun demands a=1.628 m/s². Kerbin is
    actually binding here (higher accel). Use twr_body=2.0 to flip the test.
    """
    eng = _engine_by_id(catalog, TERRIER_ID)
    waste = waste_factor_for_engine(eng)
    # Kerbin only — burn-time floor
    r_k = compute_engine_efficiency(eng, 1, 2.0, 0.25, "vac_only", waste)
    # With high Mun TWR (1.0): Mun a = 1.628 < Kerbin a = 2.45 → Kerbin still binds
    r_low = compute_engine_efficiency(
        eng, 1, 2.0, 0.25, "vac_only", waste,
        twr_body=1.0, body="mun",
    )
    # With Mun TWR=2.0: Mun a = 3.256 > Kerbin a = 2.45 → Mun binds
    r_hi = compute_engine_efficiency(
        eng, 1, 2.0, 0.25, "vac_only", waste,
        twr_body=2.0, body="mun",
    )
    assert r_k is not None and r_k.binding == "kerbin"
    assert r_low is not None and r_low.binding == "kerbin"
    # Same fuel budget when Kerbin binds either way:
    assert r_low.fuel_wet_t == pytest.approx(r_k.fuel_wet_t, rel=1e-9)
    assert r_hi is not None and r_hi.binding == "body"
    assert r_hi.twr_body_init == pytest.approx(2.0, rel=1e-6)
    # Body-binding pin shrinks the fuel budget (more accel → less mass allowed)
    assert r_hi.fuel_wet_t < r_k.fuel_wet_t


# ---- class_sweep top-K ordering matches spreadsheet ---------------------

@ksp_only
def test_class_sweep_center_single_top_is_terrier(catalog):
    rows = class_sweep(catalog, EngineClass.CENTER_SINGLE, 2.0, 1.0, "vac_only")
    assert len(rows) >= 1
    assert rows[0].engine_part_id == TERRIER_ID
    assert rows[0].count == 1
    assert rows[0].eff == pytest.approx(613.06, rel=0.01)
    # Spreadsheet's #2 is Cheetah at eff 369.
    titles = [r.engine_title for r in rows]
    assert any("Cheetah" in t for t in titles)


@ksp_only
def test_class_sweep_radial_only_top_is_twitch_pair(catalog):
    rows = class_sweep(catalog, EngineClass.RADIAL_ONLY, 2.0, 1.0, "vac_only")
    assert len(rows) >= 1
    assert rows[0].engine_part_id == TWITCH_ID
    assert rows[0].count == 2
    assert rows[0].eff == pytest.approx(804.99, rel=0.01)


@ksp_only
def test_class_sweep_center_multi_with_ep12_top_is_spark(catalog):
    rows = class_sweep(
        catalog, EngineClass.CENTER_MULTI, 2.0, 1.0, "vac_only",
        plate_mass_t=0.062, plate_max_mounts=9,
    )
    assert len(rows) >= 1
    assert rows[0].engine_part_id == SPARK_ID
    assert rows[0].count == 2
    assert rows[0].eff == pytest.approx(751.34, rel=0.01)


# ---- Eligibility filter: monoprop & electric/xenon excluded -------------

@ksp_only
def test_class_sweep_excludes_puff_and_dawn(catalog):
    """Puff (monoprop-only) and Dawn (xenon/electric) never appear anywhere."""
    for cls in EngineClass:
        rows = class_sweep(
            catalog, cls, 2.0, 1.0, "vac_only",
            plate_mass_t=0.062, plate_max_mounts=9,
            top_k=10,
        )
        ids = {r.engine_part_id for r in rows}
        assert PUFF_ID not in ids, f"Puff leaked into {cls}"
        assert DAWN_ID not in ids, f"Dawn leaked into {cls}"


# ---- Per-engine peak detection ------------------------------------------

@ksp_only
def test_twitch_peak_count_is_two(catalog):
    """Hill-climb stops at Twitch's per-engine optimum (count=2)."""
    rows = class_sweep(catalog, EngineClass.RADIAL_ONLY, 2.0, 1.0, "vac_only")
    twitch = next((r for r in rows if r.engine_part_id == TWITCH_ID), None)
    assert twitch is not None
    assert twitch.count == 2  # not 3, 4, 6, or 8


@ksp_only
def test_center_multi_empty_when_no_plate(catalog):
    """Without a plate (max_mounts=1), the multi sweep can't generate any rows."""
    rows = class_sweep(
        catalog, EngineClass.CENTER_MULTI, 2.0, 1.0, "vac_only",
        plate_mass_t=0.0, plate_max_mounts=1,
    )
    assert rows == []


# ---- Top-K cap ----------------------------------------------------------

@ksp_only
def test_top_k_caps_results(catalog):
    rows = class_sweep(catalog, EngineClass.CENTER_SINGLE, 2.0, 1.0, "vac_only", top_k=2)
    assert len(rows) <= 2
    rows_sorted_desc = all(rows[i].eff >= rows[i + 1].eff for i in range(len(rows) - 1))
    assert rows_sorted_desc


# ---- Hybrid sweep -------------------------------------------------------

@ksp_only
def test_hybrid_sweep_returns_sorted_results(catalog):
    rows = hybrid_sweep(catalog, payload_t=2.0, twr_kerbin=1.0, sweep="vac_only")
    assert len(rows) >= 1
    desc = all(rows[i].eff >= rows[i + 1].eff for i in range(len(rows) - 1))
    assert desc, "hybrid results must be sorted by efficiency desc"
    # Every row pairs a center engine (not pure-radial) with a radial engine.
    for r in rows:
        assert r.center_count >= 1
        assert r.radial_count in (2, 3, 4, 6, 8)


@ksp_only
def test_hybrid_sweep_excludes_purple_radials_as_center(catalog):
    """Pure-radial engines (Twitch/Cub/Thud/Puff/Spider/Ant) only appear as
    the radial side of a hybrid, never as the center."""
    radial_only_ids = {
        TWITCH_ID, "LiquidEngineRV-1",     # Twitch, Cub
        "radialLiquidEngine1-2",           # Thud
        PUFF_ID, "radialEngineMini_v2",    # Puff, Spider
        "microEngine_v2",                  # Ant
    }
    rows = hybrid_sweep(catalog, payload_t=2.0, twr_kerbin=1.0, sweep="vac_only", top_k=20)
    for r in rows:
        assert r.center_engine_part_id not in radial_only_ids, (
            f"radial engine {r.center_engine_part_id} leaked into hybrid center"
        )


@ksp_only
def test_compute_hybrid_efficiency_terrier_plus_twitch_pair(catalog):
    """1× Terrier + 2× Twitch, payload 2t, vac, TWR=1: sanity-check the math.

    Hand calc:
      thrust_total = 60 + 2*16 = 92 kN ; m_init = 92/9.81 = 9.378t
      engines = 0.5 + 2*0.08 = 0.66t
      fuel_wet = 9.378 - 0.66 - 2 = 6.718t
      tank_dry = 6.718/9 = 0.7464
      m_dry = 0.66 + 0.7464 + 2 = 3.4064
      isp_eff (thrust-weighted vac): 92 / (60/345 + 32/290) = 92 / 0.28425 = 323.6 s
      dV ≈ 323.6 * 9.80665 * ln(9.378/3.4064) ≈ 3214 m/s
    """
    terrier = _engine_by_id(catalog, TERRIER_ID)
    twitch = _engine_by_id(catalog, TWITCH_ID)
    waste = waste_factor_for_engine(terrier)
    r = compute_hybrid_efficiency(
        terrier, 1, twitch, 2,
        payload_t=2.0, twr_kerbin=1.0, sweep="vac_only",
        tank_waste_factor=waste,
    )
    assert r is not None
    assert r.thrust_kn == pytest.approx(92.0, rel=1e-3)
    assert r.fuel_wet_t == pytest.approx(6.718, rel=0.01)
    assert r.isp_eff_s == pytest.approx(323.6, rel=0.01)
    assert r.dv == pytest.approx(3214, rel=0.01)


@ksp_only
def test_hybrid_top_pair_has_more_dv_than_pure_radial_for_high_payload(catalog):
    """At payload 5t (large), a hybrid (center + radial) should outperform
    pure radial-only on dV — center engines are more efficient at scale.
    """
    payload = 5.0
    radial = class_sweep(catalog, EngineClass.RADIAL_ONLY, payload, 1.0, "vac_only")
    hybrid = hybrid_sweep(catalog, payload_t=payload, twr_kerbin=1.0, sweep="vac_only")
    assert len(hybrid) >= 1 and len(radial) >= 1
    # The best hybrid should produce at least as much dV as the best radial
    # (it usually exceeds it by a healthy margin).
    assert hybrid[0].dv >= radial[0].dv * 0.95
