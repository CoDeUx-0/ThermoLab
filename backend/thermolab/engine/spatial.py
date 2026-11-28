"""Spatial (2D) sub-model of a planar part, driven by a converged lumped steady solution.

The lumped network gives one temperature per part. For a board, plate or heat-sink base the
temperature varies across the part: heat enters through component footprints and spreads
in-plane. This module builds a 2D finite-volume plate model (engine.fv2d) of one part and drives
it with boundary conditions taken from the lumped solution (heat-flow-driven global / sub-model
approach, one-way coupled):

  * parts that touch the plate (components on a board, the component under a sink, a sink on a
    component), over their actual contact footprint: a part that puts heat into the plate imposes
    the heat flow of its lumped connection uniformly (it must pass through the plate whatever the
    plate temperature); a part that takes heat out is held at its lumped temperature through the
    lumped connection conductance (a reservoir, which also fixes the plate's temperature level);
  * surface convection: the h of each face as evaluated by the lumped model (held fixed), to the
    lumped fluid temperature, applied only where the face is exposed (covered footprints
    excluded, totals rescaled to the lumped exposed area); side faces become edge conditions;
  * connections without a geometric location (e.g. "standoffs to floor"): conductance to the
    lumped temperature of the other node, spread uniformly, reported as an assumption;
  * the part's own heat generation: uniform areal source.

The lumped model treats every part as isothermal. The resolved field shows where that fails: the
mean plate temperature over a footprint minus the plate mean, divided by the footprint heat, is the
spreading resistance the lumped network does not contain (reported per footprint). For a heat-sink
base it is compared with the lumped spreading resistance (Lee et al. 1995).

The field is a genuine numerical solution; it is never interpolated between lumped node
temperatures. Grid convergence is estimated by repeating the solve on a grid with half the cells
in each direction (Richardson, second order: error ~ difference / 3).
"""

from __future__ import annotations

import numpy as np

from ..model import Project
from . import fv2d
from .enclosure import _box, cavity_size, resolve_materials, sink_box
from .properties import conductivity_at

TOL = 1e-7
MAX_CELLS = 60_000
AXES = "xyz"
SIDE_FOR_FACE = {"left": "w", "right": "e", "front": "s", "back": "n"}
EDGE_NAME = {"w": "West (x min)", "e": "East (x max)", "s": "South (y min)", "n": "North (y max)"}
C0 = 273.15


class SpatialError(ValueError):
    pass


def spatial_targets(project: Project) -> list[dict]:
    """Parts that can be modelled as a plate: components thin in z and heat-sink bases."""
    out = []
    for c in project.components:
        t = c.size_m.z
        span = min(c.size_m.x, c.size_m.y)
        if span > 0 and t / span <= 0.25:
            out.append({"ref": f"component:{c.id}", "name": c.name, "kind": "component", "thickness_m": t})
    for h in project.heat_sinks:
        out.append({"ref": f"heatsink:{h.id}", "name": h.name, "kind": "heatsink", "thickness_m": h.base_thickness_m})
    return out


def _grid(lx: float, ly: float, cells_long: int) -> tuple[int, int]:
    n = max(8, int(cells_long))
    n += n % 2
    if lx >= ly:
        nx, ny = n, max(4, round(n * ly / lx))
    else:
        ny, nx = n, max(4, round(n * lx / ly))
    nx += nx % 2
    ny += ny % 2
    if nx * ny > MAX_CELLS:
        raise SpatialError(f"a grid of {nx} x {ny} cells exceeds the limit of {MAX_CELLS} cells; use fewer cells")
    return nx, ny


def _k_fn(material, k_override):
    if k_override is not None:
        return (lambda T: np.full_like(T, k_override)), False
    if material.conductivity_table:
        return (lambda T: np.vectorize(lambda t: conductivity_at(material, float(t))[0])(T)), True
    return (lambda T: np.full_like(T, material.conductivity_w_mk)), False


def _k_desc(m, k_override, kdep):
    if k_override is not None:
        return f"user in-plane conductivity {k_override:g} W/m·K (isotropic)"
    return f"{m.name}, k = {m.conductivity_w_mk:g} W/m·K" + (" (temperature-dependent table)" if kdep else "")


def spatial_analysis(project: Project, steady: dict, target: str, cells_long: int = 100,
                     k_inplane_w_mk: float | None = None) -> dict:
    if steady.get("status") != "converged":
        raise SpatialError("the spatial sub-model needs a converged steady-state solution")
    if k_inplane_w_mk is not None and not k_inplane_w_mk > 0:
        raise SpatialError("in-plane conductivity must be positive")
    T = {n["id"]: n["temperature_k"] for n in steady["nodes"]}
    labels = {n["id"]: n["label"] for n in steady["nodes"]}
    if target not in {t["ref"] for t in spatial_targets(project)}:
        if target.startswith("component:") and any(f"component:{c.id}" == target for c in project.components):
            raise SpatialError("this component is not plate-like (thickness more than 25 % of its smaller "
                               "in-plane side); a 2D plate model does not apply")
        raise SpatialError(f"unknown spatial target '{target}'")
    kind, _, ref = target.partition(":")
    if kind == "component":
        return _component_plate(project, steady, T, labels, ref, cells_long, k_inplane_w_mk)
    if kind == "heatsink":
        return _sink_plate(project, steady, T, labels, ref, cells_long, k_inplane_w_mk)
    raise SpatialError(f"unsupported target '{target}'")


def _clip_rect(x0, x1, y0, y1, lx, ly):
    return max(0.0, x0), min(lx, x1), max(0.0, y0), min(ly, y1)


# ------------------------------------------------------------------------------------------
def _component_plate(project, steady, T, labels, cid, cells_long, k_override):
    P = next((c for c in project.components if c.id == cid), None)
    if P is None:
        raise SpatialError(f"component '{cid}' not found")
    node = f"component:{cid}"
    if node not in T:
        raise SpatialError(f"{P.name}: no lumped result for this component")
    lo, hi = _box(P)
    lx, ly, t = P.size_m.x, P.size_m.y, P.size_m.z
    nx, ny = _grid(lx, ly, cells_long)
    m = resolve_materials(project)[P.material_id]
    kfn, kdep = _k_fn(m, k_override)
    area = lx * ly
    cell_area = area / (nx * ny)

    # footprints of parts touching the plate's top / bottom face (local plate coordinates)
    touching: dict[str, tuple[np.ndarray, float, str, tuple]] = {}
    cover = {"top": np.zeros((ny, nx)), "bottom": np.zeros((ny, nx))}

    def add_touch(ref, side, x0, x1, y0, y1):
        r = _clip_rect(x0 - lo[0], x1 - lo[0], y0 - lo[1], y1 - lo[1], lx, ly)
        if r[1] <= r[0] or r[3] <= r[2]:
            return
        mk = fv2d.rect_mask(lx, ly, nx, ny, *r)
        touching[ref] = (mk, float(mk.sum() * cell_area), side, r)
        cover[side] += mk

    for c in project.components:
        if c.id == cid:
            continue
        clo, chi = _box(c)
        side = "top" if abs(clo[2] - hi[2]) < TOL else "bottom" if abs(chi[2] - lo[2]) < TOL else None
        if side:
            add_touch(f"component:{c.id}", side, clo[0], chi[0], clo[1], chi[1])
    cav = cavity_size(project)
    for hs in project.heat_sinks:
        if hs.mount == node:
            slo, shi = sink_box(hs, project, cav)
            add_touch(f"heatsink:{hs.id}", "top", slo[0], shi[0], slo[1], shi[1])

    loads: list[fv2d.Load] = []
    bcs: dict[str, fv2d.EdgeBC] = {}
    footprints = []
    uniform_named = []
    for e in steady["edges"]:
        if node not in (e["a"], e["b"]):
            continue
        other = e["b"] if e["a"] == node else e["a"]
        into = e["heat_flow_w"] if e["b"] == node else -e["heat_flow_w"]  # lumped heat into the plate
        if other.startswith("junction:"):
            continue  # own power is applied as a source below
        if e["id"] == f"conv:comp:{cid}":
            T_air = T[other]
            for f in e["calc"].get("faces", []):
                h = f.get("h_w_m2k") or 0.0
                exposed = f.get("exposed_area_m2") or 0.0
                if h <= 0 or exposed <= 0:
                    continue
                face = f["face"]
                if face in ("top", "bottom"):
                    free = np.clip(1.0 - cover[face], 0.0, 1.0)
                    if free.sum() * cell_area < 1e-12:
                        free = np.ones((ny, nx))
                    g = h * free * (exposed / (free.sum() * cell_area))  # rescaled to the lumped exposed area
                    loads.append(fv2d.Load(f"Convection, {face} face", g, T_air))
                else:
                    face_area = (ly if face in ("left", "right") else lx) * t
                    bcs[SIDE_FOR_FACE[face]] = fv2d.EdgeBC("convection", T_air, h * exposed / face_area)
            continue
        G = e["conductance_w_k"]
        if other in touching:
            mk, a, side, r = touching[other]
            fp = {"name": labels.get(other, other), "ref": other, "edge_id": e["id"], "side": side,
                  "mask": mk, "lumped_heat_in_w": into, "contact_area_m2": a, "rect": r}
            if into > 0:  # upstream part: its heat must pass through the plate -> imposed heat flow
                fp["coupling"] = "heat_flow"
            else:  # downstream part: acts as a reservoir at its lumped temperature over its footprint
                fp["coupling"] = "temperature"
                fp["load"] = len(loads)
                loads.append(fv2d.Load(f"Footprint: {fp['name']}", G / a * mk, T[other]))
            footprints.append(fp)
            continue
        if G > 0:
            loads.append(fv2d.Load(e["label"], np.full((ny, nx), G / area), T[other]))
            uniform_named.append(e["label"])
    src = np.full((ny, nx), P.power_w / area)
    for f in footprints:
        if f["coupling"] == "heat_flow":
            src = src + f["lumped_heat_in_w"] * f["mask"] / (f["mask"].sum() * cell_area)
    for s in "wesn":
        bcs.setdefault(s, fv2d.EdgeBC("adiabatic"))
    pp = fv2d.PlateProblem(lx=lx, ly=ly, nx=nx, ny=ny, thickness=t, conductivity=kfn, loads=loads,
                           source_w_m2=src, edges=bcs, k_temperature_dependent=kdep)
    assumptions = [
        "Two-dimensional in-plane conduction (cell-centred finite volume, second order); temperature uniform "
        f"through the {t * 1e3:.2f} mm thickness.",
        f"Conductivity: {_k_desc(m, k_override, kdep)}. Multilayer boards conduct far better in-plane than "
        "through-plane; set an effective in-plane k if the material value is a bulk or through-plane value.",
        "Boundary conditions from the lumped steady solution, over each part's actual footprint: parts that "
        "put heat into the plate impose their lumped heat flow uniformly; parts that take heat out are held at "
        "their lumped temperature through the lumped connection conductance. Surrounding air at its lumped "
        "temperature with the lumped per-face h held fixed, applied only where a face is exposed.",
        "One-way coupling: the resolved spreading is not fed back into the lumped network.",
    ]
    if P.power_w > 0:
        assumptions.append(f"{P.name}'s own {P.power_w:g} W is applied as a uniform areal source.")
    if uniform_named:
        assumptions.append("Connections without a defined location are spread uniformly over the plate: "
                           + "; ".join(uniform_named) + ".")
    return _finish(pp, footprints, node, P.name, T, ("x", "y"), (lo[0], lo[1]), assumptions)


# ------------------------------------------------------------------------------------------
def _sink_plate(project, steady, T, labels, hid, cells_long, k_override):
    hs = next((h for h in project.heat_sinks if h.id == hid), None)
    if hs is None:
        raise SpatialError(f"heat sink '{hid}' not found")
    node = f"heatsink:{hid}"
    by_id = {e["id"]: e for e in steady["edges"]}
    conv, mount = by_id.get(f"hs:conv:{hid}"), by_id.get(f"hs:mount:{hid}")
    if not conv or not mount or node not in T:
        raise SpatialError(f"{hs.name}: no lumped result for this heat sink")
    cav = cavity_size(project)
    slo, shi = sink_box(hs, project, cav)
    kind, _, ref = hs.mount.partition(":")
    normal = 2 if kind == "component" else {"left": 0, "right": 0, "front": 1, "back": 1, "bottom": 2, "top": 2}[ref]
    a1, a2 = [k for k in range(3) if k != normal]
    lx, ly, t = shi[a1] - slo[a1], shi[a2] - slo[a2], hs.base_thickness_m
    nx, ny = _grid(lx, ly, cells_long)
    m = resolve_materials(project)[hs.material_id]
    kfn, kdep = _k_fn(m, k_override)
    area = lx * ly
    cell_area = area / (nx * ny)
    loads = [fv2d.Load("Fins and exposed base (η_o·h·A_t)", np.full((ny, nx), conv["conductance_w_k"] / area),
                       T[conv["b"]])]
    rad = by_id.get(f"hs:rad:{hid}")
    if rad and rad["conductance_w_k"] > 0:
        loads.append(fv2d.Load("Radiation (envelope)", np.full((ny, nx), rad["conductance_w_k"] / area), T[rad["b"]]))
    if kind == "component":
        c = next(c for c in project.components if c.id == ref)
        clo, chi = _box(c)
        r = _clip_rect(clo[a1] - slo[a1], chi[a1] - slo[a1], clo[a2] - slo[a2], chi[a2] - slo[a2], lx, ly)
    else:
        r = (0.0, lx, 0.0, ly)
    if r[1] <= r[0] or r[3] <= r[2]:
        raise SpatialError(f"{hs.name}: no contact area with its mount")
    mk = fv2d.rect_mask(lx, ly, nx, ny, *r)
    a_c = float(mk.sum() * cell_area)
    src_node = mount["a"]
    q_mount = mount["heat_flow_w"]  # a (component / wall) -> b (sink base)
    footprints = [{"name": labels.get(src_node, src_node), "ref": src_node, "edge_id": mount["id"], "side": "bottom",
                   "mask": mk, "lumped_heat_in_w": q_mount, "coupling": "heat_flow", "contact_area_m2": a_c, "rect": r,
                   "lumped_spreading_k_w": mount["calc"].get("R_spreading_k_w")}]
    uniform_named = []
    for e in steady["edges"]:
        if node in (e["a"], e["b"]) and e["id"].startswith("conn:") and e["conductance_w_k"] > 0:
            other = e["b"] if e["a"] == node else e["a"]
            loads.append(fv2d.Load(e["label"], np.full((ny, nx), e["conductance_w_k"] / area), T[other]))
            uniform_named.append(e["label"])
    pp = fv2d.PlateProblem(lx=lx, ly=ly, nx=nx, ny=ny, thickness=t, conductivity=kfn, loads=loads,
                           source_w_m2=q_mount * mk / a_c,
                           edges={s: fv2d.EdgeBC("adiabatic") for s in "wesn"}, k_temperature_dependent=kdep)
    assumptions = [
        "Two-dimensional in-plane conduction in the base plate (cell-centred finite volume, second order); "
        f"temperature uniform through the {t * 1e3:.2f} mm base.",
        f"Conductivity: {_k_desc(m, k_override, kdep)}.",
        f"Fin side: the lumped fin-array conductance η_o·h·A_t = {conv['conductance_w_k']:.4g} W/K spread "
        "uniformly over the base; individual fins are not resolved.",
        "Mount: the lumped mounting heat flow imposed uniformly over the actual contact footprint. The resolved "
        "in-plane spreading is compared with the lumped spreading resistance (Lee et al. 1995); the 2D model "
        "omits through-thickness spreading, so the two differ when the base is thick relative to the contact.",
        "One-way coupling: the resolved spreading is not fed back into the lumped network.",
    ]
    if uniform_named:
        assumptions.append("Connections without a defined location are spread uniformly: " + "; ".join(uniform_named) + ".")
    return _finish(pp, footprints, node, hs.name, T, (AXES[a1], AXES[a2]), (slo[a1], slo[a2]), assumptions)


# ------------------------------------------------------------------------------------------
def _coarse(pp: fv2d.PlateProblem) -> fv2d.PlateProblem:
    return fv2d.PlateProblem(
        lx=pp.lx, ly=pp.ly, nx=pp.nx // 2, ny=pp.ny // 2, thickness=pp.thickness, conductivity=pp.conductivity,
        loads=[fv2d.Load(ld.name, fv2d.coarsen(ld.g), ld.temperature_k) for ld in pp.loads],
        source_w_m2=fv2d.coarsen(pp.source_w_m2) if pp.source_w_m2 is not None else None,
        edges=pp.edges, k_temperature_dependent=pp.k_temperature_dependent)


def _finish(pp, footprints, node, name, T, axes, origin, assumptions):
    try:
        sol = fv2d.solve_plate(pp, initial_k=T[node])
    except ValueError as exc:
        raise SpatialError(f"{name}: {exc}") from exc
    warnings: list[str] = []
    notes: list[str] = []
    if not sol.converged:
        warnings.append("The conductivity iteration did not converge; the field is not valid.")
    cs = fv2d.solve_plate(_coarse(pp), initial_k=T[node])
    d = float(np.max(np.abs(fv2d.coarsen(sol.T) - cs.T)))
    grid = {"coarse_cells": [pp.nx // 2, pp.ny // 2], "max_difference_k": d, "estimated_error_k": d / 3}
    if d / 3 > 0.5:
        warnings.append(f"Estimated discretisation error {d / 3:.2f} K: increase the number of cells.")
    t = pp.thickness
    span = max(pp.lx, pp.ly)
    if t / span > 0.1:
        warnings.append(f"Thickness is {100 * t / span:.0f} % of the plate span: through-thickness gradients may be "
                        "significant and the thin-plate assumption is questionable.")
    cell_area = pp.lx * pp.ly / (pp.nx * pp.ny)
    load_heat = [float(np.sum(ld.g * cell_area * (sol.T - ld.temperature_k))) for ld in pp.loads]  # >0 = out
    mean = float(sol.T.mean())
    lumped = T[node]
    out_fp = []
    for f in footprints:
        mk = f["mask"]
        fmean = float((sol.T * mk).sum() / mk.sum())
        q = f["lumped_heat_in_w"] if f["coupling"] == "heat_flow" else -load_heat[f["load"]]
        r_sp = (fmean - mean) / q if abs(q) > 1e-6 else None
        x0, x1, y0, y1 = f["rect"]
        if f["coupling"] == "temperature" and abs(f["lumped_heat_in_w"]) > 1e-3:
            rel = (q - f["lumped_heat_in_w"]) / abs(f["lumped_heat_in_w"])
            if abs(rel) > 0.1:
                notes.append(f"{abs(q):.2f} W leaves through the {f['name']} footprint in the spatial model vs "
                             f"{abs(f['lumped_heat_in_w']):.2f} W in the lumped model ({100 * rel:+.0f} %): the "
                             "local temperature over the footprint differs from the lumped value.")
        out_fp.append({
            "name": f["name"], "ref": f["ref"], "side": f["side"], "contact_area_m2": f["contact_area_m2"],
            "coupling": f["coupling"], "heat_in_w": q, "lumped_heat_in_w": f["lumped_heat_in_w"],
            "mean_temperature_k": fmean, "max_temperature_k": float(sol.T[mk > 0].max()),
            "rise_above_plate_mean_k": fmean - mean, "spreading_resistance_k_w": r_sp,
            "lumped_spreading_k_w": f.get("lumped_spreading_k_w"),
            "rect_m": [origin[0] + x0, origin[1] + y0, origin[0] + x1, origin[1] + y1],
        })
        if q > 1e-6 and fmean - lumped > 1.0 and f.get("lumped_spreading_k_w") is None:
            notes.append(f"Under {f['name']} the plate averages {fmean - lumped:.1f} K above the lumped {name} "
                         f"temperature: the lumped network treats {name} as isothermal and omits a spreading "
                         f"resistance of about {r_sp:.2f} K/W on this path. With it, part of the {q:.2f} W would "
                         f"take other paths, so {f['name']} is between 0 and {fmean - lumped:.1f} K hotter than "
                         f"the lumped result. To quantify, add {r_sp:.2f} K/W in series with the connection and "
                         "re-run the steady solve.")
    if abs(mean - lumped) > max(0.5, 0.05 * float(sol.T.max() - sol.T.min())):
        notes.append(f"The plate mean ({mean - C0:.1f} °C) differs from the lumped {name} temperature "
                     f"({lumped - C0:.1f} °C) by {mean - lumped:+.1f} K: surface exchange is not uniform over the "
                     "plate, which a single lumped node cannot represent.")
    j = int(np.argmax(sol.T))
    iy, ix = divmod(j, pp.nx)
    src = pp.source_w_m2 if pp.source_w_m2 is not None else np.zeros_like(sol.T)
    heat_in = (float(np.clip(src, 0, None).sum() * cell_area) + sum(max(0.0, -q) for q in load_heat)
               + sum(max(0.0, -v) for v in sol.edge_heat_w.values()))
    return {
        "type": "spatial",
        "status": "converged" if sol.converged else "failed",
        "target": node, "name": name,
        "method": "Cell-centred finite volume, 5-point stencil, harmonic-mean face conductivity; sparse direct "
                  "solve (SciPy SuperLU); Picard iteration for k(T)",
        "plane_axes": list(axes), "origin_m": [float(origin[0]), float(origin[1])],
        "size_m": [pp.lx, pp.ly], "thickness_m": t, "cells": [pp.nx, pp.ny],
        "x_m": sol.x.tolist(), "y_m": sol.y.tolist(), "temperature_k": sol.T.tolist(),
        "stats": {
            "min_k": float(sol.T.min()), "max_k": float(sol.T.max()), "mean_k": mean,
            "hotspot_m": [float(origin[0] + sol.x[ix]), float(origin[1] + sol.y[iy])],
            "lumped_temperature_k": lumped, "mean_minus_lumped_k": mean - lumped,
            "energy_balance_error": sol.energy_balance_error, "iterations": sol.iterations,
            "heat_in_w": heat_in,
        },
        "exchanges": [{"name": ld.name, "heat_out_w": q} for ld, q in zip(pp.loads, load_heat)]
                     + [{"name": f"{EDGE_NAME[s]} edge", "heat_out_w": v} for s, v in sol.edge_heat_w.items()]
                     + [{"name": f"Footprint: {f['name']}", "heat_out_w": -f["lumped_heat_in_w"]}
                        for f in footprints if f["coupling"] == "heat_flow"],
        "footprints": out_fp,
        "grid_convergence": grid,
        "assumptions": assumptions, "warnings": warnings, "notes": notes,
    }
