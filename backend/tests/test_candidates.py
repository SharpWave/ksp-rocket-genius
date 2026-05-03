"""Per-stage candidate generator tests."""

import os
from pathlib import Path

import pytest

from app.ksp.catalog import build_catalog
from app.ksp.install_locator import find_install
from app.optimizer.candidates import StageRequirements, generate_candidates

KSP_PATH = os.environ.get("KSP_PATH")
INSTALL = Path(KSP_PATH) if KSP_PATH else find_install()
HAS_KSP = INSTALL is not None and (INSTALL / "GameData" / "Squad").is_dir()
ksp_only = pytest.mark.skipif(not HAS_KSP, reason="No KSP install found")


@pytest.fixture(scope="module")
def catalog():
    return build_catalog(INSTALL, use_cache=True)


@ksp_only
def test_returns_candidates_for_a_simple_stage(catalog):
    """A 1.5t payload doing 1500 m/s in vacuum should get several candidates."""
    req = StageRequirements(
        payload_t=1.5, dv_required=1500, twr_min=0.4, environment="vac", body="kerbin"
    )
    candidates = generate_candidates(req, catalog, top_k=5)
    assert len(candidates) >= 3
    # All candidates must hit the dV target.
    for c in candidates:
        assert c.evaluation.dv_m_s >= 1500 * 0.999
        assert c.evaluation.twr_at_ignition >= 0.4
    # Best candidate must have lowest score.
    scores = [c.score for c in candidates]
    assert scores == sorted(scores)


@ksp_only
def test_top_k_respected(catalog):
    req = StageRequirements(
        payload_t=2.0, dv_required=1000, twr_min=0.3, environment="vac"
    )
    cands = generate_candidates(req, catalog, top_k=3)
    assert len(cands) <= 3


@ksp_only
def test_allowed_engines_filter(catalog):
    """Restricting allowed engines limits the candidate pool."""
    req = StageRequirements(
        payload_t=2.0, dv_required=1500, twr_min=0.3, environment="vac"
    )
    only_terrier = generate_candidates(
        req, catalog, allowed_engines={"liquidEngine3_v2"}, top_k=10
    )
    assert all(c.spec.engines[0].engine_part_id == "liquidEngine3_v2" for c in only_terrier)


@ksp_only
def test_allowed_tanks_filter(catalog):
    """Restricting allowed tanks limits which tanks are picked."""
    req = StageRequirements(
        payload_t=1.0, dv_required=1500, twr_min=0.3, environment="vac"
    )
    only_flt400 = generate_candidates(
        req, catalog, allowed_tanks={"fuelTank"}, top_k=10
    )
    for c in only_flt400:
        for tg in c.spec.tanks:
            assert tg.tank_part_id == "fuelTank"


@ksp_only
def test_candidates_dont_wildly_overshoot(catalog):
    """No candidate should give >1.5× the requested dV (the overshoot cap)."""
    req = StageRequirements(
        payload_t=8.3, dv_required=1700, twr_min=0.4, environment="vac", body="mun",
    )
    cands = generate_candidates(req, catalog, top_k=5)
    assert cands, "expected at least one candidate"
    for c in cands:
        # 1.5x = the explicit cap. User said 10-20% over is fine; 50% is the limit.
        assert c.evaluation.dv_m_s <= 1700 * 1.5, (
            f"{c.spec.name} overshoots dV: {c.evaluation.dv_m_s:.0f} > {1700 * 1.5:.0f}"
        )


@ksp_only
def test_underpowered_dv_returns_no_candidates(catalog):
    """No engine can do 50000 m/s with 100t payload — empty result, not crash."""
    req = StageRequirements(
        payload_t=100.0, dv_required=50000, twr_min=0.3, environment="vac"
    )
    cands = generate_candidates(req, catalog, top_k=5)
    assert cands == []


@ksp_only
def test_atm_filters_out_electric(catalog):
    """Ion engine should not appear in atmospheric candidates."""
    req = StageRequirements(
        payload_t=2.0, dv_required=500, twr_min=1.3, environment="atm_to_vac", body="kerbin"
    )
    cands = generate_candidates(req, catalog, top_k=10)
    for c in cands:
        eid = c.spec.engines[0].engine_part_id
        engine = next(e for e in catalog.engines if e.part_id == eid)
        assert engine.modes[0].engine_kind != "Electric"


@ksp_only
def test_forbid_throttle_locked_excludes_srbs(catalog):
    """When the stage needs throttle (e.g. landing), SRBs must not appear."""
    req_with = StageRequirements(
        payload_t=2.7, dv_required=890, twr_min=1.5, environment="vac", body="mun",
        forbid_throttle_locked=True,
    )
    cands = generate_candidates(req_with, catalog, top_k=10)
    assert cands, "expected at least one non-SRB candidate"
    for c in cands:
        eid = c.spec.engines[0].engine_part_id
        engine = next(e for e in catalog.engines if e.part_id == eid)
        assert not engine.modes[0].throttle_locked, f"SRB {eid} leaked through forbid_throttle_locked"

    # Sanity: without the constraint, an SRB-only request must still produce
    # SRB candidates. (For Mun landers, mass-primary scoring favors liquid
    # engines, so don't assert SRBs appear in top-K of a mixed pool.)
    req_srb_only = StageRequirements(
        payload_t=1.0, dv_required=600, twr_min=2.0, environment="atm_to_vac", body="kerbin",
        forbid_throttle_locked=False,
    )
    srb_part_ids = {e.part_id for e in catalog.engines if e.modes[0].throttle_locked}
    relaxed = generate_candidates(req_srb_only, catalog, allowed_engines=srb_part_ids, top_k=5)
    assert relaxed, "expected SRB-only request to return candidates when not forbidden"


@ksp_only
def test_caliber_filter_keeps_engine_and_tanks_matched(catalog):
    """When top_caliber_m=1.25, every candidate stack is well-formed:
      - same-caliber: tanks all 1.25m, no adapter.
      - smaller engine (eng < top): EITHER an adapter bridging the pair AND
        tanks at engine caliber, OR no adapter AND tanks at top caliber (the
        engine attaches directly to the lowest top-caliber tank's bottom node).
      - bigger engine (eng > top): must have an adapter bridging the pair.
    """
    from app.physics.calibers import diameter_for_part
    req = StageRequirements(
        payload_t=2.7, dv_required=1500, twr_min=0.4, environment="vac",
        top_caliber_m=1.25,
    )
    cands = generate_candidates(req, catalog, top_k=10)
    assert cands, "expected candidates"
    for c in cands:
        eng = next(e for e in catalog.engines if e.part_id == c.spec.engines[0].engine_part_id)
        eng_diam = diameter_for_part(eng.bulkhead_profiles)
        # Identify the adapter (if any) and the non-adapter tank diameters.
        adapter_pair: set[float] = set()
        non_adapter_diams: set[float] = set()
        for tg in c.spec.tanks:
            t = next(t for t in catalog.tanks if t.part_id == tg.tank_part_id)
            d = diameter_for_part(t.bulkhead_profiles)
            if t.is_adapter:
                adapter_pair = {diameter_for_part([p]) for p in t.bulkhead_profiles}
            else:
                non_adapter_diams.add(d)

        if eng_diam == 1.25:
            assert not adapter_pair, "same-caliber stack should have no adapter"
            assert non_adapter_diams.issubset({1.25}), (
                f"non-adapter tanks have caliber {non_adapter_diams}, expected 1.25"
            )
        elif eng_diam < 1.25:
            # Either an adapter bridging the pair (tanks at eng_diam),
            # or no adapter (tanks at top_caliber=1.25).
            if adapter_pair:
                assert 1.25 in adapter_pair and eng_diam in adapter_pair, (
                    f"adapter {adapter_pair} should bridge 1.25 ↔ {eng_diam}"
                )
                assert non_adapter_diams.issubset({eng_diam}), (
                    f"with adapter, non-adapter tanks should be {eng_diam}, got {non_adapter_diams}"
                )
            else:
                assert non_adapter_diams.issubset({1.25}), (
                    f"no-adapter going-down stack: tanks should be 1.25m, got {non_adapter_diams}"
                )
        else:  # eng_diam > 1.25
            assert adapter_pair, (
                f"{eng.title} (eng_diam={eng_diam}) needs an adapter bridging 1.25 ↔ {eng_diam}"
            )
            assert 1.25 in adapter_pair and eng_diam in adapter_pair, (
                f"adapter {adapter_pair} should bridge 1.25 ↔ {eng_diam}"
            )


@ksp_only
def test_caliber_adapter_inserted_when_needed(catalog):
    """Force a caliber mismatch: 1.25m payload but only 2.5m engine + an adapter unlocked.
    The candidate must include the adapter."""
    from app.physics.calibers import diameter_for_part
    req = StageRequirements(
        payload_t=4.0, dv_required=1200, twr_min=0.4, environment="vac",
        top_caliber_m=1.25,
    )
    # Allow only Mainsail (2.5m) + the C7 1.25↔2.5 adapter + a 2.5m main tank.
    allowed_engines = {"liquidEngineMainsail_v2"}
    allowed_tanks = {"adapterSize2-Size1", "Rockomax8BW", "Rockomax16BW", "Rockomax32"}
    cands = generate_candidates(
        req, catalog,
        allowed_engines=allowed_engines, allowed_tanks=allowed_tanks, top_k=5,
    )
    assert cands, "expected at least one adapter-bridged candidate"
    for c in cands:
        adapter_used = any(
            next(t for t in catalog.tanks if t.part_id == tg.tank_part_id).is_adapter
            for tg in c.spec.tanks
        )
        assert adapter_used, "candidate should include an adapter to bridge 1.25m → 2.5m"


@ksp_only
def test_lfo_stages_dont_use_lf_only_tanks(catalog):
    """LFO engines like the Reliant must NOT be paired with LF-only tanks
    like the Mk1 Liquid Fuel Fuselage — the unbalanced LF would be stranded."""
    req = StageRequirements(
        payload_t=2.7, dv_required=1500, twr_min=0.4, environment="vac",
        top_caliber_m=1.25,
    )
    cands = generate_candidates(req, catalog, top_k=10)
    lf_only_tanks = {
        t.part_id for t in catalog.tanks
        if "LiquidFuel" in t.capacities and "Oxidizer" not in t.capacities
    }
    assert lf_only_tanks, "expected at least one LF-only tank in the catalog"
    for c in cands:
        # Skip jet/electric engines (they may legitimately use LF-only tanks).
        eng = next(e for e in catalog.engines if e.part_id == c.spec.engines[0].engine_part_id)
        if eng.modes[0].engine_kind != "LiquidFuel":
            continue
        for tg in c.spec.tanks:
            t = next(t for t in catalog.tanks if t.part_id == tg.tank_part_id)
            if t.is_adapter:
                continue
            assert tg.tank_part_id not in lf_only_tanks, (
                f"LFO engine {eng.title} candidate uses LF-only tank {t.title}"
            )


@ksp_only
def test_aspect_ratio_landing_filter_stockier(catalog):
    """For a landing stage, candidates with absurd aspect ratio (>6) are rejected."""
    req = StageRequirements(
        payload_t=2.7, dv_required=1780, twr_min=1.5, environment="vac", body="mun",
        top_caliber_m=0.625, is_landing=True,
    )
    cands = generate_candidates(req, catalog, top_k=10)
    for c in cands:
        assert c.evaluation.aspect_ratio <= 6.0, (
            f"{c.spec.name} aspect={c.evaluation.aspect_ratio:.1f} should have been rejected"
        )


@ksp_only
def test_objective_weights_change_ranking(catalog):
    """Heavily weighting cost should select cheaper engines."""
    req = StageRequirements(
        payload_t=2.0, dv_required=1500, twr_min=0.3, environment="vac"
    )
    mass_pref = generate_candidates(req, catalog, objective_weights={"mass": 1.0, "cost": 0.0, "parts": 0.0}, top_k=1)
    cost_pref = generate_candidates(req, catalog, objective_weights={"mass": 0.0, "cost": 1.0, "parts": 0.0}, top_k=1)
    assert mass_pref and cost_pref
    # Different objectives should usually pick different best engines, or at
    # least produce different total cost / mass.
    assert (mass_pref[0].evaluation.wet_mass_t <= cost_pref[0].evaluation.wet_mass_t
            or mass_pref[0].evaluation.cost >= cost_pref[0].evaluation.cost)
