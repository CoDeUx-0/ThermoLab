"""Transient 3D field of a thick component (block), co-stepped with the lumped transient solution.

    rho c_p dT/dt = div(k grad T) + q'''(t)       inside the block, boundary data from the lumped state at t

The lumped network is re-solved with the project's transient settings (the same backward-Euler steps as the
stored run, which must be current). After every lumped step the block problem is rebuilt from that step's
lumped state exactly as the steady block sub-model builds it from the steady solution (engine.spatial3d:
contacts over their regions, per-face convection on exposed area, uniform connections, the chosen heat input
face / heated patch / heated layer, internal layers), with the part's own power at time t, and the field takes
one backward-Euler step (engine.fv3d.step_block).

Heat capacity: per cell, the component material's rho c_p, or a layer's own `rho_cp_j_m3k` where given
(otherwise the layers take the body's value), volume-averaged over the layers a cell holds; the total is
scaled to the lumped node capacitance (rho c_p V of the component material), so both models store the same
heat per kelvin. The lumped junction node (when R_jc is given) is massless: T_j = T_case + P R_jc at every
instant. A heated die layer in the block has the heat capacity of its share of the volume (its own rho c_p if
given), so the field's die can lag the lumped junction when the power changes quickly.

Cut-outs: the steady block's extruded plan mask (engine.spatial3d); removed cells carry no heat capacity, so
the remaining cells share the lumped capacitance (rho c_p of the solid volume), and hole walls convect with the
lumped cut-out wall h at every step. Removed cells are NaN in the solver and null in slices and frames.

With the same step as the lumped model and k -> infinity the block mean reproduces the lumped temperature
history (tested). Runs are limited to MAX_CELLS_T cells (default DEFAULT_CELLS_T) and to a base of
MAX_FIELD_STEPS_3D field steps: a larger request is capped (stated in the result's notes). The field-step schedule
is the 2D plate transient's (spatial_transient.field_schedule): a base step of m lumped steps with the boundary
data at the end of each field step, refined after t = 0 and every power / fan schedule event (restart at one
lumped step, then clamp(RAMP x time since the event, dt, m dt) in equal pairs), at most 2 x max_field_steps steps
in all, uniform if the ramps do not fit.

Error estimates, both reported: grid (the same run on half the cells in each direction, Richardson for a
second-order scheme: difference / 3) and time step (the same grid stepped with the field steps merged in
consecutive pairs, the pairing restarting at each event, compared at their common times; backward Euler is first
order, so the largest difference estimates the error of the finer run).
"""

from __future__ import annotations

import time

import numpy as np

from ..model import Project
from . import fv3d
from .enclosure import ValidationFailed, build
from .errors import Cancelled, ModelError, SolverError
from .solver import TransientSettings, solve_transient
from .spatial import C0, SpatialError, _k_desc, spatial_targets
from .spatial3d import Spatial3DError, _rect_abs, _rows, across_axis, block_problem, block_setup, coarse_problem
from .spatial_transient import field_schedule, work_fraction

MAX_FIELD_STEPS_3D = 200
MAX_FRAMES_3D = 21
DEFAULT_CELLS_T = 20_000
MAX_CELLS_T = 60_000


def _r(a: np.ndarray, d: int = 3) -> list:
    a = np.asarray(a, float)
    return _rows(a, d) if a.ndim == 2 else np.round(a, d).tolist()


def transient_block_analysis(project: Project, target: str, cells_long: int = 400, k_override: float | None = None,
                             heat_input: str | None = None, layers: list[dict] | None = None,
                             heat_area_fraction: float = 1.0, max_cells: int | None = None,
                             max_field_steps: int = MAX_FIELD_STEPS_3D, adaptive: bool = True, *, progress=None,
                             should_cancel=None) -> dict:
    """`max_field_steps` above MAX_FIELD_STEPS_3D is capped (and said so in the notes). `adaptive=False` gives uniform
    field steps. `progress(fraction, phase)` / `should_cancel()`: as in spatial_transient.transient_spatial_analysis."""
    t_start = time.perf_counter()
    if k_override is not None and not k_override > 0:
        raise SpatialError("conductivity must be positive")
    max_cells = DEFAULT_CELLS_T if max_cells is None else int(max_cells)
    if not 1000 <= max_cells <= MAX_CELLS_T:
        raise SpatialError(f"transient 3D fields allow a cell budget of 1,000 to {MAX_CELLS_T:,} cells "
                           "(one 3D solve per time step)")
    requested_steps = int(max_field_steps)
    max_field_steps = int(min(max(1, requested_steps), MAX_FIELD_STEPS_3D))
    tg = next((t for t in spatial_targets(project) if t["ref"] == target), None)
    if tg is None:
        raise SpatialError(f"unknown spatial target '{target}'")
    kind, _, cid = target.partition(":")
    if kind != "component" or "block" not in tg["models"]:
        raise SpatialError(f"{tg['name']}: the 3D block model does not apply to this part")
    P = next(c for c in project.components if c.id == cid)
    node = f"component:{cid}"
    tc = project.transient
    try:
        built = build(project, transient=tc)
    except ValidationFailed as exc:
        raise SpatialError("the model does not validate: " + "; ".join(i.message for i in exc.issues)) from exc
    except ModelError as exc:
        raise SpatialError(exc.message) from exc
    net = built.network
    if node not in net.nodes:
        raise SpatialError(f"{P.name}: no lumped node for this component")
    cap_total = net.nodes[node].capacitance_j_k
    if not cap_total > 0:
        raise SpatialError(f"{P.name}: the lumped node has no heat capacity, so it has no transient")
    labels = {nid: n.label for nid, n in net.nodes.items()}
    powered = P.power_w > 0 or any(s.power_w > 0 for s in tc.power_schedules.get(cid, []))
    try:
        S = block_setup(project, cid, net.nodes, cells_long, k_override, heat_input, layers, heat_area_fraction,
                        max_cells, powered=powered)
    except Spatial3DError as exc:
        raise SpatialError(str(exc)) from exc
    nx, ny, nz = S.nx, S.ny, S.nz
    T_init = tc.initial_temperature_k if tc.initial_temperature_k is not None else project.environment.ambient_temperature_k
    sch = field_schedule(tc, max_field_steps, adaptive)
    nsteps, m, events, ramp, adaptive_used = sch["nsteps"], sch["m"], sch["events"], sch["ramp"], sch["adaptive"]
    end_set, pair_ends = sch["end_set"], sch["pair_ends"]
    jnode = f"junction:{cid}"

    def power_at(t: float) -> float:
        return sum(net.nodes[n].heat_at(t) for n in (node, jnode) if n in net.nodes)

    def caps(nx_, ny_, nz_) -> np.ndarray:
        w = S.rho_cp_cells(nx_, ny_, nz_)  # cells have equal volume: weight by rho c_p
        a3 = S.active3(nx_, ny_, nz_)
        if a3 is not None:  # cut-out cells store nothing; the remaining material holds the lumped capacitance
            w = w * a3
        return cap_total * w / w.sum()

    C_f, C_c = caps(nx, ny, nz), caps(nx // 2, ny // 2, nz // 2)
    die_mask = S.heated_source(nx, ny, nz, 1.0) > 0 if (powered and S.heated is not None) else None

    def problem(t: float, T: dict, G: list):
        edges = [{"id": c.id, "a": c.a, "b": c.b, "label": c.label, "conductance_w_k": g,
                  "heat_flow_w": g * (T[c.a] - T[c.b]), "calc": calc} for c, (g, calc) in zip(net.conductors, G)]
        return block_problem(S, edges, T, labels, power_w=power_at(t))

    layer_of = {"zmin": lambda F: F[0], "zmax": lambda F: F[-1], "ymin": lambda F: F[:, 0, :],
                "ymax": lambda F: F[:, -1, :], "xmin": lambda F: F[:, :, 0], "xmax": lambda F: F[:, :, -1]}
    st: dict = {"fine": None, "coarse": None, "half": None, "k": 0, "n": 0, "t_last": 0.0, "t_half": 0.0,
          "cache_f": {}, "cache_h": {}, "cache_c": {}, "t_field": 0.0}  # kept factors (CG preconditioners): fine, comparison, coarse
    rec: dict = {"t": [], "lumped": [], "junction": [], "fields": [], "max": [], "mean": [], "min": [], "die_max": [],
                 "fp_mean": [], "fp_max": [], "balance": [], "grid": [], "dt": [], "power": [], "coupling": [],
                 "cg": [], "solve_s": 0.0, "h": [], "h_half": [], "dt_t": []}
    meta: dict = {}

    def on_step(t: float, h: float, T: dict, G: list) -> None:
        if should_cancel is not None and should_cancel():
            raise Cancelled()
        t0 = time.perf_counter()
        if progress is not None:  # share of the work, as in spatial_transient (adaptive steps are uneven in time)
            progress(work_fraction(st["n"] + (h > 0), nsteps, st["k"], len(sch["ends"]),
                                   t0 - t_start - st["t_field"], st["t_field"]),
                     "Stepping the lumped model and the 3D field")
        try:
            field_step(t, h, T, G)
        finally:
            st["t_field"] += time.perf_counter() - t0

    def field_step(t: float, h: float, T: dict, G: list) -> None:
        if h > 0:
            st["n"] += 1
        step = st["n"]
        last = h > 0 and (step >= nsteps or t >= tc.duration_s - 1e-12)
        if h > 0 and step not in end_set and not last:
            return
        pp, fps, uniform = problem(t, T, G)
        if not meta:
            meta.update(footprints=fps, uniform=uniform)
            st["fine"] = np.full((nz, ny, nx), float(T_init))
            st["coarse"] = np.full((nz // 2, ny // 2, nx // 2), float(T_init))
            if S.act3 is not None:  # removed cells: NaN from the start
                st["fine"][~S.act3] = np.nan
                st["coarse"][~S.active3(nx // 2, ny // 2, nz // 2)] = np.nan
            st["half"] = st["fine"].copy()
        if h > 0:
            dt = t - st["t_last"]
            t0 = time.perf_counter()
            try:
                s = fv3d.step_block(pp, st["fine"], C_f, dt, st["cache_f"])
                sc = fv3d.step_block(coarse_problem(S, pp, power_at(t)), st["coarse"], C_c, dt, st["cache_c"],
                                     direct_max=0)
            except ValueError as exc:
                raise SpatialError(f"{P.name} at t = {t:g} s: {exc}") from exc
            st["fine"], st["coarse"], st["t_last"] = s.T, sc.T, t
            st["k"] += 1
            rec["h"].append(dt)
            rec["balance"].append(s.energy_balance_error)
            if s.cg_iterations is not None:
                rec["cg"].append(s.cg_iterations)
            gd = np.abs(fv3d.coarsen3(s.T) - sc.T)
            rec["grid"].append(float(np.nanmax(gd)) if np.isfinite(gd).any() else 0.0)
            if step in pair_ends or last:  # comparison run (field steps merged in pairs), compared at common times
                rec["h_half"].append(t - st["t_half"])
                sh = fv3d.step_block(pp, st["half"], C_f, t - st["t_half"], st["cache_h"])
                st["half"], st["t_half"] = sh.T, t
                rec["dt"].append(float(np.nanmax(np.abs(sh.T - s.T))))
                rec["dt_t"].append(t)
            rec["solve_s"] += time.perf_counter() - t0
        F = st["fine"]
        rec["coupling"].append({f["ref"]: f["coupling"] for f in fps})  # can change sign over a run
        rec["t"].append(t)
        rec["lumped"].append(T[node])
        rec["junction"].append(T.get(jnode))
        rec["power"].append(power_at(t))
        rec["fields"].append(F.astype(np.float32))
        rec["max"].append(float(np.nanmax(F)))
        rec["mean"].append(float(np.nanmean(F)))
        rec["min"].append(float(np.nanmin(F)))
        if die_mask is not None:
            rec["die_max"].append(float(F[die_mask].max()))
        mean_i, max_i = [], []
        for fp in meta["footprints"]:
            num = den = 0.0
            mx = -np.inf
            for f, mk, _a, _rect in fp["regions"]:
                lay = np.nan_to_num(layer_of[f](F), nan=0.0)  # masks are zero over cut-outs
                num += float((lay * mk).sum())
                den += float(mk.sum())
                mx = max(mx, float(lay[mk > 0].max()))
            mean_i.append(num / den)
            max_i.append(mx)
        rec["fp_mean"].append(mean_i)
        rec["fp_max"].append(max_i)

    try:
        res = solve_transient(net, TransientSettings(
            duration_s=tc.duration_s, time_step_s=tc.time_step_s, initial_temperature_k=T_init,
            tolerance_k=1e-5, max_iterations=60, output_every=nsteps), on_step=on_step)
    except (ModelError, SolverError) as exc:
        raise SpatialError(exc.message) from exc

    lo, L = S.lo, S.L
    dx, dy, dz = L[0] / nx, L[1] / ny, L[2] / nz
    xs, ys, zs = (np.arange(nx) + 0.5) * dx, (np.arange(ny) + 0.5) * dy, (np.arange(nz) + 0.5) * dz
    times = np.array(rec["t"])
    mx = np.array(rec["max"])
    ip = int(np.argmax(mx))
    Fp = rec["fields"][ip].astype(float)
    k_, j_, i_ = np.unravel_index(int(np.nanargmax(Fp)), Fp.shape)
    hot = [lo[0] + float(xs[i_]), lo[1] + float(ys[j_]), lo[2] + float(zs[k_])]
    dev = np.array(rec["mean"]) - np.array(rec["lumped"])
    idev = int(np.argmax(np.abs(dev)))
    grid_err = max(rec["grid"]) / 3 if rec["grid"] else 0.0
    dt_err = max(rec["dt"]) if rec["dt"] else None
    dt_at = float(rec["dt_t"][int(np.argmax(rec["dt"]))]) if rec["dt"] else None

    cuts = {"top": lambda F: F[-1], "mid": lambda F: F[nz // 2], "bottom": lambda F: F[0],
            "xz": lambda F: F[:, j_, :], "yz": lambda F: F[:, :, i_]}

    def sl(id_, label, axes, origin, size, a, b, face):
        arr = cuts[id_](Fp)
        return {"id": id_, "label": label, "plane_axes": list(axes), "origin_m": [float(origin[0]), float(origin[1])],
                "size_m": [float(size[0]), float(size[1])], "cells": [int(arr.shape[1]), int(arr.shape[0])],
                "x_m": a.tolist(), "y_m": b.tolist(), "temperature_k": _r(arr, 4), "face": face,
                "removed_cells": int(np.isnan(arr).sum())}

    slices = [
        sl("top", "Top cell layer", "xy", (lo[0], lo[1]), (L[0], L[1]), xs, ys, "zmax"),
        sl("mid", f"Mid-height layer (z = {(lo[2] + zs[nz // 2]) * 1e3:.1f} mm)", "xy", (lo[0], lo[1]), (L[0], L[1]), xs, ys, None),
        sl("bottom", "Bottom cell layer", "xy", (lo[0], lo[1]), (L[0], L[1]), xs, ys, "zmin"),
        sl("xz", f"Section x–z through the peak hot spot (y = {hot[1] * 1e3:.1f} mm)", "xz", (lo[0], lo[2]), (L[0], L[2]), xs, zs, None),
        sl("yz", f"Section y–z through the peak hot spot (x = {hot[0] * 1e3:.1f} mm)", "yz", (lo[1], lo[2]), (L[1], L[2]), ys, zs, None),
    ]
    nfr = min(MAX_FRAMES_3D, len(times))  # evenly spaced in time (the field steps are not), plus the peak
    pick = sorted({int(np.argmin(np.abs(times - tt))) for tt in np.linspace(0, times[-1], nfr)} | {0, len(times) - 1, ip})
    if len(pick) > MAX_FRAMES_3D:  # the peak was added: drop the frame nearest to it
        near = min((i for i in pick if i not in (ip, 0, len(times) - 1)), key=lambda i: abs(i - ip))
        pick.remove(near)
    frames = [{"time_s": float(times[i]),
               "slices": {k: _r(fn(rec["fields"][i].astype(float))) for k, fn in cuts.items()}} for i in pick]

    warnings, notes = [], []
    if requested_steps > MAX_FIELD_STEPS_3D:
        notes.append(f"Requested {requested_steps} field time steps; 3D block transients are capped at "
                     f"{MAX_FIELD_STEPS_3D} (one 3D solve per step), so {MAX_FIELD_STEPS_3D} were used.")
    if grid_err > 0.5:
        warnings.append(f"Estimated discretisation error {grid_err:.2f} K: use a larger cell budget.")
    if dt_err is not None and dt_err > 0.5:
        warnings.append(f"Estimated time-step error {dt_err:.2f} K: "
                        + (f"the field steps up to every {m} lumped steps ({m * tc.time_step_s:g} s, a base of at "
                           f"most {MAX_FIELD_STEPS_3D} steps in 3D); shorten the run or the transient time step."
                           if m > 1 else "reduce the transient time step."))
    if max(rec["balance"], default=0.0) > 1e-6:
        warnings.append(f"The per-step energy balance closes to {max(rec['balance']):.1e} only.")
    span = float(mx.max() - np.min(rec["min"]))
    if abs(dev[idev]) > max(0.5, 0.05 * span):
        notes.append(f"The block mean departs from the lumped {P.name} temperature by up to {dev[idev]:+.1f} K "
                     f"(at t = {times[idev]:g} s): heat input and surface exchange are not uniform over the part.")
    die = None
    if die_mask is not None:
        dmax = np.array(rec["die_max"])
        idie = int(np.argmax(dmax))
        die = {"name": S.layers[S.heated].get("name") or "heated layer", "max_k": float(dmax[idie]),
               "peak_time_s": float(times[idie]), "final_max_k": float(dmax[-1]), "lumped_junction_k": None,
               "lumped_junction_peak_time_s": None, "mean_k": float(Fp[die_mask].mean())}
        jser = [v for v in rec["junction"] if v is not None]
        if len(jser) == len(times):
            ij = int(np.argmax(jser))
            die["lumped_junction_k"] = float(jser[ij])
            die["lumped_junction_peak_time_s"] = float(times[ij])
            notes.append(f"Heated layer ({die['name']}) peaks at {die['max_k'] - C0:.1f} °C (t = {times[idie]:g} s); "
                         f"the lumped junction (case + P·R_jc, massless) peaks at {jser[ij] - C0:.1f} °C "
                         f"(t = {times[ij]:g} s).")
        if P.junction_to_case_k_w is not None:
            warnings.append(f"{P.name}: the heated layer models the die, so the field includes the path that the "
                            "lumped R_jc represents. Compare the heated-layer temperature with the lumped junction; the "
                            "boundary heat flows still come from the lumped model.")
    if P.junction_to_case_k_w is not None and S.heat_input == "volume" and powered:
        warnings.append(f"{P.name} has a junction-to-case resistance but its heat is modelled as a volumetric source: "
                        "the body then carries heat that in reality bypasses it through the case reference surface, "
                        "which overstates internal gradients.")

    fps = meta["footprints"]
    fp_mean = np.array(rec["fp_mean"]).reshape(len(times), len(fps))
    fp_max = np.array(rec["fp_max"]).reshape(len(times), len(fps))
    out_fp = []
    for i, fp in enumerate(fps):
        k = int(np.argmax(fp_max[:, i]))
        regs = fp["regions"]
        out_fp.append({"name": fp["name"], "ref": fp["ref"],
                       "coupling": rec["coupling"][k].get(fp["ref"], fp["coupling"]),  # at this footprint's peak
                       "contact_area_m2": fp["contact_area_m2"],
                       "peak_max_k": float(fp_max[k, i]), "peak_time_s": float(times[k]),
                       "peak_mean_k": float(fp_mean[:, i].max()), "final_mean_k": float(fp_mean[-1, i]),
                       "mean_k": [round(float(v), 4) for v in fp_mean[:, i]],
                       "faces": [{"face": f, "rect_m": _rect_abs(f, rect, lo)} for f, _, _, rect in regs],
                       "face": regs[0][0], "rect_m": _rect_abs(regs[0][0], regs[0][3], lo)})

    m_ = S.material
    patch = ("" if heat_area_fraction >= 1 else
             f" over a centred patch of {100 * heat_area_fraction:.0f} % of the face area (same aspect ratio)")
    if P.cutouts:
        cut_txt = (f"{len(P.cutouts)} cut-out(s) through the part, as in the steady block model: the plate outline "
                   "mask extruded through the full height; removed cells carry no heat capacity and their walls "
                   "convect with the lumped cut-out wall h at each step.")
    if S.layers:
        body = ("Layered block, from the " + str(S.heat_input) + " face inward: "
                + "; ".join(f"{ly.get('name') or f'layer {i + 1}'} {ly['thickness_m'] * 1e3:.3g} mm, k = {ly['k_w_mk']:g} W/m·K"
                            + (f", ρc_p = {ly['rho_cp_j_m3k']:.3g} J/m³·K" if ly.get("rho_cp_j_m3k") else "")
                            + (" (heated)" if ly.get("heated") else "") for i, ly in enumerate(S.layers))
                + f"; then the component material ({_k_desc(m_, k_override, S.kdep)}). Layers without their own ρc_p "
                "take the component material's.")
    else:
        body = f"Homogeneous block of the component material ({_k_desc(m_, k_override, S.kdep)})."
    heat = ("No heat generation in this part." if not powered else
            f"The part's power (lumped schedule at each time) is generated uniformly in the heated layer{patch}."
            if S.heated is not None else
            "The part's power (lumped schedule at each time) is a uniform volumetric source." if S.heat_input == "volume" else
            f"The part's power (lumped schedule at each time) enters uniformly through its {S.heat_input} face{patch}.")
    assumptions = [
        body, heat,
        "Transient: boundary conditions follow the lumped transient solution step by step (the lumped network is "
        "re-solved with the project's transient settings), applied as in the steady block model: parts feeding heat "
        "in impose their lumped heat flow at that time; parts and walls taking heat out are held at their lumped "
        "temperature through the lumped connection conductance; air with the lumped per-face h on exposed area.",
        f"Heat capacity per cell from ρ·c_p ({m_.density_kg_m3 * m_.specific_heat_j_kgk:.4g} J/m³·K for "
        f"{m_.name}), scaled so the block total equals the lumped capacitance ({cap_total:.4g} J/K). The lumped "
        "junction node, if any, is massless. Initial temperature uniform at "
        f"{T_init - C0:.1f} °C.",
        "Backward Euler, first order in time; one linear solve per step (k(T), if any, evaluated at the previous "
        "step).",
        "One-way coupling: the 3D result is not fed back into the lumped network.",
    ]
    if P.cutouts:
        assumptions.append(cut_txt)
    if S.dropped:
        warnings.append("No solid cell is left on this grid for: " + ", ".join(sorted(S.dropped))
                        + "; that lumped exchange is left out of the field. Use a larger cell budget.")
    if meta["uniform"]:
        assumptions.append("Connections without a defined location are spread uniformly over the whole surface: "
                           + "; ".join(meta["uniform"]) + ".")
    for ref, gap in S.wall_gap.items():
        if gap > 1e-7:
            assumptions.append(f"The connection to {labels.get(ref, ref)} is applied on the component face facing that "
                               f"wall ({gap * 1e3:.1f} mm away).")
    for ref, (f, how) in S.sink_face.items():
        assumptions.append(f"{labels.get(ref, ref)} acts on the {f} face of the part ({how}).")
    h_all = np.array(rec["h"]) if rec["h"] else np.array([tc.time_step_s])
    if adaptive_used:
        ev = ", ".join(f"{te:g}" for te in events)
        assumptions.append(
            f"Adaptive field steps of up to {m} lumped steps ({m * tc.time_step_s:g} s; a base of {max_field_steps} "
            f"field steps), with the boundary data at the end of each field step. After start-up and each schedule "
            f"event (t = {ev} s) the field step restarts at one lumped step and grows as {ramp:g} × the time since "
            f"the event (backward Euler's local error after a step change then stays small whatever the time "
            f"constants) back to {m * tc.time_step_s:g} s ({len(rec['h'])} field steps of "
            f"{h_all.min():g}–{h_all.max():g} s).")
    elif m > 1:
        assumptions.append(f"The field steps every {m} lumped steps ({m * tc.time_step_s:g} s; at most "
                           f"{max_field_steps} field steps), with the boundary data at the end of each field step"
                           + (" (adaptive steps around schedule events did not fit the step budget)." if adaptive else "."))
    assumptions.append("Time-step error: the same field stepped with consecutive field steps merged in pairs (the "
                       "pairing restarts at each schedule event), compared at their common times; backward Euler is "
                       "first order, so the largest difference estimates the error of the finer run.")
    thin = int(np.argmin(L))
    cg = rec["cg"]
    top = slices[0]
    elapsed = time.perf_counter() - t_start
    return {
        "type": "spatial", "model": "block", "analysis": "transient", "status": "converged",
        "target": node, "name": P.name,
        "method": "Cell-centred finite volume in 3D (7-point stencil, harmonic-mean face k, face nodes eliminated), "
                  "backward Euler co-stepped with the lumped transient; "
                  + ("sparse direct solve per step" if nx * ny * nz <= fv3d.DIRECT_MAX else
                     "conjugate gradients per step on the increment (warm start from the previous step, 1e-12 "
                     "relative residual), preconditioned by a kept sparse factor of an earlier step's matrix, "
                     "refactored when needed" if nx * ny * nz <= fv3d.FACTOR_MAX else
                     "Jacobi-preconditioned conjugate gradients per step on the increment (warm start from the "
                     "previous step, 1e-12 relative residual)"),
        "plane_axes": top["plane_axes"], "origin_m": top["origin_m"], "size_m": top["size_m"],
        "thickness_m": L[2], "cells": [nx, ny], "cells_3d": [nx, ny, nz],
        "x_m": top["x_m"], "y_m": top["y_m"], "temperature_k": top["temperature_k"],  # top layer at the peak
        "removed_cells": int((~S.act2).sum()) if S.act2 is not None else 0,  # plan cell columns removed (through z)
        "slices": slices, "heat_input": S.heat_input if powered else None,
        "layers": S.layers, "heat_area_fraction": heat_area_fraction, "heated_layer": die,
        "time": {"duration_s": tc.duration_s, "lumped_step_s": tc.time_step_s, "field_step_s": m * tc.time_step_s,
                 "field_steps": len(times) - 1, "lumped_steps": res.steps, "max_field_steps": max_field_steps,
                 "requested_field_steps": requested_steps,
                 "field_step_min_s": float(h_all.min()), "field_step_max_s": float(h_all.max()),
                 "adaptive": adaptive_used, "events_s": events if adaptive_used else []},
        "times_s": [float(v) for v in times],
        "series": {"max_k": _r(rec["max"], 4), "mean_k": _r(rec["mean"], 4), "min_k": _r(rec["min"], 4),
                   "lumped_k": _r(rec["lumped"], 4), "power_w": rec["power"],
                   **({"heated_max_k": _r(rec["die_max"], 4)} if die_mask is not None else {}),
                   **({"junction_k": _r(rec["junction"], 4)} if all(v is not None for v in rec["junction"]) else {})},
        "frames": frames,
        "stats": {
            "min_k": float(np.nanmin(Fp)), "max_k": float(mx[ip]), "mean_k": float(rec["mean"][ip]),
            "peak_time_s": float(times[ip]), "hotspot_m": hot[:2], "hotspot_3d_m": hot,
            "lumped_temperature_k": float(rec["lumped"][ip]), "mean_minus_lumped_k": float(dev[ip]),
            "final_max_k": float(mx[-1]), "final_mean_k": float(rec["mean"][-1]),
            "final_lumped_k": float(rec["lumped"][-1]),
            "max_mean_minus_lumped_k": float(dev[idev]), "max_deviation_time_s": float(times[idev]),
            "through_thickness_max_k": across_axis(Fp, S.act3, thin), "thinnest_axis": "xyz"[thin],
            "energy_balance_error": max(rec["balance"]) if rec["balance"] else 0.0,
            "iterations": len(times) - 1,
            "heat_in_w": float(rec["power"][ip]),
        },
        "exchanges": [],
        "footprints": out_fp,
        "grid_convergence": {"coarse_cells": [nx // 2, ny // 2, nz // 2], "max_difference_k": grid_err * 3,
                             "estimated_error_k": grid_err},
        "time_convergence": {"compared_step_s": float(max(rec["h_half"])) if rec["h_half"] else 2 * m * tc.time_step_s,
                             "compared_step_min_s": float(min(rec["h_half"])) if rec["h_half"] else None,
                             "estimated_error_k": dt_err, "at_time_s": dt_at},
        "solver": {"mean_cg_iterations": float(np.mean(cg)) if cg else None, "max_cg_iterations": int(max(cg)) if cg else None,
                   "solve_s": rec["solve_s"],
                   "factorizations": st["cache_f"].get("factorizations", 0) + st["cache_h"].get("factorizations", 0)},
        "elapsed_s": elapsed,
        "assumptions": assumptions, "warnings": warnings, "notes": notes,
    }
