# ThermoLab

Interactive thermal engineering design and simulation for electronic enclosures. **Phase 1 (functional foundation)** is implemented: build an enclosure, add heat-generating components, define thermal connections and cooling, solve a steady-state or transient thermal network, and inspect traceable results.

## Running locally

Requirements: Python ≥ 3.11, Node ≥ 20.

```bash
# backend (engine + API) — http://127.0.0.1:8000
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # Windows; use .venv/bin on macOS/Linux
.venv/Scripts/python -m uvicorn thermolab.api.app:app --port 8000

# frontend — http://localhost:5173 (proxies /api to the backend)
cd frontend
npm install
npm run dev

# engineering validation suite
cd backend && .venv/Scripts/python -m pytest
```

Open the app, choose **Open demonstration project**, then **Run steady** (Ctrl Enter).

## Architecture

```
backend/thermolab/
  engine/            pure computation; no web or storage imports
    constants.py     SI constants with sources
    air.py           dry-air properties (ideal gas, Sutherland)
    heat_transfer.py Fourier, Newton, Stefan–Boltzmann, ventilation, capacitance
    correlations.py  natural / forced / mixed convection (Incropera 7th ed.), validity flags
    properties.py    temperature-dependent conductivity k(T)
    network.py       thermal graph: nodes, conductors, determinacy check
    solver.py        steady (LU + Picard) and transient (backward Euler) solvers
    enclosure.py     validation + enclosure → network builder; model assumptions
    runner.py        orchestration, results processing, energy balance, limit checks
  model.py           versioned project document (schema_version 1, Pydantic)
  materials.py       material library with sources and reference/typical basis
  demo.py            §14 demonstration project (illustrative inputs)
  report.py          printable engineering report (HTML → PDF via browser print)
  api/               FastAPI app + JSON-file store (swappable for PostgreSQL)
backend/tests/       analytical validation, enclosure physics, API lifecycle
frontend/src/        React + TypeScript + Tailwind workspace; hand-built SVG charts/2D canvas; Three.js 3D view (lazy-loaded)
DESIGN.md            design system: tokens, components, decisions log
```

## Engineering model (Phase 1)

Lumped thermal-resistance network, SI units internally.

| Node | Meaning |
|---|---|
| `junction:<id>` | semiconductor junction — only if R_jc is supplied |
| `component:<id>` | lumped component body / case |
| `air` | well-mixed internal air |
| `wall:<face>:in/out` | inner and outer surface of each of the six faces |
| `ambient`, `surroundings` | fixed-temperature boundaries |

| Path | Model |
|---|---|
| Component → air | Σ h·A over exposed faces (faces in contact with walls/other parts excluded) |
| Air → wall | natural convection (Churchill–Chu, horizontal-plate correlations); mixed with flat-plate forced convection when fans run |
| Wall through-thickness / lateral | k(T)·A/L; lateral 1-D path centroid → shared edge |
| Wall → ambient | natural or mixed convection, or manual h |
| Wall → surroundings | εσA(T⁴ − T_sur⁴) as an exact secant conductance |
| Ventilation | ρ·cp·V̇ (user-supplied installed operating airflow) |
| User connections | known R, or series layers Σ t/(kA) + R″c/A |

**Steady state:** Σ G·ΔT = Q solved by LU; nonlinear terms by Picard iteration; energy balance checked (≤ 1e-6 relative) and reported. Non-convergence, singular or underdetermined models are reported as failures, never as results.
**Transient:** C·dT/dt = Q − Σ G·ΔT, C = ρ·cp·V; backward Euler with Picard per step; time-step accuracy check uses component time constants on the Schur-reduced system (massless junctions eliminated).

Every run stores the full input snapshot, an input hash, solver settings, all assumptions and all warnings. Each heat path in the Calculations panel shows its formula, correlation, Ra/Re, inputs and reference; out-of-range correlations are flagged, not hidden.

**Not modelled (stated in every result):** internal radiation, fan curves / system pressure loss, spatial temperature fields, contact conduction without a defined connection.

## Validation

49 automated tests, including: Fourier/Newton/Stefan–Boltzmann/capacitance/ventilation primitives; air properties vs. Incropera Table A.4; series, parallel, multi-source and bridge networks vs. hand-assembled solutions; radiation-only nonlinear node vs. closed form; transient RC vs. the exact discrete backward-Euler solution and the analytical exponential; discrete energy conservation; ventilation-only enclosure vs. Q/(ρ·cp·V̇) exactly; junction = case + P·R_jc; transient converging to steady state; input-validation failures; storage surviving removal of the data folder at runtime.

## Status vs. roadmap

| Phase | Status |
|---|---|
| 1 Foundation | ✅ projects, design workspace (3 orthographic 2D views + 3D), materials, components, enclosure, steady solver, tests |
| 2 Dynamic | ✅ transient solver, power/fan schedules, T-vs-t charts, run history · ⏳ ambient-change schedules |
| 3 Visualisation | ✅ component- and wall-level thermal colouring in 2D and 3D (cutaway / x-ray / solid), charts, run comparison |
| 4–6 | ⏳ heat sinks, fan curves, spatial solvers, optimisation, assistant |

Storage is JSON files under `backend/data/` (development). PostgreSQL is planned behind the same `ProjectStore` interface.
