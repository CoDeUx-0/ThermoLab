"""Plan-view outline of a component with through-thickness cut-outs (holes, slots, notches, cut corners).

All coordinates are local to the component footprint: x from its left edge (0..lx), y from its front
edge (0..ly). Cut-outs are rectangles or circles and may extend past the outline. Areas and wall lengths
are computed by dense sampling (relative error ~1e-4), which is ample for convection areas and
capacitance; the FV grids use the exact per-cell solid fraction from sub-sampling instead.
"""

from __future__ import annotations

import numpy as np

from ..model import Component, Cutout

SIDES = ("left", "right", "front", "back")


def inside(cuts: list[Cutout], x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """True where (x, y) lies inside any cut-out."""
    out = np.zeros(np.broadcast(x, y).shape, bool)
    for c in cuts:
        if c.shape == "circle":
            r = c.width_m / 2
            out |= (x - c.center_x_m) ** 2 + (y - c.center_y_m) ** 2 < r * r
        else:
            out |= (np.abs(x - c.center_x_m) < c.width_m / 2) & (np.abs(y - c.center_y_m) < c.height_m / 2)
    return out


def solid_fraction(c: Component, nx: int, ny: int, sub: int = 6) -> np.ndarray:
    """(ny, nx) fraction of each cell that is solid (not cut out), by sub-sampling each cell sub x sub."""
    lx, ly = c.size_m.x, c.size_m.y
    if not c.cutouts:
        return np.ones((ny, nx))
    xs = (np.arange(nx * sub) + 0.5) * lx / (nx * sub)
    ys = (np.arange(ny * sub) + 0.5) * ly / (ny * sub)
    X, Y = np.meshgrid(xs, ys)
    solid = ~inside(c.cutouts, X, Y)
    return solid.reshape(ny, sub, nx, sub).mean(axis=(1, 3))


def _samples(lx: float, ly: float, n: int = 1600):
    s = max(lx, ly) / n
    nx, ny = max(8, int(lx / s)), max(8, int(ly / s))
    return nx, ny


def solid_area(c: Component) -> float:
    lx, ly = c.size_m.x, c.size_m.y
    if not c.cutouts:
        return lx * ly
    nx, ny = _samples(lx, ly)
    return float(solid_fraction(c, nx, ny, sub=1).mean() * lx * ly)


def _boundary_points(cut: Cutout, ds: float):
    """Points and segment lengths along a cut-out's boundary."""
    if cut.shape == "circle":
        r = cut.width_m / 2
        n = max(64, int(2 * np.pi * r / ds))
        a = (np.arange(n) + 0.5) * 2 * np.pi / n
        return cut.center_x_m + r * np.cos(a), cut.center_y_m + r * np.sin(a), np.full(n, 2 * np.pi * r / n)
    w, h = cut.width_m, cut.height_m
    xs, ys, ls = [], [], []
    for (x0, y0, x1, y1) in ((-w, -h, w, -h), (w, -h, w, h), (w, h, -w, h), (-w, h, -w, -h)):
        length = np.hypot(x1 - x0, y1 - y0) / 2
        n = max(16, int(length / ds))
        t = (np.arange(n) + 0.5) / n
        xs.append(cut.center_x_m + (x0 + (x1 - x0) * t) / 2)
        ys.append(cut.center_y_m + (y0 + (y1 - y0) * t) / 2)
        ls.append(np.full(n, length / n))
    return np.concatenate(xs), np.concatenate(ys), np.concatenate(ls)


def wall_lengths(c: Component) -> dict[str, float]:
    """Plan-view wall length per outer side (left/right/front/back) that remains solid, and 'cutouts': the
    length of cut-out walls inside the part (hole and notch walls exposed to air)."""
    lx, ly = c.size_m.x, c.size_m.y
    out = {"left": ly, "right": ly, "front": lx, "back": lx, "cutouts": 0.0}
    if not c.cutouts:
        return out
    ds = max(lx, ly) / 4000
    n = 4000
    tx = (np.arange(n) + 0.5) / n
    eps = ds * 1e-3
    for side, (x, y, L) in {"left": (np.full(n, eps), tx * ly, ly), "right": (np.full(n, lx - eps), tx * ly, ly),
                            "front": (tx * lx, np.full(n, eps), lx), "back": (tx * lx, np.full(n, ly - eps), lx)}.items():
        out[side] = float((~inside(c.cutouts, x, y)).mean() * L)
    for i, cut in enumerate(c.cutouts):
        x, y, ln = _boundary_points(cut, ds)
        keep = (x > 0) & (x < lx) & (y > 0) & (y < ly)
        others = [o for j, o in enumerate(c.cutouts) if j != i]
        if others:
            keep &= ~inside(others, x, y)
        out["cutouts"] += float(ln[keep].sum())
    return out


def validate_cutouts(c: Component) -> list[tuple[int, str]]:
    """(index, message) for invalid cut-outs; index -1 for the component as a whole."""
    errs = []
    lx, ly = c.size_m.x, c.size_m.y
    for i, cut in enumerate(c.cutouts):
        if not cut.width_m > 0 or (cut.shape == "rect" and not cut.height_m > 0):
            errs.append((i, "cut-out size must be positive"))
            continue
        hw = cut.width_m / 2
        hh = hw if cut.shape == "circle" else cut.height_m / 2
        if cut.center_x_m + hw <= 0 or cut.center_x_m - hw >= lx or cut.center_y_m + hh <= 0 or cut.center_y_m - hh >= ly:
            errs.append((i, "cut-out lies entirely outside the part"))
    if c.cutouts and not errs and solid_area(c) < 0.05 * lx * ly:
        errs.append((-1, "cut-outs remove more than 95 % of the part"))
    return errs
