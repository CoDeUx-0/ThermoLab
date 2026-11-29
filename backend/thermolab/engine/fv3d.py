"""Three-dimensional steady conduction in a rectangular block: cell-centred finite-volume method.

    div(k grad T) + q''' = 0      inside the block

Boundary exchange is defined per face, per face cell:

    Robin loads    g (W/m^2 K) to a fixed temperature, e.g. convection, a contact to a part held at
                   its temperature; g = inf means the face is held at that temperature (Dirichlet).
                   The face cell is coupled through half a cell of conduction in series with 1/g.
    Flux loads     q'' (W/m^2, positive into the block), e.g. heat imposed by a touching part.

Same conventions as fv2d: uniform grid, harmonic-mean face conductance, Picard iteration for k(T),
and a discrete energy balance reported for every solve. Arrays are indexed [k, j, i] = [z, y, x].

Conductivity may be anisotropic per cell: the conductivity callable returns either one array
(isotropic) or a tuple (kx, ky, kz). This represents layered bodies on a uniform grid, with each
cell's layer fractions averaged in series across the layers and in parallel along them.

Cut-outs: an optional boolean `active` mask (nz, ny, nx) removes cells (holes, slots, notches extruded
through the block). Removed cells carry no unknown (NaN in the solution); conduction stops at them. Faces
between an active and a removed cell are hole walls: adiabatic, or convection `hole_h_w_m2k` to
`hole_temperature_k` over the wall area, in series with the half-cell conduction (as fv2d). Face loads,
fluxes and sources act on active cells only. A mask that leaves no cell or splits the block is rejected.

Transient: step_block takes one backward-Euler step with a per-cell heat capacity (same operator).

Linear solve: sparse direct (SuperLU) for small grids; above DIRECT_MAX unknowns, conjugate
gradients with a Jacobi preconditioner (the matrix is symmetric positive definite) to a relative
residual of 1e-12, falling back to the direct solver if CG does not converge.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

FACES = ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")
DIRECT_MAX = 6000  # unknowns up to which the sparse direct solver is used


@dataclass
class FaceLoad:
    name: str
    face: str
    g: np.ndarray            # W/m^2K per face cell (may contain inf for a held temperature)
    temperature_k: float


@dataclass
class FaceFlux:
    name: str
    face: str
    q: np.ndarray            # W/m^2 into the block, per face cell


@dataclass
class BlockProblem:
    lx: float
    ly: float
    lz: float
    nx: int
    ny: int
    nz: int
    conductivity: Callable[[np.ndarray], np.ndarray]
    loads: list[FaceLoad] = field(default_factory=list)
    fluxes: list[FaceFlux] = field(default_factory=list)
    source_w_m3: np.ndarray | None = None
    k_temperature_dependent: bool = False
    active: np.ndarray | None = None  # (nz, ny, nx) bool; None = all cells
    hole_h_w_m2k: float = 0.0
    hole_temperature_k: float | None = None


@dataclass
class BlockSolution:
    T: np.ndarray            # (nz, ny, nx)
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    load_heat_w: list[float]  # heat leaving through each load (>0 out), same order as loads
    face_temperature_k: dict  # face -> surface temperature per face cell (faces with any exchange)
    flux_heat_w: list[float]  # heat entering through each flux
    source_w: float
    energy_balance_error: float
    iterations: int
    converged: bool
    hole_heat_w: float = 0.0  # heat leaving through cut-out walls


def face_shape(pp: BlockProblem, face: str) -> tuple[int, int]:
    """Face arrays are indexed like the block with the normal axis removed."""
    return {"x": (pp.nz, pp.ny), "y": (pp.nz, pp.nx), "z": (pp.ny, pp.nx)}[face[0]]


def _face_geom(pp: BlockProblem, face: str):
    dx, dy, dz = pp.lx / pp.nx, pp.ly / pp.ny, pp.lz / pp.nz
    ax = face[0]
    area = {"x": dy * dz, "y": dx * dz, "z": dx * dy}[ax]
    half = {"x": dx, "y": dy, "z": dz}[ax] / 2
    lo = face.endswith("min")
    sl = {"x": (slice(None), slice(None), 0 if lo else -1), "y": (slice(None), 0 if lo else -1, slice(None)),
          "z": (0 if lo else -1, slice(None), slice(None))}[ax]
    return sl, area, half


def validate_block(pp: BlockProblem) -> list[str]:
    errs = []
    if not (pp.lx > 0 and pp.ly > 0 and pp.lz > 0):
        errs.append("block dimensions must be positive")
    if min(pp.nx, pp.ny, pp.nz) < 2:
        errs.append("the grid needs at least 2 cells in each direction")
    for ld in pp.loads:
        if ld.face not in FACES or ld.g.shape != face_shape(pp, ld.face) or np.any(ld.g < 0) or np.any(np.isnan(ld.g)):
            errs.append(f"load '{ld.name}': conductance field must be non-negative and match its face grid")
    for fl in pp.fluxes:
        if fl.face not in FACES or fl.q.shape != face_shape(pp, fl.face) or not np.all(np.isfinite(fl.q)):
            errs.append(f"flux '{fl.name}': must be finite and match its face grid")
    if pp.source_w_m3 is not None and pp.source_w_m3.shape != (pp.nz, pp.ny, pp.nx):
        errs.append("source field does not match the grid")
    act = _act(pp)
    if pp.active is not None:
        if pp.active.shape != (pp.nz, pp.ny, pp.nx) or not act.any():
            errs.append("the active-cell mask must match the grid and contain at least one cell")
            return errs
        if _components(act) > 1:
            errs.append("the block falls apart into separate pieces; each piece needs its own model")
    if pp.hole_h_w_m2k < 0 or (pp.hole_h_w_m2k > 0 and pp.hole_temperature_k is None):
        errs.append("hole walls: convection needs h >= 0 and a fluid temperature")
    walls = pp.active is not None and pp.hole_h_w_m2k > 0 and _has_walls(act)
    if not walls and not any(np.any((ld.g > 0) & _face_act(pp, act, ld.face)) for ld in pp.loads
                             if ld.face in FACES and ld.g.shape == face_shape(pp, ld.face)):
        errs.append("no path to a fixed temperature: the block temperature is undetermined (singular system)")
    return errs


def _act(pp: BlockProblem) -> np.ndarray:
    return np.ones((pp.nz, pp.ny, pp.nx), bool) if pp.active is None else np.asarray(pp.active, bool)


def _face_act(pp: BlockProblem, act: np.ndarray, face: str) -> np.ndarray:
    return act[_face_geom(pp, face)[0]]


def _components(act: np.ndarray) -> int:
    from scipy.ndimage import label
    return int(label(act)[1])  # face neighbours only (6-connectivity), as the stencil


def _has_walls(act: np.ndarray) -> bool:
    return any(bool((np.diff(act.astype(np.int8), axis=a) != 0).any()) for a in range(3))


def _hole_walls(pp: BlockProblem, act: np.ndarray, k) -> np.ndarray:
    """Conductance (W/K) per active cell to the hole-wall fluid: each face to a removed neighbour inside the grid
    carries half-cell conduction in series with h over the face area (the outer boundary is the face loads')."""
    kx, ky, kz = _kxyz(k)
    dx, dy, dz = pp.lx / pp.nx, pp.ly / pp.ny, pp.lz / pp.nz
    h = pp.hole_h_w_m2k
    out = np.zeros(act.shape)
    for axis, d, area, ka in ((2, dx, dy * dz, kx), (1, dy, dx * dz, ky), (0, dz, dx * dy, kz)):
        ka = np.broadcast_to(ka, act.shape)
        g = 1.0 / (d / (2 * ka * area) + 1.0 / (h * area))
        a = [slice(None)] * 3
        b = [slice(None)] * 3
        a[axis], b[axis] = slice(None, -1), slice(1, None)
        a, b = tuple(a), tuple(b)
        out[a] += np.where(act[a] & ~act[b], g[a], 0.0)  # removed neighbour on the high side
        out[b] += np.where(act[b] & ~act[a], g[b], 0.0)  # removed neighbour on the low side
    return out


def _kxyz(k):
    return tuple(k) if isinstance(k, (tuple, list)) else (k, k, k)


def _linear_solve(A: sp.csr_matrix, b: np.ndarray, x0: np.ndarray | None = None, count: list | None = None) -> np.ndarray:
    if A.shape[0] <= DIRECT_MAX:
        return spla.spsolve(A.tocsc(), b)
    d = A.diagonal()
    M = spla.LinearOperator(A.shape, lambda v: v / d)
    cb = None
    if count is not None:
        def cb(_x):
            count[0] += 1
    x, info = spla.cg(A, b, x0=x0, rtol=1e-12, atol=0.0, maxiter=20 * int(round(A.shape[0] ** (1 / 3))) + 2000, M=M,
                      callback=cb)
    if info != 0:
        return spla.spsolve(A.tocsc(), b)
    return x


def _assemble(pp: BlockProblem, k):
    kx, ky, kz = _kxyz(k)
    nx, ny, nz = pp.nx, pp.ny, pp.nz
    dx, dy, dz = pp.lx / nx, pp.ly / ny, pp.lz / nz
    n = nx * ny * nz
    act = _act(pp)
    masked = pp.active is not None
    idx = np.arange(n).reshape(nz, ny, nx)
    diag = np.zeros((nz, ny, nx))
    rhs = np.zeros((nz, ny, nx))
    rows, cols, vals = [], [], []
    for axis, d, area, ka in ((2, dx, dy * dz, kx), (1, dy, dx * dz, ky), (0, dz, dx * dy, kz)):
        a = [slice(None)] * 3
        b = [slice(None)] * 3
        a[axis], b[axis] = slice(None, -1), slice(1, None)
        a, b = tuple(a), tuple(b)
        g = area / (d / (2 * ka[a]) + d / (2 * ka[b]))
        if masked:
            g = g * (act[a] & act[b])  # no conduction into removed cells
        rows += [idx[a].ravel(), idx[b].ravel()]
        cols += [idx[b].ravel(), idx[a].ravel()]
        vals += [-g.ravel(), -g.ravel()]
        diag[a] += g
        diag[b] += g
    vol = dx * dy * dz
    if pp.source_w_m3 is not None:
        rhs += pp.source_w_m3 * vol * act
    # Boundary faces: one face node per face cell, eliminated analytically. Heat imposed on a face enters at
    # the face (not the cell centre), and all exchanges on a face cell share its half-cell conduction:
    #   T_f = (G_h T_c + sum g_i A T_i + Q) / (G_h + sum g_i A)
    # A held temperature (g = inf) fixes T_f. This keeps the scheme second order for flux faces.
    faces = {}
    for f in FACES:
        lds = [i for i, ld in enumerate(pp.loads) if ld.face == f]
        fls = [fl for fl in pp.fluxes if fl.face == f]
        if not lds and not fls:
            continue
        sl, area, half = _face_geom(pp, f)
        af = act[sl]
        Gh = np.broadcast_to({"x": kx, "y": ky, "z": kz}[f[0]], act.shape)[sl] * area / half * af
        shape = Gh.shape
        Q = sum((fl.q * area * af for fl in fls), np.zeros(shape))
        gA = [np.where(np.isinf(pp.loads[i].g) | ~af, 0.0, pp.loads[i].g * area) for i in lds]
        S = sum(gA, np.zeros(shape))
        ST = sum((g * pp.loads[i].temperature_k for g, i in zip(gA, lds)), np.zeros(shape))
        held = np.zeros(shape, bool)
        T_held = np.zeros(shape)
        held_by = np.full(shape, -1)
        for i in lds:
            m = np.isinf(pp.loads[i].g) & ~held & af
            T_held[m] = pp.loads[i].temperature_k
            held_by[m] = i
            held |= m
        D = Gh + S
        D = np.where(D > 0, D, 1.0)  # removed face cells: no exchange
        diag[sl] += np.where(held, Gh, Gh * S / D)
        rhs[sl] += np.where(held, Gh * T_held, Gh * (ST + Q) / D)
        faces[f] = (sl, Gh, Q, gA, lds, S, ST, held, T_held, held_by)
    load_g = faces
    hole_g = np.zeros((nz, ny, nx))
    if masked and pp.hole_h_w_m2k > 0:
        hole_g = _hole_walls(pp, act, k)
        diag += hole_g
        rhs += hole_g * pp.hole_temperature_k
    if masked:
        diag[~act] = 1.0  # removed cells: identity rows, solution discarded
        rhs[~act] = 0.0
    rows.append(idx.ravel())
    cols.append(idx.ravel())
    vals.append(diag.ravel())
    A = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
    return A, rhs.ravel(), load_g, hole_g


def solve_block(pp: BlockProblem, tol_k: float = 1e-6, max_iter: int = 50, initial_k: float | None = None) -> BlockSolution:
    errs = validate_block(pp)
    if errs:
        raise ValueError("; ".join(errs))
    T0 = initial_k if initial_k is not None else np.mean([ld.temperature_k for ld in pp.loads])
    T = np.full((pp.nz, pp.ny, pp.nx), float(T0))
    act = _act(pp)
    converged, it = False, 0
    for it in range(1, max_iter + 1):
        A, b, load_g, hole_g = _assemble(pp, pp.conductivity(T))
        Tn = _linear_solve(A, b, T.ravel()).reshape(T.shape)
        if pp.active is not None:
            Tn[~act] = float(np.mean(Tn[act]))  # keep k(T) finite in removed cells
        delta = float(np.max(np.abs(Tn - T)))
        T = Tn
        if not pp.k_temperature_dependent or delta < tol_k:
            converged = True
            break
    load_heat, face_T, flux_heat, q, hole = _exchange(pp, T, load_g, hole_g)
    inflow = q + sum(flux_heat)
    out = sum(load_heat) + hole
    scale = max(abs(q) + sum(abs(v) for v in flux_heat), sum(abs(v) for v in load_heat) + abs(hole), 1e-12)
    dx, dy, dz = pp.lx / pp.nx, pp.ly / pp.ny, pp.lz / pp.nz
    if pp.active is not None:
        T = np.where(act, T, np.nan)
    return BlockSolution(T=T, x=(np.arange(pp.nx) + 0.5) * dx, y=(np.arange(pp.ny) + 0.5) * dy,
                         z=(np.arange(pp.nz) + 0.5) * dz, load_heat_w=load_heat, face_temperature_k=face_T, flux_heat_w=flux_heat, source_w=q,
                         energy_balance_error=abs(inflow - out) / scale, iterations=it, converged=converged,
                         hole_heat_w=hole)


def _exchange(pp: BlockProblem, T: np.ndarray, load_g: dict, hole_g: np.ndarray):
    """Heat leaving through each load, face-node temperatures, heat entering through each flux, source and heat
    leaving through cut-out walls (W). `T` must be finite everywhere (removed cells carry no weight)."""
    act = _act(pp)
    load_heat = [0.0] * len(pp.loads)
    face_T = {}
    for f, (sl, Gh, Q, gA, lds, S, ST, held, T_held, held_by) in load_g.items():
        Tc = T[sl]
        af = act[sl]
        Tf = np.where(held, T_held, (Gh * Tc + ST + Q) / np.where(af, Gh + S, 1.0))
        face_T[f] = np.where(af, Tf, np.nan) if pp.active is not None else Tf
        finite_out = np.zeros(Tc.shape)
        for g, i in zip(gA, lds):
            h = g * (Tf - pp.loads[i].temperature_k)
            finite_out += h
            load_heat[i] += float(h.sum())
        for i in set(held_by[held].tolist()):
            m = held & (held_by == i)
            load_heat[i] += float((Gh * (Tc - Tf) + Q - finite_out)[m].sum())
    flux_heat = []
    for fl in pp.fluxes:
        sl, area, _ = _face_geom(pp, fl.face)
        flux_heat.append(float(np.sum(fl.q * act[sl]) * area))
    vol = pp.lx * pp.ly * pp.lz / (pp.nx * pp.ny * pp.nz)
    q = float(np.sum(pp.source_w_m3 * act) * vol) if pp.source_w_m3 is not None else 0.0
    hole = float(np.sum(hole_g * (T - pp.hole_temperature_k))) if hole_g.any() else 0.0
    return load_heat, face_T, flux_heat, q, hole


@dataclass
class BlockStep:
    T: np.ndarray             # (nz, ny, nx) at the end of the step
    load_heat_w: list[float]  # heat leaving through each load (>0 out), same order as loads
    flux_heat_w: list[float]  # heat entering through each flux
    source_w: float
    stored_w: float           # rate of heat storage over the step: sum C (T - T_old) / h
    energy_balance_error: float  # |source + flux in - load out - hole out - stored| / scale
    cg_iterations: int | None  # None: direct solve
    hole_heat_w: float = 0.0  # heat leaving through cut-out walls


FACTOR_MAX = 30_000  # transient steps: largest grid whose sparse factor is kept as a CG preconditioner
REFACTOR_ITERATIONS = 12  # refactor when CG preconditioned by the kept factor needs more iterations than this
FACTOR_POOL = 4  # kept factors per stepping sequence (variable steps: one per step size range, see _factored_cg)


def _factored_cg(M: sp.csr_matrix, b: np.ndarray, cache: dict, count: list, h: float | None = None,
                 x0: np.ndarray | None = None) -> np.ndarray:
    """CG on M x = b preconditioned by an exact sparse factor of an earlier step's matrix (kept in `cache`).
    Over a transient at a fixed step the matrix changes only through the boundary data and k(T), so the old factor
    is a nearly exact SPD preconditioner and CG needs a few iterations; when it needs more than
    REFACTOR_ITERATIONS, the current matrix is factored again (symmetric ordering, no pivoting: the matrix is SPD).
    With variable steps (adaptive schedules) the C/h diagonal changes as well, so up to FACTOR_POOL factors are
    kept, each with the step `h` it was made at, and the one nearest in log h is tried; a failed attempt replaces
    it, and a new step more than a factor 2 from every kept one adds a factor (the least recently used is dropped).
    Steps that recur (the ramp after every schedule event, the comparison run's doubled steps) then reuse them.
    `x0`: initial guess (zero if None); the stopping test is relative to |b| either way."""
    x_init = np.zeros_like(b) if x0 is None else x0
    def run(lu, maxiter):
        k = [0]

        def cb(_x):
            k[0] += 1
        P = spla.LinearOperator(M.shape, lu.solve, dtype=M.dtype)  # dtype given: no probing solve
        x, info = spla.cg(M, b, x0=x_init, rtol=1e-12, atol=0.0, maxiter=maxiter, M=P, callback=cb)
        count[0] += k[0]
        return x, info, k[0]

    pool: list = cache.setdefault("pool", [])  # [h, lu], most recently used last
    near = None
    if pool:
        near = min(pool, key=lambda e: 0.0 if h is None or e[0] is None else abs(math.log(h / e[0])))
        pool.remove(near)
        pool.append(near)
        x, info, _ = run(near[1], REFACTOR_ITERATIONS)
        if info == 0:
            return x
        if h is not None and near[0] is not None and abs(math.log(h / near[0])) > math.log(2.0):
            near = None  # too far in step size: keep it for its own range, add a new factor
    lu = spla.splu(M.tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0, options={"SymmetricMode": True})
    if near is not None:
        near[0], near[1] = h, lu
    else:
        pool.append([h, lu])
        if len(pool) > FACTOR_POOL:
            pool.pop(0)
    cache["factorizations"] = cache.get("factorizations", 0) + 1
    x, info, _ = run(lu, 50)
    return x if info == 0 else spla.spsolve(M.tocsc(), b)


def step_block(pp: BlockProblem, T_old: np.ndarray, capacitance_j_k: np.ndarray, h: float,
               cache: dict | None = None, direct_max: int = DIRECT_MAX) -> BlockStep:
    """One backward-Euler step of transient conduction in the block,

        rho c_p dT/dt = div(k grad T) + q''',

    with per-cell heat capacity `capacitance_j_k` (J/K, shape nz x ny x nx) and step h (s):

        (A + C/h) T = b + C/h T_old.

    A and b are the steady operator with the face nodes eliminated: face nodes carry no heat capacity, so the
    elimination is exact at every step. All boundary data are those of `pp` (the end of the step); k(T) is
    evaluated at T_old (lagged one step, so each step is one linear solve). Above DIRECT_MAX unknowns:
    Jacobi-preconditioned CG on the increment T - T_old, starting from zero, i.e. warm-started from T_old (C/h
    makes the system better conditioned than the steady one), direct solve as the fallback. With a `cache` dict
    (one per stepping sequence) and up to FACTOR_MAX unknowns, CG is instead preconditioned by a kept sparse
    factor of an earlier step's matrix (see _factored_cg), starting from the previous step's increment scaled to
    this step where that lowers the initial residual; `direct_max` lowers the direct-solve limit for such a
    sequence (0: kept-factor CG on any grid, e.g. the coarse grid of the error estimate, where it beats a fresh
    direct solve per step). The discrete energy balance source + flux in - load out = stored is
    reported for every step. Without any exchange to a fixed temperature the system stays non-singular."""
    errs = [e for e in validate_block(pp) if not e.startswith("no path")]
    if errs:
        raise ValueError("; ".join(errs))
    if not h > 0:
        raise ValueError("time step must be positive")
    act = _act(pp)
    C = np.asarray(capacitance_j_k, float)
    if C.shape != (pp.nz, pp.ny, pp.nx) or not np.all(np.isfinite(C[act])) or not np.all(C[act] > 0):
        raise ValueError("heat capacity must be positive and finite in every cell")
    T_old = np.asarray(T_old, float)
    if pp.active is not None:  # removed cells: no capacity, no unknown; k(T) evaluated at a finite value
        C = np.where(act, C, 0.0)
        T_k = np.where(act, T_old, float(np.mean(T_old[act])))
        T_old = np.where(act, T_old, 0.0)
    else:
        T_k = T_old
    A, b, load_g, hole_g = _assemble(pp, pp.conductivity(T_k))
    M = (A + sp.diags((C / h).ravel())).tocsr()
    rhs = b + (C / h * T_old).ravel()
    # solve for the increment: CG's relative tolerance then applies to the change over the step (warm start
    # from T_old), which keeps the energy balance tight when the step changes the field little
    it = [0]
    r0 = rhs - M @ T_old.ravel()
    n = M.shape[0]
    if cache is not None and min(direct_max, DIRECT_MAX) < n <= FACTOR_MAX:
        # initial guess: the previous step's increment scaled to this step (T extrapolated linearly in time), kept
        # only if its residual is below |r0| (after a sudden change it is not, and CG starts from zero)
        x0 = None
        d_prev, h_prev = cache.get("d_prev"), cache.get("h_prev")
        if d_prev is not None and d_prev.shape == r0.shape:
            g = d_prev * (h / h_prev)
            if np.linalg.norm(r0 - M @ g) < np.linalg.norm(r0):
                x0 = g
        d = _factored_cg(M, r0, cache, it, h, x0)
        cache["d_prev"], cache["h_prev"] = d, h
    else:
        d = _linear_solve(M, r0, np.zeros_like(r0), it)
    T = T_old + d.reshape(T_old.shape)
    load_heat, _, flux_heat, q, hole = _exchange(pp, T, load_g, hole_g)
    stored = float(np.sum(C * (T - T_old)) / h)
    scale = max(abs(q) + sum(abs(v) for v in flux_heat), sum(abs(v) for v in load_heat) + abs(hole), abs(stored), 1e-12)
    err = abs(q + sum(flux_heat) - sum(load_heat) - hole - stored) / scale
    if pp.active is not None:
        T = np.where(act, T, np.nan)
    return BlockStep(T=T, load_heat_w=load_heat, flux_heat_w=flux_heat, source_w=q, stored_w=stored,
                     energy_balance_error=err, cg_iterations=it[0] if M.shape[0] > DIRECT_MAX else None,
                     hole_heat_w=hole)


def coarsen3(T: np.ndarray) -> np.ndarray:
    """Volume-average 2 x 2 x 2 blocks; NaN (removed) cells are left out, and a block of removed cells stays NaN."""
    nz, ny, nx = T.shape
    b = T[: nz - nz % 2, : ny - ny % 2, : nx - nx % 2].reshape(nz // 2, 2, ny // 2, 2, nx // 2, 2)
    if not np.isnan(b).any():
        return b.mean(axis=(1, 3, 5))
    n = (~np.isnan(b)).sum(axis=(1, 3, 5))
    with np.errstate(invalid="ignore"):
        return np.where(n > 0, np.nansum(b, axis=(1, 3, 5)) / np.maximum(n, 1), np.nan)


def coarsen_face(a: np.ndarray) -> np.ndarray:
    """Area-average 2x2 blocks of a face array (inf stays inf when any member is inf)."""
    r, c = a.shape
    b = a[: r - r % 2, : c - c % 2].reshape(r // 2, 2, c // 2, 2)
    inf = np.isinf(b).any(axis=(1, 3))
    with np.errstate(invalid="ignore"):
        m = np.where(np.isinf(b), 0.0, b).mean(axis=(1, 3))
    return np.where(inf, np.inf, m)
