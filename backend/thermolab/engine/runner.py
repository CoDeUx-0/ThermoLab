"""Run orchestration and results processing. Produces JSON-serialisable result documents.

Nothing here invents numbers: every reported value is either a user input, a resolved
material property, or a quantity computed from the solved network.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections import defaultdict

from ..model import Project
from . import air, airflow as af
from .enclosure import (BuiltModel, ValidationFailed, build, cavity_size, stack_groups, validate,
                        vent_effective_area)
from .errors import Issue, ModelError, SolverError
from .solver import SolverSettings, TransientSettings, solve_steady, solve_transient

ENGINE_VERSION = "0.2.0"
APPROACH_MARGIN_K = 5.0  # a component within this margin of its limit is flagged "approaching"
BIOT_LIMIT = 0.1
ENERGY_TOLERANCE = 1e-6  # relative


def input_hash(project: Project) -> str:
    data = project.model_dump(mode="json", exclude={"id", "name", "description", "created_at", "updated_at", "archived"})
    for c in data.get("components", []):  # fields added later hash only when used, so older runs stay current
        if not c.get("cutouts"):
            c.pop("cutouts", None)
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def _failure(kind: str, project: Project, issues: list[Issue], message: str, t0: float) -> dict:
    return {
        "type": kind, "status": "failed", "engine_version": ENGINE_VERSION, "input_hash": input_hash(project),
        "message": message, "issues": [i.as_dict() for i in issues], "elapsed_s": time.perf_counter() - t0,
    }


def _add_series_resistance(built: BuiltModel, extra: dict[str, float]) -> None:
    """Put an extra resistance (K/W) in series with named conductors: G' = 1 / (1/G + R).
    Used by the two-way spatial coupling to add resolved spreading resistances."""
    for c in built.network.conductors:
        R = extra.get(c.id)
        if not R:
            continue
        if R < 0:
            raise ModelError("invalid_coupling", f"{c.label}: negative coupling resistance {R:g} K/W")
        inner = c.evaluate

        def ev(Ta, Tb, t, inner=inner, R=R):
            G, calc = inner(Ta, Tb, t)
            G2 = 1.0 / (1.0 / G + R)
            return G2, {**calc, "conductance_w_k": G2, "base_conductance_w_k": G,
                        "added_spreading_resistance_k_w": R,
                        "formula": f"{calc.get('formula', 'G')};  G' = 1/(1/G + R_sp,2D)"}
        c.evaluate = ev


def run_steady(project: Project, extra_resistance: dict[str, float] | None = None) -> dict:
    t0 = time.perf_counter()
    try:
        built = build(project)
        if extra_resistance:
            _add_series_resistance(built, extra_resistance)
        sv = project.solver
        res = solve_steady(built.network, SolverSettings(sv.tolerance_k, sv.max_iterations, sv.relaxation))
    except ValidationFailed as e:
        return _failure("steady", project, e.issues, "Model validation failed; no solution was attempted.", t0)
    except (ModelError, SolverError) as e:
        return _failure("steady", project, [Issue("error", e.code, e.message, refs=getattr(e, "refs", []))],
                        e.message, t0)

    net = built.network
    T = res.temperatures_k
    issues = list(built.issues) + list(res.issues)
    T_amb = project.environment.ambient_temperature_k

    energy_err = res.energy_balance_error if res.generated_w > 0 else 0.0
    if res.generated_w > 0 and energy_err > ENERGY_TOLERANCE:
        issues.append(Issue("error", "energy_imbalance",
                            f"Energy balance error {energy_err:.2e} exceeds tolerance {ENERGY_TOLERANCE:.0e}."))

    # Correlation validity / extrapolation flags
    flagged = [e for e in res.edges if e.calc.get("within_validity_range") is False]
    if flagged:
        details = "; ".join(f"{e.label}" + (f" ({', '.join(e.calc.get('notes', [])[:2])})" if e.calc.get("notes") else "")
                            for e in flagged[:8])
        issues.append(Issue("warning", "correlation_extrapolated",
                            f"{len(flagged)} heat-transfer path(s) evaluated outside their correlation or property "
                            f"validity range: {details}{' …' if len(flagged) > 8 else ''}",
                            refs=[e.id for e in flagged]))

    edges_out = [{
        "id": e.id, "a": e.a, "b": e.b, "kind": e.kind, "label": e.label,
        "conductance_w_k": e.conductance_w_k,
        "resistance_k_w": (1.0 / e.conductance_w_k) if e.conductance_w_k > 0 else None,
        "heat_flow_w": e.heat_flow_w, "delta_t_k": T[e.a] - T[e.b], "calc": _clean(e.calc), "meta": e.meta,
    } for e in res.edges]

    nodes_out = [{
        "id": n.id, "label": n.label, "kind": n.kind, "temperature_k": T[n.id], "heat_w": n.heat_w,
        "boundary": n.is_boundary, "capacitance_j_k": n.capacitance_j_k,
        "component_id": n.meta.get("component_id"), "face": n.meta.get("face"),
    } for n in net.nodes.values()]

    # Component results
    comps = []
    by_node = defaultdict(list)
    for e in edges_out:
        by_node[e["a"]].append((e, +1))
        by_node[e["b"]].append((e, -1))
    for c in project.components:
        nid = f"component:{c.id}"
        Tc = T[nid]
        Tj = T.get(f"junction:{c.id}")
        limit = c.temperature_limit_k
        basis_T = Tj if c.limit_basis == "junction" else Tc
        if limit is None:
            status, margin = "no_limit", None
        elif basis_T is None:
            status, margin = "not_evaluated", None
        else:
            margin = limit - basis_T
            status = "exceeded" if margin < 0 else ("approaching" if margin < APPROACH_MARGIN_K else "ok")
        paths = []
        for e, sign in by_node[nid]:
            if e["kind"] == "junction":
                continue
            other = e["b"] if sign > 0 else e["a"]
            paths.append({"edge_id": e["id"], "label": e["label"], "to": other, "kind": e["kind"],
                          "heat_w": sign * e["heat_flow_w"], "resistance_k_w": e["resistance_k_w"]})
        conv = next((e for e, _ in by_node[nid] if e["id"] == f"conv:comp:{c.id}"), None)
        node = net.nodes[nid]
        biot = None
        if conv and node.meta["exposed_area_m2"] > 0:
            m = built.materials[c.material_id]
            Lc = node.meta["volume_m3"] / node.meta["exposed_area_m2"]
            biot = conv["calc"]["h_w_m2k"] * Lc / m.conductivity_w_mk
            if biot > BIOT_LIMIT:
                issues.append(Issue("warning", "lumped_invalid",
                                    f"{c.name}: Biot number {biot:.2f} > {BIOT_LIMIT}; the lumped (uniform-temperature) "
                                    "assumption is questionable and internal gradients may be significant.",
                                    refs=[c.id]))
        if status == "exceeded":
            issues.append(Issue("warning", "limit_exceeded",
                                f"{c.name}: estimated {c.limit_basis} temperature {basis_T - 273.15:.1f} °C exceeds its "
                                f"limit of {limit - 273.15:.1f} °C by {-margin:.1f} K.", refs=[c.id]))
        elif status == "approaching":
            issues.append(Issue("warning", "limit_approaching",
                                f"{c.name}: within {margin:.1f} K of its {c.limit_basis} temperature limit.", refs=[c.id]))
        comps.append({
            "id": c.id, "name": c.name, "kind": c.kind, "power_w": c.power_w,
            "case_temperature_k": Tc, "junction_temperature_k": Tj,
            "temperature_rise_k": Tc - T_amb, "limit_k": limit, "limit_basis": c.limit_basis,
            "margin_k": margin, "status": status, "heat_paths": paths, "biot": biot,
            "exposed_area_m2": node.meta["exposed_area_m2"],
        })

    # Heat pipes: transport limit
    for e in edges_out:
        if e["meta"].get("heat_pipe") and e["meta"].get("max_heat_w") is not None:
            q = abs(e["heat_flow_w"])
            if q > e["meta"]["max_heat_w"]:
                issues.append(Issue("warning", "heat_pipe_capacity",
                                    f"{e['label']}: carries {q:.2f} W, above its transport limit Q_max = "
                                    f"{e['meta']['max_heat_w']:.2f} W. A real heat pipe would dry out and its "
                                    "resistance rise sharply; this path's result is not valid.", refs=[e["id"]]))

    sinks = _heat_sink_results(project, edges_out, T)
    airflow_out = _airflow_results(project, built, edges_out)
    for a in airflow_out.get("fans", []):
        if a.get("stalled"):
            issues.append(Issue("warning", "fan_stall_region",
                                f"{a['name']}: operating at {a['flow_m3_s'] / a['free_air_flow_m3_s'] * 100:.0f} % of "
                                "its free-air flow, in the region where many axial fans stall; check the datasheet "
                                "curve and the flow path.", refs=[a["id"]]))

    # Heat removal breakdown (flows into boundaries)
    removal = []
    for e in edges_out:
        na, nb = net.nodes[e["a"]], net.nodes[e["b"]]
        if nb.is_boundary and not na.is_boundary:
            q = e["heat_flow_w"]
        elif na.is_boundary and not nb.is_boundary:
            q = -e["heat_flow_w"]
        else:
            continue
        mech = {"convection": "External convection", "radiation": "Radiation", "advection": "Ventilation",
                "conduction": "Conduction to fixed-temperature face"}.get(e["kind"], e["kind"])
        if e["id"] == "stack":
            if e["conductance_w_k"] == 0.0:
                continue  # inactive while fans move air
            mech = "Natural ventilation"
        elif e["meta"].get("heat_sink_id"):
            mech = "Heat sink (external)" if e["kind"] == "convection" else mech
        removal.append({"edge_id": e["id"], "label": e["label"], "mechanism": mech, "face": e["meta"].get("face"),
                        "heat_w": q})

    comps_sorted = sorted(comps, key=lambda c: c["junction_temperature_k"] or c["case_temperature_k"], reverse=True)
    hottest = comps_sorted[0] if comps_sorted else None
    status = "converged" if res.converged and not any(i.code == "energy_imbalance" for i in issues) else "failed"

    return {
        "type": "steady",
        "status": status,
        "engine_version": ENGINE_VERSION,
        "input_hash": input_hash(project),
        "elapsed_s": time.perf_counter() - t0,
        "summary": {
            "ambient_temperature_k": T_amb,
            "air_temperature_k": T["air"],
            "total_heat_w": res.generated_w,
            "heat_removed_w": res.removed_w,
            "energy_balance_error": energy_err,
            "hottest_component_id": hottest["id"] if hottest else None,
            "max_component_temperature_k": max((c["case_temperature_k"] for c in comps), default=None),
            "max_junction_temperature_k": max((c["junction_temperature_k"] for c in comps
                                               if c["junction_temperature_k"] is not None), default=None),
            "components_exceeded": sum(c["status"] == "exceeded" for c in comps),
            "components_approaching": sum(c["status"] == "approaching" for c in comps),
        },
        "solver": {
            "method": "Picard iteration + dense LU (numpy.linalg.solve)" if net.is_nonlinear
            else "Direct linear solve (dense LU, numpy.linalg.solve)",
            "nonlinear": net.is_nonlinear, "converged": res.converged, "iterations": res.iterations,
            "tolerance_k": project.solver.tolerance_k, "max_iterations": project.solver.max_iterations,
            "relaxation": project.solver.relaxation, "max_node_residual_w": res.max_node_residual_w,
            "condition_number": res.condition_number, "unknowns": len(net.unknown_ids),
            "conductors": len(net.conductors), "history": res.history,
        },
        "components": comps,
        "nodes": nodes_out,
        "edges": edges_out,
        "heat_removal": removal,
        "heat_sinks": sinks,
        "airflow": airflow_out,
        "geometry": built.geometry,
        "materials_used": _materials_used(project, built),
        "issues": [i.as_dict() for i in _dedupe(issues)],
        "assumptions": built.assumptions + [
            "Steady state: constant heat generation and boundary temperatures.",
            f"A component is flagged 'approaching' when within {APPROACH_MARGIN_K:g} K of its limit.",
        ],
        "air_model": {"density_kg_m3_at_ambient": air.density(T_amb, project.environment.pressure_pa),
                      "cp_j_kgk": air.CP_AIR},
    }


def run_transient(project: Project, extra_resistance: dict[str, float] | None = None) -> dict:
    t0 = time.perf_counter()
    tc = project.transient
    try:
        built = build(project, transient=tc)
        if extra_resistance:
            _add_series_resistance(built, extra_resistance)
        T_init = tc.initial_temperature_k if tc.initial_temperature_k is not None else project.environment.ambient_temperature_k
        out_every = max(1, int(math.ceil((tc.duration_s / tc.time_step_s) / 600)))
        res = solve_transient(built.network, TransientSettings(
            duration_s=tc.duration_s, time_step_s=tc.time_step_s, initial_temperature_k=T_init,
            tolerance_k=1e-5, max_iterations=60, output_every=out_every,
            accuracy_nodes=[f"component:{c.id}" for c in project.components]))
    except ValidationFailed as e:
        return _failure("transient", project, e.issues, "Model validation failed; no solution was attempted.", t0)
    except (ModelError, SolverError) as e:
        return _failure("transient", project, [Issue("error", e.code, e.message, refs=getattr(e, "refs", []))],
                        e.message, t0)

    net = built.network
    issues = list(built.issues) + list(res.issues)
    series = []
    for c in project.components:
        for nid, label, role in ((f"component:{c.id}", c.name, "case"), (f"junction:{c.id}", f"{c.name} (junction)", "junction")):
            if nid not in res.temperatures_k:
                continue
            ts = res.temperatures_k[nid]
            entry = {"node_id": nid, "component_id": c.id, "label": label, "role": role, "temperature_k": ts,
                     "final_k": ts[-1], "max_k": max(ts)}
            limit_T = c.temperature_limit_k if c.limit_basis == role else None
            for key, thr in (("time_to_limit_s", limit_T), ("time_to_threshold_s", tc.threshold_k)):
                entry[key] = _crossing_time(res.times_s, ts, thr) if thr is not None else None
            series.append(entry)
    series.append({"node_id": "air", "component_id": None, "label": "Internal air", "role": "air",
                   "temperature_k": res.temperatures_k["air"], "final_k": res.temperatures_k["air"][-1],
                   "max_k": max(res.temperatures_k["air"]), "time_to_limit_s": None,
                   "time_to_threshold_s": _crossing_time(res.times_s, res.temperatures_k["air"], tc.threshold_k)
                   if tc.threshold_k else None})

    # energy accounting: integral of (in - out) vs change in stored energy
    stored_change = sum(net.nodes[n].capacitance_j_k * (res.temperatures_k[n][-1] - res.temperatures_k[n][0])
                        for n in net.unknown_ids)

    return {
        "type": "transient", "status": "converged", "engine_version": ENGINE_VERSION,
        "input_hash": input_hash(project), "elapsed_s": time.perf_counter() - t0,
        "times_s": res.times_s, "series": series,
        "heat_in_w": res.heat_in_w, "heat_out_w": res.heat_out_w,
        "stored_energy_change_j": stored_change,
        "solver": {"method": "Backward (implicit) Euler, Picard iteration per step", "time_step_s": tc.time_step_s,
                   "duration_s": tc.duration_s, "steps": res.steps, "output_every_steps": out_every,
                   "max_picard_iterations": res.max_picard_iterations,
                   "fastest_time_constant_s": res.fastest_time_constant_s},
        "issues": [i.as_dict() for i in _dedupe(issues)],
        "assumptions": built.assumptions + [
            "Lumped thermal capacitance C = rho cp V per node; junction nodes are massless.",
            "Internal air capacitance uses air density at ambient temperature. The air node's own time constant is "
            "typically below a second, so it responds quasi-statically; the time-step accuracy check therefore "
            "considers component nodes only.",
            "Backward Euler is first-order accurate in time; accuracy depends on the time step.",
        ],
    }


def _crossing_time(times, values, threshold):
    if threshold is None:
        return None
    if values[0] >= threshold:
        return 0.0
    for i in range(1, len(values)):
        if values[i] >= threshold:
            v0, v1 = values[i - 1], values[i]
            return times[i - 1] + (threshold - v0) / (v1 - v0) * (times[i] - times[i - 1])
    return None


def _materials_used(project: Project, built: BuiltModel) -> list[dict]:
    ids = {project.enclosure.material_id} | {c.material_id for c in project.components}
    ids |= {h.material_id for h in project.heat_sinks}
    ids |= {h.interface.material_id for h in project.heat_sinks if h.interface.material_id}
    for cn in project.connections:
        if cn.model.type == "layers":
            ids |= {l.material_id for l in cn.model.layers}
    return [built.materials[i].model_dump(mode="json") for i in sorted(ids)]


def _dedupe(issues: list[Issue]) -> list[Issue]:
    seen, out = set(), []
    for i in issues:
        key = (i.code, i.message)
        if key not in seen:
            seen.add(key)
            out.append(i)
    return out


def _clean(obj):
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    return obj


def _heat_sink_results(project: Project, edges_out: list[dict], T: dict) -> list[dict]:
    by_id = {e["id"]: e for e in edges_out}
    out = []
    for hs in project.heat_sinks:
        conv = by_id.get(f"hs:conv:{hs.id}")
        mount = by_id.get(f"hs:mount:{hs.id}")
        rad = by_id.get(f"hs:rad:{hs.id}")
        if not conv or not mount:
            continue
        c, mc = conv["calc"], mount["calc"]
        T_base = T[f"heatsink:{hs.id}"]
        q_total = mount["heat_flow_w"]
        r_conv = conv["resistance_k_w"]
        r_sink = None  # base-to-fluid resistance with radiation in parallel
        if q_total and abs(q_total) > 1e-12:
            fluid_T = T[conv["b"]]
            r_sink = (T_base - fluid_T) / q_total
        out.append({
            "id": hs.id, "name": hs.name, "mount": hs.mount, "base_temperature_k": T_base,
            "heat_w": q_total, "convection_w": conv["heat_flow_w"], "radiation_w": rad["heat_flow_w"] if rad else None,
            "h_w_m2k": c.get("h_w_m2k"), "regime": c.get("regime"), "fin_efficiency": c.get("fin_efficiency"),
            "overall_efficiency": c.get("overall_efficiency"), "fin_spacing_m": c["inputs"]["fin_spacing_m"],
            "optimum_spacing_m": c.get("optimum_spacing_m"), "total_area_m2": c["inputs"]["total_area_m2"],
            "approach_velocity_m_s": c["inputs"]["approach_velocity_m_s"],
            "channel_velocity_m_s": c["inputs"]["channel_velocity_m_s"], "configuration": c["inputs"]["configuration"],
            "rayleigh": (c.get("convection") or {}).get("rayleigh"), "reynolds": (c.get("convection") or {}).get("reynolds"),
            "R_contact_k_w": mc["R_contact_k_w"], "R_tim_k_w": mc["R_tim_k_w"], "R_base_k_w": mc["R_base_k_w"],
            "R_spreading_k_w": mc["R_spreading_k_w"], "R_convection_k_w": r_conv, "R_sink_to_fluid_k_w": r_sink,
            "within_validity_range": c.get("within_validity_range", True), "notes": c.get("notes", []),
        })
    return out


def _curve_samples(fn, q_max: float, n: int = 41) -> list[list[float]]:
    return [[q_max * i / (n - 1), fn(q_max * i / (n - 1))] for i in range(n)]


def airflow_analysis(project: Project) -> dict:
    """Flow-path / fan operating point for the steady (enabled) fan set, without a thermal solve.

    Usable while the rest of the model is incomplete: only airflow-related validation errors block it."""
    issues = [i for i in validate(project) if i.severity == "error"
              and i.code in ("invalid_fan_curve", "no_flow_path", "invalid_vent", "invalid_airflow", "invalid_geometry",
                             "invalid_resistance") and (i.path or "").split("[")[0] in ("fans", "vents", "airflow", "enclosure")]
    if issues:
        return {"status": "failed", "issues": [i.as_dict() for i in issues]}
    env = project.environment
    rho = air.density(env.ambient_temperature_k, env.pressure_pa)
    vent_area = sum(vent_effective_area(v) for v in project.vents)
    c_sys = af.system_coefficient(rho, vent_area, project.airflow.additional_resistance_pa_s2_m6)
    on = [f for f in project.fans if f.enabled]
    curves = {f.id: af.FanCurve.from_points([(q.flow_m3_s, q.pressure_pa) for q in f.curve], rho / f.curve_density_kg_m3)
              for f in on if f.airflow_mode == "curve"}
    fixed = {f.id: f.operating_airflow_m3_s for f in on if f.airflow_mode == "manual"}
    op = af.operating_point(curves, fixed, c_sys)
    q_free = sum(c.free_air_flow for c in curves.values()) + sum(fixed.values())
    q_max = max(q_free, op.total_flow_m3_s, 1e-6) * 1.1
    fans = []
    for f in project.fans:
        entry = {"id": f.id, "name": f.name, "enabled": f.enabled, "mode": f.airflow_mode,
                 "flow_m3_s": op.fan_flows_m3_s.get(f.id, 0.0) if f.enabled else 0.0}
        if f.id in curves:
            cv = curves[f.id]
            entry.update({"free_air_flow_m3_s": cv.free_air_flow, "shutoff_pressure_pa": cv.shutoff_pressure,
                          "pressure_pa": op.pressure_pa, "stalled": f.id in op.stalled,
                          "curve": [[q, pp] for q, pp in ((q, cv.pressure(q)) for q, _ in cv.points)]})
        fans.append(entry)
    combined = None
    if curves:
        p_hi = max(c.shutoff_pressure for c in curves.values())
        combined = [[sum(c.flow_at(p_hi * i / 40) for c in curves.values()) + sum(fixed.values()), p_hi * i / 40]
                    for i in range(41)]
        combined.sort()
    cav = cavity_size(project)
    stack = stack_groups(project, cav) if project.vents and project.airflow.stack_ventilation else None
    return {
        "status": "ok",
        "rho_inlet_kg_m3": rho,
        "vent_effective_area_m2": vent_area,
        "additional_resistance_pa_s2_m6": project.airflow.additional_resistance_pa_s2_m6,
        "system_coefficient_pa_s2_m6": c_sys,
        "total_flow_m3_s": op.total_flow_m3_s,
        "operating_pressure_pa": op.pressure_pa,
        "fans": fans,
        "notes": op.notes,
        "system_curve": _curve_samples(lambda q: c_sys * q * q, q_max),
        "fan_curve_combined": combined,
        "stack": stack,
        "flow_path_defined": c_sys > 0,
    }


def _airflow_results(project: Project, built: BuiltModel, edges_out: list[dict]) -> dict:
    if not project.fans and not project.vents:
        return {}
    out = airflow_analysis(project)
    stack_edge = next((e for e in edges_out if e["id"] == "stack"), None)
    if stack_edge:
        out["stack_flow_m3_s"] = stack_edge["calc"].get("airflow_m3_s")
        out["stack_heat_w"] = stack_edge["heat_flow_w"]
    vent_edge = next((e for e in edges_out if e["id"] == "vent"), None)
    if vent_edge:
        out["fan_ventilation_heat_w"] = vent_edge["heat_flow_w"]
    return out
