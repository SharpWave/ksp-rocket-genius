# KSP Rocket Genius

Local web app to design optimal Kerbal Space Program 1 rockets. Replaces and extends the
single-stage `Kerbal rocket calculator v2.xlsx` with multi-stage support, asparagus
crossfeed modeling, mission-aware delta-v budgeting, and a parts catalog parsed from
your real KSP install (so it works with mods).

## Status

Phase 2 complete. Working features:

- **Parts catalog** auto-parsed from `GameData/**/*.cfg` (engines, fuel tanks, resources,
  multi-mode engines, SRBs). 49 stock fuel tanks, 57 stock engines on a stock install.
  Localized titles. Detects Module Manager mods and warns.
- **Single-stage analyzer**: pick engine + count + tank + payload + environment, get
  ΔV, effective Isp, total thrust, TWR at ignition/burnout, burn time, cost.
- **Spreadsheet parity verified**: 1× LV-T45 + 1× FL-T400 + 1t payload in vacuum gives
  ΔV = 1715 m/s exactly as the spreadsheet computes.

Phases 3–6 (multi-stage, mission DB, optimizer, asparagus, polish) are still to do.

## Running

Requires Python 3.11+ and Node 20+. KSP1 must be installed in a standard Steam location
or pointed at via the `KSP_PATH` environment variable.

### Backend

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
cd backend
..\.venv\Scripts\python -m uvicorn app.main:app --reload
```

The API serves at `http://127.0.0.1:8000`. OpenAPI docs at `/docs`.

### Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open `http://127.0.0.1:5173/`. Vite proxies `/api/*` to the backend.

### Tests

```powershell
.venv\Scripts\python -m pytest backend/tests
```

31 tests, all passing. Tests against the real KSP install are skipped automatically when
no install is found.

## Architecture

See [the implementation plan](C:\Users\sulli\.claude\plans\i-want-to-make-humble-flame.md)
for the full design.

- `backend/app/ksp/` — install locator, hand-rolled .cfg parser, localization loader,
  resource densities, catalog builder (cached to `cache/catalog.pkl`).
- `backend/app/physics/` — body gravities, single-stage Tsiolkovsky evaluator. Multi-stage
  and asparagus arrive in Phases 3 and 5.
- `backend/app/models/` — Pydantic models shared between the API and the physics layer.
- `backend/app/api/` — FastAPI routers for `/api/parts`, `/api/parts/refresh`,
  `/api/evaluate`.
- `frontend/` — SvelteKit 2 + TypeScript. Static SPA; one page so far.
