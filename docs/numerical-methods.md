# Numerical methods in ThermoLab (Phase 5)

This document covers which spatial methods ThermoLab implements, how they are validated, and how heavier open-source solvers would be integrated instead of rebuilt.

## 1. Methods compared

| Method | What it discretises | Strengths | Weaknesses | Use in ThermoLab |
|---|---|---|---|---|
| Lumped network (Phases 1–4) | One node per part, conductances between nodes | Fast (ms); every number traceable to a formula | No gradients inside a part | Global model |
| Finite difference (FD) | Point values on a structured grid | Simple; easy to verify | Awkward flux boundary conditions and material interfaces; not conservative near them | Not used. FV gives the same stencil on a uniform grid with conservation built in |
| **Finite volume (FV)** | Cell averages; fluxes across faces | Conservative by construction (exact discrete energy balance); handles material jumps with harmonic face conductances; natural for flux and convection boundaries | Structured grid limits geometry to rectangles | **Implemented**: 2D thin-plate conduction (`engine/fv2d.py`) |
| Finite element (FEM) | Shape functions on an unstructured mesh | Arbitrary geometry; higher order; mature libraries | Fluxes are post-processed (not locally conservative); needs meshing | **Cross-check**: scikit-fem solves the same problem in the test suite |
| CFD | Navier–Stokes plus energy | Resolves airflow, recirculation and bypass | Orders of magnitude more expensive; needs a mesh, turbulence models and expertise | **Not rebuilt**: see §4 for an adapter to OpenFOAM |

## 2. What is implemented

### 2.1 2D finite-volume plate solver (`backend/thermolab/engine/fv2d.py`)

The solver handles a thin plate of thickness `t` whose temperature is uniform through the thickness:

    ∂/∂x(k t ∂T/∂x) + ∂/∂y(k t ∂T/∂y) − Σ g_j (T − T_j) + q″ = 0

- **Grid and unknowns.** The grid is uniform with one unknown at each cell centre, using a 5-point stencil.
- **Face conductance.** Face conductance is `t·Δ / (Δx/2k_i + Δx/2k_j)`, the harmonic mean, so flux stays continuous across material changes.
- **Distributed exchange `g_j` (W/m²K).** This term covers surface convection, linearised radiation, and contact over a footprint.
- **Edges.** Each edge is adiabatic, fixed-temperature, or convective. Fixed and convective edges use half-cell conduction in series with `1/(h·A)`.
- **Solver.** The system is solved with a sparse direct method (SciPy SuperLU). When conductivity depends on temperature, `k(T)` is handled by Picard iteration.
- **Outputs.** Each solve reports the heat through every exchange and every edge, plus the discrete energy-balance error. That error is round-off, about 1e-12.

### 2.2 Spatial sub-model (`backend/thermolab/engine/spatial.py`)

The lumped model treats every part as isothermal. The sub-model solves one plate-like part in 2D. Its boundary conditions come from a **converged, current** steady run, so it is one-way coupled:

| Exchange | Boundary condition |
|---|---|
| Part that puts heat into the plate (a CPU on a board, a component under a sink) | Lumped heat flow imposed uniformly over its real footprint |
| Part that takes heat out (sink on a CPU, board under a component) | Held at its lumped temperature through the lumped conductance, over its footprint |
| Top/bottom face convection | The face `h` from the lumped model, applied only where the face is exposed and rescaled to the lumped exposed area |
| Side faces | Convective edge conditions |
| Connection with no defined location (e.g. standoffs) | Spread uniformly; listed as an assumption |
| Heat-sink fin array | `η_o·h·A_t` spread uniformly over the base; fins are not resolved |

**Why the split between flux and temperature conditions.** If every footprint imposed a heat flow, a plate whose surface exchange is small would have a poorly fixed temperature level. Holding downstream parts at their temperatures fixes that level. If every footprint were instead held at a temperature, an upstream part would push less heat than the lumped model, because the plate under it is hotter than the plate's mean. Imposing upstream heat flows keeps energy consistent with the lumped solution.

**Outputs.**

- The field itself, with minimum, mean, maximum and hot-spot location.
- Mean and maximum temperature per footprint.
- **Resolved spreading resistance** per footprint, `(T̄_footprint − T̄_plate) / Q`. The lumped network does not contain this resistance.
- A grid-convergence estimate. The same problem is solved on a grid with half the cells in each direction; for a second-order scheme the error is about the difference divided by 3 (Richardson).
- Warnings when the thin-plate assumption is doubtful (t/L > 10 %) or the estimated grid error exceeds 0.5 K.

**Two-way coupling** (`coupling: "two_way"`, board and plate targets only).

- **How it works.** The resolved spreading resistance under each part that feeds heat into the plate is added in series with that part's connection: `G' = 1/(1/G + R_sp)`. The network is then re-solved and the field re-computed. This repeats until the footprint heat flows change by less than 1 %; on the demo it takes 3–4 rounds.
- **Where results go.** The stored steady run is not changed, because the inputs are the same. The corrected network temperatures are stored in the spatial run and shown in the card and the report.
- **Demo result** (board k = 20 W/m·K):
  - CPU junction 83.0 → 94.3 °C.
  - VRM junction 86.6 → 110.2 °C.
  - Heat into the board through the CPU footprint 9.46 → 6.38 W. The rest is diverted to the heat sink.
- **Heat-sink bases are excluded.** Their network path already contains the Lee (1995) spreading resistance.

**API.**

- `POST /api/projects/{id}/spatial` with `{target, cells_long, k_inplane_w_mk}`. It returns 409 when the steady run is missing, failed or out of date, so a field is never built on stale boundary conditions.
- `GET /api/projects/{id}/spatial/targets` lists the parts that can be modelled.
- Runs are stored as type `spatial` together with `base_run_id`.

**Rule from §7.3 of the specification.** The UI shows a contour only for a stored, current field. The 2D canvas replaces the uniform colour of that one plate and labels it as a solved field; every other part keeps its lumped colour.

## 3. Validation (`backend/tests/test_fv2d.py`, `test_spatial.py`)

| Test | Reference | Result |
|---|---|---|
| Straight fin, convecting faces, adiabatic tip | Incropera Eq. 3.80/3.81 (cosh profile, `q = kA_c m θ_b tanh mL`) | Second order (error ratio ≈ 4 per refinement); base heat within 0.1 % |
| Uniform source between fixed edges | Exact parabola plus the known boundary truncation `q″Δx²/8kt` | Matches to 1e-6 |
| Manufactured `sin·sin` solution in 2D | Exact | Second order |
| `k(T) = k₀(1 + b(T − T₀))` | Kirchhoff transform | < 5 mK |
| Plate with a heated footprint | **scikit-fem** (Q1 Galerkin FEM, independent code) | Agreement within 1e-3 of the temperature span (observed 3e-4) |
| Sub-model with k → ∞ | Must reproduce the lumped temperature exactly | Within 2 mK for board, CPU and both sink bases |
| CPU sink base spreading | Lee et al. (1995) closed form used by the lumped model | Resolved 0.024 K/W vs 0.0275 K/W (−13 %, consistent with the 2D model omitting through-thickness spreading) |
| Grid refinement 100 → 200 cells | Richardson estimate | Peak moves less than 1.5 × the estimate |
| Two-way coupling fixed point | Each feeding part's case temperature = footprint mean + Q/G | Within the plate-mean vs node offset (0.43 K) + 0.05 K |
| Two-way coupling, k → ∞ | No correction | All component changes < 0.01 K |
| Two-way coupling vs in-plane k | Correction must shrink as k increases | CPU Δ at 80 W/m·K < Δ at 20 W/m·K |

## 4. Integration study: FEA and CFD engines

ThermoLab should not rebuild general 3D FEM or CFD solvers. The table below shows how established open-source engines would plug in.

| Engine | Licence | Fit | Integration route |
|---|---|---|---|
| **scikit-fem** | BSD-3 | Small, pure Python; 2D/3D conduction on structured or Gmsh meshes | Already used for cross-validation. It could become a backend for non-rectangular plates (meshed with Gmsh) without changing the API |
| **FEniCSx (DOLFINx)** | LGPL-3 | Production FEM, MPI-parallel, nonlinear k(T), 3D solids | Optional worker process: build the mesh with Gmsh from the project geometry, export loads and boundary conditions from the lumped result, return nodal T on a sampled grid. Heavy install (conda/docker), so keep it out of the core requirements |
| **Elmer FEM** | GPL/LGPL | Multiphysics heat transfer with radiation view factors, solved through `.sif` input files | File-based adapter: write mesh plus SIF, run `ElmerSolver` in a container, parse VTU. Good candidate for internal radiation, which ThermoLab does not model today |
| **OpenFOAM** (`chtMultiRegionFoam`) | GPL-3 | Conjugate heat transfer with real airflow (bypass, recirculation, sink pressure drop) | Case generator: `blockMesh`/`snappyHexMesh` from the enclosure, fan as a `fanPressure` boundary or MRF zone, run as a queued job (minutes to hours), import probe temperatures and wall heat flux. Use it to calibrate the lumped `h` values, not as the interactive solver |

**Recommended adapter shape.**

- A `SpatialEngine` protocol: `prepare(project, steady) → case`, `run(case) → field`, `describe() → method/assumptions`. The current FV solver is the default implementation.
- External engines run in the background job queue that the run record already anticipates (`status` field). The API stays the same because results arrive as a stored run with `type`, `base_run_id` and a sampled field.
- Every external result must pass the same checks before it is shown: an energy-balance report, a mesh/grid-convergence statement, and a comparison against the lumped node temperature.

**Not done in Phase 5, and why.**

- No 3D conduction inside parts: the thin-plate model covers boards and sink bases, the common hot-spot question.
- No CFD: it is far too costly for the interactive loop. The adapter above is the path.
- Two-way coupling is limited to boards and plates, and only to parts that feed heat into the plate. A sink base already carries an analytical spreading resistance in the network.

## 5. Next steps

1. ~~Two-way coupling~~: done (§2.2).
2. **Non-rectangular plates and cut-outs** using scikit-fem on a Gmsh mesh.
3. **Transient fields.** Backward Euler on the same FV operator, driven by the stored transient run.
4. **Several plates coupled at once** (e.g. a board and the sink base together).
