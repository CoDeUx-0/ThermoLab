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


@dataclass
class PlateSolution:
    T: np.ndarray  # (ny, nx) kelvin
    x: np.ndarray  # cell-centre coordinates (nx,)
    y: np.ndarray  # (ny,)
    load_heat_w: dict[str, float]  # heat leaving the plate through each load (W, >0 = out of plate)
    edge_heat_w: dict[str, float]  # heat leaving through each edge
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
    for s, bc in pp.edges.items():
        if bc.kind == "fixed" and bc.temperature_k is None:
            errs.append(f"edge {s}: fixed temperature missing")
        if bc.kind == "convection" and (bc.h_w_m2k < 0 or bc.temperature_k is None):
            errs.append(f"edge {s}: convection needs h >= 0 and a fluid temperature")
    determinate = any(np.any(ld.g > 0) for ld in pp.loads) or any(
        bc.kind == "fixed" or (bc.kind == "convection" and bc.h_w_m2k > 0) for bc in pp.edges.values())
    if not determinate:
        errs.append("no path to a fixed temperature: the plate temperature is undetermined (singular system)")
    return errs


def _assemble(pp: PlateProblem, k: np.ndarray):
    nx, ny, t = pp.nx, pp.ny, pp.thickness
    dx, dy = pp.lx / nx, pp.ly / ny
    n = nx * ny
    idx = np.arange(n).reshape(ny, nx)
    diag = np.zeros((ny, nx))
    rhs = np.zeros((ny, nx))
    rows, cols, vals = [], [], []

    # interior faces, x direction: G = t dy / (dx/2k_i + dx/2k_j)
    gx = t * dy / (dx / (2 * k[:, :-1]) + dx / (2 * k[:, 1:]))
    gy = t * dx / (dy / (2 * k[:-1, :]) + dy / (2 * k[1:, :]))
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
        G = ld.g * area
        diag += G
        rhs += G * ld.temperature_k
    if pp.source_w_m2 is not None:
        rhs += pp.source_w_m2 * area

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
        g = 1 / r
        edge_g[side] = g
        sl = {"w": (slice(None), 0), "e": (slice(None), -1), "s": (0, slice(None)), "n": (-1, slice(None))}[side]
        diag[sl] += g
        rhs[sl] += g * bc.temperature_k
    rows.append(idx.ravel())
    cols.append(idx.ravel())
    vals.append(diag.ravel())
    A = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
    return A, rhs.ravel(), edge_g


def solve_plate(pp: PlateProblem, tol_k: float = 1e-6, max_iter: int = 50, initial_k: float | None = None) -> PlateSolution:
    errs = validate_problem(pp)
    if errs:
        raise ValueError("; ".join(errs))
    T0 = initial_k if initial_k is not None else np.mean([ld.temperature_k for ld in pp.loads] or [300.0])
    T = np.full((pp.ny, pp.nx), float(T0))
    converged, it = False, 0
    for it in range(1, max_iter + 1):
        k = pp.conductivity(T)
        A, b, edge_g = _assemble(pp, k)
        Tn = spla.spsolve(A.tocsc(), b).reshape(pp.ny, pp.nx)
        delta = float(np.max(np.abs(Tn - T)))
        T = Tn
        if not pp.k_temperature_dependent or delta < tol_k:
            converged = True
            break
    dx, dy = pp.lx / pp.nx, pp.ly / pp.ny
    area = dx * dy
    load_heat = {ld.name: float(np.sum(ld.g * area * (T - ld.temperature_k))) for ld in pp.loads}
    edge_heat = {}
    for side, g in edge_g.items():
        sl = {"w": T[:, 0], "e": T[:, -1], "s": T[0, :], "n": T[-1, :]}[side]
        edge_heat[side] = float(np.sum(g * (sl - pp.edges[side].temperature_k)))
    q = float(np.sum(pp.source_w_m2) * area) if pp.source_w_m2 is not None else 0.0
    out = sum(load_heat.values()) + sum(edge_heat.values())
    scale = max(abs(q), sum(abs(v) for v in load_heat.values()) + sum(abs(v) for v in edge_heat.values()), 1e-12)
    return PlateSolution(
        T=T, x=(np.arange(pp.nx) + 0.5) * dx, y=(np.arange(pp.ny) + 0.5) * dy,
        load_heat_w=load_heat, edge_heat_w=edge_heat, source_w=q,
        energy_balance_error=abs(q - out) / scale, iterations=it, converged=converged,
    )


def coarsen(T: np.ndarray) -> np.ndarray:
    """Area-average 2 x 2 blocks of a cell-centred field (for grid-convergence comparison)."""
    ny, nx = T.shape
    return T[: ny - ny % 2, : nx - nx % 2].reshape(ny // 2, 2, nx // 2, 2).mean(axis=(1, 3))


def rect_mask(lx: float, ly: float, nx: int, ny: int, x0: float, x1: float, y0: float, y1: float) -> np.ndarray:
    """Fraction of each cell covered by the rectangle [x0,x1] x [y0,y1] (exact area overlap)."""
    dx, dy = lx / nx, ly / ny
    xe = np.arange(nx + 1) * dx
    ye = np.arange(ny + 1) * dy
    fx = np.clip(np.minimum(xe[1:], x1) - np.maximum(xe[:-1], x0), 0, None) / dx
    fy = np.clip(np.minimum(ye[1:], y1) - np.maximum(ye[:-1], y0), 0, None) / dy
    return np.outer(fy, fx)
