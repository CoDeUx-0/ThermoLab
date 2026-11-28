"""2D finite-volume plate conduction: analytical solutions, convergence order and an independent
finite-element cross-check (scikit-fem)."""

import math

import numpy as np
import pytest

from thermolab.engine.fv2d import EdgeBC, Load, PlateProblem, coarsen, rect_mask, solve_plate


def const_k(k):
    return lambda T: np.full_like(T, k)


def fin_strip(nx, h=10.0, k=200.0, t=0.002, L=0.1, W=0.01, Tb=350.0, Ta=300.0):
    pp = PlateProblem(lx=L, ly=W, nx=nx, ny=2, thickness=t, conductivity=const_k(k),
                      loads=[Load("faces", np.full((2, nx), 2 * h), Ta)],
                      edges={"w": EdgeBC("fixed", Tb)})
    return pp, solve_plate(pp)


def test_fin_equation_matches_analytical_and_is_second_order():
    """Straight fin, fixed base, both faces convecting, adiabatic tip (Incropera Eq. 3.80/3.81)."""
    h, k, t, L, W, Tb, Ta = 10.0, 200.0, 0.002, 0.1, 0.01, 350.0, 300.0
    m = math.sqrt(2 * h / (k * t))
    errs = []
    for nx in (25, 50, 100):
        pp, s = fin_strip(nx)
        exact = Ta + (Tb - Ta) * np.cosh(m * (L - s.x)) / math.cosh(m * L)
        errs.append(np.max(np.abs(s.T[0] - exact)))
        assert s.energy_balance_error < 1e-10
    assert errs[-1] < 2e-3  # K, on a 50 K excess
    assert 3.5 < errs[0] / errs[1] < 4.5 and 3.5 < errs[1] / errs[2] < 4.5  # second order
    # base heat flow: q = k A_c m theta_b tanh(mL)
    _, s = fin_strip(200)
    q_exact = k * W * t * m * (Tb - Ta) * math.tanh(m * L)
    assert -s.edge_heat_w["w"] == pytest.approx(q_exact, rel=1e-3)


def test_uniform_source_between_fixed_edges_truncation_is_known():
    """Quadratic solution: interior stencil is exact; the half-cell boundary closure adds the known
    uniform second-order offset q dx^2 / (8 k t)."""
    L, k, t, q = 0.05, 15.0, 0.001, 2.0e4  # q in W/m^2 (areal)
    pp = PlateProblem(lx=L, ly=0.01, nx=20, ny=3, thickness=t, conductivity=const_k(k),
                      source_w_m2=np.full((3, 20), q), edges={"w": EdgeBC("fixed", 300.0), "e": EdgeBC("fixed", 300.0)})
    s = solve_plate(pp)
    exact = 300.0 + q / (k * t) * s.x * (L - s.x) / 2
    dx = L / 20
    assert np.allclose(s.T[1] - exact, q * dx**2 / (8 * k * t), rtol=1e-6, atol=1e-9)
    assert s.energy_balance_error < 1e-12
    assert sum(s.edge_heat_w.values()) == pytest.approx(q * L * 0.01, rel=1e-12)


def test_manufactured_2d_solution_converges_second_order():
    """T = T0 + A sin(pi x/L) sin(pi y/L) with all edges fixed: q'' = 2 k t (pi/L)^2 A sin sin."""
    L, k, t, A, T0 = 0.1, 50.0, 0.002, 10.0, 300.0
    errs = []
    for n in (16, 32, 64):
        x = (np.arange(n) + 0.5) * L / n
        X, Y = np.meshgrid(x, x)
        exact = T0 + A * np.sin(np.pi * X / L) * np.sin(np.pi * Y / L)
        q = 2 * k * t * (np.pi / L) ** 2 * (exact - T0)
        pp = PlateProblem(lx=L, ly=L, nx=n, ny=n, thickness=t, conductivity=const_k(k), source_w_m2=q,
                          edges={s: EdgeBC("fixed", T0) for s in "wesn"})
        errs.append(np.max(np.abs(solve_plate(pp).T - exact)))
    assert errs[-1] < 0.01
    assert errs[0] / errs[1] > 3.5 and errs[1] / errs[2] > 3.5


def test_temperature_dependent_conductivity_kirchhoff():
    """k = k0 (1 + b (T - T0)), fixed ends, no source: the Kirchhoff potential is linear in x."""
    k0, b, T1, T2, L = 100.0, 4e-3, 300.0, 400.0, 0.1
    pp = PlateProblem(lx=L, ly=0.01, nx=200, ny=2, thickness=0.002, conductivity=lambda T: k0 * (1 + b * (T - T1)),
                      edges={"w": EdgeBC("fixed", T1), "e": EdgeBC("fixed", T2)}, k_temperature_dependent=True)
    s = solve_plate(pp, tol_k=1e-9)
    assert s.converged and s.iterations > 1
    # theta = (T-T1) + b/2 (T-T1)^2 varies linearly between 0 and theta(T2)
    th2 = (T2 - T1) + b / 2 * (T2 - T1) ** 2
    th = th2 * s.x / L
    exact = T1 + (-1 + np.sqrt(1 + 2 * b * th)) / b
    assert np.max(np.abs(s.T[0] - exact)) < 5e-3


def test_convective_edge_and_energy_balance():
    pp = PlateProblem(lx=0.05, ly=0.05, nx=30, ny=30, thickness=0.0016, conductivity=const_k(0.3),
                      source_w_m2=np.where(rect_mask(0.05, 0.05, 30, 30, 0.02, 0.03, 0.02, 0.03) > 0, 1e4, 0.0),
                      loads=[Load("top", np.full((30, 30), 8.0), 310.0)],
                      edges={s: EdgeBC("convection", 305.0, 15.0) for s in "wesn"})
    s = solve_plate(pp)
    assert s.energy_balance_error < 1e-10
    assert s.source_w == pytest.approx(1e4 * 0.01 * 0.01, rel=1e-9)
    assert s.T.max() > 310 and s.T[15, 15] == s.T.max() or abs(s.T[15, 15] - s.T.max()) < 1e-9


def test_singular_and_invalid_problems_are_rejected():
    with pytest.raises(ValueError, match="undetermined"):
        solve_plate(PlateProblem(lx=0.1, ly=0.1, nx=4, ny=4, thickness=0.001, conductivity=const_k(1.0)))
    with pytest.raises(ValueError, match="positive"):
        solve_plate(PlateProblem(lx=0.0, ly=0.1, nx=4, ny=4, thickness=0.001, conductivity=const_k(1.0),
                                 edges={"w": EdgeBC("fixed", 300.0)}))


def test_rect_mask_and_coarsen():
    m = rect_mask(0.1, 0.05, 10, 5, 0.013, 0.057, 0.005, 0.031)
    assert m.sum() * 0.01 * 0.01 == pytest.approx(0.044 * 0.026, rel=1e-12)
    T = np.arange(16.0).reshape(4, 4)
    assert coarsen(T)[0, 0] == pytest.approx((0 + 1 + 4 + 5) / 4)


def test_matches_independent_finite_element_solution():
    """Same plate problem solved with scikit-fem (bilinear quadrilateral FEM, Galerkin) — an
    established open-source FE library — must agree with the FV field."""
    skfem = pytest.importorskip("skfem")
    from skfem import Basis, BilinearForm, ElementQuad1, LinearForm, MeshQuad, condense, solve
    from skfem.helpers import dot, grad

    Lx, Ly, t, k, h, Ta, Tw, q0 = 0.08, 0.05, 0.0016, 20.0, 12.0, 310.0, 330.0, 3e4
    src = (0.045, 0.065, 0.015, 0.035)  # heated footprint

    # finite volume
    nx, ny = 160, 100
    mask = rect_mask(Lx, Ly, nx, ny, *src)
    pp = PlateProblem(lx=Lx, ly=Ly, nx=nx, ny=ny, thickness=t, conductivity=const_k(k),
                      loads=[Load("faces", np.full((ny, nx), 2 * h), Ta)], source_w_m2=q0 * mask,
                      edges={"w": EdgeBC("fixed", Tw)})
    fv = solve_plate(pp)

    # finite element (nodes on the footprint edges so the source is represented exactly)
    xs = np.unique(np.concatenate([np.linspace(0, Lx, 161), [src[0], src[1]]]))
    ys = np.unique(np.concatenate([np.linspace(0, Ly, 101), [src[2], src[3]]]))
    mesh = MeshQuad.init_tensor(xs, ys)
    basis = Basis(mesh, ElementQuad1())

    @BilinearForm
    def a(u, v, w):
        return t * k * dot(grad(u), grad(v)) + 2 * h * u * v

    @LinearForm
    def l(v, w):
        x, y = w.x
        q = np.where((x > src[0]) & (x < src[1]) & (y > src[2]) & (y < src[3]), q0, 0.0)
        return (q + 2 * h * Ta) * v

    A, b = a.assemble(basis), l.assemble(basis)
    D = basis.get_dofs(lambda x: np.isclose(x[0], 0.0))
    u = np.zeros(basis.N)
    u[D] = Tw
    u = solve(*condense(A, b, x=u, D=D))
    # Q1 elements on a tensor mesh: the FE solution is exactly bilinear between nodes
    from scipy.interpolate import RegularGridInterpolator
    V = np.empty((len(ys), len(xs)))
    V[np.searchsorted(ys, mesh.p[1]), np.searchsorted(xs, mesh.p[0])] = u
    X, Y = np.meshgrid(fv.x, fv.y)
    fe = RegularGridInterpolator((ys, xs), V)(np.column_stack([Y.ravel(), X.ravel()])).reshape(fv.T.shape)

    span = fv.T.max() - fv.T.min()
    assert span > 5
    assert np.max(np.abs(fe - fv.T)) < 1e-3 * span  # observed ~3e-4
    assert fe.max() == pytest.approx(fv.T.max(), abs=0.01 * span)


# ---- non-rectangular plates (active-cell mask) --------------------------------------------------
def test_masked_plate_equals_the_truncated_plate():
    """Removing the east half of a plate, with convection on the new wall, must reproduce a plate of half
    the length with the same convection on its east edge, cell for cell."""
    k, t, g, Ta, he, q = 20.0, 0.002, 15.0, 300.0, 40.0, 800.0

    def base(lx, nx, **kw):
        return PlateProblem(lx=lx, ly=0.04, nx=nx, ny=8, thickness=t, conductivity=const_k(k),
                            loads=[Load("conv", np.full((8, nx), g), Ta)], source_w_m2=np.full((8, nx), q), **kw)
    act = np.zeros((8, 20), bool)
    act[:, :10] = True
    full = solve_plate(base(0.1, 20, active=act, hole_h_w_m2k=he, hole_temperature_k=Ta,
                            edges={"w": EdgeBC("fixed", 320.0)}))
    half = solve_plate(base(0.05, 10, edges={"w": EdgeBC("fixed", 320.0), "e": EdgeBC("convection", Ta, he)}))
    assert np.allclose(full.T[:, :10], half.T, atol=1e-9)
    assert np.isnan(full.T[:, 10:]).all()
    assert full.hole_heat_w == pytest.approx(half.edge_heat_w["e"], rel=1e-9)
    assert full.energy_balance_error < 1e-10


def test_uniform_exchange_around_holes_stays_uniform():
    """Uniform source and uniform surface exchange with adiabatic hole walls: T = Ta + q/g everywhere,
    whatever the hole shape (checks that loads and sources act on remaining cells only)."""
    n = 30
    yy, xx = np.mgrid[0:n, 0:n]
    act = ~(((xx - 10) ** 2 + (yy - 15) ** 2 < 30) | ((xx > 20) & (yy > 22)))
    pp = PlateProblem(lx=0.03, ly=0.03, nx=n, ny=n, thickness=0.0016, conductivity=const_k(0.3),
                      loads=[Load("g", np.full((n, n), 12.0), 310.0)], source_w_m2=np.full((n, n), 600.0), active=act)
    s = solve_plate(pp)
    assert np.allclose(s.T[act], 310.0 + 600.0 / 12.0, atol=1e-9)
    assert s.energy_balance_error < 1e-12


def test_plate_split_into_pieces_is_rejected():
    act = np.ones((6, 6), bool)
    act[:, 3] = False
    pp = PlateProblem(lx=0.01, ly=0.01, nx=6, ny=6, thickness=0.001, conductivity=const_k(1.0),
                      loads=[Load("g", np.full((6, 6), 5.0), 300.0)], active=act)
    with pytest.raises(ValueError, match="separate pieces"):
        solve_plate(pp)


def test_plate_with_hole_matches_finite_elements():
    """Plate with a square hole (walls convecting), fixed west edge, uniform source and surface exchange,
    against scikit-fem Q1 on the same mesh with the hole elements removed. Observed: max difference
    1.20 / 0.64 / 0.40 K at 30 / 60 / 120 cells (span 123 K), converging to the same field."""
    skfem = pytest.importorskip("skfem")
    from skfem import Basis, BilinearForm, ElementQuad1, FacetBasis, LinearForm, MeshQuad, condense, solve
    from skfem.helpers import dot, grad

    lx, ly, nx, ny, t, k, g, Ta, Tw, q, hh = 0.06, 0.04, 60, 40, 0.0015, 15.0, 10.0, 300.0, 330.0, 3000.0, 25.0
    hole = (0.03, 0.045, 0.01, 0.025)  # on cell edges
    xc, yc = (np.arange(nx) + 0.5) * lx / nx, (np.arange(ny) + 0.5) * ly / ny
    X, Y = np.meshgrid(xc, yc)
    act = ~((X > hole[0]) & (X < hole[1]) & (Y > hole[2]) & (Y < hole[3]))
    pp = PlateProblem(lx=lx, ly=ly, nx=nx, ny=ny, thickness=t, conductivity=const_k(k),
                      loads=[Load("g", np.full((ny, nx), g), Ta)], source_w_m2=np.full((ny, nx), q),
                      edges={"w": EdgeBC("fixed", Tw)}, active=act, hole_h_w_m2k=hh, hole_temperature_k=Ta)
    fv = solve_plate(pp)

    xs, ys = np.linspace(0, lx, nx + 1), np.linspace(0, ly, ny + 1)
    mesh = MeshQuad.init_tensor(xs, ys)
    mid = mesh.p[:, mesh.t].mean(axis=1)
    inhole = (mid[0] > hole[0]) & (mid[0] < hole[1]) & (mid[1] > hole[2]) & (mid[1] < hole[3])
    mesh = mesh.remove_elements(np.nonzero(inhole)[0])
    e = ElementQuad1()
    basis = Basis(mesh, e)
    eps = 1e-9
    walls = mesh.facets_satisfying(lambda x: (x[0] > hole[0] - eps) & (x[0] < hole[1] + eps) & (x[1] > hole[2] - eps)
                                   & (x[1] < hole[3] + eps), boundaries_only=True)
    fb = FacetBasis(mesh, e, facets=walls)

    @BilinearForm
    def a(u, v, w):
        return t * k * dot(grad(u), grad(v)) + g * u * v

    @LinearForm
    def l(v, w):
        return (q + g * Ta) * v

    @BilinearForm
    def rw(u, v, w):
        return hh * t * u * v

    @LinearForm
    def lw(v, w):
        return hh * t * Ta * v

    A = a.assemble(basis) + rw.assemble(fb)
    b = l.assemble(basis) + lw.assemble(fb)
    D = basis.get_dofs(lambda x: np.isclose(x[0], 0.0))
    u = np.full(basis.N, Tw)
    u = solve(*condense(A, b, x=u, D=D))
    pts = np.vstack([X[act], Y[act]])
    fe = basis.probes(pts) @ u
    span = np.nanmax(fv.T) - np.nanmin(fv.T)
    assert span > 5
    err = np.abs(fe - fv.T[act])
    # the re-entrant hole corners are singular, which limits both methods locally; elsewhere they agree closely
    assert err.mean() < 1e-3 * span
    assert err.max() < 1e-2 * span
