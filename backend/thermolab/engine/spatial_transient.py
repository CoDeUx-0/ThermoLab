"""Transient 2D field of a board or plate, co-stepped with the lumped transient solution.

The lumped transient run gives one temperature history per part. This module resolves the in-plane
field of one planar component over time:

    rho c t dT/dt = div(k t grad T) - sum_j g_j(t) (T - T_j(t)) + q''(t)

The lumped network is re-solved here with the project's transient settings (the same backward-Euler
steps as the stored run, which must be current). After every lumped step the plate problem is rebuilt
from that step's lumped state exactly as the steady sub-model builds it from the steady solution
(engine.spatial: footprints, per-face convection rescaled to the lumped areas, uniform connections,
cut-out walls, the part's own power at time t), and the field takes one backward-Euler step
(engine.fv2d.step_plate). Heat capacity is rho c_p t per unit area, scaled so its total equals the lumped
node capacitance. With the same step as the lumped model and k -> infinity the field reproduces the
lumped temperature history (tested).

Long runs: the field steps every m lumped steps (m chosen so there are at most `max_field_steps` field
steps, default MAX_FIELD_STEPS), with the boundary data at the end of each field step (backward Euler on the coarser step).

Error estimates, both reported: grid (the same run on half the cells in each direction, Richardson for a
second-order scheme: difference / 3) and time step (the same grid stepped at twice the field step;
backward Euler is first order, so the difference estimates the error of the finer run).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

import numpy as np

from ..model import Project
from . import fv2d, outline
from .enclosure import ValidationFailed, build
from .errors import Cancelled, ModelError, SolverError
from .solver import TransientSettings, solve_transient
from .spatial import C0, EDGE_NAME, SpatialError, _coarse, _component_problem, _grid, spatial_targets

MAX_FIELD_STEPS = 300
MAX_FRAMES = 41


def transient_spatial_analysis(project: Project, target: str, cells_long: int = 60,
                               k_inplane_w_mk: float | None = None, max_field_steps: int = MAX_FIELD_STEPS, *,
                               progress: Callable[[float, str], None] | None = None,
                               should_cancel: Callable[[], bool] | None = None) -> dict:
    """`progress(fraction, phase)` is called after every lumped step with the simulated-time fraction (0..1);
    `should_cancel()` is polled at the same point and, when it returns True, the solve stops by raising
    errors.Cancelled (nothing is returned or stored)."""
    t_start = time.perf_counter()
    if k_inplane_w_mk is not None and not k_inplane_w_mk > 0:
        raise SpatialError("in-plane conductivity must be positive")
    tg = next((t for t in spatial_targets(project) if t["ref"] == target), None)
    if tg is None:
        raise SpatialError(f"unknown spatial target '{target}'")
    kind, _, cid = target.partition(":")
    if kind != "component" or "plate" not in tg["models"]:
        raise SpatialError(f"{tg['name']}: transient fields are available for boards and plates (2D model) only")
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
    T_init = tc.initial_temperature_k if tc.initial_temperature_k is not None else project.environment.ambient_temperature_k
    nsteps = int(math.ceil(tc.duration_s / tc.time_step_s - 1e-9))
    m = max(1, int(math.ceil(nsteps / max_field_steps)))
    nx, ny = _grid(P.size_m.x, P.size_m.y, cells_long)
    solid = outline.solid_fraction(P, nx, ny) if P.cutouts else None

    def power_at(t: float) -> float:
        return sum(net.nodes[n].heat_at(t) for n in (node, f"junction:{cid}") if n in net.nodes)

    def problem(t: float, T: dict, G: list):
        edges = [{"id": c.id, "a": c.a, "b": c.b, "label": c.label, "conductance_w_k": g,
                  "heat_flow_w": g * (T[c.a] - T[c.b]), "calc": calc} for c, (g, calc) in zip(net.conductors, G)]
        return _component_problem(project, {"edges": edges}, T, labels, cid, cells_long, k_inplane_w_mk,
                                  power_w=power_at(t), solid=solid)

    def caps(pp: fv2d.PlateProblem) -> np.ndarray:
        act = np.ones((pp.ny, pp.nx), bool) if pp.active is None else pp.active
        return cap_total * act / act.sum()

    st: dict = {"fine": None, "coarse": None, "half": None, "k": 0, "t_last": 0.0, "t_half": 0.0}
    rec: dict = {"t": [], "lumped": [], "fields": [], "max": [], "mean": [], "min": [], "fp_mean": [], "fp_max": [],
                 "balance": [], "grid": [], "dt": [], "power": [], "coupling": []}
    meta: dict = {}

    def on_step(t: float, h: float, T: dict, G: list) -> None:
        if should_cancel is not None and should_cancel():
            raise Cancelled()
        if progress is not None:
            progress(min(1.0, t / tc.duration_s), "Stepping the lumped model and the field")
        step = round(t / tc.time_step_s) if h > 0 else 0
        last = h > 0 and t >= tc.duration_s - 1e-12
        if h > 0 and step % m and not last:
            return
        pp, fps, _, _, origin, assumptions = problem(t, T, G)
        if not meta:
            meta.update(origin=origin, assumptions=assumptions, footprints=fps, pp=pp)
            init = np.where(pp.active if pp.active is not None else True, float(T_init), np.nan) * np.ones((pp.ny, pp.nx))
            pc = _coarse(pp)
            st["fine"], st["half"] = init.copy(), init.copy()
            st["coarse"] = np.where(pc.active if pc.active is not None else True, float(T_init), np.nan) * np.ones((pc.ny, pc.nx))
        if h > 0:
            dt = t - st["t_last"]
            try:
                s = fv2d.step_plate(pp, st["fine"], caps(pp), dt)
                pc = _coarse(pp)
                sc = fv2d.step_plate(pc, st["coarse"], caps(pc), dt)
            except ValueError as exc:
                raise SpatialError(f"{P.name} at t = {t:g} s: {exc}") from exc
            st["fine"], st["coarse"], st["t_last"] = s.T, sc.T, t
            st["k"] += 1
            out = sum(s.load_heat_w.values()) + sum(s.edge_heat_w.values()) + s.hole_heat_w
            scale = max(abs(s.source_w), sum(abs(v) for v in s.load_heat_w.values())
                        + sum(abs(v) for v in s.edge_heat_w.values()) + abs(s.hole_heat_w) + abs(s.stored_w), 1e-12)
            rec["balance"].append(abs(s.source_w - out - s.stored_w) / scale)
            diff = np.abs(fv2d.coarsen(s.T) - sc.T)
            rec["grid"].append(float(np.nanmax(diff)) if np.isfinite(diff).any() else 0.0)
            if st["k"] % 2 == 0 or last:
                sh = fv2d.step_plate(pp, st["half"], caps(pp), t - st["t_half"])
                st["half"], st["t_half"] = sh.T, t
                if st["k"] % 2 == 0:
                    rec["dt"].append(float(np.nanmax(np.abs(sh.T - s.T))))
        F = st["fine"]
        rec["coupling"].append({f["ref"]: f["coupling"] for f in fps})  # can change sign over a run
        rec["t"].append(t)
        rec["lumped"].append(T[node])
        rec["power"].append(power_at(t))
        rec["fields"].append(F)
        rec["max"].append(float(np.nanmax(F)))
        rec["mean"].append(float(np.nanmean(F)))
        rec["min"].append(float(np.nanmin(F)))
        Ff = np.nan_to_num(F)
        rec["fp_mean"].append([float((Ff * f["mask"]).sum() / f["mask"].sum()) for f in meta["footprints"]])
        rec["fp_max"].append([float(np.nanmax(np.where(f["mask"] > 0, F, np.nan))) for f in meta["footprints"]])

    try:
        res = solve_transient(net, TransientSettings(
            duration_s=tc.duration_s, time_step_s=tc.time_step_s, initial_temperature_k=T_init,
            tolerance_k=1e-5, max_iterations=60, output_every=nsteps), on_step=on_step)
    except (ModelError, SolverError) as exc:
        raise SpatialError(exc.message) from exc

    pp: fv2d.PlateProblem = meta["pp"]
    origin = meta["origin"]
    times = np.array(rec["t"])
    mx = np.array(rec["max"])
    ip = int(np.argmax(mx))
    Fp = rec["fields"][ip]
    j = int(np.nanargmax(Fp))
    iy, ix = divmod(j, pp.nx)
    dx, dy = pp.lx / pp.nx, pp.ly / pp.ny
    dev = np.array(rec["mean"]) - np.array(rec["lumped"])
    idev = int(np.argmax(np.abs(dev)))
    grid_err = max(rec["grid"]) / 3 if rec["grid"] else 0.0
    dt_err = max(rec["dt"]) if rec["dt"] else None

    nfr = min(MAX_FRAMES, len(times))
    pick = sorted(set(np.linspace(0, len(times) - 1, nfr).round().astype(int).tolist()) | {ip})
    act = np.isfinite(rec["fields"][-1])

    def grid_list(F):
        return [[None if not np.isfinite(v) else round(float(v), 4) for v in row] for row in F]

    warnings, notes = [], []
    if grid_err > 0.5:
        warnings.append(f"Estimated discretisation error {grid_err:.2f} K: increase the number of cells.")
    if dt_err is not None and dt_err > 0.5:
        warnings.append(f"Estimated time-step error {dt_err:.2f} K: "
                        + (f"the field steps every {m} lumped steps ({m * tc.time_step_s:g} s); allow more field time "
                           "steps or shorten the run." if m > 1 else "reduce the transient time step."))
    if abs(dev[idev]) > max(0.5, 0.05 * float(mx.max() - np.min(rec["min"]))):
        notes.append(f"The plate mean departs from the lumped {P.name} temperature by up to {dev[idev]:+.1f} K "
                     f"(at t = {times[idev]:g} s): heat input and surface exchange are not uniform over the plate.")
    t = pp.thickness
    if t / max(pp.lx, pp.ly) > 0.1:
        warnings.append(f"Thickness is {100 * t / max(pp.lx, pp.ly):.0f} % of the plate span: the thin-plate "
                        "assumption is questionable.")
    fps = meta["footprints"]
    fp_mean, fp_max = np.array(rec["fp_mean"]).reshape(len(times), len(fps)), np.array(rec["fp_max"]).reshape(len(times), len(fps))
    out_fp = []
    for i, f in enumerate(fps):
        k = int(np.argmax(fp_max[:, i]))
        x0, x1, y0, y1 = f["rect"]
        out_fp.append({"name": f["name"], "ref": f["ref"], "side": f["side"],
                       "coupling": rec["coupling"][k].get(f["ref"], f["coupling"]),  # at this footprint's peak
                       "contact_area_m2": f["contact_area_m2"],
                       "peak_max_k": float(fp_max[k, i]), "peak_time_s": float(times[k]),
                       "peak_mean_k": float(fp_mean[:, i].max()), "final_mean_k": float(fp_mean[-1, i]),
                       "mean_k": [round(float(v), 4) for v in fp_mean[:, i]],
                       "rect_m": [origin[0] + x0, origin[1] + y0, origin[0] + x1, origin[1] + y1]})
    assumptions = list(meta["assumptions"]) + [
        "Transient: boundary conditions follow the lumped transient solution step by step (the lumped network is "
        "re-solved with the project's transient settings); conductances, fluid and neighbour temperatures and the "
        "part's own power are those of the lumped model at the end of each step. Parts feeding heat into the plate "
        "impose their lumped heat flow at that time.",
        f"Heat capacity ρ·c_p·t per unit area, scaled so the plate total equals the lumped capacitance "
        f"({cap_total:.4g} J/K). Initial temperature uniform at {T_init - C0:.1f} °C.",
        "Backward Euler, first order in time; one linear solve per step (k(T), if any, evaluated at the previous "
        "step).",
    ]
    if m > 1:
        assumptions.append(f"The field steps every {m} lumped steps ({m * tc.time_step_s:g} s), with the boundary data "
                           "at the end of each field step.")
    return {
        "type": "spatial", "model": "plate", "analysis": "transient", "status": "converged",
        "target": node, "name": P.name,
        "method": "Cell-centred finite volume (5-point stencil, harmonic-mean face k), backward Euler co-stepped "
                  "with the lumped transient; sparse direct solve per step",
        "plane_axes": ["x", "y"], "origin_m": [float(origin[0]), float(origin[1])],
        "size_m": [pp.lx, pp.ly], "thickness_m": t, "cells": [pp.nx, pp.ny],
        "x_m": ((np.arange(pp.nx) + 0.5) * dx).tolist(), "y_m": ((np.arange(pp.ny) + 0.5) * dy).tolist(),
        "removed_cells": int((~act).sum()),
        "time": {"duration_s": tc.duration_s, "lumped_step_s": tc.time_step_s, "field_step_s": m * tc.time_step_s,
                 "field_steps": len(times) - 1, "lumped_steps": res.steps},
        "times_s": [float(v) for v in times],
        "series": {"max_k": [round(v, 4) for v in rec["max"]], "mean_k": [round(v, 4) for v in rec["mean"]],
                   "min_k": [round(v, 4) for v in rec["min"]], "lumped_k": [round(v, 4) for v in rec["lumped"]],
                   "power_w": rec["power"]},
        "frames": [{"time_s": float(times[i]), "temperature_k": grid_list(rec["fields"][i])} for i in pick],
        "temperature_k": grid_list(Fp),  # the field at the time of the peak
        "stats": {
            "min_k": float(np.nanmin(Fp)), "max_k": float(mx[ip]), "mean_k": float(rec["mean"][ip]),
            "peak_time_s": float(times[ip]),
            "hotspot_m": [float(origin[0] + (ix + 0.5) * dx), float(origin[1] + (iy + 0.5) * dy)],
            "lumped_temperature_k": float(rec["lumped"][ip]),
            "final_max_k": float(mx[-1]), "final_mean_k": float(rec["mean"][-1]),
            "final_lumped_k": float(rec["lumped"][-1]),
            "max_mean_minus_lumped_k": float(dev[idev]), "max_deviation_time_s": float(times[idev]),
            "energy_balance_error": max(rec["balance"]) if rec["balance"] else 0.0,
        },
        "footprints": out_fp,
        "grid_convergence": {"coarse_cells": [pp.nx // 2, pp.ny // 2], "max_difference_k": grid_err * 3,
                             "estimated_error_k": grid_err},
        "time_convergence": {"compared_step_s": 2 * m * tc.time_step_s, "estimated_error_k": dt_err},
        "elapsed_s": time.perf_counter() - t_start,
        "assumptions": assumptions, "warnings": warnings, "notes": notes,
    }
