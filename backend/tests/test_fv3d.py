"""3D finite-volume block conduction: exact 1D solutions, a manufactured 3D solution (second order)
and an independent finite-element cross-check (scikit-fem, trilinear hexahedra)."""

import numpy as np
import pytest

from thermolab.engine.fv3d import BlockProblem, FaceFlux, FaceLoad, coarsen3, coarsen_face, face_shape, solve_block


def const_k(k):
    return lambda T: np.full_like(T, k)


def full(pp, face, v):
    return np.full(face_shape(pp, face), v)


def test_flux_in_convection_out_is_exact():
    """q'' into z = 0, h to Ta at z = L, other faces adiabatic: T(z) = Ta + q/h + q (L - z)/k, linear,
    which the scheme (half-cell boundary closure included) reproduces exactly."""
    k, h, q, Ta, L = 15.0, 40.0, 2.0e4, 300.0, 0.01
    pp = BlockProblem(lx=0.02, ly=0.03, lz=L, nx=3, ny=4, nz=10, conductivity=const_k(k))
    pp.loads = [FaceLoad("conv", "zmax", full(pp, "zmax", h), Ta)]
    pp.fluxes = [FaceFlux("in", "zmin", full(pp, "zmin", q))]
    s = solve_block(pp)
    exact = Ta + q / h + q * (L - s.z) / k
    assert np.allclose(s.T[:, 1, 1], exact, rtol=0, atol=1e-9)
    assert s.energy_balance_error < 1e-12
    assert s.load_heat_w[0] == pytest.approx(q * 0.02 * 0.03, rel=1e-12)


def test_flux_and_robin_on_same_face_is_exact():
    """Heat imposed and removed on the same face, all else adiabatic: the block is isothermal at
    T_ref + q/g. A centre-deposited flux would instead put the cells half a cell of conduction hotter."""
    k, h, q, Ta = 0.5, 200.0, 5.0e4, 300.0
    pp = BlockProblem(lx=0.01, ly=0.01, lz=0.02, nx=3, ny=3, nz=4, conductivity=const_k(k))
    pp.loads = [FaceLoad("conv", "zmax", full(pp, "zmax", h), Ta)]
    pp.fluxes = [FaceFlux("in", "zmax", full(pp, "zmax", q))]
    s = solve_block(pp)
    assert np.allclose(s.T, Ta + q / h, rtol=0, atol=1e-9)
    assert np.allclose(s.face_temperature_k["zmax"], Ta + q / h, atol=1e-9)
    assert s.load_heat_w[0] == pytest.approx(q * 1e-4, rel=1e-12)
    assert s.energy_balance_error < 1e-12


def test_flux_beside_held_face_reports_held_heat():
    """Flux into a face that is also partly held: the held load's heat includes the imposed flux."""
    k, q, T0 = 10.0, 1e4, 310.0
    pp = BlockProblem(lx=0.01, ly=0.01, lz=0.01, nx=2, ny=2, nz=4, conductivity=const_k(k))
    pp.loads = [FaceLoad("held", "zmin", full(pp, "zmin", np.inf), T0)]
    pp.fluxes = [FaceFlux("in", "zmin", full(pp, "zmin", q))]
    s = solve_block(pp)
    assert np.allclose(s.T, T0, atol=1e-9)
    assert s.load_heat_w[0] == pytest.approx(q * 1e-4, rel=1e-9)


def test_uniform_source_between_held_faces_known_truncation():
    k, q, L, T0, n = 5.0, 1e7, 0.004, 320.0, 16
    pp = BlockProblem(lx=0.01, ly=0.01, lz=L, nx=2, ny=2, nz=n, conductivity=const_k(k))
    pp.loads = [FaceLoad("a", "zmin", full(pp, "zmin", np.inf), T0), FaceLoad("b", "zmax", full(pp, "zmax", np.inf), T0)]
    pp.source_w_m3 = np.full((n, 2, 2), q)
    s = solve_block(pp)
    exact = T0 + q / (2 * k) * s.z * (L - s.z)
    dz = L / n
    assert np.allclose(s.T[:, 0, 0] - exact, q * dz**2 / (8 * k), atol=1e-9)
    assert sum(s.load_heat_w) == pytest.approx(q * 0.01 * 0.01 * L, rel=1e-12)


def test_manufactured_3d_solution_second_order():
    L, k, A, T0 = 0.02, 20.0, 5.0, 300.0
    errs = []
    for n in (6, 12, 24):
        c = (np.arange(n) + 0.5) * L / n
        Z, Y, X = np.meshgrid(c, c, c, indexing="ij")
        ex = T0 + A * np.sin(np.pi * X / L) * np.sin(np.pi * Y / L) * np.sin(np.pi * Z / L)
        pp = BlockProblem(lx=L, ly=L, lz=L, nx=n, ny=n, nz=n, conductivity=const_k(k),
                          source_w_m3=3 * k * (np.pi / L) ** 2 * (ex - T0))
        pp.loads = [FaceLoad(f, f, full(pp, f, np.inf), T0) for f in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")]
        errs.append(np.max(np.abs(solve_block(pp).T - ex)))
    assert errs[-1] < 0.03
    assert errs[0] / errs[1] > 3.3 and errs[1] / errs[2] > 3.5


def test_rejects_undetermined_block_and_coarsening_helpers():
    pp = BlockProblem(lx=0.01, ly=0.01, lz=0.01, nx=2, ny=2, nz=2, conductivity=const_k(1.0))
    pp.fluxes = [FaceFlux("in", "zmin", full(pp, "zmin", 1.0))]
    with pytest.raises(ValueError, match="undetermined"):
        solve_block(pp)
    assert coarsen3(np.arange(8.0).reshape(2, 2, 2))[0, 0, 0] == pytest.approx(3.5)
    f = np.array([[1.0, np.inf], [3.0, 5.0]])
    assert np.isinf(coarsen_face(f)[0, 0])


def test_matches_independent_finite_element_solution():
    skfem = pytest.importorskip("skfem")
    from scipy.interpolate import RegularGridInterpolator
    from skfem import Basis, BilinearForm, ElementHex1, FacetBasis, LinearForm, MeshHex, condense, solve
    from skfem.helpers import dot, grad

    lx, ly, lz, k, h, Ta, Tw, q0 = 0.03, 0.02, 0.008, 3.0, 25.0, 300.0, 310.0, 4e6
    src = (0.015, 0.025, 0.005, 0.015, 0.0, 0.004)  # heated sub-volume, on cell faces

    nx, ny, nz = 36, 24, 12
    pp = BlockProblem(lx=lx, ly=ly, lz=lz, nx=nx, ny=ny, nz=nz, conductivity=const_k(k))
    xc, yc, zc = ((np.arange(n) + 0.5) * L / n for n, L in ((nx, lx), (ny, ly), (nz, lz)))
    Z, Y, X = np.meshgrid(zc, yc, xc, indexing="ij")
    pp.source_w_m3 = np.where((X > src[0]) & (X < src[1]) & (Y > src[2]) & (Y < src[3]) & (Z < src[5]), q0, 0.0)
    pp.loads = [FaceLoad("wall", "xmin", full(pp, "xmin", np.inf), Tw), FaceLoad("top", "zmax", full(pp, "zmax", h), Ta)]
    fv = solve_block(pp)

    # FE mesh with nodes on the FV cell faces, so the source region is represented identically
    xs, ys, zs = np.linspace(0, lx, nx + 1), np.linspace(0, ly, ny + 1), np.linspace(0, lz, nz + 1)
    mesh = MeshHex.init_tensor(xs, ys, zs)
    e = ElementHex1()
    basis = Basis(mesh, e)
    top = FacetBasis(mesh, e, facets=mesh.facets_satisfying(lambda x: np.isclose(x[2], lz)))

    @BilinearForm
    def a(u, v, w):
        return k * dot(grad(u), grad(v))

    @BilinearForm
    def robin(u, v, w):
        return h * u * v

    @LinearForm
    def l(v, w):
        x, y, z = w.x
        return np.where((x > src[0]) & (x < src[1]) & (y > src[2]) & (y < src[3]) & (z < src[5]), q0, 0.0) * v

    @LinearForm
    def lr(v, w):
        return h * Ta * v

    A = a.assemble(basis) + robin.assemble(top)
    b = l.assemble(basis) + lr.assemble(top)
    D = basis.get_dofs(lambda x: np.isclose(x[0], 0.0))
    u = np.zeros(basis.N)
    u[D] = Tw
    u = solve(*condense(A, b, x=u, D=D))
    V = np.empty((nz + 1, ny + 1, nx + 1))
    V[np.searchsorted(zs, mesh.p[2]), np.searchsorted(ys, mesh.p[1]), np.searchsorted(xs, mesh.p[0])] = u
    fe = RegularGridInterpolator((zs, ys, xs), V)(np.column_stack([Z.ravel(), Y.ravel(), X.ravel()])).reshape(fv.T.shape)
    span = fv.T.max() - fv.T.min()
    assert span > 5
    assert np.max(np.abs(fe - fv.T)) < 5e-3 * span  # both converge O(h^2) to the same field
    assert fe.max() == pytest.approx(fv.T.max(), abs=0.02 * span)


def test_layered_stack_anisotropic_conductivity_is_exact():
    """Layers aligned with cell faces, flux in at z = 0, convection out at the top: the surface
    temperature is Ta + q/h + q * sum(t_i / k_i) exactly; in-plane k must not matter in 1D."""
    q, h, Ta, n, L = 1e4, 50.0, 300.0, 12, 0.012
    kz_layers = np.repeat([390.0, 2.0, 0.8], 4)  # 4 mm each
    kz = np.broadcast_to(kz_layers[:, None, None], (n, 2, 2)).copy()
    pp = BlockProblem(lx=0.01, ly=0.01, lz=L, nx=2, ny=2, nz=n,
                      conductivity=lambda T: (np.full_like(T, 7.0), np.full_like(T, 9.0), kz))
    pp.loads = [FaceLoad("conv", "zmax", full(pp, "zmax", h), Ta)]
    pp.fluxes = [FaceFlux("in", "zmin", full(pp, "zmin", q))]
    s = solve_block(pp)
    exact = Ta + q / h + q * 0.004 * (1 / 390 + 1 / 2 + 1 / 0.8)
    assert s.face_temperature_k["zmin"][0, 0] == pytest.approx(exact, abs=1e-8)


def test_iterative_solver_matches_direct(monkeypatch):
    import thermolab.engine.fv3d as fv3d
    n = 40
    pp = BlockProblem(lx=0.02, ly=0.01, lz=0.006, nx=n, ny=n // 2, nz=8, conductivity=const_k(3.0))
    pp.loads = [FaceLoad("w", "xmin", full(pp, "xmin", np.inf), 310.0), FaceLoad("c", "zmax", full(pp, "zmax", 20.0), 300.0)]
    pp.fluxes = [FaceFlux("in", "zmin", full(pp, "zmin", 3e3))]
    assert n * n // 2 * 8 > fv3d.DIRECT_MAX
    it = solve_block(pp)
    monkeypatch.setattr(fv3d, "DIRECT_MAX", 10**9)
    di = solve_block(pp)
    assert np.max(np.abs(it.T - di.T)) < 1e-7
    assert it.energy_balance_error < 1e-8
