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

- `POST /api/projects/{id}/spatial` with `{target, cells_long, k_inplane_w_mk, coupling, model, heat_input}`; `model` is `auto`, `plate` or `block`. It returns 409 when the steady run is missing, failed or out of date, so a field is never built on stale boundary conditions.
- `GET /api/projects/{id}/spatial/targets` lists the parts that can be modelled.
- Runs are stored as type `spatial` together with `base_run_id`.

**Rule from §7.3 of the specification.** The UI shows a contour only for a stored, current field. The 2D canvas replaces the uniform colour of that one plate and labels it as a solved field; every other part keeps its lumped colour.

### 2.3 3D block sub-model (`fv3d.py`, `spatial3d.py`)

Thick parts (packages, power devices, blocks) are not plates: heat crosses the body in all three directions. They are modelled as a homogeneous rectangular block.

**Solver (`fv3d`).** Cell-centred finite volume, 7-point stencil, harmonic-mean face conductance, Picard iteration for k(T). Conductivity may be anisotropic per cell (kx, ky, kz).

**Linear solve.**

- Up to 6,000 unknowns: sparse direct (SuperLU).
- Above that: conjugate gradients with a Jacobi preconditioner, to a relative residual of 1e-12. The matrix is symmetric positive definite. If CG fails, the solve falls back to the direct solver.
- Timing: SuperLU took 4.4 s at 38k cells; CG takes 0.1 s.

**Grid presets.** These are cell budgets of 20k, 60k and 150k (the maximum). The grid fills the chosen budget, so each preset is a distinct grid.

**Boundary faces.** Each face cell carries a face node that is eliminated analytically. All exchanges on that face cell (convection, contacts, imposed flux) share its half-cell of conduction:

    T_f = (G_h·T_c + Σ gᵢ·A·Tᵢ + q″·A) / (G_h + Σ gᵢ·A),   G_h = k·A / (Δ/2)

A held temperature (g = ∞) fixes T_f. Heat imposed on a face therefore enters *at* the face, not at the cell centre. The first version deposited it at the cell centre, which is first order: the demo's grid estimates were 1–2.7 K. With face nodes they are ≤ 0.27 K (≤ 0.01 K for the power parts).

**Sub-model rules.** The rules follow the plate model:

- Contacts on any face of the part become footprints, using the same flux/Robin rule as the plate.
- A connection to an enclosure wall is localised on the part face that looks at that wall within 5 mm, for example across a gap pad. This is stated as an assumption.
- A mounted heat sink acts on the face its base sits on, found from the geometry (smallest gap ≤ 10 mm with in-plane overlap). The mount definition (the top face) is the fallback. The assumption names the face.
- Connections without a location are spread over the whole surface.

**Internal layers.** An optional stack (up to 8 layers) starts at the heat-input face, for example a copper tab, die attach and die. Each layer has a thickness and a conductivity, and the remainder is the component material.

- **Mixed cells.** On the uniform grid, a cell holding several layers gets the series average of its layer fractions across the layers and the parallel average along them. The through-stack resistance of every cell is therefore exact, which is tested.
- **Grid refinement.** The stack axis is refined so the heated layer, and every layer thicker than 5 % of the depth, spans at least 4 cells (up to 96 cells). The in-plane axes give up cells to keep within budget.
- **Thin passive layers.** Layers such as a 50 µm attach act through their exact series resistance.
- **Effect on the demo transistor** (tab, attach and die over a 25 % patch). Without stack refinement, the die temperature drifted 63.9 → 58.4 → 56.2 °C over the three presets. With refinement it agrees within 0.004 K across presets, and the grid estimate is ≤ 0.36 K.
- **Heated layer.** One layer can be marked as heated (the die), and the power is then generated in it. The result reports the die's maximum and power-weighted mean, next to the lumped junction (case + P·R_jc), with a warning that the field now includes the path that R_jc represents.
- **Heated area.** Heat entering through a face, or generated in the heated layer, can be confined to a centred patch with the face's aspect ratio (the die footprint).

**Heat input is a user choice.** Where the heat enters is not in the lumped model.

- **Part has R_jc:** the heat reaches the body at the case reference surface (exposed pad, tab or lid). The user must pick that face, or the API returns 422. A volumetric source is allowed but carries a warning: the body would then carry heat that in reality bypasses it.
- **Part without R_jc:** the default is a uniform volumetric source.

**Outputs.**

- Field views: the top, mid and bottom layers, plus x–z and y–z sections through the hot spot.
- Statistics: the 3D hot spot and the largest temperature difference across the thinnest dimension.
- Footprints, with the face(s) each one lies on.
- A spreading resistance only where the footprint is not on the heat-input face. There, rise/heat is not a spreading resistance.

**Model choice.** Thickness/span ≤ 0.10 defaults to the plate; ≤ 0.25 offers both models; above 0.25 the block is the only model. The same rule holds for parts with cut-outs. Two-way coupling remains plate-only.

**Cut-outs (§2.4).** The block uses the plate's mask: the same rasterisation (a cell column is solid when at least half of it is, 6 × 6 sub-samples), extruded through every z layer.

- Removed cells leave the system (`fv3d` active mask): no conduction into them, identity rows, NaN in the solver, `null` in slices. The probe reads "cut-out" there.
- Faces between solid and removed cells are hole walls with the plate's rule: Robin to the lumped air at the lumped h of the `cutouts` face, in series with the half cell. The h is rescaled so the staircase wall conductance (wall faces × cell edge × height) equals the lumped value.
- Contacts, convection, wall connections, the heat-input face or patch and the heated layer are clipped to solid face cells or cells. Each keeps its lumped total on the remaining area. The volumetric source is spread over the remaining volume, and uniform connections over the remaining outer surface.
- The grid estimate re-derives the half-grid outline from the solid fraction and keeps every exchange total, as the plate does.
- A mask that leaves no solid cell, or that splits the part, is rejected with the plate's message. So is a heated patch lying entirely over a cut-out.
- Result: `removed_cells` counts the removed plan columns, and each slice carries its own count.

### 2.4 Cut-outs (`engine/outline.py`, `fv2d.py`)

A component can carry through-thickness cut-outs: round holes or rectangles (slots, notches, cut corners), placed in the part's local coordinates from its left/front corner. A rectangle may extend past the edge, which is how notches and cut corners are made.

**Lumped model.** Cut-outs change the part's geometry, not its node count.

- Top and bottom faces use the solid plan area (exact for rectangles; circles by sub-sampling, clipped to the part).
- Side faces lose the edge length a notch removes.
- Hole walls form a new vertical face, `cutouts`, with the vertical-plate correlation and the hole-wall perimeter × thickness.
- Mass and capacitance use the solid volume.

**2D field.** The FV grid keeps its rectangle, with an active mask.

- A cell is solid when at least half of it is solid (6 × 6 sub-samples).
- Removed cells are excluded; faces between solid and removed cells get the hole-wall convection (Robin), at the same h and temperature as the lumped `cutouts` face.
- Convection on solid cells, the edge walls and the hole walls is rescaled so that their totals equal the lumped areas. With k → ∞ the field therefore reproduces the lumped temperature, which is tested.
- Removed cells are NaN in the solver and `null` in the API; the map and canvas show them as openings.
- A part that cut-outs split into separate pieces is rejected, since the lumped model has one node per part.

**3D block.** Cut-outs extrude the same mask through the block (§2.3) in the steady and the transient block field (§2.6).

**Not supported:** cut-outs that do not go through the part (blind holes, pockets), and arbitrary polygons. A Gmsh / scikit-fem path stays the route for curved outlines that the staircase mask does not resolve.

### 2.5 Transient fields (`fv2d.step_plate`, `spatial_transient.py`, `spatial_coupled.py`)

The transient field of a board, plate or heat-sink base solves

    ρ c_p t ∂T/∂t = ∇·(k t ∇T) − Σ g_j(t) (T − T_j(t)) + q″(t)

on the same finite-volume operator as §2.1, with backward Euler: (A + C/Δt) Tⁿ⁺¹ = b + C/Δt Tⁿ.

**Co-stepping with the lumped run.** The field is not driven by stored output samples.

- The lumped network is re-solved with the project's transient settings, through a per-step hook in the transient solver. The stored transient run must be converged and current (409 otherwise), so both describe the same design.
- After each lumped step, the plate problem is rebuilt from that step's lumped state with the same builder as the steady sub-model: footprints, per-face convection rescaled to the lumped areas, uniform connections, cut-out walls, and the part's own power at that time (power schedules included).
- Heat capacity is ρ c_p t per unit area, scaled so the plate total equals the lumped node capacitance. The initial field is uniform at the lumped initial temperature.
- Each footprint's coupling (imposed heat flow vs held temperature) is decided per step, since the direction of heat flow can change during a run.

**Linear solve per step.** Each field run keeps one sparse factor per stepping sequence (fine grid, coarse grid, comparison run). A step solves for the increment Tⁿ⁺¹ − Tⁿ by CG preconditioned with the kept factor of an earlier step's matrix, to a relative residual of 1e-13 (true residual checked); when that needs more than 10 iterations, or no factor is kept yet, the current matrix is factored (SuperLU, symmetric minimum-degree ordering, no pivoting: the matrix is symmetric positive definite) and used directly. Over a run the matrix changes only through the boundary data, the step and k(T), so one factor serves many steps. Demo board (60 × 44 cells, 364 field steps): 15 factorizations and about 5 CG iterations per step instead of 910 factorizations; fields equal the direct solve within 1e-11 K, energy balance ≤ 1e-11 (tested against the direct step while the loads and step drift).

**Long runs.** The base field step is m lumped steps, with m chosen so a uniform run would take at most 150 / 300 / 600 field steps (user choice), and the boundary data taken at the end of each field step. With m = 1 and k → ∞ the field reproduces the lumped history exactly.

**Adaptive steps around schedule events.** A coarse step that straddles a power or fan change smears it (demo: 2.19 K time-step error at m = 18). Events are t = 0 and every schedule time inside the run.

- A field step always ends just before the first lumped step that sees the event.
- After it the step is h = clamp(r·s, Δt, m Δt), with s the time since the event and r = 0.1, taken in equal pairs. It restarts at one lumped step and grows by about 1 + r per step back to m Δt.
- Why proportional to s: the backward-Euler local error is ≈ h² T″/2, and a mode of time constant τ excited by a step ΔT gives T″ ≈ ΔT/τ² e^(−s/τ). With h = r s the local error is ≤ 0.54 r² ΔT for every τ, so one ramp covers the whole spectrum of plate and network time constants.
- The total is capped at 2 × the field-step budget: r is doubled until it fits, else the run falls back to uniform steps (stated in the assumptions). The result reports the step count and the smallest and largest field step.

**Error estimates, both reported.**

- Grid: the same run on half the cells in each direction, at every step (Richardson, second order: difference / 3).
- Time step: the same grid with consecutive field steps merged in pairs, the pairing restarting at each event. Because the fine steps come in equal pairs, each comparison step is exactly twice the steps it replaces. The two runs are compared at their common times (the ends of the merged steps). Backward Euler is first order, so the largest difference estimates the error of the finer run.

**Frame encoding.** Stored frames use `frames_encoding: "u16-base64"`: per frame `time_s`, `lo_k`, `scale_k` and `q`, the base64 of little-endian uint16 codes (row-major ny × nx, 65535 = removed cell), with value = lo_k + q·scale_k. One step is used for the whole run, its range / 65534 (at most 0.01 K), so a decoded value is within scale_k / 2. The peak-time field and all series stay plain JSON. On the demo board at 100 cells, the frames shrink from 2.98 MB to 0.81 MB and the whole result from 3.08 MB to 0.92 MB.

**Outputs.** Up to 41 stored frames, evenly spaced in time (always including the peak), plate max / mean / min and the lumped temperature at every field step, per-footprint mean histories, the peak and its time and location, and the worst per-step energy balance.

**Heat-sink bases.** The base problem is built per step by the same builder as the steady base model (`spatial._sink_problem`): the lumped mounting heat flow imposed over the contact footprint, the fin-array conductance η_o·h·A_t and the envelope radiation spread uniformly, user connections uniform. The lumped heat-sink node capacitance is ρ c_p V of base **and** fins. The base share (footprint × base thickness / solid volume; 45 % for the demo CPU sink) is uniform ρ c_p t per unit area. The fins' share is spread over the base in proportion to the fin-side conductance field (the first load), i.e. fin metal is stored where the fins exchange heat; with the unresolved, uniform fin array this is uniform too. This takes the fin metal at the local base temperature and so neglects the delay of heat travelling up the fins. The total equals the lumped capacitance, so k → ∞ reproduces the lumped heat-sink history (tested for the CPU sink and the wall sink). Two-way coupling does not apply: the base already carries the Lee et al. spreading resistance in the network.

**Two-way coupling (transient).** An outer fixed-point iteration around the whole transient run:

1. run the transient field one-way;
2. for each part that feeds heat into the plate through a footprint over a user connection, take its effective transient spreading resistance: the constant R that best reproduces the footprint-rise history ΔT(t) = T̄_fp(t) − T̄_plate(t) ≈ R q(t) in the least-squares sense over the times it feeds heat (q > 0), each sample weighted by the time it stands for: R = Σ w q ΔT / Σ w q². A single series resistance cannot vary in time. The q² weight makes the high-heat periods, where the peaks arise, dominate, and keeps R defined near t = 0, where q → 0 and ΔT/q is ill-conditioned. A peak-time value would ignore the rest of the history; a plain time average of ΔT/q would be dominated by the start;
3. put R in series with that connection (`runner._add_series_resistance`, the same path as the steady two-way coupling), re-run the lumped transient and the field on it, and repeat until every added resistance changes by less than 1 % (at most 8 rounds; convergence and history are reported).

The corrected component peaks (and their times) come from the lumped transient with the converged resistances: the lumped solution co-stepped in the last round, which is exactly `run_transient(project, extra_resistance)` (same network, settings and output interval; tested), so it is not solved again. Each part's peak is read from its own series on its limit basis (junction, else case) and compared with the stored transient run, with limit status on that basis. The stored run is not modified. On the demo (one hour, fan off at 30 min, 60 cells, 300 field steps) the iteration converges in 3 rounds (last change 0.3 %): R = 3.54 K/W under the CPU and 7.66 K/W under the VRM (steady two-way: 3.47 and 8.00 K/W). CPU junction peak 131.1 → 153.5 °C (+22.37 K), VRM 125.6 → 148.0 °C (+22.43 K), board −5.5 K; all peaks at the end of the run. A constant R cannot represent the early, storage-dominated part of the response exactly; the fit is weighted towards the high-heat periods that set the peaks.

*Why the CPU and VRM rise by almost the same amount.* A coincidence, not a shared series. At 60 min the VRM sends 3.71 W (was 3.82 W) through 6 + 7.69 K/W, so its case–board drop grows from 22.92 to 50.84 K (+27.91 K); the CPU sends 10.18 W (was 14.22 W; the heat sink takes 9.20 W instead of 5.36 W) through 2 + 3.53 K/W, so its drop grows from 28.45 to 56.30 K (+27.85 K). Both sit on the same board node, which cools by 5.48 K, and R_jc·P is unchanged, so both junctions rise by ≈ 22.4 K. Taken one at a time: the CPU resistance alone raises the CPU by 22.40 K and cools the VRM by 5.11 K (through the board); the VRM resistance alone raises the VRM by 27.26 K and moves the CPU by −0.09 K. At 45 min the two rises differ (+20.75 and +22.10 K). Regression test: `test_parts_on_one_board_are_corrected_independently`.

*Cost.* Each round is a full transient field run. On the demo (60 cells, dt = 1 s, 3 rounds) the job went from 34–39 s to 21.6 s: kept plate factors (step_plate 3.8 → 1.9 s per round), the lumped Picard predictor (§2.7; lumped solve 5.9 → 3.4 s per run), and no separate final lumped run (one fewer, 5.5 s).

*Progress.* The field run reports the expected fraction of its work done: lumped and field steps done and left, each weighted by its mean measured cost (the field steps are known in advance and cluster after schedule events, so the simulated-time fraction misleads). Two-way coupling reports (finished rounds + fraction of the current round) / expected rounds, with the round and the expected rounds. Before any history the expected count is 3 (one-way, corrected, confirming); after round k ≥ 2 it assumes geometric convergence at the last observed ratio ρ = c_k / c_{k−1} of relative changes, k + ⌈log(tol/c_k)/log ρ⌉ (at most 8). The job view keeps a monotone `progress` for the bar and the latest `work_fraction`, which may step back when more rounds are expected; the client estimates the time left from `work_fraction` and shows none until it reaches 5 % and 2 s have elapsed.

**Not covered.** 3D blocks: see §2.6. k(T) is evaluated at the previous step (one linear solve per step). Transient fields of boards, plates and heat-sink bases are in the HTML report (a sub-section of section 9; sub-sections are numbered consecutively, so its letter depends on which optional sections precede it).

### 2.6 Transient 3D block fields (`fv3d.step_block`, `spatial3d_transient.py`)

The transient field of a thick part solves

    ρ c_p ∂T/∂t = ∇·(k ∇T) + q‴(t)

on the 3D operator of §2.3, with backward Euler: (A + C/Δt) Tⁿ⁺¹ = b + C/Δt Tⁿ.

- **Face nodes.** A and b are the steady operator with the boundary face nodes eliminated. Face nodes carry no heat capacity, so the elimination is exact at every step (the same half-cell closure as the steady model).
- **Energy balance.** Every step reports |source + flux in − load out − stored| / scale, with stored = Σ C (Tⁿ⁺¹ − Tⁿ)/Δt.
- **Linear solve.** The system is solved for the increment Tⁿ⁺¹ − Tⁿ (warm start from the previous step, CG relative residual 1e-12 on the increment). Up to 6,000 cells: sparse direct. Up to 30,000 cells: CG preconditioned by a kept sparse factor of an earlier step's matrix, refactored when CG needs more than 12 iterations. With variable field steps the C/Δt diagonal changes too, so up to 4 factors are kept, each with the step it was made at, and the one nearest in log Δt is tried (a new step more than 2× from every kept one adds a factor, dropping the least recently used); the ramps after each event and the comparison run's doubled steps reuse them. CG starts from the previous increment scaled to the new step when that lowers the initial residual (else from zero). The coarse grid of the error estimate uses the same kept-factor CG. Above 30,000 cells: Jacobi-preconditioned CG (≈ 300 iterations per step at 60k cells).
- **Co-stepping.** As in §2.5: the lumped network is re-solved with the project's transient settings, and after each field step the block problem is rebuilt from that step's lumped state by the same builder as the steady block model (`spatial3d.block_problem`). That covers contacts over their regions, per-face convection on exposed area, uniform connections, the heat input face, the heated patch or heated layer, internal layers, and the part's power at that time (schedules included). Footprint coupling is decided per step.
- **Heat capacity.** Per cell, from the component material's ρ c_p. A layer may give its own `rho_cp_j_m3k`; otherwise it takes the material's. Cells holding several layers use the volume average. The total is scaled to the lumped node capacitance (ρ c_p V of the material), so both models store the same heat per kelvin.
- **Cut-outs.** The steady block's extruded mask (§2.3). Removed cells hold no heat, so the remaining cells share the lumped capacitance (ρ c_p of the solid volume). The hole walls convect at each step's lumped h. Removed cells are `null` in every frame.
- **Junction.** The lumped junction node is massless: T_j = T_case + P·R_jc at every instant. A heated die layer in the block has the heat capacity of its share of the volume, so after a power step it can lag the lumped junction. Both histories are reported; the field's die includes the path that R_jc represents.
- **Field steps.** The schedule of §2.5, shared code (`spatial_transient.field_schedule`): a base step of m lumped steps (a uniform run would take at most the field-step budget), refined after t = 0 and each power or fan schedule event. A field step ends just before the first lumped step that sees the event, then the step restarts at one lumped step and grows as h = clamp(0.1·s, Δt, m Δt), s the time since the event, in equal pairs; the total is capped at 2 × the budget (ramp doubled until it fits, else uniform, stated in the assumptions). The result reports the step count, the smallest and largest field step, `adaptive` and the events.
- **Limits.** A field-step budget of at most 200 (a larger request is capped, and the result's notes say so; the API takes 200 when the request leaves `field_steps` out). The default cell budget is 20,000, and at most 60,000 is allowed.
- **Error estimates.** Grid: the same run on half the cells in each direction (Richardson, difference / 3). Time step: as in §2.5, the same grid with consecutive field steps merged in pairs (the pairing restarting at each event), compared at the common times; backward Euler is first order, so the largest difference estimates the error of the finer run.
- **Measured (advanced demo, power transistor, volumetric heat, 20k cells: 14 × 30 × 44; 3,600 s at 1 s, fan off at 1,800 s, m = 18).** Uniform 200 × 18 s steps: time-step error 12.5 K, 27–32 s (mean 29 s). Adaptive: 274 steps of 1–18 s, time-step error 1.7 K (largest at t = 28 s, in the start-up ramp at 1–2 s steps), 37–41 s (mean 39 s, 1.3×; fine + coarse + comparison runs, the lumped network included; same machine, three runs each, back to back; 60k cells not re-measured). Grid error 0.25 K either way, energy balance ≈ 2e-13.
- **Outputs.** Times, plus block max / mean / min and the lumped node at every field step. With a heated layer, also its maximum and the lumped junction history. Then the peak, its time and 3D hot spot, and up to 21 frames, evenly spaced in time (the field steps are not), always including the peak. Each frame holds the top, mid and bottom cell layers and the x–z / y–z sections through the peak hot spot, rounded to 1 mK. Per-footprint histories and the worst per-step energy balance complete the result.
- **Report.** The HTML report includes the block as a section 9 sub-section: block max / mean, the lumped node and, with a heated layer, its maximum and the lumped junction versus time (peak marked); the five slices at the peak on one shared colour range; peak, final and hot-spot statistics, the through-thickness difference, heat input, grid and time-step errors, energy balance, per-footprint peaks, warnings, notes and assumptions.

**Not covered.** Two-way coupling, and k(T) within a step (it is evaluated at the previous step).

### 2.7 Lumped transient: Picard predictor (`solver.solve_transient`)

Backward Euler with Picard iteration per step; a step is accepted when successive iterates differ by less than 1e-5 K. For nonlinear networks the first iterate of each step is the linear extrapolation of the last two steps, Tⁿ + (Tⁿ − Tⁿ⁻¹)·h/hₙ₋₁ (the previous step's temperatures if that is not positive), instead of Tⁿ. The fixed point and the acceptance test are unchanged, so the result agrees with the old iteration within the tolerance (advanced demo: ≤ 3.8e-6 K over the hour; demo: ≤ 8.5e-7 K); it saves about one conductance evaluation per step (advanced demo: 3.27 → 1.75 per step, 5.9 → 3.4 s). Linear networks take one solve per step as before. The conductance matrix is assembled with precomputed index arrays.

## 3. Validation (`backend/tests/test_fv2d.py`, `test_spatial.py`, `test_fv3d.py`, `test_spatial3d.py`, `test_cutouts.py`, `test_spatial_transient.py`, `test_spatial_transient_sink_coupled.py`, `test_fv3d_transient.py`, `test_spatial3d_transient.py`, `test_fv3d_cutouts.py`)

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
| 3D: flux in, convection out (1D) | Exact linear profile | Exact to 1e-9 |
| 3D: flux and convection on the same face | Isothermal block at T∞ + q″/h | Exact to 1e-9 (fails with a cell-centre flux) |
| 3D: uniform source between held faces | Parabola plus known truncation q‴Δz²/8k | Matches to 1e-9 |
| 3D: manufactured `sin·sin·sin` | Exact | Second order (error ratios > 3.3, 3.5) |
| 3D: heated sub-volume, wall + convection | **scikit-fem** Hex1 FEM | Within 5e-3 of the span |
| Block sub-model with k → ∞ | Lumped temperature | Within 0.1 K, block span < 0.05 K |
| Block footprint heat | Lumped connection heat | Within 5 %; energy balance < 1e-9 |
| Heat input opposite the wall | Must be hotter than input at the wall face | Yes, by more than 1 K |
| 3D layered stack, anisotropic k | Exact series sum Σ t/k | Exact to 1e-8 |
| Layer fractions on non-aligned grids | Stack resistance preserved | Exact to 1e-12 for 7, 18, 41 cells |
| Iterative (CG) vs direct solve | Same field | Within 1e-7 K |
| Layered die, 20k vs 60k cells | Grid independence | Die max within 0.05 K |
| Copper layer under a 10 % heat patch | Must lower the peak vs no layer | Yes, by more than 0.5 K |
| Cell-budget presets | Distinct grids within each budget | 60–100 % of the budget, strictly increasing |
| Masked plate vs truncated plate | Hole-wall heat = the truncated plate's edge heat | Exact to 1e-9 |
| Uniform plate with holes | No gradient when nothing drives one | Uniform to 1e-9 |
| Plate with a hole, heated footprint | **scikit-fem** Q1 on the same mesh with the hole elements removed | Mean error < 1e-3 and max < 1e-2 of the span; max error halves with refinement (1.20 → 0.64 → 0.40 K, limited by the hole corners) |
| Cut-out geometry | Exact area, wall lengths and hole perimeter | Area within 1e-4, walls within 1e-3 |
| Sub-model with cut-outs, k → ∞ | Lumped temperature | Mean within 0.02 K, span < 0.01 K |
| Split part; invalid or > 95 % removing cut-outs | Must be rejected | Solver error / `invalid_cutout` validation issue |
| Transient: uniform plate, exchange g | Exact backward-Euler decay (T₀ − T∞)/(1 + gΔt/c)ⁿ | Exact to 1e-9 |
| Transient: decaying sin·sin mode, fixed edges | Heat equation, exp(−απ²(1/Lx² + 1/Ly²)t) | Error 0.75 → 0.19 → 0.048 % of the amplitude (ratios 3.9, 4.0 with Δt ∝ Δx²) |
| Transient step with cut-outs | Energy: source − outflow = stored | Exact to 1e-8 |
| Transient field with k → ∞, same step | Lumped transient history | Within 1e-4 K over a 16 K rise; lumped history identical to the stored run |
| Transient run to steady state | Steady sub-model field | Within 5e-5 K |
| Demo transient field | Energy balance per step | < 1e-8 (observed 5e-12) |
| Transient sink base with k → ∞, same step | Lumped heat-sink history (capacitance incl. fins) | Mean within 2e-3 K over a 34 K (CPU sink) and 9 K (wall sink) rise; lumped history equal to a direct solve within 1e-4 K (output rounding) |
| Transient sink base run to steady state | Steady base field | Within 5e-5 K (CPU sink), 3e-5 K (wall sink); energy balance < 1e-10 |
| Two-way transient, k → ∞ | No correction | Added R < 1e-3 K/W, all peak changes < 0.01 K |
| Two-way transient on the demo | Fixed point within 1 % | Converges (3 rounds at 60 cells); CPU peak rises (+22.4 K) with positive spreading resistance, board node cools |
| Two-way transient: corrected peaks | Equal to a plain transient run with the converged resistances, each part from its own series | Within 1e-9 K, same peak times |
| Two-way transient: parts on one board | Resistance on the VRM attach only raises the VRM by ≈ q·R, the CPU barely | VRM > 10 K and within 25 % of q·R; CPU < 5 % of that |
| Plate step with kept factor vs direct step | Same steps while loads and step drift | Within 1e-9 K, energy balance < 1e-10, ≤ 8 factorizations in 20 steps |
| Lumped transient with Picard predictor | Same backward-Euler fixed point | Within 1e-5 K of a run converged to 1e-11 K; ≤ 2.1 evaluations per step |
| Adaptive field steps, demo (90 min, 12 → 4 W CPU step at 45 min, m = 18) | Estimated time-step error, uniform vs adaptive steps | CPU 2.19 → 0.36 K (6.0×), board 1.89 → 0.42 K (4.5×); 300 → 374 field steps; energy balance < 1e-8 (test: ≥ 4×) |
| Encoded frames (u16-base64) | Plain peak-time field | Within the stated step / 2 (≤ 0.005 K), removed cells preserved |
| 3D transient: 2 × 2 × 2 block, exchange g on all faces | Exact backward-Euler decay (T₀ − T∞)/(1 + G_cΔt/C_c)ⁿ, G_c = series half cell + 1/g over three faces | Exact to 1e-10; balance < 1e-12 |
| 3D transient: slab, held face, adiabatic elsewhere | Fourier series solution at Fo = 0.15 | Max error 0.57 → 0.14 → 0.034 K of 40 K (ratios 4.1, 4.0 with Δz/2, Δt/4) |
| 3D transient step, mixed exchange, direct and CG | Energy: source + flux in − outflow = stored | < 1e-9 |
| 3D transient: kept-factor CG vs Jacobi CG | Same steps while the boundary data drift | Within 1e-8 K, fewer iterations, refactored only when needed |
| 3D transient: long steps | Steady block field | Within 1e-6 K |
| Transient block with k → ∞, same step | Lumped transient history | Block mean within 1e-4 K over a 15 K rise; span < 1e-4 K |
| 3D cut-outs: thin block (2 layers), k_z → ∞, vs the masked plate (hole, notch, cut corner, hole walls, convecting edge) | Plate field, hole-wall and edge heat | Error ∝ 1/k_z: 8e-6 → 7.7e-8 of the span (k_z = 1e3 → 1e5); wall and edge heat within 1e-6 |
| 3D cut-outs: loads given over removed cells | Totals over solid cells only | Exact to 1e-12; balance < 1e-10 |
| 3D cut-outs: transient step, direct and kept-factor CG | Energy: source + flux in − outflow − hole walls = stored | < 1e-9 |
| 3D cut-outs: centred round hole (`outline` mask), symmetric loads | x, y mirror and x ↔ y symmetry | < 1e-9 of the span |
| 3D cut-outs: empty mask; slot splitting the part | Must be rejected | Solver error; "separate pieces" from both plate and block sub-models |
| 3D cut-outs: grid convergence, hole on cell faces, 4 levels | Order of convergence | Hole-wall heat second order (ratios 4.01, 4.04); block mean order 4/3 (ratios 2.59, 2.58, as re-entrant corners allow) |
| Holed demo board, block (4 layers) vs plate, k = 50 W/m·K | Plate sub-model | Mean +0.054 K and max +0.19 K over a 38.7 K span; same removed cells; hole-wall heat +0.12 %; balance 4e-11 |
| Holed block sub-model, k → ∞ | Lumped temperature | Mean within 1e-5 K, span < 1e-3 K |
| Transistor with a 2 mm hole, transient, k → ∞, same step | Lumped transient history | Block mean within 1e-4 K (output rounding) over a 15 K rise; balance < 1e-8, removed cells null in every frame |
| Transient block run to steady state (40,000 s) | Steady block sub-model field | Within 5e-4 K (frames stored to 1 mK) |
| Layered transient block (tab, attach, heated die), 20k cells | Energy balance per step | < 1e-8 (observed 4e-10); the die is the hottest point |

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

- 3D conduction inside parts was added after Phase 5 (§2.3), including user-defined internal layers. Layers span the full cross-section; only the heat source can be a patch.
- No CFD: it is far too costly for the interactive loop. The adapter above is the path.
- Two-way coupling is limited to boards and plates, and only to parts that feed heat into the plate. A sink base already carries an analytical spreading resistance in the network.

## 5. Next steps

1. ~~Two-way coupling~~: done (§2.2).
1. ~~3D blocks for thick parts~~: done (§2.3).
2. ~~Non-rectangular plates and cut-outs~~: done on a masked FV grid (§2.4). Curved outlines beyond the staircase mask would still need a Gmsh mesh.
3. ~~Transient fields~~: done for boards, plates and heat-sink bases, with two-way coupling for boards and plates (§2.5). 3D blocks could follow on the same pattern.
4. **Several plates coupled at once** (e.g. a board and the sink base together).
