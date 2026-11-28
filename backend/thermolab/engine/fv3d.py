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

Linear solve: sparse direct (SuperLU) for small grids; above DIRECT_MAX unknowns, conjugate
gradients with a Jacobi preconditioner (the matrix is symmetric positive definite) to a relative
residual of 1e-12, falling back to the direct solver if CG does not converge.
"""

from __future__ import annotations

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
    if not any(np.any(ld.g > 0) for ld in pp.loads):
        errs.append("no path to a fixed temperature: the block temperature is undetermined (singular system)")
    return errs


def _kxyz(k):
    return tuple(k) if isinstance(k, (tuple, list)) else (k, k, k)


def _linear_solve(A: sp.csr_matrix, b: np.ndarray, x0: np.ndarray | None = None) -> np.ndarray:
    if A.shape[0] <= DIRECT_MAX:
        return spla.spsolve(A.tocsc(), b)
    d = A.diagonal()
    M = spla.LinearOperator(A.shape, lambda v: v / d)
    x, info = spla.cg(A, b, x0=x0, rtol=1e-12, atol=0.0, maxiter=20 * int(round(A.shape[0] ** (1 / 3))) + 2000, M=M)
    if info != 0:
        return spla.spsolve(A.tocsc(), b)
    return x


def _assemble(pp: BlockProblem, k):
    kx, ky, kz = _kxyz(k)
    nx, ny, nz = pp.nx, pp.ny, pp.nz
    dx, dy, dz = pp.lx / nx, pp.ly / ny, pp.lz / nz
    n = nx * ny * nz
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
        rows += [idx[a].ravel(), idx[b].ravel()]
        cols += [idx[b].ravel(), idx[a].ravel()]
        vals += [-g.ravel(), -g.ravel()]
        diag[a] += g
        diag[b] += g
    vol = dx * dy * dz
    if pp.source_w_m3 is not None:
        rhs += pp.source_w_m3 * vol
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
        Gh = {"x": kx, "y": ky, "z": kz}[f[0]][sl] * area / half
        shape = Gh.shape
        Q = sum((fl.q * area for fl in fls), np.zeros(shape))
        gA = [np.where(np.isinf(pp.loads[i].g), 0.0, pp.loads[i].g * area) for i in lds]
        S = sum(gA, np.zeros(shape))
        ST = sum((g * pp.loads[i].temperature_k for g, i in zip(gA, lds)), np.zeros(shape))
        held = np.zeros(shape, bool)
        T_held = np.zeros(shape)
        held_by = np.full(shape, -1)
        for i in lds:
            m = np.isinf(pp.loads[i].g) & ~held
            T_held[m] = pp.loads[i].temperature_k
            held_by[m] = i
            held |= m
        D = Gh + S
        diag[sl] += np.where(held, Gh, Gh * S / D)
        rhs[sl] += np.where(held, Gh * T_held, Gh * (ST + Q) / D)
        faces[f] = (sl, Gh, Q, gA, lds, S, ST, held, T_held, held_by)
    load_g = faces
    rows.append(idx.ravel())
    cols.append(idx.ravel())
    vals.append(diag.ravel())
    A = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
    return A, rhs.ravel(), load_g


def solve_block(pp: BlockProblem, tol_k: float = 1e-6, max_iter: int = 50, initial_k: float | None = None) -> BlockSolution:
    errs = validate_block(pp)
    if errs:
        raise ValueError("; ".join(errs))
    T0 = initial_k if initial_k is not None else np.mean([ld.temperature_k for ld in pp.loads])
    T = np.full((pp.nz, pp.ny, pp.nx), float(T0))
    converged, it = False, 0
    for it in range(1, max_iter + 1):
        A, b, load_g = _assemble(pp, pp.conductivity(T))
        Tn = _linear_solve(A, b, T.ravel()).reshape(T.shape)
        delta = float(np.max(np.abs(Tn - T)))
        T = Tn
        if not pp.k_temperature_dependent or delta < tol_k:
            converged = True
            break
    load_heat = [0.0] * len(pp.loads)
    face_T = {}
    for f, (sl, Gh, Q, gA, lds, S, ST, held, T_held, held_by) in load_g.items():
        Tc = T[sl]
        Tf = np.where(held, T_held, (Gh * Tc + ST + Q) / (Gh + S))
        face_T[f] = Tf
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
        _, area, _ = _face_geom(pp, fl.face)
        flux_heat.append(float(np.sum(fl.q) * area))
    vol = pp.lx * pp.ly * pp.lz / (pp.nx * pp.ny * pp.nz)
    q = float(np.sum(pp.source_w_m3) * vol) if pp.source_w_m3 is not None else 0.0
    inflow = q + sum(flux_heat)
    out = sum(load_heat)
    scale = max(abs(q) + sum(abs(v) for v in flux_heat), sum(abs(v) for v in load_heat), 1e-12)
    dx, dy, dz = pp.lx / pp.nx, pp.ly / pp.ny, pp.lz / pp.nz
    return BlockSolution(T=T, x=(np.arange(pp.nx) + 0.5) * dx, y=(np.arange(pp.ny) + 0.5) * dy,
                         z=(np.arange(pp.nz) + 0.5) * dz, load_heat_w=load_heat, face_temperature_k=face_T, flux_heat_w=flux_heat, source_w=q,
                         energy_balance_error=abs(inflow - out) / scale, iterations=it, converged=converged)


def coarsen3(T: np.ndarray) -> np.ndarray:
    nz, ny, nx = T.shape
    return T[: nz - nz % 2, : ny - ny % 2, : nx - nx % 2].reshape(nz // 2, 2, ny // 2, 2, nx // 2, 2).mean(axis=(1, 3, 5))


def coarsen_face(a: np.ndarray) -> np.ndarray:
    """Area-average 2x2 blocks of a face array (inf stays inf when any member is inf)."""
    r, c = a.shape
    b = a[: r - r % 2, : c - c % 2].reshape(r // 2, 2, c // 2, 2)
    inf = np.isinf(b).any(axis=(1, 3))
    with np.errstate(invalid="ignore"):
        m = np.where(np.isinf(b), 0.0, b).mean(axis=(1, 3))
    return np.where(inf, np.inf, m)
