"""Two-dimensional steady conduction in a thin plate: cell-centred finite-volume method.

Governing equation (plate of thickness t, temperature uniform through the thickness):

    d/dx(k t dT/dx) + d/dy(k t dT/dy) - sum_j g_j (T - T_j) + q'' = 0

    k     conductivity (W/m K), may depend on temperature (Picard iteration)
    g_j   distributed conductance per unit plate area (W/m^2 K) to a fixed temperature T_j:
          surface convection h, linearised radiation, or a contact over a footprint
    q''   areal heat source (W/m^2)

Discretisation: uniform nx x ny grid, one unknown per cell at its centre. Face conductance
between neighbours uses the harmonic mean of the cell conductivities (series half-cells), which
keeps the flux continuous across material changes. Edge boundary conditions per side
(west x=0, east x=Lx, south y=0, north y=Ly): adiabatic, fixed temperature (half-cell
conduction to the edge) or convection (half-cell in series with h over the edge face t*dy).
The scheme is second-order accurate and conservative: the assembled system satisfies the
discrete energy balance to round-off, which is checked and reported.

Non-rectangular plates: an optional boolean `active` mask removes cells (holes, slots, notches,
cut corners; a cell is active when at least half of it is solid). Removed cells carry no unknown
temperature (NaN in the solution). Faces between an active and a removed cell are hole walls:
adiabatic, or convection `hole_h_w_m2k` to `hole_temperature_k` over the wall t x (cell edge), in
series with the half-cell conduction. Loads, sources and edge conditions act on active cells only.
The removed outline is a staircase on the grid, so curved edges converge at first order locally;
the grid-convergence estimate reports it.

Pure numerical module; no project or network dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

Side = Literal["w", "e", "s", "n"]


@dataclass
class EdgeBC:
    kind: Literal["adiabatic", "fixed", "convection"] = "adiabatic"
    temperature_k: float | None = None
    h_w_m2k: float = 0.0  # convection only, over the edge face (thickness x length)


@dataclass
class Load:
    """Distributed exchange g (W/m^2K per cell, shape ny x nx) with a fixed temperature."""
    name: str
    g: np.ndarray
    temperature_k: float


@dataclass
class PlateProblem:
    lx: float
    ly: float
    nx: int
    ny: int
    thickness: float
    conductivity: Callable[[np.ndarray], np.ndarray]  # T (ny x nx) -> k (ny x nx)
    loads: list[Load] = field(default_factory=list)
    source_w_m2: np.ndarray | None = None
    edges: dict[str, EdgeBC] = field(default_factory=dict)
    k_temperature_dependent: bool = False
    active: np.ndarray | None = None  # (ny, nx) bool; None = all cells
    hole_h_w_m2k: float = 0.0
    hole_temperature_k: float | None = None
    solid_fraction: np.ndarray | None = None  # (ny, nx) solid fraction behind `active` (for grid coarsening)


@dataclass
class PlateSolution:
    T: np.ndarray  # (ny, nx) kelvin
    x: np.ndarray  # cell-centre coordinates (nx,)
    y: np.ndarray  # (ny,)
    load_heat_w: dict[str, float]  # heat leaving the plate through each load (W, >0 = out of plate)
    edge_heat_w: dict[str, float]  # heat leaving through each edge
    hole_heat_w: float  # heat leaving through hole / notch walls
    source_w: float
    energy_balance_error: float  # |sum in - sum out| / max(|in|, |out|, tiny)
    iterations: int
    converged: bool


def validate_problem(pp: PlateProblem) -> list[str]:
    errs = []
    if not (pp.lx > 0 and pp.ly > 0 and pp.thickness > 0):
        errs.append("plate dimensions and thickness must be positive")
    if pp.nx < 2 or pp.ny < 2:
        errs.append("the grid needs at least 2 x 2 cells")
    for ld in pp.loads:
        if ld.g.shape != (pp.ny, pp.nx) or np.any(ld.g < 0) or not np.all(np.isfinite(ld.g)):
            errs.append(f"load '{ld.name}': conductance field must be finite, non-negative and match the grid")
    if pp.source_w_m2 is not None and pp.source_w_m2.shape != (pp.ny, pp.nx):
        errs.append("source field does not match the grid")
    act = _act(pp)
    if pp.active is not None and (pp.active.shape != (pp.ny, pp.nx) or not act.any()):
        errs.append("the active-cell mask must match the grid and contain at least one cell")
    if pp.hole_h_w_m2k < 0 or (pp.hole_h_w_m2k > 0 and pp.hole_temperature_k is None):
        errs.append("hole walls: convection needs h >= 0 and a fluid temperature")
    if act.any() and pp.active is not None and _components(act) > 1:
        errs.append("the plate falls apart into separate pieces; each piece needs its own model")
    for s, bc in pp.edges.items():
        if bc.kind == "fixed" and bc.temperature_k is None:
            errs.append(f"edge {s}: fixed temperature missing")
        if bc.kind == "convection" and (bc.h_w_m2k < 0 or bc.temperature_k is None):
            errs.append(f"edge {s}: convection needs h >= 0 and a fluid temperature")
    determinate = any(np.any((ld.g > 0) & act) for ld in pp.loads) or any(
        bc.kind == "fixed" or (bc.kind == "convection" and bc.h_w_m2k > 0) for bc in pp.edges.values()) or (
        pp.active is not None and pp.hole_h_w_m2k > 0)
    if not determinate:
        errs.append("no path to a fixed temperature: the plate temperature is undetermined (singular system)")
    return errs


def _act(pp: PlateProblem) -> np.ndarray:
    return np.ones((pp.ny, pp.nx), bool) if pp.active is None else pp.active.astype(bool)


def _components(act: np.ndarray) -> int:
    from scipy.ndimage import label
    return int(label(act)[1])


def _assemble(pp: PlateProblem, k: np.ndarray):
    nx, ny, t = pp.nx, pp.ny, pp.thickness
    act = _act(pp)
    dx, dy = pp.lx / nx, pp.ly / ny
    n = nx * ny
    idx = np.arange(n).reshape(ny, nx)
    diag = np.zeros((ny, nx))
    rhs = np.zeros((ny, nx))
    rows, cols, vals = [], [], []

    # interior faces, x direction: G = t dy / (dx/2k_i + dx/2k_j)
    gx = t * dy / (dx / (2 * k[:, :-1]) + dx / (2 * k[:, 1:])) * (act[:, :-1] & act[:, 1:])
    gy = t * dx / (dy / (2 * k[:-1, :]) + dy / (2 * k[1:, :])) * (act[:-1, :] & act[1:, :])
    for g, a, b in ((gx, idx[:, :-1], idx[:, 1:]), (gy, idx[:-1, :], idx[1:, :])):
        rows += [a.ravel(), b.ravel()]
        cols += [b.ravel(), a.ravel()]
        vals += [-g.ravel(), -g.ravel()]
    diag[:, :-1] += gx
    diag[:, 1:] += gx
    diag[:-1, :] += gy
    diag[1:, :] += gy

    area = dx * dy
    for ld in pp.loads:
        G = ld.g * area * act
        diag += G
        rhs += G * ld.temperature_k
    if pp.source_w_m2 is not None:
        rhs += pp.source_w_m2 * area * act
    # hole walls: active cell next to a removed cell (half-cell conduction in series with h over t x edge)
    hole_g = np.zeros((ny, nx))
    if pp.active is not None and pp.hole_h_w_m2k > 0:
        h = pp.hole_h_w_m2k
        for d, face, half in ((1, t * dy, dx / 2), (0, t * dx, dy / 2)):
            for sh in (1, -1):
                nb = np.roll(act, sh, axis=d)
                edge = np.ones_like(act)  # the outer boundary is handled by the edge conditions
                if d == 1:
                    edge[:, 0 if sh == 1 else -1] = False
                else:
                    edge[0 if sh == 1 else -1, :] = False
                wall = act & ~nb & edge
                hole_g += wall / (half / (k * face) + 1 / (h * face))
        diag += hole_g
        rhs += hole_g * pp.hole_temperature_k

    edge_g: dict[str, np.ndarray] = {}
    for side, bc in pp.edges.items():
        if bc.kind == "adiabatic":
            continue
        if side in ("w", "e"):
            kk = k[:, 0] if side == "w" else k[:, -1]
            face, half = t * dy, dx / 2
        else:
            kk = k[0, :] if side == "s" else k[-1, :]
            face, half = t * dx, dy / 2
        r = half / (kk * face)
        if bc.kind == "convection":
            if bc.h_w_m2k <= 0:
                continue
            r = r + 1 / (bc.h_w_m2k * face)
        sl = {"w": (slice(None), 0), "e": (slice(None), -1), "s": (0, slice(None)), "n": (-1, slice(None))}[side]
        g = act[sl] / r
        edge_g[side] = g
        diag[sl] += g
        rhs[sl] += g * bc.temperature_k
    diag[~act] = 1.0  # removed cells: identity rows, solution discarded
    rhs[~act] = 0.0
    rows.append(idx.ravel())
    cols.append(idx.ravel())
    vals.append(diag.ravel())
    A = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
    return A, rhs.ravel(), edge_g, hole_g


def solve_plate(pp: PlateProblem, tol_k: float = 1e-6, max_iter: int = 50, initial_k: float | None = None) -> PlateSolution:
    errs = validate_problem(pp)
    if errs:
        raise ValueError("; ".join(errs))
    T0 = initial_k if initial_k is not None else np.mean([ld.temperature_k for ld in pp.loads] or [300.0])
    T = np.full((pp.ny, pp.nx), float(T0))
    act = _act(pp)
    converged, it = False, 0
    for it in range(1, max_iter + 1):
        k = pp.conductivity(T)
        A, b, edge_g, hole_g = _assemble(pp, k)
        Tn = spla.spsolve(A.tocsc(), b).reshape(pp.ny, pp.nx)
        Tn[~act] = float(np.mean(Tn[act]))  # keep k(T) finite in removed cells
        delta = float(np.max(np.abs(Tn - T)))
        T = Tn
        if not pp.k_temperature_dependent or delta < tol_k:
            converged = True
            break
    dx, dy = pp.lx / pp.nx, pp.ly / pp.ny
    area = dx * dy
    load_heat = {ld.name: float(np.sum(ld.g * area * act * (T - ld.temperature_k))) for ld in pp.loads}
    edge_heat = {}
    for side, g in edge_g.items():
        sl = {"w": T[:, 0], "e": T[:, -1], "s": T[0, :], "n": T[-1, :]}[side]
        edge_heat[side] = float(np.sum(g * (sl - pp.edges[side].temperature_k)))
    hole = float(np.sum(hole_g * (T - pp.hole_temperature_k))) if hole_g.any() else 0.0
    q = float(np.sum(pp.source_w_m2 * act) * area) if pp.source_w_m2 is not None else 0.0
    out = sum(load_heat.values()) + sum(edge_heat.values()) + hole
    scale = max(abs(q), sum(abs(v) for v in load_heat.values()) + sum(abs(v) for v in edge_heat.values()) + abs(hole), 1e-12)
    T = np.where(act, T, np.nan)
    return PlateSolution(
        T=T, x=(np.arange(pp.nx) + 0.5) * dx, y=(np.arange(pp.ny) + 0.5) * dy,
        load_heat_w=load_heat, edge_heat_w=edge_heat, hole_heat_w=hole, source_w=q,
        energy_balance_error=abs(q - out) / scale, iterations=it, converged=converged,
    )


@dataclass
class PlateStep:
    T: np.ndarray  # (ny, nx) kelvin, NaN in removed cells
    load_heat_w: dict[str, float]
    edge_heat_w: dict[str, float]
    hole_heat_w: float
    source_w: float
    stored_w: float  # rate of change of stored energy over the step, sum C (T - T_old) / h


def step_plate(pp: PlateProblem, T_old: np.ndarray, capacitance_j_k: np.ndarray, h: float,
               cache: dict | None = None) -> PlateStep:
    """One backward-Euler step of the transient plate equation

        rho c t dT/dt = div(k t grad T) - sum_j g_j (T - T_j) + q''

    with per-cell heat capacity `capacitance_j_k` (J/K, shape ny x nx) and step h (s):
    (A + C/h) T = b + C/h T_old, all boundary data taken at the end of the step. k(T) is evaluated at T_old
    (lagged one step, so each step is a single linear solve). The discrete energy balance
    source - outflow = stored holds to round-off.

    With a `cache` dict (one per stepping sequence: same grid, mask and capacity), the step is solved for the
    increment T - T_old by CG preconditioned with a kept sparse factor of an earlier step's matrix (_kept_factor_solve):
    over a transient the matrix changes only through the boundary data, the step h and k(T), so the old factor is a
    nearly exact preconditioner and one factorisation serves many steps."""
    errs = validate_problem(pp)
    if errs:
        raise ValueError("; ".join(errs))
    if not h > 0:
        raise ValueError("time step must be positive")
    act = _act(pp)
    To = np.where(act, T_old, 0.0)
    k = pp.conductivity(np.where(act, T_old, np.nanmean(T_old[act])))
    A, b, edge_g, hole_g = _assemble(pp, k)
    C = np.where(act, capacitance_j_k, 0.0)
    M = A + sp.diags((C / h).ravel())
    rhs = b + (C / h * To).ravel()
    # direct solve (energy balance to round-off); large grids: Jacobi-preconditioned CG warm-started from T_old
    # (symmetric positive definite, weighted by C/h), with the direct solve as the fallback
    if cache is not None:  # M is symmetric: its CSR arrays read as CSC are M itself (no conversion)
        Mc = sp.csc_matrix((M.data, M.indices, M.indptr), shape=M.shape)
        T = (To.ravel() + _kept_factor_solve(Mc, rhs - M @ To.ravel(), cache)).reshape(pp.ny, pp.nx)
    else:
        x, info = None, 1
        if pp.nx * pp.ny > 20_000:
            x, info = spla.cg(M, rhs, x0=To.ravel(), rtol=1e-12, atol=0.0, maxiter=4000, M=sp.diags(1.0 / M.diagonal()))
        T = (x if info == 0 else spla.spsolve(M.tocsc(), rhs)).reshape(pp.ny, pp.nx)
    area = pp.lx * pp.ly / (pp.nx * pp.ny)
    load_heat = {ld.name: float(np.sum(ld.g * area * act * (T - ld.temperature_k))) for ld in pp.loads}
    edge_heat = {}
    for side, g in edge_g.items():
        sl = {"w": T[:, 0], "e": T[:, -1], "s": T[0, :], "n": T[-1, :]}[side]
        edge_heat[side] = float(np.sum(g * (sl - pp.edges[side].temperature_k)))
    hole = float(np.sum(hole_g * (T - pp.hole_temperature_k))) if hole_g.any() else 0.0
    q = float(np.sum(pp.source_w_m2 * act) * area) if pp.source_w_m2 is not None else 0.0
    stored = float(np.sum(C * (T - To)) / h)
    return PlateStep(T=np.where(act, T, np.nan), load_heat_w=load_heat, edge_heat_w=edge_heat, hole_heat_w=hole,
                     source_w=q, stored_w=stored)


KEPT_FACTOR_RTOL = 1e-13  # CG on the step increment: relative residual reached before the solution is accepted
REFACTOR_ITERATIONS = 10  # refactor when CG preconditioned by the kept factor needs more iterations than this


def _pcg(M: sp.csc_matrix, b: np.ndarray, prec, maxiter: int) -> tuple[np.ndarray | None, int]:
    """Preconditioned conjugate gradients from x = 0 to ||b - M x|| <= KEPT_FACTOR_RTOL ||b||; (None, n) when it
    does not get there in `maxiter` iterations. The true residual is checked before a solution is accepted."""
    x = np.zeros_like(b)
    bn = float(np.linalg.norm(b))
    if bn == 0.0:
        return x, 0
    tol = KEPT_FACTOR_RTOL * bn
    r = b.copy()
    z = prec(r)
    p = z.copy()
    rz = float(r @ z)
    for k in range(1, maxiter + 1):
        q = M @ p
        a = rz / float(p @ q)
        x += a * p
        r -= a * q
        if np.linalg.norm(r) <= tol:
            return (x, k) if np.linalg.norm(b - M @ x) <= 10 * tol else (None, k)
        z = prec(r)
        rz, rz_old = float(r @ z), rz
        p = z + (rz / rz_old) * p
    return None, maxiter


def _kept_factor_solve(M: sp.csc_matrix, b: np.ndarray, cache: dict) -> np.ndarray:
    """Solve M x = b (M symmetric positive definite) by CG preconditioned with the sparse factor kept in `cache`;
    when that needs more than REFACTOR_ITERATIONS iterations (or no factor is kept yet, or the sparsity pattern
    changed), M itself is factored, kept, and used directly. Counts: cache["factorizations"], cache["cg_iterations"]."""
    lu, pat = cache.get("lu"), (M.shape, M.nnz)
    if lu is not None and cache.get("pattern") == pat:
        x, k = _pcg(M, b, lu.solve, REFACTOR_ITERATIONS)
        cache["cg_iterations"] = cache.get("cg_iterations", 0) + k
        if x is not None:
            return x
    lu = spla.splu(M, permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0, options={"SymmetricMode": True})
    cache.update(lu=lu, pattern=pat, factorizations=cache.get("factorizations", 0) + 1)
    x = lu.solve(b)
    if not np.all(np.isfinite(x)):  # pivot-free factor failed: fall back to the pivoting direct solve
        cache.pop("lu")
        x = spla.spsolve(M, b)
    return x


def wall_faces(active: np.ndarray) -> tuple[int, int]:
    """Number of hole-wall faces normal to x and to y (active cell next to a removed cell, inside the grid)."""
    a = active.astype(bool)
    fx = int((a[:, :-1] ^ a[:, 1:]).sum())
    fy = int((a[:-1, :] ^ a[1:, :]).sum())
    return fx, fy


def coarsen(T: np.ndarray) -> np.ndarray:
    """Area-average 2 x 2 blocks of a cell-centred field (for grid-convergence comparison); NaN (removed)
    cells are left out, and a block of removed cells stays NaN."""
    ny, nx = T.shape
    b = T[: ny - ny % 2, : nx - nx % 2].reshape(ny // 2, 2, nx // 2, 2)
    if not np.isnan(b).any():
        return b.mean(axis=(1, 3))
    with np.errstate(invalid="ignore"):
        n = (~np.isnan(b)).sum(axis=(1, 3))
        return np.where(n > 0, np.nansum(b, axis=(1, 3)) / np.maximum(n, 1), np.nan)


def rect_mask(lx: float, ly: float, nx: int, ny: int, x0: float, x1: float, y0: float, y1: float) -> np.ndarray:
    """Fraction of each cell covered by the rectangle [x0,x1] x [y0,y1] (exact area overlap)."""
    dx, dy = lx / nx, ly / ny
    xe = np.arange(nx + 1) * dx
    ye = np.arange(ny + 1) * dy
    fx = np.clip(np.minimum(xe[1:], x1) - np.maximum(xe[:-1], x0), 0, None) / dx
    fy = np.clip(np.minimum(ye[1:], y1) - np.maximum(ye[:-1], y0), 0, None) / dy
    return np.outer(fy, fx)
