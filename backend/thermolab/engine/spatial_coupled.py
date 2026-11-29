"""Two-way coupling of the transient plate field with the lumped transient network.

One-way, the lumped transient treats a board as isothermal: heat entering under a component meets no spreading
resistance. The transient field (engine.spatial_transient) resolves the footprint rise above the plate mean. This
module feeds it back by an outer fixed-point iteration:

  1. run the transient field one-way;
  2. for every part that feeds heat into the plate through a footprint, take its effective transient spreading
     resistance R_sp: the constant R that best reproduces the footprint-rise history dT(t) ~ R q(t) in the
     least-squares sense over the times the part feeds heat (time-weighted; engine.spatial_transient._spreading).
     A single series resistance cannot vary in time, and the q^2 weighting makes the high-heat periods, where the
     peaks arise, dominate, while staying defined near t = 0 where q -> 0 (a peak-time value would ignore the rest
     of the history; a plain time average of dT/q is undefined where q vanishes);
  3. put R_sp in series with that part's lumped connection (runner._add_series_resistance), re-run the lumped
     transient and the field on it, and repeat until every added resistance changes by less than `tol` (relative).

The corrected component peaks come from the lumped transient with the converged resistances (the lumped solution
co-stepped in the last field round, which is that transient: same network, settings and output interval); they are
reported against the stored transient run, which is not modified. Each part's peak is read from its own series on
its limit basis (junction, else case), so parts that share a board are corrected independently. With k -> infinity the plate is isothermal, R_sp -> 0 and
the correction vanishes (tested).
"""

from __future__ import annotations

import math

from ..model import Project
from .spatial import SpatialError
from .spatial_transient import MAX_FIELD_STEPS, transient_spatial_analysis

FIRST_GUESS_ROUNDS = 3  # rounds expected before any convergence history: one-way, corrected, confirming


def expected_rounds(changes: list[float], tol: float, max_iter: int) -> int:
    """Rounds the fixed point is expected to need, from the relative changes seen so far (one per finished round;
    the first is 1 by definition, from no added resistance). Before a contraction ratio is known: FIRST_GUESS_ROUNDS.
    After that, geometric convergence at the last observed ratio rho: j more rounds with rho^j c_k < tol. An estimate
    for the progress report only; it never limits the iteration."""
    k = len(changes)
    if k and changes[-1] < tol:
        return k
    if k < 2:
        return min(max_iter, max(FIRST_GUESS_ROUNDS, k + 1))
    rho = min(0.9, changes[-1] / changes[-2]) if changes[-2] > 0 else 0.9
    j = math.log(tol / changes[-1]) / math.log(rho) if rho > 0 else 1.0
    return min(max_iter, k + max(1, math.ceil(j - 0.05)))  # 0.05: a ratio estimated from one pair is not exact


def _transient_dict(project: Project, res) -> dict:
    """The parts of runner.run_transient's result that _peaks reads, from a solver.TransientResult."""
    series = []
    for c in project.components:
        for nid, role in ((f"component:{c.id}", "case"), (f"junction:{c.id}", "junction")):
            if nid in res.temperatures_k:
                series.append({"node_id": nid, "component_id": c.id, "role": role, "temperature_k": res.temperatures_k[nid]})
    return {"status": "converged", "times_s": res.times_s, "series": series, "solver": {"steps": res.steps}}


def _peaks(project: Project, tr: dict) -> dict[str, dict]:
    """Per component: the series on its limit basis (case when no junction node), peak value and time."""
    times = tr["times_s"]
    out = {}
    for c in project.components:
        ser = {s["role"]: s for s in tr["series"] if s.get("component_id") == c.id}
        role = c.limit_basis if c.limit_basis in ser else "case"
        s = ser.get(role)
        if s is None:
            continue
        ts = s["temperature_k"]
        i = max(range(len(ts)), key=ts.__getitem__)
        out[c.id] = {"name": c.name, "basis": role, "peak_k": ts[i], "time_s": times[i],
                     "limit_k": c.temperature_limit_k if role == c.limit_basis else None,
                     "has_limit": c.temperature_limit_k is not None}
    return out


def _status(p: dict) -> str:
    from .runner import APPROACH_MARGIN_K
    if p["limit_k"] is None:
        return "not_evaluated" if p["has_limit"] else "no_limit"
    margin = p["limit_k"] - p["peak_k"]
    return "exceeded" if margin < 0 else ("approaching" if margin < APPROACH_MARGIN_K else "ok")


def _resolved(field: dict) -> dict[str, tuple[float, dict]]:
    """Feeding footprints over a user connection: edge id -> (R_sp > 0, footprint)."""
    out = {}
    for f in field["footprints"]:
        e, R = f.get("edge_id"), f.get("spreading_resistance_k_w")
        if e and e.startswith("conn:") and f["coupling"] == "heat_flow" and R is not None and R > 0:
            out[e] = (R, f)
    return out


def coupled_transient_spatial_analysis(project: Project, target: str, cells_long: int = 60,
                                       k_inplane_w_mk: float | None = None, max_field_steps: int = MAX_FIELD_STEPS,
                                       base_transient: dict | None = None, tol: float = 0.01,
                                       max_iter: int = 8, *, progress=None, should_cancel=None) -> dict:
    """Each round is a full lumped transient + field run. `progress(fraction, phase, detail)` reports the expected
    fraction of the whole job: (finished rounds + work fraction of the current round) / expected rounds
    (expected_rounds, revised after every round, so the fraction can step back when the estimate grows); `detail`
    carries round, rounds_expected and round_fraction. `should_cancel` stops any round."""
    from .runner import run_transient  # local import: runner imports nothing from here

    if not target.startswith("component:"):
        raise SpatialError("two-way coupling applies to boards and plates; a heat-sink base already carries a "
                           "spreading resistance (Lee et al. 1995) in the network")
    base = base_transient if base_transient is not None else run_transient(project)
    if base.get("status") != "converged":
        raise SpatialError("two-way coupling needs a converged transient run")
    changes: list[float] = []

    def hooks(rnd: int) -> dict:
        n_exp = max(rnd, expected_rounds(changes, tol, max_iter))

        def prog(f: float, ph: str, detail: dict | None = None) -> None:
            progress(min(1.0, (rnd - 1 + f) / n_exp), f"Coupling round {rnd}: {ph}",
                     {"round": rnd, "rounds_expected": n_exp, "round_fraction": f})
        return {"progress": prog if progress else None, "should_cancel": should_cancel, "lumped_out": lumped}

    lumped: dict = {}
    field = transient_spatial_analysis(project, target, cells_long, k_inplane_w_mk, max_field_steps, **hooks(1))
    one_way_fps = {f["ref"]: f for f in field["footprints"]}
    extra: dict[str, float] = {}
    history = []
    converged = False
    for it in range(1, max_iter + 1):
        res = _resolved(field)
        new = {e: R for e, (R, _) in res.items()}
        keys = set(new) | set(extra)
        change = max((abs(new.get(e, 0.0) - extra.get(e, 0.0)) / max(new.get(e, 0.0), extra.get(e, 0.0), 1e-12)
                      for e in keys), default=0.0)
        history.append({"iteration": it, "added_resistance_k_w": dict(extra), "resolved_resistance_k_w": dict(new),
                        "max_relative_change": change})
        changes.append(change)
        if change < tol:
            converged = True  # the field was run on (within tol of) the resistances it resolves
            break
        if it == max_iter:
            break
        extra = new
        field = transient_spatial_analysis(project, target, cells_long, k_inplane_w_mk, max_field_steps,
                                           extra_resistance=extra, **hooks(it + 1))

    # the last field round co-stepped the lumped transient with exactly these resistances (same network, settings
    # and output interval as run_transient), so its solution is the corrected transient: no extra solve
    cur = _transient_dict(project, lumped["result"]) if extra else base
    if cur.get("status") != "converged":
        raise SpatialError("the lumped transient did not converge with the coupled spreading resistances")
    pb, pc = _peaks(project, base), _peaks(project, cur)
    comps = []
    for cid, c in pc.items():
        b = pb.get(cid)
        if b is None:
            continue
        comps.append({"id": cid, "name": c["name"], "basis": c["basis"],
                      "network_peak_k": b["peak_k"], "network_peak_time_s": b["time_s"],
                      "coupled_peak_k": c["peak_k"], "coupled_peak_time_s": c["time_s"],
                      "delta_k": c["peak_k"] - b["peak_k"], "limit_k": c["limit_k"],
                      "status": _status(c), "network_status": _status(b)})
    comps.sort(key=lambda x: -abs(x["delta_k"]))
    final_fps = {f["ref"]: f for f in field["footprints"]}
    edges = []
    for e, R in extra.items():
        ref = next((f["ref"] for f in final_fps.values() if f.get("edge_id") == e), None)
        f1, f2 = one_way_fps.get(ref, {}), final_fps.get(ref, {})
        edges.append({"edge_id": e, "label": f"{f2.get('name', ref)} → {field['name']}", "footprint": ref,
                      "added_resistance_k_w": R,
                      "one_way_peak_heat_w": f1.get("peak_heat_in_w"), "coupled_peak_heat_w": f2.get("peak_heat_in_w")})
    field["coupling"] = {
        "mode": "two_way", "analysis": "transient", "converged": converged, "iterations": len(history),
        "tolerance": tol, "history": history, "edges": edges, "components": comps,
        "resistance_basis": "least_squares_heat_weighted",
        "summary": {"network_run": "stored transient run", "lumped_steps": cur["solver"]["steps"]},
    }
    if not converged:
        field["warnings"].append(f"Two-way coupling did not converge in {max_iter} iterations (last change "
                                 f"{100 * history[-1]['max_relative_change']:.1f} %); the corrected peaks are not "
                                 "reliable.")
    field["assumptions"] = [a for a in field["assumptions"] if not a.startswith("One-way coupling")] + [
        "Two-way coupling (transient): each feeding footprint's effective spreading resistance — the constant R that "
        "best fits its rise above the plate mean, ΔT(t) ≈ R·q(t), least squares over the times it feeds heat — is "
        "added in series with its lumped connection; the lumped transient and the field are re-run until the added "
        f"resistances change by less than {100 * tol:g} %. A constant R cannot represent the early, storage-dominated "
        "part of the response exactly. The stored transient run is unchanged; corrected peaks are reported here."]
    return field
