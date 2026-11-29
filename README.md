# ThermoLab

Interactive thermal engineering design and simulation for electronic enclosures. Phases 1–4 are implemented: build an enclosure, add heat-generating components, thermal connections, plate-fin heat sinks, vents and fans (fixed flow or datasheet fan curve), solve a steady-state or transient thermal network, and inspect traceable results in 2D, 3D and charts.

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

Open the app, choose **Basic demo** or **Cooling demo** (vents, fan curve, heat sinks, fan-failure transient), then **Run steady** (Ctrl Enter). Demo inputs are illustrative.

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

## Engineering model

Lumped thermal-resistance network, SI units internally.

| Node | Meaning |
|---|---|
| `junction:<id>` | semiconductor junction — only if R_jc is supplied |
| `component:<id>` | lumped component body / case |
| `air` | well-mixed internal air |
| `wall:<face>:in/out` | inner and outer surface of each of the six faces |
| `heatsink:<id>` | plate-fin heat sink, one node at its base temperature |
| `ambient`, `surroundings` | fixed-temperature boundaries |

| Path | Model |
|---|---|
| Component → air | Σ h·A over exposed faces (faces in contact with walls/other parts excluded) |
| Air → wall | natural convection (Churchill–Chu, horizontal-plate correlations); mixed with flat-plate forced convection when fans run |
| Wall through-thickness / lateral | k(T)·A/L; lateral 1-D path centroid → shared edge |
| Wall → ambient | natural or mixed convection, or manual h |
| Wall → surroundings | εσA(T⁴ − T_sur⁴) as an exact secant conductance |
| Ventilation (fans) | ρ·cp·V̇, V̇ = user estimate **or** fan-curve / flow-path operating point |
| Fan operating point | p_fan(V̇)·ρ/ρ_ref = (ρ/(2A_eff²) + K)·V̇², A_eff = Σ Cd·φ·A over vents; parallel curve fans share the pressure; flagged below 25 % of free-air flow (stall region) |
| Stack ventilation | V̇ = A*·√(2gHΔT/T_in), 1/A*² = 1/A_in² + 1/A_out² (vents split at the area-weighted mean height); off while fans run |
| Heat sink → air | η_o·h·A_t; natural: Bar-Cohen & Rohsenow channel correlation; forced: Teertstra et al. (2000); combined n = 3; fin efficiency tanh(mL_c)/(mL_c) |
| Source → heat sink | R″c/A + t_TIM/(k·A) + base conduction + spreading resistance (Lee et al. 1995) |
| User connections | known R, series layers Σ t/(kA) + R″c/A, or heat pipe (vendor R; Q_max transport check) |

**Steady state:** Σ G·ΔT = Q solved by LU; nonlinear terms by Picard iteration; energy balance checked (≤ 1e-6 relative) and reported. Non-convergence, singular or underdetermined models are reported as failures, never as results.
**Transient:** C·dT/dt = Q − Σ G·ΔT, C = ρ·cp·V; backward Euler with Picard per step; time-step accuracy check uses component time constants on the Schur-reduced system (massless junctions eliminated).

Every run stores the full input snapshot, an input hash, solver settings, all assumptions and all warnings. Each heat path in the Calculations panel shows its formula, correlation, Ra/Re, inputs and reference; out-of-range correlations are flagged, not hidden.

**Not modelled (stated in every result):** internal radiation, heat-sink pressure drop and flow bypass, wind effects on vents, heat-pipe temperature/orientation dependence, spatial temperature fields in the lumped network (see the 2D sub-model below), contact conduction without a defined connection. Non-vertical natural-convection sink configurations are evaluated with the vertical-channel correlation and flagged as outside its validated range.

`POST /api/airflow` returns the fan operating point and curves for an unsaved document without a thermal solve (used by the live fan-curve chart).

## Spatial field (Phase 5)

The **Spatial field** card in Analyze solves conduction inside one part: 2D in-plane for a board, plate or heat-sink base, or a 3D block for a thick part (package, power device). It uses a cell-centred finite-volume solver, and its boundary conditions come from the current steady run (sub-model).

- **Outputs:** hot spots, per-footprint temperatures, and the spreading resistance the lumped network omits. Each solve also reports a Richardson grid-error estimate and its energy balance.
- **Two-way coupling** (boards and plates): the resolved spreading resistance is fed back into the network and the solve iterates. Corrected component temperatures are reported, and the stored steady run is left unchanged.
- **3D blocks:** layer and section views through the hot spot, plus the temperature difference across the part. For a part with R_jc you choose the face its heat enters through.
  - Optional internal layers (tab, die attach, heated die) and a heated patch give die temperatures, compared with the lumped junction.
  - Grids of 20k / 60k / 150k cells solve in about 0.1–3 s.
- **Cut-outs:** boards and plates can have round holes, slots, notches and cut corners (Inspector → Cut-outs). They change the part's area, surfaces and mass in the lumped model. The 2D plate field and the 3D block field (steady and transient) treat them as openings through the thickness, with convecting walls.
- **Transient fields** (boards, plates and heat-sink bases): the field is stepped alongside the transient run, with its heat flows, temperatures, surface coefficients and power schedules at every step. A time scrubber with playback shows the map at any time. A chart compares plate max, plate mean and the lumped curve, and each result reports grid and time-step error estimates. Needs a current transient run.
  - Heat-sink bases carry the full lumped sink capacitance (fins included), so the k → ∞ limit is the lumped history.
  - **Two-way** (boards and plates): each heat-feeding part's effective spreading resistance is fed back into the transient network, iterated to 1 %. Corrected peak temperatures and times are reported per component against the stored transient run, which is left unchanged.
- **Report:** the engineering report includes the steady field (map, footprints, errors) and the transient field: for a plate, plate max / mean / lumped versus time with the peak marked and maps at an early time, the peak and the end on one shared colour range; for a 3D block, block max / mean / lumped (plus heated layer and lumped junction) versus time and the five slices at the peak on one shared colour range; both with grid and time-step errors, energy balance, per-footprint peak and final temperatures, warnings and assumptions. Section 9 sub-sections are numbered consecutively (9a, 9b, …) whichever are present, and the chart colours meet WCAG AA on paper. `GET /api/projects/{id}/runs/{steady}/report?transient=…&spatial=…&transient_spatial=…`; a transient field needs the `transient` run it was solved from, otherwise 400.
- **Transient 3D blocks:** thick parts get the same treatment in 3D, with the steady model's heat input face, heated patch and internal layers (each layer can carry its own ρc_p). A base of up to 200 field steps (a larger API request is capped, with a note), refined after start-up and every schedule change as for the 2D fields; the cell budget is 20k by default (about 40 s for the advanced demo's transistor) or 60k. A slice switcher works with the player. The stats compare the heated layer's peak with the lumped junction's.
- **Canvas:** the field also colours its part on the 2D canvas (top layer for a block). Transient fields stay in the card.
- **API:** `POST /api/projects/{id}/spatial` returns 409 when the steady run is missing or out of date.
- **Background jobs (transient fields):** `POST /api/projects/{id}/spatial/jobs` validates like `/spatial` (409 / 422 at once) and returns 202 `{job_id}`. `GET …/spatial/jobs/{job_id}` reports `status` (queued · running · done · failed · cancelled), `progress` (share of simulated time, 0–1), `phase`, `elapsed_s`, `error` and, when done, the stored `run`. `DELETE …/spatial/jobs/{job_id}` cancels: the solver stops at its next time step and nothing is stored. Jobs are held in memory (two workers) for an hour after they finish.
- **More:** methods, validation (including an independent scikit-fem FEM cross-check) and the FEniCSx / Elmer / OpenFOAM integration study are in [docs/numerical-methods.md](docs/numerical-methods.md).

## Validation

194 automated tests, including: Fourier/Newton/Stefan–Boltzmann/capacitance/ventilation primitives; air properties vs. Incropera Table A.4; series, parallel, multi-source and bridge networks vs. hand-assembled solutions; radiation-only nonlinear node vs. closed form; transient RC vs. the exact discrete backward-Euler solution and the analytical exponential; discrete energy conservation; ventilation-only enclosure vs. Q/(ρ·cp·V̇) exactly; junction = case + P·R_jc; transient converging to steady state; input-validation failures; storage surviving removal of the data folder at runtime. Phase 4: Bar-Cohen–Rohsenow fully developed and isolated-plate asymptotes; optimum fin spacing; Teertstra fully developed and developing limits; fin and overall surface efficiency; spreading resistance → 0 for a full-area source and → the half-space isoflux-disk value 8/(3π²ka) within 5 %; fan operating point vs. the analytic solution for linear curves (single, parallel, density-scaled); vents-only enclosure energy balance against the stack formula; heat-sink network vs. a hand calculation; heat-pipe Q_max warning; schema v1 → v2 upgrade; cooling demo end-to-end through the API. Phase 5: FV fin vs. the analytical cosh solution (second order, base heat within 0.1 %); manufactured 2D solution (second order); k(T) vs. Kirchhoff transform; FV vs. scikit-fem FEM (within 1e-3 of span); sub-model isothermal limit reproduces every lumped temperature; heat-sink base spreading vs. Lee et al. within 25 %; spatial API 409 on stale/missing steady runs; two-way coupling fixed-point consistency, vanishing correction for k → ∞ and monotonic in k. 3D blocks: exact 1D profiles including flux and convection on one face, manufactured 3D solution (second order), scikit-fem hexahedral FEM cross-check, isothermal limit, footprint heat vs. lumped, heat-input validation, layered stack exact in series, layer fractions preserving stack resistance, CG vs. direct solve, die temperature grid independence, mounted-sink face detection. Cut-outs: masked plate equal to a truncated plate, uniform plate with holes, scikit-fem cross-check on a holed plate, cut-out geometry, isothermal limit with holes, split parts rejected. Transient fields: exact backward-Euler decay, decaying 2D mode vs the heat equation (second order in space, first in time), energy conservation per step, k → ∞ reproducing the lumped history, long run reaching the steady field, API 409 on missing or stale transient runs, transient-field report (including cut-outs, 400 on a mismatched transient run) and encoded-frame decoding, background job lifecycle (progress → done → stored run; cancel → nothing stored); heat-sink bases: k → ∞ reproducing the lumped heat-sink history, long run reaching the steady base field, energy balance; two-way transient: vanishing correction for k → ∞, convergence on the demo, CPU peak rising with positive spreading resistance; adaptive field steps after schedule events (time-step error cut ≥ 4×), encoded frames within half a quantisation step; transient 3D blocks: exact backward-Euler decay of a uniform block, 1D slab vs the Fourier series (second order in space, first in time), per-step energy balance on the direct and CG paths, kept-factor preconditioner vs plain CG, k → ∞ reproducing the lumped history, long run reaching the steady block field, layered die vs lumped junction, adaptive field steps restarting after a power step (true time-step error vs a run at every lumped step cut ≥ 5×), field-step cap stated in the notes, API validation; 3D cut-outs: thin block equal to the masked plate as k_z → ∞, loads over removed cells ignored, per-step energy balance, symmetry of a centred hole, empty and split masks rejected, grid convergence on a holed block, holed board block vs plate, isothermal limits (steady and transient). Report: 3D block transient section, consecutive section numbering, chart-colour contrast ≥ 4.5:1, footprint labels kept inside small maps.

## Status vs. roadmap

| Phase | Status |
|---|---|
| 1 Foundation | ✅ projects, design workspace (3 orthographic 2D views + 3D), materials, components, enclosure, steady solver, tests |
| 2 Dynamic | ✅ transient solver, power/fan schedules, T-vs-t charts, run history · ⏳ ambient-change schedules |
| 3 Visualisation | ✅ component- and wall-level thermal colouring in 2D and 3D (cutaway / x-ray / solid), charts, run comparison |
| 4 Advanced cooling | ✅ plate-fin heat sinks (component or wall), fin-channel correlations, spreading resistance, fan curves + flow-path operating point, vents, stack ventilation, heat pipes |
| 5 Numerical methods | ✅ 2D finite-volume plate solver, steady sub-model driven by the lumped run, field map + canvas overlay, FEM cross-check (scikit-fem), FEA/CFD integration study |
| 6 | ⏳ optimisation, assistant |

Engine 0.2.0 changed two Phase-1 results slightly: Churchill–Chu now uses the laminar form (Incropera Eq. 9.27) for Ra ≤ 10⁹, and the internal velocity uses the free (unobstructed) cross-section. Earlier runs show as out of date until re-run.

Storage is JSON files under `backend/data/` (development). PostgreSQL is planned behind the same `ProjectStore` interface.
