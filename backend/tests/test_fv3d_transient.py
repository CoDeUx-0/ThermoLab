"""Transient 3D block step (backward Euler): exact discrete decay, the 1D slab series solution, energy
balance on the direct and CG paths, and the steady limit."""

import math

import numpy as np
import pytest

from thermolab.engine import fv3d
from thermolab.engine.fv3d import BlockProblem, FaceFlux, FaceLoad, face_shape, solve_block, step_block


def const_k(k):
    return lambda T: np.full_like(T, k)


def full(pp, face, v):
    return np.full(face_shape(pp, face), v)


def test_uniform_block_follows_the_exact_backward_euler_decay():
    """2 x 2 x 2 cells, the same exchange g on all six faces: every cell is a corner cell with one face of each
    orientation, so a uniform field stays uniform and decays exactly as
    T_n - T_a = (T_0 - T_a) / (1 + G_c h / C_c)^n, with G_c the series conductance (half cell + 1/g) of its
    three faces."""
    lx, ly, lz, k, g, Ta, T0, rho_c = 0.02, 0.03, 0.012, 4.0, 25.0, 300.0, 360.0, 1.8e6
    pp = BlockProblem(lx=lx, ly=ly, lz=lz, nx=2, ny=2, nz=2, conductivity=const_k(k))
    pp.loads = [FaceLoad(f, f, full(pp, f, g), Ta) for f in fv3d.FACES]
    dx, dy, dz = lx / 2, ly / 2, lz / 2
    Gc = sum(1.0 / (d / 2 / (k * a) + 1.0 / (g * a)) for d, a in ((dx, dy * dz), (dy, dx * dz), (dz, dx * dy)))
    Cc = rho_c * dx * dy * dz
    C = np.full((2, 2, 2), Cc)
    T, h = np.full((2, 2, 2), T0), 15.0
    for n in range(1, 21):
        s = step_block(pp, T, C, h)
        T = s.T
        assert np.allclose(T, Ta + (T0 - Ta) / (1 + Gc * h / Cc) ** n, rtol=0, atol=1e-10)
        assert s.energy_balance_error < 1e-12
        assert s.stored_w == pytest.approx(-sum(s.load_heat_w), rel=1e-12)


def _slab_series(z, t, L, alpha, n_terms=200):
    """Slab 0 <= z <= L, adiabatic at z = 0, held at 0 at z = L, initially 1."""
    out = np.zeros_like(z)
    for n in range(n_terms):
        lam = (2 * n + 1) * math.pi / (2 * L)
        out += 4 * (-1) ** n / ((2 * n + 1) * math.pi) * np.cos(lam * z) * math.exp(-alpha * lam ** 2 * t)
    return out


def test_slab_matches_the_analytical_series_and_converges():
    """1D transient slab (other faces adiabatic) from a uniform start, face z = L held: error against the
    Fourier series falls with dz/2, h/4 (second order in space, first in time)."""
    L, k, rho_c, Ts, T0 = 0.01, 20.0, 3.5e6, 300.0, 340.0
    alpha = k / rho_c
    t_end = 0.15 * L ** 2 / alpha  # Fourier number 0.15
    errs = []
    for nz, steps in ((10, 10), (20, 40), (40, 160)):
        pp = BlockProblem(lx=0.004, ly=0.004, lz=L, nx=2, ny=2, nz=nz, conductivity=const_k(k))
        pp.loads = [FaceLoad("held", "zmax", full(pp, "zmax", np.inf), Ts)]
        C = np.full((nz, 2, 2), rho_c * 0.004 * 0.004 * L / (4 * nz))
        T = np.full((nz, 2, 2), T0)
        for _ in range(steps):
            s = step_block(pp, T, C, t_end / steps)
            assert s.energy_balance_error < 1e-10
            T = s.T
        z = (np.arange(nz) + 0.5) * L / nz
        exact = Ts + (T0 - Ts) * _slab_series(z, t_end, L, alpha)
        errs.append(float(np.max(np.abs(T[:, 0, 0] - exact))))
    assert errs[-1] < 1.5e-3 * (T0 - Ts)  # < 0.15 % of the initial difference
    assert errs[0] / errs[1] > 3.0 and errs[1] / errs[2] > 3.0


@pytest.mark.parametrize("n", [(8, 6, 5), (24, 20, 16)])  # direct and CG paths (DIRECT_MAX = 6000)
def test_step_conserves_energy_with_mixed_exchange(n):
    nx, ny, nz = n
    pp = BlockProblem(lx=0.03, ly=0.025, lz=0.01, nx=nx, ny=ny, nz=nz, conductivity=const_k(3.0))
    g = full(pp, "zmax", 12.0)
    g[: ny // 2, : nx // 2] = np.inf  # part of the face held
    pp.loads = [FaceLoad("top", "zmax", g, 305.0), FaceLoad("side", "xmin", full(pp, "xmin", 30.0), 295.0)]
    q = np.zeros(face_shape(pp, "zmin"))
    q[1:3, 1:4] = 2e4
    pp.fluxes = [FaceFlux("in", "zmin", q)]
    pp.source_w_m3 = np.full((nz, ny, nx), 5e4)
    C = np.full((nz, ny, nx), 2e6 * 0.03 * 0.025 * 0.01 / (nx * ny * nz))
    T = np.full((nz, ny, nx), 300.0)
    worst = 0.0
    for _ in range(5):
        s = step_block(pp, T, C, 2.0)
        T = s.T
        worst = max(worst, s.energy_balance_error)
        assert s.source_w + sum(s.flux_heat_w) - sum(s.load_heat_w) == pytest.approx(s.stored_w, rel=1e-8, abs=1e-9)
    assert worst < 1e-9
    assert (s.cg_iterations is None) == (nx * ny * nz <= fv3d.DIRECT_MAX)


def test_long_steps_reach_the_steady_field():
    pp = BlockProblem(lx=0.02, ly=0.02, lz=0.008, nx=10, ny=10, nz=6, conductivity=const_k(5.0))
    pp.loads = [FaceLoad("conv", "zmax", full(pp, "zmax", 50.0), 300.0)]
    pp.fluxes = [FaceFlux("in", "zmin", full(pp, "zmin", 3e3))]
    steady = solve_block(pp).T
    C = np.full((6, 10, 10), 1e-3)
    T = np.full((6, 10, 10), 300.0)
    for _ in range(60):
        T = step_block(pp, T, C, 50.0).T
    assert np.max(np.abs(T - steady)) < 1e-6


def test_step_validation():
    pp = BlockProblem(lx=0.01, ly=0.01, lz=0.01, nx=2, ny=2, nz=2, conductivity=const_k(1.0))
    T = np.full((2, 2, 2), 300.0)
    s = step_block(pp, T, np.ones((2, 2, 2)), 1.0)  # insulated: no fixed temperature needed in a transient
    assert np.allclose(s.T, 300.0)
    with pytest.raises(ValueError, match="heat capacity"):
        step_block(pp, T, np.zeros((2, 2, 2)), 1.0)
    with pytest.raises(ValueError, match="time step"):
        step_block(pp, T, np.ones((2, 2, 2)), 0.0)


def test_kept_factor_preconditioner_matches_the_plain_solve():
    """The cached-factor CG path (transient runs) gives the same steps as Jacobi CG while the boundary data
    drift, refactoring only when needed."""
    nx, ny, nz = 24, 20, 16
    C = np.full((nz, ny, nx), 2e6 * 0.03 * 0.025 * 0.01 / (nx * ny * nz))
    Ta, Tb = np.full((nz, ny, nx), 300.0), np.full((nz, ny, nx), 300.0)
    cache: dict = {}
    for n in range(12):
        pp = BlockProblem(lx=0.03, ly=0.025, lz=0.01, nx=nx, ny=ny, nz=nz, conductivity=const_k(3.0))
        pp.loads = [FaceLoad("top", "zmax", full(pp, "zmax", 10.0 + n), 300.0 + 0.5 * n)]
        pp.source_w_m3 = np.full((nz, ny, nx), 4e4)
        a = step_block(pp, Ta, C, 3.0)
        b = step_block(pp, Tb, C, 3.0, cache)
        Ta, Tb = a.T, b.T
        assert np.max(np.abs(Ta - Tb)) < 1e-8 and b.energy_balance_error < 1e-10
        assert b.cg_iterations < a.cg_iterations
    assert 1 <= cache["factorizations"] < 12
