"""Transient 2D field of a board or plate, co-stepped with the lumped transient solution.

The lumped transient run gives one temperature history per part. This module resolves the in-plane
field of one planar part (board, plate or heat-sink base) over time:

    rho c t dT/dt = div(k t grad T) - sum_j g_j(t) (T - T_j(t)) + q''(t)

The lumped network is re-solved here with the project's transient settings (the same backward-Euler
steps as the stored run, which must be current). After every lumped step the plate problem is rebuilt
from that step's lumped state exactly as the steady sub-model builds it from the steady solution
(engine.spatial: footprints, per-face convection rescaled to the lumped areas, uniform connections,
cut-out walls, the part's own power at time t), and the field takes one backward-Euler step
(engine.fv2d.step_plate). Heat capacity is rho c_p t per unit area, scaled so its total equals the lumped
node capacitance. With the same step as the lumped model and k -> infinity the field reproduces the
lumped temperature history (tested).

Long runs: the base field step is m lumped steps (m chosen so a uniform run would take at most
`max_field_steps` field steps, default MAX_FIELD_STEPS), with the boundary data at the end of each field step
(backward Euler on the coarser step). Field steps are adaptive around schedule events (field_step_ends): t = 0
(start-up) and every power or fan schedule time inside the run. A field step always ends just before the first
lumped step that sees an event; after it the field step is h = clamp(RAMP x s, dt, m dt), s the time since the
event, taken in equal pairs (so it grows geometrically, by about (1 + RAMP) per step, back to m dt). Why
proportional to s: backward Euler's local error is ~ h^2 T''/2, and after a step change of size dT a mode of time
constant tau contributes T'' ~ dT/tau^2 exp(-s/tau); with h = r s that is r^2 dT (s/tau)^2 exp(-s/tau) / 2
<= 0.54 r^2 dT for every tau, so one ramp serves the whole spectrum of plate and network time constants (the
usual start-up ramp of stiff integrators). If the ramps would push the total above 2 x max_field_steps, RAMP is
doubled until it fits, and the run falls back to uniform steps if even that does not fit (stated in the
assumptions).

Error estimates, both reported: grid (the same run on half the cells in each direction, Richardson for a
second-order scheme: difference / 3) and time step: the same grid stepped with the field steps merged in
consecutive pairs (field_pair_ends), the pairing restarting at every event, so each comparison step is twice the
two equal fine steps it replaces (a step left unpaired before an event or at the end is taken as is). The two
runs are compared at their common times (the ends of the merged steps); backward Euler is first order, so the
largest difference estimates the error of the finer run.

Frames are stored compactly (encode_frames): per frame lo_k, scale_k and the base64 of little-endian uint16
codes, row-major ny x nx, value = lo_k + q scale_k, q = 65535 for a removed cell. scale_k is one step for the
whole run (its temperature range / 65534, at most FRAME_STEP_K), so a decoded value is within scale_k / 2.
"""

from __future__ import annotations

import base64
import math
import time
from collections.abc import Callable

import numpy as np

from ..model import Project
from . import fv2d, outline
from .enclosure import ValidationFailed, build
from .errors import Cancelled, ModelError, SolverError
from .solver import TransientSettings, solve_transient
from .spatial import (C0, EDGE_NAME, SpatialError, _coarse, _component_problem, _grid, _sink_problem,
                      spatial_targets)

MAX_FIELD_STEPS = 300
MAX_FRAMES = 41
RAMP = 0.1  # after a schedule event the field step is at most RAMP x the time since the event (>= 1 lumped step)
FRAME_STEP_K = 0.01  # largest quantisation step of the stored frames
U16_NULL = 65535


def schedule_events(tc, duration_s: float) -> list[float]:
    """t = 0 and every power / fan schedule time inside (0, duration)."""
    ts = {0.0}
    for steps in list((tc.power_schedules or {}).values()) + list((tc.fan_schedules or {}).values()):
        ts.update(float(st.time_s) for st in steps if 0 < st.time_s < duration_s)
    return sorted(ts)


def field_step_ends(nsteps: int, m: int, starts: list[int], ramp: float | None = RAMP) -> list[int]:
    """Lumped step indices (1..nsteps) at which the field steps end. `starts` are the lumped step indices just
    before each event (0 for start-up): a field step ends there, and after it the step (in lumped steps) is
    clamp(floor(ramp x lumped steps since the event), 1, m), chosen at the start of each pair of steps and used
    for both. Uniform steps of m when ramp is None or there are no starts."""
    starts = sorted({s for s in starts if 0 <= s < nsteps}) if ramp else []
    ends: list[int] = []
    k, seg = 0, 0  # seg: index of the next start
    since, h_pair, n = None, m, 0
    while k < nsteps:
        if seg < len(starts) and k == starts[seg]:
            since, n = 0, 0
            seg += 1
        nxt = starts[seg] if seg < len(starts) else nsteps
        if since is None:
            h = m
        else:
            if n % 2 == 0:  # equal pairs, so the comparison run doubles the step exactly
                h_pair = min(m, max(1, int(ramp * since)))
            h = h_pair
            n += 1
        h = max(1, min(h, nxt - k))
        k += h
        if since is not None:
            since += h
        ends.append(k)
    return ends


def work_fraction(lumped_done: int, lumped_total: int, field_done: int, field_total: int,
                  lumped_s: float, field_s: float) -> float:
    """Expected fraction of a co-stepped run's work done: steps done over steps done + left, lumped and field steps
    each weighted by its mean cost so far (seconds per step; a field step not yet timed counts as a lumped step).
    Falls back to the lumped-step fraction before anything is timed."""
    if lumped_done <= 0 or lumped_total <= 0:
        return 0.0
    cl = lumped_s / lumped_done
    cf = field_s / field_done if field_done > 0 else cl
    done = lumped_s + field_s
    rest = max(0, lumped_total - lumped_done) * cl + max(0, field_total - field_done) * cf
    if not done + rest > 0:
        return min(1.0, lumped_done / lumped_total)
    return min(1.0, done / (done + rest))


def field_pair_ends(ends: list[int], starts: list[int]) -> list[int]:
    """Ends of the comparison run: consecutive field steps merged in pairs, the pairing restarting at each event
    start; a step left unpaired before an event (or at the end) is kept as is."""
    br = set(starts)
    out: list[int] = []
    n = 0
    for e in ends:
        n += 1
        if n == 2 or e in br or e == ends[-1]:
            out.append(e)
            n = 0
    return out


def field_schedule(tc, max_field_steps: int, adaptive: bool = True) -> dict:
    """Field-step schedule of a co-stepped transient (shared by the 2D plate and the 3D block fields): nsteps lumped
    steps, base field step m lumped steps (a uniform run takes at most max_field_steps), the schedule events and,
    when adaptive, the ramped steps after each event (field_step_ends). If the ramps would push the total above
    2 x max_field_steps, the ramp is doubled until it fits, else the steps are uniform. `end_set`: lumped step indices
    ending a field step; `pair_ends`: those ending a step of the comparison run (field_pair_ends)."""
    nsteps = int(math.ceil(tc.duration_s / tc.time_step_s - 1e-9))
    m = max(1, int(math.ceil(nsteps / max_field_steps)))
    events = schedule_events(tc, tc.duration_s)
    # the lumped step before the first one that sees each event (backward Euler takes end-of-step data)
    starts = sorted({max(0, int(math.ceil(te / tc.time_step_s - 1e-9)) - 1) for te in events})
    ramp = RAMP if adaptive and m > 1 else None
    ends = field_step_ends(nsteps, m, starts, ramp)
    while ramp and len(ends) > 2 * max_field_steps:  # keep the total bounded: ramp up faster, else uniform
        ramp = 2 * ramp if ramp < 1 else None
        ends = field_step_ends(nsteps, m, starts, ramp)
    adaptive_used = ramp is not None
    if not adaptive_used:
        starts = []
    return {"nsteps": nsteps, "m": m, "events": events, "ramp": ramp, "adaptive": adaptive_used, "starts": starts,
            "ends": ends, "end_set": set(ends), "pair_ends": set(field_pair_ends(ends, starts))}


def encode_frames(frames: list[tuple[float, np.ndarray]], lo_run: float, hi_run: float) -> list[dict]:
    """Frames as uint16 codes (see the module docstring); NaN cells are removed cells."""
    scale = min(FRAME_STEP_K, max((hi_run - lo_run) / (U16_NULL - 1), 1e-9))
    out = []
    for t, F in frames:
        ok = np.isfinite(F)
        lo = float(np.min(F[ok])) if ok.any() else 0.0
        q = np.where(ok, np.clip(np.rint((np.where(ok, F, lo) - lo) / scale), 0, U16_NULL - 1), U16_NULL)
        out.append({"time_s": float(t), "lo_k": lo, "scale_k": scale,
                    "q": base64.b64encode(q.astype("<u2").tobytes()).decode("ascii")})
    return out


def decode_frame(fr: dict, ny: int, nx: int) -> np.ndarray:
    """Inverse of encode_frames for one frame; removed cells are NaN."""
    q = np.frombuffer(base64.b64decode(fr["q"]), dtype="<u2").reshape(ny, nx)
    return np.where(q == U16_NULL, np.nan, fr["lo_k"] + q * fr["scale_k"])


def transient_spatial_analysis(project: Project, target: str, cells_long: int = 60,
                               k_inplane_w_mk: float | None = None, max_field_steps: int = MAX_FIELD_STEPS,
                               extra_resistance: dict[str, float] | None = None, adaptive: bool = True, *,
                               progress: Callable[[float, str], None] | None = None,
                               should_cancel: Callable[[], bool] | None = None,
                               lumped_out: dict | None = None) -> dict:
    """`extra_resistance` (K/W per conductor id) is put in series with those lumped connections before the lumped
    network is solved (two-way coupling, engine.spatial_coupled); None gives the plain one-way field.
    `adaptive=False` gives uniform field steps (no refinement after schedule events).
    `progress(fraction, phase)` is called after every lumped step with the expected fraction of the work done
    (work_fraction: lumped and field steps done and left, each weighted by its measured mean cost; the field steps
    are known in advance, field_step_ends, and cluster after schedule events, so this is steadier than the
    simulated-time fraction);
    `should_cancel()` is polled at the same point and, when it returns True, the solve stops by raising
    errors.Cancelled (nothing is returned or stored).
    `lumped_out`, when given, receives the co-stepped lumped solution under "result" (engine.solver.TransientResult,
    recorded at the same output interval as runner.run_transient, so its series are those of a plain transient run
    with the same extra resistances; the two-way coupling reads its corrected peaks from it instead of re-solving)."""
    t_start = time.perf_counter()
    if k_inplane_w_mk is not None and not k_inplane_w_mk > 0:
        raise SpatialError("in-plane conductivity must be positive")
    tg = next((t for t in spatial_targets(project) if t["ref"] == target), None)
    if tg is None:
        raise SpatialError(f"unknown spatial target '{target}'")
    if "plate" not in tg["models"]:
        raise SpatialError(f"{tg['name']}: transient fields use the 2D plate model (boards, plates and heat-sink "
                           "bases); this part is modelled as a 3D block only")
    tc = project.transient
    try:
        built = build(project, transient=tc)
        if extra_resistance:
            from .runner import _add_series_resistance  # local import: runner does not import this module
            _add_series_resistance(built, extra_resistance)
    except ValidationFailed as exc:
        raise SpatialError("the model does not validate: " + "; ".join(i.message for i in exc.issues)) from exc
    except ModelError as exc:
        raise SpatialError(exc.message) from exc
    net = built.network
    tp = _plate_target(project, net, target, tg, cells_long, k_inplane_w_mk)
    node, name, cap_total, power_at, problem, caps = (tp["node"], tp["name"], tp["cap_total"], tp["power_at"],
                                                      tp["problem"], tp["caps"])
    T_init = tc.initial_temperature_k if tc.initial_temperature_k is not None else project.environment.ambient_temperature_k
    sch = field_schedule(tc, max_field_steps, adaptive)
    nsteps, m, events, ramp, adaptive_used = sch["nsteps"], sch["m"], sch["events"], sch["ramp"], sch["adaptive"]
    end_set, pair_ends = sch["end_set"], sch["pair_ends"]

    st: dict = {"fine": None, "coarse": None, "half": None, "k": 0, "n": 0, "t_last": 0.0, "t_half": 0.0,
                "t_field": 0.0, "t0": time.perf_counter()}
    factors: dict = {"fine": {}, "coarse": {}, "half": {}}  # kept sparse factors, one per stepping sequence (fv2d)
    rec: dict = {"t": [], "lumped": [], "fields": [], "max": [], "mean": [], "min": [], "fp_mean": [], "fp_max": [],
                 "balance": [], "grid": [], "dt": [], "power": [], "coupling": [], "fp_q": [], "h": [], "h_half": [],
                 "dt_t": []}
    meta: dict = {}

    def on_step(t: float, h: float, T: dict, G: list) -> None:
        if should_cancel is not None and should_cancel():
            raise Cancelled()
        t0 = time.perf_counter()
        if progress is not None:
            progress(work_fraction(st["n"] + (h > 0), nsteps, st["k"], len(sch["ends"]),
                                   t0 - st["t0"] - st["t_field"], st["t_field"]),
                     "Stepping the lumped model and the field")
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
                s = fv2d.step_plate(pp, st["fine"], caps(pp), dt, factors["fine"])
                pc = _coarse(pp)
                sc = fv2d.step_plate(pc, st["coarse"], caps(pc), dt, factors["coarse"])
            except ValueError as exc:
                raise SpatialError(f"{name} at t = {t:g} s: {exc}") from exc
            st["fine"], st["coarse"], st["t_last"] = s.T, sc.T, t
            st["k"] += 1
            rec["h"].append(dt)
            out = sum(s.load_heat_w.values()) + sum(s.edge_heat_w.values()) + s.hole_heat_w
            scale = max(abs(s.source_w), sum(abs(v) for v in s.load_heat_w.values())
                        + sum(abs(v) for v in s.edge_heat_w.values()) + abs(s.hole_heat_w) + abs(s.stored_w), 1e-12)
            rec["balance"].append(abs(s.source_w - out - s.stored_w) / scale)
            diff = np.abs(fv2d.coarsen(s.T) - sc.T)
            rec["grid"].append(float(np.nanmax(diff)) if np.isfinite(diff).any() else 0.0)
            if step in pair_ends or last:  # comparison run (field steps merged in pairs), compared at common times
                rec["h_half"].append(t - st["t_half"])
                sh = fv2d.step_plate(pp, st["half"], caps(pp), t - st["t_half"], factors["half"])
                st["half"], st["t_half"] = sh.T, t
                rec["dt"].append(float(np.nanmax(np.abs(sh.T - s.T))))
                rec["dt_t"].append(t)
        F = st["fine"]
        rec["coupling"].append({f["ref"]: f["coupling"] for f in fps})  # can change sign over a run
        rec["fp_q"].append({f["ref"]: f["lumped_heat_in_w"] for f in fps})  # lumped heat into the plate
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
            tolerance_k=1e-5, max_iterations=60,
            output_every=nsteps if lumped_out is None else max(1, int(math.ceil((tc.duration_s / tc.time_step_s) / 600)))),
            on_step=on_step)
        if lumped_out is not None:
            lumped_out["result"] = res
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
    dt_at = float(rec["dt_t"][int(np.argmax(rec["dt"]))]) if rec["dt"] else None

    nfr = min(MAX_FRAMES, len(times))  # evenly spaced in time (the field steps are not), plus the peak
    pick = sorted({int(np.argmin(np.abs(times - tt))) for tt in np.linspace(0, times[-1], nfr)} | {0, len(times) - 1, ip})
    act = np.isfinite(rec["fields"][-1])

    def grid_list(F):
        return [[None if not np.isfinite(v) else round(float(v), 4) for v in row] for row in F]

    warnings, notes = [], []
    if grid_err > 0.5:
        warnings.append(f"Estimated discretisation error {grid_err:.2f} K: increase the number of cells.")
    if dt_err is not None and dt_err > 0.5:
        warnings.append(f"Estimated time-step error {dt_err:.2f} K: "
                        + (f"the field steps up to every {m} lumped steps ({m * tc.time_step_s:g} s); allow more field "
                           "time steps or shorten the run." if m > 1 else "reduce the transient time step."))
    if abs(dev[idev]) > max(0.5, 0.05 * float(mx.max() - np.min(rec["min"]))):
        notes.append(f"The plate mean departs from the lumped {name} temperature by up to {dev[idev]:+.1f} K "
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
                       "edge_id": f.get("edge_id"),
                       **_spreading(f["ref"], fp_mean[:, i], rec["mean"], rec["fp_q"], times),
                       "rect_m": [origin[0] + x0, origin[1] + y0, origin[0] + x1, origin[1] + y1]})
    assumptions = list(meta["assumptions"]) + [
        "Transient: boundary conditions follow the lumped transient solution step by step (the lumped network is "
        "re-solved with the project's transient settings); conductances, fluid and neighbour temperatures and the "
        "part's own power are those of the lumped model at the end of each step. Parts feeding heat into the plate "
        "impose their lumped heat flow at that time.",
        tp["capacity_note"] + f" Initial temperature uniform at {T_init - C0:.1f} °C.",
        "Backward Euler, first order in time; one linear solve per step (k(T), if any, evaluated at the previous "
        "step).",
    ]
    h_all = np.array(rec["h"]) if rec["h"] else np.array([tc.time_step_s])
    if adaptive_used:
        ev = ", ".join(f"{te:g}" for te in events)
        assumptions.append(
            f"Adaptive field steps of up to {m} lumped steps ({m * tc.time_step_s:g} s), with the boundary data at the "
            f"end of each field step. After start-up and each schedule event (t = {ev} s) the field step restarts at "
            f"one lumped step and grows as {ramp:g} × the time since the event (backward Euler's local error after a "
            f"step change then stays small whatever the time constants) back to {m * tc.time_step_s:g} s "
            f"({len(rec['h'])} field steps of {h_all.min():g}–{h_all.max():g} s).")
    elif m > 1:
        assumptions.append(f"The field steps every {m} lumped steps ({m * tc.time_step_s:g} s), with the boundary data "
                           "at the end of each field step"
                           + (" (adaptive steps around schedule events did not fit the step budget)." if adaptive else "."))
    assumptions.append("Time-step error: the same field stepped with consecutive field steps merged in pairs (the pairing "
                       "restarts at each schedule event), compared at their common times; backward Euler is first "
                       "order, so the largest difference estimates the error of the finer run.")
    lo_run, hi_run = float(np.min(rec["min"])), float(np.max(rec["max"]))
    frames = encode_frames([(float(times[i]), rec["fields"][i]) for i in pick], lo_run, hi_run)
    assumptions.append(f"Stored animation frames are quantised in steps of {frames[0]['scale_k']:.2g} K (16-bit); "
                       "the peak-time field and all series are given to 1e-4 K.")
    return {
        "type": "spatial", "model": "plate", "analysis": "transient", "status": "converged",
        "target": node, "name": name,
        "method": "Cell-centred finite volume (5-point stencil, harmonic-mean face k), backward Euler co-stepped "
                  "with the lumped transient; sparse direct solve per step",
        "plane_axes": list(tp["axes"]()), "origin_m": [float(origin[0]), float(origin[1])],
        "size_m": [pp.lx, pp.ly], "thickness_m": t, "cells": [pp.nx, pp.ny],
        "x_m": ((np.arange(pp.nx) + 0.5) * dx).tolist(), "y_m": ((np.arange(pp.ny) + 0.5) * dy).tolist(),
        "removed_cells": int((~act).sum()),
        "time": {"duration_s": tc.duration_s, "lumped_step_s": tc.time_step_s, "field_step_s": m * tc.time_step_s,
                 "field_steps": len(times) - 1, "lumped_steps": res.steps,
                 "field_step_min_s": float(h_all.min()), "field_step_max_s": float(h_all.max()),
                 "adaptive": adaptive_used, "events_s": events if adaptive_used else []},
        "times_s": [float(v) for v in times],
        "series": {"max_k": [round(v, 4) for v in rec["max"]], "mean_k": [round(v, 4) for v in rec["mean"]],
                   "min_k": [round(v, 4) for v in rec["min"]], "lumped_k": [round(v, 4) for v in rec["lumped"]],
                   "power_w": rec["power"]},
        "frames_encoding": "u16-base64", "frames": frames,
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
        "time_convergence": {"compared_step_s": float(max(rec["h_half"])) if rec["h_half"] else 2 * m * tc.time_step_s,
                             "compared_step_min_s": float(min(rec["h_half"])) if rec["h_half"] else None,
                             "estimated_error_k": dt_err, "at_time_s": dt_at},
        "elapsed_s": time.perf_counter() - t_start,
        "assumptions": assumptions, "warnings": warnings, "notes": notes,
    }


def _lumped_edges(net, T: dict, G: list) -> list[dict]:
    """Steady-shaped edge list of a lumped state (what the plate-problem builders read)."""
    return [{"id": c.id, "a": c.a, "b": c.b, "label": c.label, "conductance_w_k": g,
             "heat_flow_w": g * (T[c.a] - T[c.b]), "calc": calc} for c, (g, calc) in zip(net.conductors, G)]


def _plate_target(project: Project, net, target: str, tg: dict, cells_long: int, k_inplane_w_mk) -> dict:
    """Per-target pieces of the transient plate model: the plate problem at a lumped state (same 6-tuple for every
    target), the per-cell heat capacity (total = lumped node capacitance, so k -> infinity reproduces the lumped
    history) and the part's own power."""
    kind, _, ref = target.partition(":")
    node = target
    labels = {nid: n.label for nid, n in net.nodes.items()}
    if node not in net.nodes:
        raise SpatialError(f"{tg['name']}: no lumped node for this part")
    cap_total = net.nodes[node].capacitance_j_k
    if not cap_total > 0:
        raise SpatialError(f"{tg['name']}: the lumped node has no heat capacity, so it has no transient")

    if kind == "component":
        P = next(c for c in project.components if c.id == ref)
        nx, ny = _grid(P.size_m.x, P.size_m.y, cells_long)
        solid = outline.solid_fraction(P, nx, ny) if P.cutouts else None

        def power_at(t: float) -> float:
            return sum(net.nodes[n].heat_at(t) for n in (node, f"junction:{ref}") if n in net.nodes)

        def problem(t: float, T: dict, G: list):
            return _component_problem(project, {"edges": _lumped_edges(net, T, G)}, T, labels, ref, cells_long,
                                      k_inplane_w_mk, power_w=power_at(t), solid=solid)

        def caps(pp: fv2d.PlateProblem) -> np.ndarray:
            act = np.ones((pp.ny, pp.nx), bool) if pp.active is None else pp.active
            return cap_total * act / act.sum()

        note = (f"Heat capacity ρ·c_p·t per unit area, scaled so the plate total equals the lumped capacitance "
                f"({cap_total:.4g} J/K).")
        return {"node": node, "name": P.name, "axes": lambda: ("x", "y"), "cap_total": cap_total, "power_at": power_at,
                "problem": problem, "caps": caps, "capacity_note": note}

    if kind == "heatsink":
        from .enclosure import fin_array
        hs = next(h for h in project.heat_sinks if h.id == ref)
        fa = fin_array(hs)
        base_share = min(1.0, fa.footprint_m2 * fa.base_thickness_m / fa.solid_volume_m3)
        box: dict = {}

        def power_at(t: float) -> float:
            return net.nodes[node].heat_at(t)

        def problem(t: float, T: dict, G: list):
            pp, fps, nd, nm, axes, origin, assumptions = _sink_problem(
                project, {"edges": _lumped_edges(net, T, G)}, T, labels, ref, cells_long, k_inplane_w_mk)
            box["axes"] = axes
            return pp, fps, nd, nm, origin, assumptions

        def caps(pp: fv2d.PlateProblem) -> np.ndarray:
            # base: uniform rho c t per unit area. Fins: their share of the lumped capacitance spread in proportion to
            # the fin-side conductance field (the first load), i.e. fin metal is stored where the fins exchange heat.
            n = pp.nx * pp.ny
            g = pp.loads[0].g
            w = g / g.sum() if g.sum() > 0 else np.full((pp.ny, pp.nx), 1.0 / n)
            return cap_total * (base_share / n + (1.0 - base_share) * w)

        note = (f"Heat capacity: the lumped heat-sink capacitance ρ·c_p·V of base and fins ({cap_total:.4g} J/K). The "
                f"base share ({100 * base_share:.0f} %) is uniform ρ·c_p·t per unit area; the fins' share is spread over "
                "the base in proportion to the fin-side conductance η_o·h·A_t (uniform, as the fins are not "
                "resolved): fin metal is taken at the local base temperature, so the delay of heat travelling up the "
                "fins is neglected. The total equals the lumped capacitance.")
        return {"node": node, "name": hs.name, "axes": lambda: box["axes"], "cap_total": cap_total, "power_at": power_at,
                "problem": problem, "caps": caps, "capacity_note": note}
    raise SpatialError(f"unsupported target '{target}'")


def _spreading(ref: str, fp_mean, plate_mean, fp_q: list[dict], times) -> dict:
    """Effective transient spreading resistance of a footprint: the constant R that best reproduces the history of the
    footprint rise above the plate mean, dT(t) ~ R q(t), in the least-squares sense over the times the part feeds
    heat in (q > 0), each sample weighted by the time it stands for: R = sum(w q dT) / sum(w q^2). The q^2 weight
    makes the high-heat periods (where peaks arise) dominate and keeps R defined near t = 0, where q -> 0."""
    q = np.array([d.get(ref, 0.0) for d in fp_q], float)
    dT = np.asarray(fp_mean, float) - np.asarray(plate_mean, float)
    t = np.asarray(times, float)
    w = np.diff(t, prepend=t[0]) if len(t) else t
    feed = q > 1e-9
    den = float(np.sum((w * q * q)[feed]))
    R = float(np.sum((w * q * dT)[feed]) / den) if den > 0 else None
    k = int(np.argmax(q)) if len(q) else 0
    return {"heat_in_w": [round(float(v), 6) for v in q], "spreading_resistance_k_w": R,
            "peak_heat_in_w": float(q[k]) if len(q) else 0.0,
            "spreading_at_peak_heat_k_w": float(dT[k] / q[k]) if len(q) and q[k] > 1e-9 else None}
