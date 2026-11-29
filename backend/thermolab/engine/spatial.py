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
from . import fv2d, outline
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


PLATE_RATIO = 0.1   # thickness / smaller in-plane side up to which the 2D thin-plate model is the default
PLATE_LIMIT = 0.25  # beyond this the plate model is not offered at all


def spatial_targets(project: Project) -> list[dict]:
    """Parts that can be modelled: components (2D plate when thin, 3D block otherwise) and heat-sink bases.
    `models` lists the admissible models, `model` the default."""
    out = []
    for c in project.components:
        t = c.size_m.z
        span = min(c.size_m.x, c.size_m.y)
        ratio = t / span if span > 0 else float("inf")
        if c.cutouts:  # only the plate model represents cut-outs (with a thickness warning when thick)
            models, default = ["plate"], "plate"
        else:
            models = (["plate"] if ratio <= PLATE_LIMIT else []) + ["block"]
            default = "plate" if ratio <= PLATE_RATIO else "block"
        out.append({"ref": f"component:{c.id}", "name": c.name, "kind": "component", "thickness_m": t,
                    "model": default, "models": models, "cutouts": len(c.cutouts)})
    for h in project.heat_sinks:
        out.append({"ref": f"heatsink:{h.id}", "name": h.name, "kind": "heatsink", "thickness_m": h.base_thickness_m,
                    "model": "plate", "models": ["plate"]})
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
                     k_inplane_w_mk: float | None = None, model: str = "auto", heat_input: str | None = None,
                     layers: list[dict] | None = None, heat_area_fraction: float = 1.0,
                     max_cells: int | None = None) -> dict:
    if steady.get("status") != "converged":
        raise SpatialError("the spatial sub-model needs a converged steady-state solution")
    if k_inplane_w_mk is not None and not k_inplane_w_mk > 0:
        raise SpatialError("in-plane conductivity must be positive")
    T = {n["id"]: n["temperature_k"] for n in steady["nodes"]}
    labels = {n["id"]: n["label"] for n in steady["nodes"]}
    tg = next((t for t in spatial_targets(project) if t["ref"] == target), None)
    if tg is None:
        raise SpatialError(f"unknown spatial target '{target}'")
    model = tg["model"] if model == "auto" else model
    if model not in tg["models"]:
        raise SpatialError(f"{tg['name']}: the {model} model does not apply"
                           + (" (thickness more than 25 % of its smaller in-plane side)" if model == "plate" else ""))
    if model == "block":
        from .spatial3d import Spatial3DError, block_analysis
        try:
            return block_analysis(project, steady, target.partition(":")[2], cells_long, k_inplane_w_mk, heat_input,
                                  layers, heat_area_fraction, max_cells)
        except Spatial3DError as exc:
            raise SpatialError(str(exc)) from exc
    if layers or heat_area_fraction < 1:
        raise SpatialError("internal layers and a heated patch apply to the 3D block model")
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
    pp, footprints, node, name, origin, assumptions = _component_problem(project, steady, T, labels, cid, cells_long,
                                                                         k_override)
    return _finish(pp, footprints, node, name, T, ("x", "y"), origin, assumptions)


def _component_problem(project, steady, T, labels, cid, cells_long, k_override, power_w=None, solid=None):
    """Plate problem of a board / plate from a lumped state (`steady`-shaped: edges with conductance, heat flow and
    calc; `T` node temperatures). `power_w` overrides the part's own power (transient schedules); `solid` reuses a
    precomputed solid-fraction field."""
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
    cell_area = lx * ly / (nx * ny)
    solid = outline.solid_fraction(P, nx, ny) if solid is None else solid
    act = solid >= 0.5  # cells at least half solid carry the plate; the rest are cut out
    actf = act.astype(float)
    area = float(act.sum() * cell_area)  # plate area on the grid
    if P.cutouts and not act.any():
        raise SpatialError(f"{P.name}: the cut-outs leave no solid cell on this grid; use more cells")

    # footprints of parts touching the plate's top / bottom face (local plate coordinates)
    touching: dict[str, tuple[np.ndarray, float, str, tuple]] = {}
    cover = {"top": np.zeros((ny, nx)), "bottom": np.zeros((ny, nx))}

    def add_touch(ref, side, x0, x1, y0, y1):
        r = _clip_rect(x0 - lo[0], x1 - lo[0], y0 - lo[1], y1 - lo[1], lx, ly)
        if r[1] <= r[0] or r[3] <= r[2]:
            return
        mk = fv2d.rect_mask(lx, ly, nx, ny, *r) * actf
        if mk.sum() <= 0:
            return  # entirely over a cut-out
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
    hole_h, T_hole = 0.0, None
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
            T_air = T_hole = T[other]
            for f in e["calc"].get("faces", []):
                h = f.get("h_w_m2k") or 0.0
                exposed = f.get("exposed_area_m2") or 0.0
                if h <= 0 or exposed <= 0:
                    continue
                face = f["face"]
                if face in ("top", "bottom"):
                    free = np.clip(1.0 - cover[face], 0.0, 1.0) * actf
                    if free.sum() * cell_area < 1e-12:
                        free = actf
                    g = h * free * (exposed / (free.sum() * cell_area))  # rescaled to the lumped exposed area
                    loads.append(fv2d.Load(f"Convection, {face} face", g, T_air))
                elif face == "cutouts":
                    fx, fy = fv2d.wall_faces(act)
                    wall = (fx * ly / ny + fy * lx / nx) * t  # staircase wall area on this grid
                    if wall > 0:
                        hole_h = h * exposed / wall  # rescaled to the lumped hole-wall area
                else:
                    sl = {"left": act[:, 0], "right": act[:, -1], "front": act[0, :], "back": act[-1, :]}[face]
                    face_area = float(sl.sum()) * (ly / ny if face in ("left", "right") else lx / nx) * t
                    if face_area > 0:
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
            loads.append(fv2d.Load(e["label"], actf * G / area, T[other]))
            uniform_named.append(e["label"])
    power = P.power_w if power_w is None else power_w
    src = actf * power / area
    for f in footprints:
        if f["coupling"] == "heat_flow":
            src = src + f["lumped_heat_in_w"] * f["mask"] / (f["mask"].sum() * cell_area)
    for s in "wesn":
        bcs.setdefault(s, fv2d.EdgeBC("adiabatic"))
    pp = fv2d.PlateProblem(lx=lx, ly=ly, nx=nx, ny=ny, thickness=t, conductivity=kfn, loads=loads,
                           source_w_m2=src, edges=bcs, k_temperature_dependent=kdep,
                           active=act if P.cutouts else None, hole_h_w_m2k=hole_h, hole_temperature_k=T_hole,
                           solid_fraction=solid if P.cutouts else None)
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
    if P.cutouts:
        assumptions.append(
            f"{len(P.cutouts)} cut-out(s) through the plate: grid cells at least half cut out are removed (a staircase "
            "outline on the grid). Hole and notch walls convect to the internal air with the lumped h of the "
            "cut-out walls, rescaled so the wall conductance equals the lumped value; footprints and loads act only "
            "on remaining material.")
    if uniform_named:
        assumptions.append("Connections without a defined location are spread uniformly over the plate: "
                           + "; ".join(uniform_named) + ".")
    return pp, footprints, node, P.name, (lo[0], lo[1]), assumptions


# ------------------------------------------------------------------------------------------
def _sink_plate(project, steady, T, labels, hid, cells_long, k_override):
    pp, footprints, node, name, axes, origin, assumptions = _sink_problem(project, steady, T, labels, hid, cells_long,
                                                                          k_override)
    return _finish(pp, footprints, node, name, T, axes, origin, assumptions)


def _sink_problem(project, steady, T, labels, hid, cells_long, k_override):
    """Plate problem of a heat-sink base from a lumped state (`steady`-shaped edges with conductance, heat flow and
    calc; `T` node temperatures). The first load is always the fin-array convection (the transient model distributes
    the fins' heat capacity in proportion to it)."""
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
    return pp, footprints, node, hs.name, (AXES[a1], AXES[a2]), (slo[a1], slo[a2]), assumptions


# ------------------------------------------------------------------------------------------
def _coarse(pp: fv2d.PlateProblem) -> fv2d.PlateProblem:
    if pp.active is None:
        return fv2d.PlateProblem(
            lx=pp.lx, ly=pp.ly, nx=pp.nx // 2, ny=pp.ny // 2, thickness=pp.thickness, conductivity=pp.conductivity,
            loads=[fv2d.Load(ld.name, fv2d.coarsen(ld.g), ld.temperature_k) for ld in pp.loads],
            source_w_m2=fv2d.coarsen(pp.source_w_m2) if pp.source_w_m2 is not None else None,
            edges=pp.edges, k_temperature_dependent=pp.k_temperature_dependent)
    # cut-outs: the coarse outline is re-derived from the solid fraction; every exchange keeps its fine-grid total
    af = pp.active.astype(float)
    solid_c = fv2d.coarsen(pp.solid_fraction)
    act_c = solid_c >= 0.5
    if not act_c.any():
        act_c = solid_c >= solid_c.max()
    acf = act_c.astype(float)

    def keep_total(fine):
        c = fv2d.coarsen(fine * af) * acf
        tf, tc = float((fine * af).sum()), float(c.sum()) * 4
        return c * (tf / tc) if tc > 0 else c

    fx, fy = fv2d.wall_faces(pp.active)
    cx, cy = fv2d.wall_faces(act_c)
    dx, dy = pp.lx / pp.nx, pp.ly / pp.ny
    wf, wc = fx * dy + fy * dx, cx * 2 * dy + cy * 2 * dx
    edges = {}
    for side, bc in pp.edges.items():
        if bc.kind == "convection":
            sl = {"w": (slice(None), 0), "e": (slice(None), -1), "s": (0, slice(None)), "n": (-1, slice(None))}[side]
            nf, nc = pp.active[sl].sum(), act_c[sl].sum() * 2
            edges[side] = fv2d.EdgeBC("convection", bc.temperature_k, bc.h_w_m2k * nf / nc if nc else 0.0)
        else:
            edges[side] = bc
    return fv2d.PlateProblem(
        lx=pp.lx, ly=pp.ly, nx=pp.nx // 2, ny=pp.ny // 2, thickness=pp.thickness, conductivity=pp.conductivity,
        loads=[fv2d.Load(ld.name, keep_total(ld.g), ld.temperature_k) for ld in pp.loads],
        source_w_m2=keep_total(pp.source_w_m2) if pp.source_w_m2 is not None else None,
        edges=edges, k_temperature_dependent=pp.k_temperature_dependent, active=act_c,
        hole_h_w_m2k=pp.hole_h_w_m2k * (wf / wc) if wc else 0.0, hole_temperature_k=pp.hole_temperature_k,
        solid_fraction=solid_c)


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
    diff = np.abs(fv2d.coarsen(sol.T) - cs.T)
    d = float(np.nanmax(diff)) if np.isfinite(diff).any() else 0.0
    grid = {"coarse_cells": [pp.nx // 2, pp.ny // 2], "max_difference_k": d, "estimated_error_k": d / 3}
    if d / 3 > 0.5:
        warnings.append(f"Estimated discretisation error {d / 3:.2f} K: increase the number of cells.")
    t = pp.thickness
    span = max(pp.lx, pp.ly)
    if t / span > 0.1:
        warnings.append(f"Thickness is {100 * t / span:.0f} % of the plate span: through-thickness gradients may be "
                        "significant and the thin-plate assumption is questionable.")
    cell_area = pp.lx * pp.ly / (pp.nx * pp.ny)
    load_heat = [float(np.nansum(ld.g * cell_area * (sol.T - ld.temperature_k))) for ld in pp.loads]  # >0 = out
    Tf = np.nan_to_num(sol.T, nan=0.0)
    mean = float(np.nanmean(sol.T))
    lumped = T[node]
    out_fp = []
    for f in footprints:
        mk = f["mask"]
        fmean = float((Tf * mk).sum() / mk.sum())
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
            "mean_temperature_k": fmean, "max_temperature_k": float(np.nanmax(sol.T[mk > 0])),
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
    if abs(mean - lumped) > max(0.5, 0.05 * float(np.nanmax(sol.T) - np.nanmin(sol.T))):
        notes.append(f"The plate mean ({mean - C0:.1f} °C) differs from the lumped {name} temperature "
                     f"({lumped - C0:.1f} °C) by {mean - lumped:+.1f} K: surface exchange is not uniform over the "
                     "plate, which a single lumped node cannot represent.")
    j = int(np.nanargmax(sol.T))
    iy, ix = divmod(j, pp.nx)
    src = pp.source_w_m2 if pp.source_w_m2 is not None else np.zeros_like(sol.T)
    act = np.isfinite(sol.T)
    heat_in = (float(np.clip(src * act, 0, None).sum() * cell_area) + sum(max(0.0, -q) for q in load_heat)
               + sum(max(0.0, -v) for v in sol.edge_heat_w.values()) + max(0.0, -sol.hole_heat_w))
    return {
        "type": "spatial", "model": "plate",
        "status": "converged" if sol.converged else "failed",
        "target": node, "name": name,
        "method": "Cell-centred finite volume, 5-point stencil, harmonic-mean face conductivity; sparse direct "
                  "solve (SciPy SuperLU); Picard iteration for k(T)",
        "plane_axes": list(axes), "origin_m": [float(origin[0]), float(origin[1])],
        "size_m": [pp.lx, pp.ly], "thickness_m": t, "cells": [pp.nx, pp.ny],
        "x_m": sol.x.tolist(), "y_m": sol.y.tolist(),
        "temperature_k": [[None if np.isnan(v) else float(v) for v in row] for row in sol.T] if not act.all()
                         else sol.T.tolist(),
        "removed_cells": int((~act).sum()),
        "stats": {
            "min_k": float(np.nanmin(sol.T)), "max_k": float(np.nanmax(sol.T)), "mean_k": mean,
            "hotspot_m": [float(origin[0] + sol.x[ix]), float(origin[1] + sol.y[iy])],
            "lumped_temperature_k": lumped, "mean_minus_lumped_k": mean - lumped,
            "energy_balance_error": sol.energy_balance_error, "iterations": sol.iterations,
            "heat_in_w": heat_in,
        },
        "exchanges": [{"name": ld.name, "heat_out_w": q} for ld, q in zip(pp.loads, load_heat)]
                     + [{"name": f"{EDGE_NAME[s]} edge", "heat_out_w": v} for s, v in sol.edge_heat_w.items()]
                     + ([{"name": "Cut-out walls", "heat_out_w": sol.hole_heat_w}] if pp.hole_h_w_m2k > 0 else [])
                     + [{"name": f"Footprint: {f['name']}", "heat_out_w": -f["lumped_heat_in_w"]}
                        for f in footprints if f["coupling"] == "heat_flow"],
        "footprints": out_fp,
        "grid_convergence": grid,
        "assumptions": assumptions, "warnings": warnings, "notes": notes,
    }


# ------------------------------------------------------------------------------------------
def coupled_spatial_analysis(project: Project, steady: dict, target: str, cells_long: int = 100,
                             k_inplane_w_mk: float | None = None, tol: float = 0.01, max_iter: int = 12) -> dict:
    """Two-way coupling: the resolved spreading resistance under each part that feeds heat into the
    plate is added in series with that part's lumped connection; network and field are re-solved until
    the footprint heat flows change by less than `tol` (relative). The stored steady run is not changed:
    the corrected network temperatures are reported inside the spatial result."""
    from .runner import run_steady  # local import: runner imports nothing from here, avoid a cycle at load

    if not target.startswith("component:"):
        raise SpatialError("two-way coupling applies to boards and plates; a heat-sink base already carries a "
                           "spreading resistance (Lee et al. 1995) in the network")
    tg = next((t for t in spatial_targets(project) if t["ref"] == target), None)
    if tg is None or "plate" not in tg["models"]:
        raise SpatialError("two-way coupling is available for board and plate (2D) models only")
    base = steady
    field = spatial_analysis(project, steady, target, cells_long, k_inplane_w_mk, "plate")
    extra: dict[str, float] = {}
    history = []
    converged = False
    cur = steady
    prev_q: dict[str, float] = {}
    for it in range(1, max_iter + 1):
        fps = {f["ref"]: f for f in field["footprints"] if f["coupling"] == "heat_flow"}
        edge_of = _footprint_edges(cur, target, fps)
        q = {e: fps[r]["heat_in_w"] for r, e in edge_of.items()}
        change = max((abs(q[e] - prev_q[e]) / max(abs(q[e]), 1e-9) for e in q if e in prev_q), default=None)
        history.append({"iteration": it, "heat_w": dict(q), "added_resistance_k_w": dict(extra),
                        "max_relative_change": change})
        if change is not None and change < tol:
            converged = True
            break
        if not edge_of:
            converged = True  # nothing flows into the plate through a footprint: one-way is already exact
            break
        prev_q = q
        new = {}
        for r, e in edge_of.items():
            rsp = fps[r]["spreading_resistance_k_w"]
            if rsp is not None and rsp > 0:
                new[e] = rsp
        extra = new
        cur = run_steady(project, extra)
        if cur["status"] != "converged":
            raise SpatialError("the network did not converge with the coupled spreading resistances")
        field = spatial_analysis(project, cur, target, cells_long, k_inplane_w_mk, "plate")

    def temps(res):
        return {c["id"]: c for c in res["components"]}

    b, c = temps(base), temps(cur)
    changes = []
    for cid, cc in c.items():
        bb = b[cid]
        tb = bb["junction_temperature_k"] or bb["case_temperature_k"]
        tc = cc["junction_temperature_k"] or cc["case_temperature_k"]
        changes.append({"id": cid, "name": cc["name"], "basis": "junction" if cc["junction_temperature_k"] else "case",
                        "lumped_k": tb, "coupled_k": tc, "delta_k": tc - tb,
                        "limit_k": cc["limit_k"], "status": cc["status"], "lumped_status": bb["status"]})
    changes.sort(key=lambda x: -abs(x["delta_k"]))
    edges = []
    by_id = {e["id"]: e for e in cur["edges"]}
    base_edges = {e["id"]: e for e in base["edges"]}
    for e, R in extra.items():
        edges.append({"edge_id": e, "label": by_id[e]["label"], "added_resistance_k_w": R,
                      "lumped_resistance_k_w": base_edges[e]["resistance_k_w"],
                      "coupled_resistance_k_w": by_id[e]["resistance_k_w"],
                      "lumped_heat_w": abs(base_edges[e]["heat_flow_w"]), "coupled_heat_w": abs(by_id[e]["heat_flow_w"])})
    field["coupling"] = {
        "mode": "two_way", "converged": converged, "iterations": len(history), "tolerance": tol,
        "history": history, "edges": edges, "components": changes,
        "summary": {"energy_balance_error": cur["summary"]["energy_balance_error"],
                    "air_temperature_k": cur["summary"]["air_temperature_k"],
                    "lumped_air_temperature_k": base["summary"]["air_temperature_k"]},
    }
    if not converged:
        field["warnings"].append(f"Two-way coupling did not converge in {max_iter} iterations; the corrected "
                                 "temperatures are not reliable.")
    # the field's notes about "between 0 and X K hotter" refer to one-way coupling: replace them
    field["notes"] = [n for n in field["notes"] if "is between 0 and" not in n]
    field["assumptions"] = [a for a in field["assumptions"] if not a.startswith("One-way coupling")] + [
        "Two-way coupling: the resolved spreading resistance (footprint mean minus plate mean, over the footprint "
        "heat) is added in series with each feeding connection and the network is re-solved, iterated until the "
        f"footprint heat flows change by less than {100 * tol:g} %. The stored steady run is unchanged; corrected "
        "temperatures are reported here."]
    return field


def _footprint_edges(steady: dict, target: str, fps: dict) -> dict[str, str]:
    """Network edge carrying each footprint's heat (the user connection between that part and the plate)."""
    out = {}
    for e in steady["edges"]:
        for ref in fps:
            if {e["a"], e["b"]} == {ref, target} and e["id"].startswith("conn:"):
                out[ref] = e["id"]
    return out
