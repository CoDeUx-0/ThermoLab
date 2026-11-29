"""3D sub-model of one component block (engine.fv3d), driven by a converged lumped steady solution.

For parts too thick for the thin-plate model (thickness > 10 % of the smaller in-plane side), or
whose lumped Biot number is high, the temperature varies through the part as well as across it.
Boundary conditions follow the same rules as the 2D plate sub-model (engine.spatial), on all six
faces:

  * touching parts and enclosure walls, over their actual contact region on the touching face:
    a part feeding heat in imposes its lumped heat flow; a part taking heat out is held at its lumped
    temperature through the lumped connection conductance;
  * convection: the lumped per-face h to the lumped air temperature, on exposed area only;
  * connections without a geometric location: spread uniformly over the whole surface (assumption);
  * own heat generation: a user choice: uniform volumetric source, or entering through one face (the
    case reference surface) over the whole face or a centred patch, or generated in a heated internal
    layer (die);
  * optional internal layers stacked from the chosen face inward (e.g. tab, die attach, die), each with
    its own thickness and conductivity; the remainder is the component material. On the uniform grid a
    cell holding several layers gets their series average across the layers and parallel average along
    them, so the through-stack resistance of every cell is exact.

Cut-outs (through z, engine.outline): the part's plan outline is rasterised exactly as for the 2D plate (a
cell column is solid when at least half of it is, 6 x 6 sub-samples) and extruded through every z layer;
removed cells leave the system (fv3d active mask). Hole and notch walls convect to the lumped air with the
lumped h of the `cutouts` face, rescaled so the staircase wall conductance equals the lumped value (as the
plate model). Contacts, convection, heat input patches, heated layers and the volumetric source act only on
remaining material; every exchange keeps its lumped total, and the heat capacity is that of the remaining
cells.

Reported per footprint: mean and maximum of the face cell layer under it, and its rise over the block
mean. Output is the 3D field plus planar slices (top and bottom cell layers, mid-height layer, and
vertical sections through the hot spot) for display.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from ..model import Project
from . import fv2d, fv3d, outline
from .enclosure import _box, cavity_size, resolve_materials, sink_box

TOL = 1e-7
MAX_CELLS_3D = 150_000
MAX_STACK_CELLS = 96  # cells across a layer stack (CG slows with very flat cells)
FACE_OF = {"left": "xmin", "right": "xmax", "front": "ymin", "back": "ymax", "bottom": "zmin", "top": "zmax"}
WALL_OF = {"left": ("xmin", 0, 0), "right": ("xmax", 0, 1), "front": ("ymin", 1, 0), "back": ("ymax", 1, 1),
           "bottom": ("zmin", 2, 0), "top": ("zmax", 2, 1)}  # wall face -> (block face, axis, at cavity max?)
C0 = 273.15


class Spatial3DError(ValueError):
    pass


def _grid3(l: tuple[float, float, float], cells_long: int, stack_axis: int | None = None,
           t_resolve: float | None = None, budget: int = MAX_CELLS_3D) -> tuple[int, int, int]:
    """Even cell counts with near-cubic cells, the longest side getting `cells_long`, within MAX_CELLS_3D.
    With internal layers, the stack axis is refined so the thinnest layer that matters (`t_resolve`) spans
    at least 4 cells (up to MAX_STACK_CELLS); the in-plane axes give up cells to stay within budget."""
    lmax = max(l)
    r = [x / lmax for x in l]
    n = max(8, int(cells_long))
    # largest even n_long such that the block fits the cell budget, with at least 4 cells on each axis
    while True:
        dims = [max(4, round(n * ri)) for ri in r]
        dims = [d + d % 2 for d in dims]
        if dims[0] * dims[1] * dims[2] <= budget or n <= 8:
            break
        n -= 2
    if dims[0] * dims[1] * dims[2] > budget:
        raise Spatial3DError(f"the block is too elongated for a budget of {budget:,} cells")
    if stack_axis is not None and t_resolve:
        need = min(MAX_STACK_CELLS, int(np.ceil(4 * l[stack_axis] / t_resolve)))
        need += need % 2
        if need > dims[stack_axis]:
            dims[stack_axis] = need
            others = [a for a in range(3) if a != stack_axis]
            f = min(1.0, (budget / (dims[0] * dims[1] * dims[2])) ** 0.5)
            for a in others:
                d = max(8, int(dims[a] * f))
                dims[a] = d + d % 2
            while dims[0] * dims[1] * dims[2] > budget and dims[stack_axis] > 8:
                dims[stack_axis] -= 2
    return dims[0], dims[1], dims[2]


def _face_rect(face: str, lo, hi, olo, ohi):
    """Overlap of another box with a block face, in that face's 2D coordinates (local, from the block corner)."""
    ax = "xyz".index(face[0])
    a1, a2 = [k for k in range(3) if k != ax]
    r = []
    for k in (a1, a2):
        x0, x1 = max(lo[k], olo[k]) - lo[k], min(hi[k], ohi[k]) - lo[k]
        if x1 <= x0 + TOL:
            return None
        r += [x0, x1]
    return tuple(r), (a1, a2)


def _touches(face: str, lo, hi, olo, ohi) -> bool:
    ax = "xyz".index(face[0])
    return abs((lo[ax] if face.endswith("min") else hi[ax]) - (ohi[ax] if face.endswith("min") else olo[ax])) < TOL


HEAT_INPUTS = ("volume",) + tuple(FACE_OF)  # "volume" or a component face name (left, right, ..., top, bottom)
WALL_GAP_MAX = 0.005  # a connection to a wall is localised on the facing component face within this gap (m)


def _patch(la: float, lb: float, frac: float) -> tuple[float, float, float, float]:
    """Centred patch with the face's aspect ratio covering `frac` of its area, in face coordinates."""
    r = frac ** 0.5
    return (la * (1 - r) / 2, la * (1 + r) / 2, lb * (1 - r) / 2, lb * (1 + r) / 2)


def _layer_fractions(layers: list[dict], length: float, n: int) -> np.ndarray:
    """(n, len(layers) + 1): fraction of each cell (counted from the stack face) in each layer; last column
    is the remaining component material."""
    d = length / n
    e0 = np.arange(n) * d
    out = np.zeros((n, len(layers) + 1))
    z = 0.0
    for i, ly in enumerate(layers):
        z1 = z + ly["thickness_m"]
        out[:, i] = np.clip(np.minimum(e0 + d, z1) - np.maximum(e0, z), 0, None) / d
        z = z1
    out[:, -1] = np.clip(1.0 - out[:, :-1].sum(axis=1), 0.0, 1.0)
    return out


def _validate_layers(layers, face, L) -> None:
    if not layers:
        return
    if face is None:
        raise Spatial3DError("internal layers are stacked from a face: choose the face they start from")
    for ly in layers:
        if not (ly.get("thickness_m", 0) > 0 and ly.get("k_w_mk", 0) > 0):
            raise Spatial3DError(f"layer '{ly.get('name', '?')}': thickness and conductivity must be positive")
        rc = ly.get("rho_cp_j_m3k")
        if rc is not None and not (np.isfinite(rc) and rc > 0):
            raise Spatial3DError(f"layer '{ly.get('name', '?')}': volumetric heat capacity must be positive")
    if sum(bool(ly.get("heated")) for ly in layers) > 1:
        raise Spatial3DError("at most one layer can generate the heat (the die)")
    depth = L["xyz".index(face[0])]
    tot = sum(ly["thickness_m"] for ly in layers)
    if tot > depth * (1 + 1e-9):
        raise Spatial3DError(f"the layers add up to {tot * 1e3:.3g} mm, more than the part's {depth * 1e3:.3g} mm "
                             f"from the {face} face")


def block_setup(project: Project, cid: str, node_ids, cells_long: int = 60, k_override: float | None = None,
                heat_input: str | None = None, layers: list[dict] | None = None, heat_area_fraction: float = 1.0,
                max_cells: int | None = None, powered: bool | None = None) -> SimpleNamespace:
    """Geometry of the block sub-model of component `cid`, independent of the lumped state: validated heat
    input and layers, grid, conductivity, contact regions on each face. `node_ids`: the lumped node ids (the
    component must have one). `powered`: whether the part generates heat at any time (default: power_w > 0;
    transient runs also count a power schedule)."""
    from .spatial import _k_fn  # shared helper

    P = next((c for c in project.components if c.id == cid), None)
    if P is None:
        raise Spatial3DError(f"component '{cid}' not found")
    node = f"component:{cid}"
    if node not in node_ids:
        raise Spatial3DError(f"{P.name}: no lumped result for this component")
    if heat_input is not None and heat_input not in HEAT_INPUTS:
        raise Spatial3DError(f"heat input must be one of {', '.join(HEAT_INPUTS)}")
    powered = P.power_w > 0 if powered is None else powered
    if powered and heat_input is None:
        if P.junction_to_case_k_w is not None:
            raise Spatial3DError(
                f"{P.name} has a junction-to-case resistance, so its heat reaches the body at the case reference "
                "surface (e.g. an exposed pad, tab or lid), which is not part of the model. Choose the face where the "
                "heat enters, or 'volume' for a part that generates heat throughout its body.")
        heat_input = "volume"
    lo, hi = _box(P)
    L = (P.size_m.x, P.size_m.y, P.size_m.z)
    layers = [dict(ly) for ly in (layers or [])]
    if not 0 < heat_area_fraction <= 1:
        raise Spatial3DError("the heated area fraction must be in (0, 1]")
    stack_face = FACE_OF.get(heat_input) if heat_input else None
    _validate_layers(layers, stack_face, L)
    heated = next((i for i, ly in enumerate(layers) if ly.get("heated")), None)
    if heat_area_fraction < 1 and stack_face is None:
        raise Spatial3DError("a heated area fraction applies to heat entering through a face or a heated layer")
    t_res = None
    if layers:
        ax_s = "xyz".index(stack_face[0])
        # resolve the heated layer and every layer thicker than 5 % of the depth; thinner passive layers act
        # through their exact series resistance
        keep = [ly["thickness_m"] for i, ly in enumerate(layers) if i == heated or ly["thickness_m"] >= 0.05 * L[ax_s]]
        rest = L[ax_s] - sum(ly["thickness_m"] for ly in layers)
        if rest > 0.05 * L[ax_s]:
            keep.append(rest)
        t_res = min(keep) if keep else None
    budget = min(MAX_CELLS_3D, max_cells) if max_cells else MAX_CELLS_3D
    nx, ny, nz = _grid3(L, cells_long, "xyz".index(stack_face[0]) if layers else None, t_res, budget)
    m = resolve_materials(project)[P.material_id]
    kbase, kdep = _k_fn(m, k_override)

    # cut-outs: the plate outline mask (same rasterisation as the 2D plate), extruded through z
    solid = outline.solid_fraction(P, nx, ny) if P.cutouts else None
    act2 = solid >= 0.5 if solid is not None else None
    if act2 is not None:
        if not act2.any():
            raise Spatial3DError(f"{P.name}: the cut-outs leave no solid cell on this grid; use more cells")
        if fv2d._components(act2) > 1:
            raise Spatial3DError(f"{P.name}: the block falls apart into separate pieces on this grid; each piece "
                                 "needs its own model")

    def plan_active(nx_, ny_):
        """(ny_, nx_) solid cell columns: the fine grid's, or for the half grid re-derived from the solid fraction
        (as the plate's grid estimate). None without cut-outs."""
        if act2 is None:
            return None
        if (nx_, ny_) == (nx, ny):
            return act2
        sc = fv2d.coarsen(solid)
        a = sc >= 0.5
        return a if a.any() else sc >= sc.max()

    def active3(nx_, ny_, nz_):
        a = plan_active(nx_, ny_)
        return None if a is None else np.broadcast_to(a[None], (nz_, ny_, nx_)).copy()

    def stack_profile(n_ax, values, body):
        """Per-cell average of a layer property along the stack axis (cells counted from the block origin),
        shaped to broadcast over [z, y, x]: (series=False) volume average of `values` with `body` for the rest."""
        ax = "xyz".index(stack_face[0])
        F = _layer_fractions(layers, L[ax], n_ax)
        if stack_face.endswith("max"):
            F = F[::-1]
        shape = [1, 1, 1]
        shape[2 - ax] = n_ax  # arrays are [z, y, x]
        return ((F[:, :-1] * np.asarray(values, float)).sum(axis=1) + F[:, -1] * body).reshape(shape)

    def make_k(nx_, ny_, nz_):
        """Conductivity callable for a grid: isotropic without layers, (kx, ky, kz) with layers."""
        if not layers:
            return kbase
        ax = "xyz".index(stack_face[0])
        n_ax = (nx_, ny_, nz_)[ax]
        F = _layer_fractions(layers, L[ax], n_ax)
        if stack_face.endswith("max"):
            F = F[::-1]
        shape = [1, 1, 1]
        shape[2 - ax] = n_ax  # arrays are [z, y, x]
        kl = np.array([ly["k_w_mk"] for ly in layers])
        r_l = (F[:, :-1] / kl).sum(axis=1).reshape(shape)  # series part of the layers in each cell
        p_l = (F[:, :-1] * kl).sum(axis=1).reshape(shape)
        fb = F[:, -1].reshape(shape)

        def k(T):
            kb = kbase(T)
            kn = 1.0 / (r_l + fb / kb)
            kt = p_l + fb * kb
            return tuple(kn if a == ax else kt for a in range(3))
        return k

    def heated_source(nx_, ny_, nz_, power_w):
        """Volumetric source (W/m^3) of the heated layer, restricted to the patch."""
        ax = "xyz".index(stack_face[0])
        n3 = (nx_, ny_, nz_)
        F = _layer_fractions(layers, L[ax], n3[ax])[:, heated]
        if stack_face.endswith("max"):
            F = F[::-1]
        a1, a2 = [c for c in range(3) if c != ax]
        mk = fv2d.rect_mask(L[a1], L[a2], n3[a1], n3[a2], *_patch(L[a1], L[a2], heat_area_fraction))  # (n_a2, n_a1)
        w = np.zeros((nz_, ny_, nx_))
        idx = np.moveaxis(w, [2 - ax, 2 - a1, 2 - a2], [0, 1, 2])
        idx[:] = F[:, None, None] * mk.T[None, :, :]
        a3 = active3(nx_, ny_, nz_)
        if a3 is not None:
            w = w * a3  # the die is clipped by the cut-outs
            if not w.sum() > 0:
                raise Spatial3DError(f"{P.name}: the heated layer patch lies entirely over a cut-out")
        vcell = L[0] * L[1] * L[2] / (nx_ * ny_ * nz_)
        return power_w * w / (w.sum() * vcell)

    def rho_cp_cells(nx_, ny_, nz_):
        """Volumetric heat capacity per cell (J/m^3 K): the component material, and each layer's own value
        where given (otherwise the material's), volume-averaged over the layers a cell holds."""
        body = m.density_kg_m3 * m.specific_heat_j_kgk
        out = np.full((nz_, ny_, nx_), body)
        if layers:
            ax = "xyz".index(stack_face[0])
            vals = [ly.get("rho_cp_j_m3k") or body for ly in layers]
            out = out * 0 + stack_profile((nx_, ny_, nz_)[ax], vals, body)
        return out

    shell = fv3d.BlockProblem(lx=L[0], ly=L[1], lz=L[2], nx=nx, ny=ny, nz=nz, conductivity=lambda T: T)
    n_of = {"x": nx, "y": ny, "z": nz}
    l_of = {"x": L[0], "y": L[1], "z": L[2]}
    act3 = active3(nx, ny, nz)
    face_act = {f: (np.ones(fv3d.face_shape(shell, f)) if act3 is None else act3[fv3d._face_geom(shell, f)[0]].astype(float))
                for f in fv3d.FACES}  # solid face cells (1) on each face

    def face_mask(face, rect):
        """Fraction of each face cell inside `rect` (face coordinates), on remaining material only."""
        a1, a2 = [c for c in "xyz" if c != face[0]]
        return fv2d.rect_mask(l_of[a1], l_of[a2], n_of[a1], n_of[a2], *rect) * face_act[face]  # shape (n_a2, n_a1)

    def cell_area(face):
        a1, a2 = [c for c in "xyz" if c != face[0]]
        return l_of[a1] * l_of[a2] / (n_of[a1] * n_of[a2])

    # contacts: other components, sinks mounted on this part, enclosure walls the block sits against
    touching: dict[str, list[tuple[str, np.ndarray, float, tuple]]] = {}
    cover = {f: np.zeros(fv3d.face_shape(shell, f)) for f in fv3d.FACES}

    def add(ref, face, rect):
        mk = face_mask(face, rect)
        a = float(mk.sum() * cell_area(face))
        if a > 0:
            touching.setdefault(ref, []).append((face, mk, a, rect))
            cover[face] += mk

    for c in project.components:
        if c.id == cid:
            continue
        olo, ohi = _box(c)
        for f in fv3d.FACES:
            if _touches(f, lo, hi, olo, ohi):
                fr = _face_rect(f, lo, hi, olo, ohi)
                if fr:
                    add(f"component:{c.id}", f, fr[0])
    cav = cavity_size(project)
    sink_face: dict[str, str] = {}
    for hs in project.heat_sinks:
        if hs.mount == node:
            slo, shi = sink_box(hs, project, cav)
            # the face the base sits on: smallest non-negative gap along a face normal, with in-plane overlap
            best = None
            for f in fv3d.FACES:
                ax = "xyz".index(f[0])
                gap = (lo[ax] - shi[ax]) if f.endswith("min") else (slo[ax] - hi[ax])
                if gap > -TOL and _face_rect(f, lo, hi, slo, shi) and (best is None or gap < best[1]):
                    best = (f, gap)
            f = best[0] if best and best[1] <= 0.01 else "zmax"
            fr = _face_rect(f, lo, hi, slo, shi)
            if fr:
                add(f"heatsink:{hs.id}", f, fr[0])
                sink_face[f"heatsink:{hs.id}"] = (f, "found from the geometry" if best and best[0] == f else "from the mount definition")
    wall_gap: dict[str, float] = {}
    for wall, (f, ax, at_max) in WALL_OF.items():
        gap = (cav[ax] - hi[ax]) if at_max else lo[ax]
        if -TOL < gap <= WALL_GAP_MAX:  # touching, or facing it across a small gap (e.g. a gap pad)
            a1, a2 = [k for k in range(3) if k != ax]
            add(f"wall:{wall}:in", f, (0.0, L[a1], 0.0, L[a2]))
            wall_gap[f"wall:{wall}:in"] = max(gap, 0.0)

    return SimpleNamespace(
        P=P, cid=cid, node=node, lo=lo, hi=hi, L=L, layers=layers, stack_face=stack_face, heated=heated,
        heat_input=heat_input, powered=powered, heat_area_fraction=heat_area_fraction, t_res=t_res, budget=budget,
        nx=nx, ny=ny, nz=nz, material=m, k_override=k_override, kdep=kdep, make_k=make_k,
        heated_source=heated_source, rho_cp_cells=rho_cp_cells, face_mask=face_mask, cell_area=cell_area,
        l_of=l_of, touching=touching, cover=cover, sink_face=sink_face, wall_gap=wall_gap,
        solid=solid, act2=act2, act3=act3, active3=active3, face_act=face_act, dropped=set())


def block_problem(S: SimpleNamespace, edges: list[dict], T: dict, labels: dict, power_w: float | None = None):
    """Block problem from a lumped state (`edges`: id, a, b, label, conductance_w_k, heat_flow_w, calc; `T`: node
    temperatures), with the part's own power `power_w` (default: its nominal power). Returns the problem, the
    footprints (contacts with their coupling) and the labels of connections spread over the whole surface."""
    P, node, L, cid = S.P, S.node, S.L, S.cid
    power_w = P.power_w if power_w is None else power_w
    nx, ny, nz = S.nx, S.ny, S.nz
    pp = fv3d.BlockProblem(lx=L[0], ly=L[1], lz=L[2], nx=nx, ny=ny, nz=nz, conductivity=S.make_k(nx, ny, nz),
                           k_temperature_dependent=S.kdep, active=S.act3)
    cover, cell_area, touching, face_act = S.cover, S.cell_area, S.touching, S.face_act
    surface = sum(float(face_act[f].sum()) * cell_area(f) for f in fv3d.FACES)  # outer surface of the material
    footprints, uniform_named = [], []
    for e in edges:
        if node not in (e["a"], e["b"]):
            continue
        other = e["b"] if e["a"] == node else e["a"]
        into = e["heat_flow_w"] if e["b"] == node else -e["heat_flow_w"]
        if other.startswith("junction:"):
            continue
        if e["id"] == f"conv:comp:{cid}":
            for fc in e["calc"].get("faces", []):
                h, exposed = fc.get("h_w_m2k") or 0.0, fc.get("exposed_area_m2") or 0.0
                if h <= 0 or exposed <= 0:
                    continue
                if fc["face"] == "cutouts":  # hole and notch walls: lumped h, rescaled to the staircase wall area
                    wall = _wall_area(S.act2, L) if S.act2 is not None else 0.0
                    if wall > 0:
                        pp.hole_h_w_m2k, pp.hole_temperature_k = h * exposed / wall, T[other]
                    else:
                        S.dropped.add("cut-out walls")
                    continue
                f = FACE_OF[fc["face"]]
                free = np.clip(1.0 - cover[f], 0.0, 1.0) * face_act[f]
                if free.sum() < 1e-12:
                    free = face_act[f].copy()
                if free.sum() < 1e-12:  # the face is cut away entirely on this grid
                    S.dropped.add(f"{fc['face']} face")
                    continue
                pp.loads.append(fv3d.FaceLoad(f"Convection, {fc['face']} face", f,
                                              h * free * exposed / (free.sum() * cell_area(f)), T[other]))
            continue
        G = e["conductance_w_k"]
        if other in touching:
            parts = touching[other]
            a_tot = sum(p[2] for p in parts)
            fp = {"name": labels.get(other, other), "ref": other, "edge_id": e["id"], "lumped_heat_in_w": into,
                  "contact_area_m2": a_tot, "regions": parts}
            if into > 0:
                fp["coupling"] = "heat_flow"
                for f, mk, a, _ in parts:
                    pp.fluxes.append(fv3d.FaceFlux(f"Footprint: {fp['name']}", f, into / a_tot * mk / 1.0))
            else:
                fp["coupling"] = "temperature"
                fp["loads"] = []
                for f, mk, a, _ in parts:
                    fp["loads"].append(len(pp.loads))
                    pp.loads.append(fv3d.FaceLoad(f"Footprint: {fp['name']}", f, G / a_tot * mk, T[other]))
            footprints.append(fp)
            continue
        if G > 0:
            for f in fv3d.FACES:
                pp.loads.append(fv3d.FaceLoad(e["label"], f, face_act[f] * (G / surface), T[other]))
            uniform_named.append(e["label"])
    vol = L[0] * L[1] * L[2]
    if S.powered and S.heated is not None:
        pp.source_w_m3 = S.heated_source(nx, ny, nz, power_w)
    elif S.powered and S.heat_input != "volume":
        f = FACE_OF[S.heat_input]
        a1, a2 = [c for c in "xyz" if c != f[0]]
        mk = S.face_mask(f, _patch(S.l_of[a1], S.l_of[a2], S.heat_area_fraction))
        if not mk.sum() > 0:
            raise Spatial3DError(f"{P.name}: the heated area on the {S.heat_input} face lies entirely over a cut-out")
        pp.fluxes.append(fv3d.FaceFlux(f"Heat input ({S.heat_input} face)", f,
                                       power_w * mk / (mk.sum() * cell_area(f))))
        pp.source_w_m3 = None
    elif S.act3 is not None:  # volumetric source over the remaining material
        pp.source_w_m3 = S.act3 * (power_w / (S.act3.sum() * vol / (nx * ny * nz)))
    else:
        pp.source_w_m3 = np.full((nz, ny, nx), power_w / vol)
    return pp, footprints, uniform_named


def _wall_area(act2: np.ndarray, L) -> float:
    """Staircase hole / notch wall area of the extruded plan mask (inside the grid)."""
    ny, nx = act2.shape
    fx, fy = fv2d.wall_faces(act2)
    return (fx * L[1] / ny + fy * L[0] / nx) * L[2]


def coarse_problem(S: SimpleNamespace, pp: fv3d.BlockProblem, power_w: float | None = None) -> fv3d.BlockProblem:
    """The same problem on half the cells in each direction (for the grid-convergence estimate)."""
    L, nx, ny, nz = S.L, S.nx, S.ny, S.nz
    power_w = S.P.power_w if power_w is None else power_w
    if S.act3 is not None:
        return _coarse_cut(S, pp, power_w)
    return fv3d.BlockProblem(lx=L[0], ly=L[1], lz=L[2], nx=nx // 2, ny=ny // 2, nz=nz // 2,
                             conductivity=S.make_k(nx // 2, ny // 2, nz // 2),
                             loads=[fv3d.FaceLoad(ld.name, ld.face, fv3d.coarsen_face(ld.g), ld.temperature_k) for ld in pp.loads],
                             fluxes=[fv3d.FaceFlux(fl.name, fl.face, fv3d.coarsen_face(fl.q)) for fl in pp.fluxes],
                             source_w_m3=(S.heated_source(nx // 2, ny // 2, nz // 2, power_w) if S.powered and S.heated is not None
                                          else fv3d.coarsen3(pp.source_w_m3) if pp.source_w_m3 is not None else None),
                             k_temperature_dependent=S.kdep)


def _coarse_cut(S: SimpleNamespace, pp: fv3d.BlockProblem, power_w: float) -> fv3d.BlockProblem:
    """Half grid with cut-outs: the coarse outline is re-derived from the solid fraction (as the plate model),
    and every face exchange, flux, source and the hole-wall conductance keep their fine-grid totals."""
    L, nx, ny, nz = S.L, S.nx, S.ny, S.nz
    cx, cy, cz = nx // 2, ny // 2, nz // 2
    act_c = S.active3(cx, cy, cz)
    shell = fv3d.BlockProblem(lx=L[0], ly=L[1], lz=L[2], nx=cx, ny=cy, nz=cz, conductivity=lambda T: T)

    def keep_face(a, face):
        af = S.face_act[face]
        afc = act_c[fv3d._face_geom(shell, face)[0]].astype(float)
        c = fv3d.coarsen_face(np.where(af > 0, a, 0.0)) * afc
        if np.isinf(c).any():
            return np.where(afc > 0, c, 0.0)
        tf, tc = float((a * af).sum()), float(c.sum()) * 4
        return c * (tf / tc) if tc > 0 else c

    src = None
    if pp.source_w_m3 is not None:
        if S.powered and S.heated is not None:
            src = S.heated_source(cx, cy, cz, power_w)
        else:
            src = fv3d.coarsen3(pp.source_w_m3 * S.act3) * act_c
            tf, tc = float((pp.source_w_m3 * S.act3).sum()), float(src.sum()) * 8
            src = src * (tf / tc) if tc > 0 else src
    wf = _wall_area(S.act2, L)
    wc = _wall_area(act_c[0], L)
    return fv3d.BlockProblem(lx=L[0], ly=L[1], lz=L[2], nx=cx, ny=cy, nz=cz, conductivity=S.make_k(cx, cy, cz),
                             loads=[fv3d.FaceLoad(ld.name, ld.face, keep_face(ld.g, ld.face), ld.temperature_k) for ld in pp.loads],
                             fluxes=[fv3d.FaceFlux(fl.name, fl.face, keep_face(fl.q, fl.face)) for fl in pp.fluxes],
                             source_w_m3=src, k_temperature_dependent=S.kdep, active=act_c,
                             hole_h_w_m2k=pp.hole_h_w_m2k * wf / wc if wc > 0 else 0.0,
                             hole_temperature_k=pp.hole_temperature_k)


def _rows(a: np.ndarray, d: int | None = None) -> list:
    """2D array as nested lists, NaN (removed cells) as None; optionally rounded to `d` decimals."""
    a = np.asarray(a, float)
    if d is not None:
        a = np.round(a, d)
    if np.isfinite(a).all():
        return a.tolist()
    return [[None if not np.isfinite(v) else float(v) for v in row] for row in a]


def across_axis(F: np.ndarray, act: np.ndarray | None, axis: int) -> float:
    """Largest temperature difference across the block along `axis` (0 = x, 1 = y, 2 = z; arrays are [z, y, x])
    between the last and the first solid cell of every line through the material."""
    ax = 2 - axis
    if act is None:
        return float(np.max(np.abs(np.take(F, -1, axis=ax) - np.take(F, 0, axis=ax))))
    n = F.shape[ax]
    any_ = act.any(axis=ax)
    first = np.argmax(act, axis=ax)
    last = n - 1 - np.argmax(np.flip(act, axis=ax), axis=ax)
    lo = np.take_along_axis(F, np.expand_dims(first, ax), axis=ax).squeeze(ax)
    hi = np.take_along_axis(F, np.expand_dims(last, ax), axis=ax).squeeze(ax)
    d = np.abs(hi - lo)[any_]
    return float(d.max()) if d.size else 0.0


def block_analysis(project: Project, steady: dict, cid: str, cells_long: int = 60,
                   k_override: float | None = None, heat_input: str | None = None,
                   layers: list[dict] | None = None, heat_area_fraction: float = 1.0,
                   max_cells: int | None = None) -> dict:
    from .spatial import _k_desc  # shared helper

    T = {n["id"]: n["temperature_k"] for n in steady["nodes"]}
    labels = {n["id"]: n["label"] for n in steady["nodes"]}
    S = block_setup(project, cid, T, cells_long, k_override, heat_input, layers, heat_area_fraction, max_cells)
    P, node, lo, L, layers, stack_face, heated, heat_input = S.P, S.node, S.lo, S.L, S.layers, S.stack_face, S.heated, S.heat_input
    t_res, budget, nx, ny, nz, m, kdep = S.t_res, S.budget, S.nx, S.ny, S.nz, S.material, S.kdep
    wall_gap, sink_face = S.wall_gap, S.sink_face
    pp, footprints, uniform_named = block_problem(S, steady["edges"], T, labels)
    in_face = stack_face if P.power_w > 0 else None

    try:
        sol = fv3d.solve_block(pp, initial_k=T[node])
    except ValueError as exc:
        raise Spatial3DError(f"{P.name}: {exc}") from exc

    warnings: list[str] = []
    notes: list[str] = []
    if t_res and (nx, ny, nz)["xyz".index(stack_face[0])] >= MAX_STACK_CELLS and 4 * L["xyz".index(stack_face[0])] / t_res > MAX_STACK_CELLS:
        warnings.append(f"The thinnest layer ({t_res * 1e3:.3g} mm) is resolved by fewer than 4 cells; check the "
                        "grid estimate.")
    if max(nx, ny, nz) < max(8, int(cells_long)) - 1 and not layers and not max_cells:
        notes.append(f"Grid limited by the 3D budget of {budget:,} cells: {max(nx, ny, nz)} cells on the longest "
                     f"side instead of the {int(cells_long)} requested.")
    if not sol.converged:
        warnings.append("The conductivity iteration did not converge; the field is not valid.")
    cp = coarse_problem(S, pp)
    try:
        cs = fv3d.solve_block(cp, initial_k=T[node])
    except ValueError as exc:
        raise Spatial3DError(f"{P.name} (grid estimate on half the cells): {exc}") from exc
    diff = np.abs(fv3d.coarsen3(sol.T) - cs.T)
    d = float(np.nanmax(diff)) if np.isfinite(diff).any() else 0.0
    grid = {"coarse_cells": [nx // 2, ny // 2, nz // 2], "max_difference_k": d, "estimated_error_k": d / 3}
    if d / 3 > 0.5:
        warnings.append(f"Estimated discretisation error {d / 3:.2f} K: increase the number of cells.")

    Tm = sol.T  # NaN in removed (cut-out) cells
    Tz = np.nan_to_num(Tm, nan=0.0)
    mean = float(np.nanmean(Tm))
    lumped = T[node]
    layer = {"zmin": Tz[0], "zmax": Tz[-1], "ymin": Tz[:, 0, :], "ymax": Tz[:, -1, :], "xmin": Tz[:, :, 0], "xmax": Tz[:, :, -1]}
    out_fp = []
    for fp in footprints:
        num = den = 0.0
        mx = -np.inf
        for f, mk, a, rect in fp["regions"]:
            num += float((layer[f] * mk).sum())
            den += float(mk.sum())
            mx = max(mx, float(layer[f][mk > 0].max()))
        fmean = num / den
        q = fp["lumped_heat_in_w"] if fp["coupling"] == "heat_flow" else -sum(sol.load_heat_w[i] for i in fp["loads"])
        # heat entering on the same face as this footprint: rise / heat flow is not a spreading resistance
        shares_input = any(f == in_face for f, _, _, _ in fp["regions"])
        out_fp.append({
            "name": fp["name"], "ref": fp["ref"], "coupling": fp["coupling"], "contact_area_m2": fp["contact_area_m2"],
            "heat_in_w": q, "lumped_heat_in_w": fp["lumped_heat_in_w"], "mean_temperature_k": fmean,
            "max_temperature_k": mx, "rise_above_plate_mean_k": fmean - mean,
            "spreading_resistance_k_w": (fmean - mean) / q if abs(q) > 1e-6 and not shares_input else None, "lumped_spreading_k_w": None,
            "faces": [{"face": f, "rect_m": _rect_abs(f, rect, lo)} for f, _, _, rect in fp["regions"]],
            "face": fp["regions"][0][0], "rect_m": _rect_abs(fp["regions"][0][0], fp["regions"][0][3], lo),
            "side": "top" if fp["regions"][0][0] == "zmax" else "bottom" if fp["regions"][0][0] == "zmin" else fp["regions"][0][0],
        })
        if fp["coupling"] == "temperature" and abs(fp["lumped_heat_in_w"]) > 1e-3:
            rel = (q - fp["lumped_heat_in_w"]) / abs(fp["lumped_heat_in_w"])
            if abs(rel) > 0.1:
                notes.append(f"{abs(q):.2f} W leaves through the {fp['name']} contact in the 3D model vs "
                             f"{abs(fp['lumped_heat_in_w']):.2f} W in the lumped model ({100 * rel:+.0f} %).")

    k_, j_, i_ = np.unravel_index(int(np.nanargmax(Tm)), Tm.shape)
    hot = [lo[0] + float(sol.x[i_]), lo[1] + float(sol.y[j_]), lo[2] + float(sol.z[k_])]
    t_max, t_min = float(np.nanmax(Tm)), float(np.nanmin(Tm))
    span = t_max - t_min
    die = None
    if P.power_w > 0 and heated is not None:
        src = pp.source_w_m3 > 0
        die = {"name": layers[heated].get("name") or "heated layer", "max_k": float(Tm[src].max()),
               "mean_k": float((Tz * pp.source_w_m3).sum() / pp.source_w_m3.sum())}
        tj = T.get(f"junction:{cid}")
        die["lumped_junction_k"] = tj
        notes.append(f"Heated layer ({die['name']}): maximum {die['max_k'] - C0:.1f} °C, power-weighted mean "
                     f"{die['mean_k'] - C0:.1f} °C" + (f"; the lumped junction (case + P·R_jc) is {tj - C0:.1f} °C." if tj else "."))
    if span > 1.0:
        notes.append(f"Temperature varies by {span:.1f} K inside {P.name}; the lumped model uses one temperature "
                     f"({lumped - C0:.1f} °C). " + (f"The hottest point is {t_max - lumped:+.1f} K from it."
                     if abs(t_max - lumped) >= 0.05 else "The hottest point is at that temperature."))
    if abs(mean - lumped) > max(0.5, 0.05 * span):
        notes.append(f"The block mean ({mean - C0:.1f} °C) differs from the lumped {P.name} temperature "
                     f"({lumped - C0:.1f} °C) by {mean - lumped:+.1f} K.")

    def sl(id_, label, arr, axes, origin, size, xs, ys, face):
        return {"id": id_, "label": label, "plane_axes": list(axes), "origin_m": [float(origin[0]), float(origin[1])],
                "size_m": [float(size[0]), float(size[1])], "cells": [int(arr.shape[1]), int(arr.shape[0])],
                "x_m": xs.tolist(), "y_m": ys.tolist(), "temperature_k": _rows(arr), "face": face,
                "removed_cells": int(np.isnan(arr).sum())}

    slices = [
        sl("top", "Top cell layer", Tm[-1], "xy", (lo[0], lo[1]), (L[0], L[1]), sol.x, sol.y, "zmax"),
        sl("mid", f"Mid-height layer (z = {(lo[2] + sol.z[nz // 2]) * 1e3:.1f} mm)", Tm[nz // 2], "xy", (lo[0], lo[1]), (L[0], L[1]), sol.x, sol.y, None),
        sl("bottom", "Bottom cell layer", Tm[0], "xy", (lo[0], lo[1]), (L[0], L[1]), sol.x, sol.y, "zmin"),
        sl("xz", f"Section x–z through the hot spot (y = {hot[1] * 1e3:.1f} mm)", Tm[:, j_, :], "xz", (lo[0], lo[2]), (L[0], L[2]), sol.x, sol.z, None),
        sl("yz", f"Section y–z through the hot spot (x = {hot[0] * 1e3:.1f} mm)", Tm[:, :, i_], "yz", (lo[1], lo[2]), (L[1], L[2]), sol.y, sol.z, None),
    ]
    thin = int(np.argmin(L))  # temperature difference across the thinnest dimension
    through = across_axis(Tm, S.act3, thin)
    patch_txt = ("" if heat_area_fraction >= 1 else
                 f" over a centred patch of {100 * heat_area_fraction:.0f} % of the face area (same aspect ratio)")
    if layers:
        body = ("Three-dimensional conduction (cell-centred finite volume, second order, 7-point stencil) in a layered "
                f"block. From the {heat_input} face inward: "
                + "; ".join(f"{ly.get('name') or f'layer {i + 1}'} {ly['thickness_m'] * 1e3:.3g} mm, k = {ly['k_w_mk']:g} W/m·K"
                            + (" (heated)" if ly.get("heated") else "") for i, ly in enumerate(layers))
                + f"; then the component material ({_k_desc(m, k_override, kdep)}). Layers span the full cross-section. "
                "A cell holding several layers uses their series average across the layers and parallel average along them.")
    else:
        body = ("Three-dimensional conduction (cell-centred finite volume, second order, 7-point stencil) in the "
                f"component treated as a homogeneous block. Conductivity: {_k_desc(m, k_override, kdep)}. Real "
                "packages are layered (die, attach, lead frame, mould compound); add internal layers to represent them, "
                "otherwise the result is the gradient of an equivalent material, not die temperatures.")
    assumptions = [
        body,
        ("No heat generation in this part." if P.power_w <= 0 else
         f"The component's {P.power_w:g} W is generated uniformly in the heated layer{patch_txt}."
         if heated is not None else
         f"The component's {P.power_w:g} W is a uniform volumetric source (part that generates heat throughout its "
         "body)." if heat_input == "volume" else
         f"The component's {P.power_w:g} W enters uniformly through its {heat_input} face (user-selected case "
         f"reference surface){patch_txt}."),
        "Boundary conditions from the lumped steady solution over each contact's actual region: parts feeding heat "
        "in impose their lumped heat flow; parts and walls taking heat out are held at their lumped temperature "
        "through the lumped connection conductance; air at its lumped temperature with the lumped per-face h, on "
        "exposed area only.",
        "One-way coupling: the 3D result is not fed back into the lumped network.",
    ]
    if uniform_named:
        assumptions.append("Connections without a defined location are spread uniformly over the whole surface: "
                           + "; ".join(uniform_named) + ".")
    for ref, gap in wall_gap.items():
        if gap > TOL:
            assumptions.append(f"The connection to {labels.get(ref, ref)} is applied on the component face facing that "
                               f"wall ({gap * 1e3:.1f} mm away).")
    for ref, (f, how) in sink_face.items():
        assumptions.append(f"{labels.get(ref, ref)} acts on the {f} face of the part ({how}).")
    if P.power_w > 0 and P.junction_to_case_k_w is not None and heated is not None:
        warnings.append(f"{P.name}: the heated layer models the die, so the field includes the path that the lumped "
                        "R_jc represents. Compare the heated-layer temperature with the lumped junction; the boundary "
                        "heat flows still come from the lumped model.")
    if P.power_w > 0 and P.junction_to_case_k_w is not None and heat_input == "volume":
        warnings.append(f"{P.name} has a junction-to-case resistance but its heat is modelled as a volumetric source: "
                        "the body then carries heat that in reality bypasses it through the case reference surface, "
                        "which overstates internal gradients.")
    if P.cutouts:
        assumptions.append(
            f"{len(P.cutouts)} cut-out(s) through the part: the plan outline is rasterised as for the 2D plate (cell "
            "columns at least half cut out are removed, a staircase outline) and extruded through the full height. "
            "Hole and notch walls convect to the internal air with the lumped h of the cut-out walls, rescaled so the "
            "wall conductance equals the lumped value; contacts, convection, the heat input and the heat source act "
            "only on remaining material, each keeping its lumped total.")
    if S.dropped:
        warnings.append("No solid cell is left on this grid for: " + ", ".join(sorted(S.dropped))
                        + "; that lumped exchange is left out of the field. Use more cells.")
    top = slices[0]
    return {
        "type": "spatial", "model": "block",
        "status": "converged" if sol.converged else "failed",
        "target": node, "name": P.name,
        "method": "Cell-centred finite volume in 3D, 7-point stencil, harmonic-mean face conductivity; "
                  + ("sparse direct solve (SciPy SuperLU)" if nx * ny * nz <= fv3d.DIRECT_MAX else
                     "conjugate gradients with Jacobi preconditioning to a 1e-12 relative residual")
                  + "; Picard iteration for k(T)",
        "plane_axes": top["plane_axes"], "origin_m": top["origin_m"], "size_m": top["size_m"],
        "thickness_m": L[2], "cells": [nx, ny], "cells_3d": [nx, ny, nz],
        "x_m": top["x_m"], "y_m": top["y_m"], "temperature_k": top["temperature_k"],
        "removed_cells": int((~S.act2).sum()) if S.act2 is not None else 0,  # plan cell columns removed (through z)
        "slices": slices, "heat_input": heat_input if P.power_w > 0 else None,
        "layers": layers, "heat_area_fraction": heat_area_fraction, "heated_layer": die,
        "stats": {
            "min_k": t_min, "max_k": t_max, "mean_k": mean,
            "hotspot_m": hot[:2], "hotspot_3d_m": hot, "lumped_temperature_k": lumped, "mean_minus_lumped_k": mean - lumped,
            "through_thickness_max_k": through, "thinnest_axis": "xyz"[thin],
            "energy_balance_error": sol.energy_balance_error, "iterations": sol.iterations,
            "heat_in_w": sol.source_w + sum(sol.flux_heat_w) + sum(max(0.0, -q) for q in sol.load_heat_w)
                         + max(0.0, -sol.hole_heat_w),
        },
        "exchanges": _merge([(ld.name, q) for ld, q in zip(pp.loads, sol.load_heat_w)]
                            + [(fl.name, -q) for fl, q in zip(pp.fluxes, sol.flux_heat_w)]
                            + ([("Cut-out walls", sol.hole_heat_w)] if pp.hole_h_w_m2k > 0 else [])),
        "footprints": out_fp,
        "grid_convergence": grid,
        "assumptions": assumptions, "warnings": warnings, "notes": notes,
    }


def _rect_abs(face, rect, lo):
    a1, a2 = [k for k in range(3) if k != "xyz".index(face[0])]
    return [lo[a1] + rect[0], lo[a2] + rect[2], lo[a1] + rect[1], lo[a2] + rect[3]]


def _merge(pairs):
    out: dict[str, float] = {}
    for n, q in pairs:
        out[n] = out.get(n, 0.0) + q
    return [{"name": n, "heat_out_w": q} for n, q in out.items()]
