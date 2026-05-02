# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Local web app that designs optimal Kerbal Space Program 1 rockets. Replaces the original `Kerbal rocket calculator v2.xlsx` with an iterative top-down designer: pick a mission template, the app proposes top-N engine + tank combinations for each stage, you pick one and its wet mass becomes the payload of the stage below.

The README still says "Phase 2 complete" but the project is well past that — caliber-aware stack building, asparagus radial boosters, save-file unlocked-parts loader, mass-primary scoring with hard constraints (dV, TWR, caliber, aspect ratio for landings), atmospheric SLT, etc. are all shipped. The plan file at `C:\Users\sulli\.claude\plans\i-want-to-make-humble-flame.md` is more current than the README.

## Commands

Backend uses a venv at `.venv/`. **Run backend commands from the `backend/` directory** — the package is configured via `[tool.setuptools.packages.find] where = ["backend"]` in `pyproject.toml`, and `pythonpath = ["backend"]` is set for pytest. Trying to import `app.*` from the project root will fail.

```powershell
# Setup (once)
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
cd frontend && npm install

# Run backend (from backend/)
cd backend
..\.venv\Scripts\python -m uvicorn app.main:app --reload
# API at http://127.0.0.1:8000  ·  OpenAPI docs at /docs

# Run frontend (from frontend/)
cd frontend
npm run dev
# UI at http://127.0.0.1:5173/  ·  Vite proxies /api/* to backend

# All tests
.venv\Scripts\python -m pytest backend/tests

# One test
.venv\Scripts\python -m pytest backend/tests/test_candidates.py::test_caliber_filter_keeps_engine_and_tanks_matched -v

# Frontend type check (no separate lint step)
cd frontend && npx svelte-check --tsconfig ./tsconfig.json

# Backend lint (configured but not in CI)
.venv\Scripts\python -m ruff check backend
```

When running ad-hoc Python scripts that print Unicode (e.g. KSP titles with `→`, `×`), prefix with `PYTHONIOENCODING=utf-8` — the default Windows code page can't encode these.

`gh` (GitHub CLI) is installed at `C:\Program Files\GitHub CLI\gh.exe` and may not be on the shell PATH; call by full path or `export PATH="$PATH:/c/Program Files/GitHub CLI"`.

## KSP install dependency

The catalog parser walks the user's KSP1 install. The default location is `C:\Program Files (x86)\Steam\steamapps\common\Kerbal Space Program\`; override with the `KSP_PATH` environment variable. Tests that need the install use the `ksp_only` skip-mark and run only when found — they're real integration tests against thousands of cfg files.

The catalog is pickled to `backend/app/cache/catalog.pkl`, keyed on a SHA1 of `(path, mtime, size)` for every `.cfg` under `GameData` plus a `_CACHE_VERSION` constant in [backend/app/ksp/catalog.py](backend/app/ksp/catalog.py). **Bump `_CACHE_VERSION` whenever the `Engine` / `Tank` / `PartCatalog` Pydantic schemas change** so existing caches invalidate cleanly. If you add a field and don't bump, deployed users get attribute errors.

## Architecture

The interesting cross-file shapes:

### Catalog pipeline (backend/app/ksp/)

`install_locator.find_install()` → `cfg_parser.parse_file()` (recursive-descent over KSP's curly-brace cfg format) → `catalog.build_catalog()` walks `GameData/**/*.cfg`, classifies parts, dedupes, caches.

Three classification rules to know:
- **Tank-vs-engine tie-breaker**: if `category = FuelTank` is set in the cfg, the part is a tank — even if it also has a `ModuleEngines` block. This rules out parts like `FL-C1000` (Making History fuel tank with a built-in sepratron) being misclassified as engines.
- **Multi-mode engines** (RAPIER, Panther) emit one `EngineMode` per `ModuleEnginesFX` block, keyed by `engineID`. Air-breathing modes are tagged via `IntakeAir` propellant and skipped by the optimizer in v1.
- **Dedupe by title** (preferring `_v2` part_ids) collapses legacy + v2 versions of the same engine/tank.

Module Manager patches (`@PART[…]`, `+PART`, `!RESOURCE`) are **silently ignored**. The catalog sets `has_module_manager_patches=True` if any are detected so the UI can show a warning banner.

Save files (`saves/<name>/persistent.sfs`) parse with the same cfg parser. The `Tech { … part = X }` lines list player-purchased parts; `saves.load_unlocked_parts()` returns the part_id set. **KSP saves use dotted part names** (`solidBooster.sm.v2`) while cfgs use underscores (`solidBooster_sm_v2`); the loader normalizes dots → underscores so they intersect with the catalog cleanly.

### Physics ([backend/app/physics/stage_eval.py](backend/app/physics/stage_eval.py))

`evaluate_stage()` takes a `StageInput` and returns a fully-evaluated `StageEvaluation`. Three branches:

1. **No boosters** — straight Tsiolkovsky.
2. **LFO crossfeed asparagus** — outer pair's tanks feed center engine + all inner-pair engines; outer pair drops when its tanks empty; repeat inward; center burns its own fuel last. Sequential drop events.
3. **SRB parallel staging** — solid fuel can't crossfeed (sealed casing). All SRB pairs fire at t=0, burn their own fuel for time T, drop **simultaneously**. Center engine burns its own LFO during T proportional to its mdot, then continues alone.

The branch is per-`BoosterPair`, picked by `engine_kind == "SolidBooster" and not bp_tanks`.

**Two thrust values** are computed: `total_thrust` (vacuum, used for dV math since dV is dominated by Isp) and `total_thrust_for_twr` (sea-level-scaled for atm/atm_to_vac stages). KSP scales engine thrust as `Isp(P) / Isp(0)` — so a Reliant rated at 240 kN delivers ~205 kN at sea level. Using vacuum thrust for TWR over-reports SLT and is a real footgun.

### Candidate generation ([backend/app/optimizer/candidates.py](backend/app/optimizer/candidates.py))

`generate_candidates()` walks (engine × tank packing × adapter × booster config), evaluates each via `evaluate_stage()`, applies hard constraints, scores by mass-primary, dedupes, returns top-K.

**Hard constraints** (any failure → reject the candidate):
- `dv >= dv_required * 0.999`
- `dv <= dv_required * MAX_DV_OVERSHOOT_RATIO` (1.5×)
- `twr_at_ignition >= twr_min` (using sea-level thrust for atm stages)
- `aspect_ratio <= LANDING_ASPECT_HARD_REJECT` (6.0) when `req.is_landing`
- Engine caliber matches `top_caliber_m`, OR a compatible adapter tank is included

**Score** is `wet_mass_t * 1.0 + cost * 0.001 + parts * 0.05` — wet mass is primary, others are tiebreakers. The user's mental model is "given constraints met, pick the lightest." Don't reintroduce mass/cost mixing without strong reason.

**Tank packing** is greedy-largest-first (coin-change algorithm in `_greedy_largest_first`). Stock LFO tanks share the 1/9 dry/wet ratio so any combo with the same total fuel mass has the same wet mass — the user wants the fewest parts. Single-type packs of the smallest few tanks are also generated as visual-uniformity alternatives.

`_tank_supplies(tank, needed)` requires the tank to provide **all** needed propellants — not any. This rejects LF-only spaceplane fuselages from LFO rocket stages (the unbalanced LF would be stranded). `_engine_compatible_resources()` excludes `IntakeAir` (atmospheric) and `ElectricCharge` (solar/battery, not a fuel-tank resource) from the matching set.

**`ENGINE_COUNTS = (1,)`** — center stack always uses one engine in v1. Multi-engine clusters need specific engine plate parts (Engine Cluster Adapter, Mammoth, Twin-Boar) that aren't yet modeled. If thrust isn't enough, the optimizer adds radial boosters via the asparagus path.

**Booster engine filter**: SRBs need `surface_attachable = True` and `≥100` units of built-in SolidFuel (rejects sepratron-class motors masquerading as boosters). LFO engines don't need `surface_attachable` (in real KSP they're radial-mounted via a small decoupler — the engine itself doesn't need a `srf` profile).

**Final dedup key** is `(engine_part_id, count, booster_signature)`. Different engines (e.g. Reliant vs Swivel — gimbal vs no-gimbal) survive as distinct candidates. Two tank arrangements of the same engine+booster combo collapse to the lowest-scoring one.

### API ↔ UI coupling

The frontend in [frontend/src/lib/api.ts](frontend/src/lib/api.ts) hand-maintains TypeScript types matching the Pydantic models. **No code generation** — when you add or change a field on a Pydantic model in `backend/app/models/`, mirror it in `api.ts` or you'll silently get `undefined` in the UI. The same goes for the `CandidateRequest` request body in `backend/app/api/candidates.py` and the matching TS interface.

Process-wide catalog cache lives in [backend/app/state.py](backend/app/state.py). FastAPI dependency-injection isn't used; `get_catalog()` is just a module-level singleton lazily-initialized on first call. `refresh_catalog()` bypasses the on-disk pickle cache (the `POST /api/parts/refresh` endpoint).

### Mission DB ([backend/app/missions/stock_dv.py](backend/app/missions/stock_dv.py))

Hardcoded stock dV map from the KSP wiki. Each `Leg` has an `action` (launch / transfer / capture / land / ascend / dock / return / stay / drop_subvehicle / redock) and a `requires_throttle` flag derived from action via `_THROTTLE_REQUIRED_ACTIONS`. The frontend's `legsToStages()` ([frontend/src/lib/stages.ts](frontend/src/lib/stages.ts)) groups adjacent legs sharing `(body, environment)` into stages and sets `requires_throttle` and `is_landing` from the legs in the group. These flags propagate through to candidate generation: throttle-required stages exclude SRBs entirely; landing stages enable the aspect-ratio reject.

## Conventions worth respecting

- Per-stage extra mass (decouplers, fairings) is added at the UI layer to the payload propagated to the next stage down — `extraMassByIndex` in [frontend/src/routes/+page.svelte](frontend/src/routes/+page.svelte). Don't push this into the physics layer.
- Stages are designed top-down. `topDownOrder()` reverses the leg-grouped stage list so index 1 (the launch stage, fires first) is the last designed.
- Caliber propagation: stage K's top caliber = stage K+1's `bottom_diameter_m` (the engine of the stage above). The topmost stage's top caliber comes from the user's "Final stage bottom caliber" dropdown.
