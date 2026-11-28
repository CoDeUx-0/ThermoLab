"""Transient plate field: the backward-Euler step against exact discrete and analytical solutions, and the
co-stepped sub-model against the lumped transient it follows."""

import math

import numpy as np
import pytest

from thermolab.demo import advanced_cooling_project
from thermolab.engine import fv2d
from thermolab.engine.runner import run_steady, run_transient
from thermolab.engine.spatial import SpatialError, spatial_analysis
from thermolab.engine.spatial_transient import transient_spatial_analysis
from thermolab.model import Cutout


def _const_k(k):
    return lambda T: np.full_like(T, k, dtype=float)


def test_uniform_plate_follows_the_exact_backward_euler_decay():
    """Uniform exchange g to T_inf, no gradients: T_n - T_inf = (T_0 - T_inf) / (1 + g h / c)^n exactly."""
    nx, ny, lx, ly, t = 6, 4, 0.06, 0.04, 0.002
    g, Ta, T0, rho_c = 15.0, 300.0, 350.0, 2.0e6
    pp = fv2d.PlateProblem(lx, ly, nx, ny, t, _const_k(5.0), loads=[fv2d.Load("conv", np.full((ny, nx), g), Ta)])
    C = np.full((ny, nx), rho_c * t * lx * ly / (nx * ny))
    T, h = np.full((ny, nx), T0), 20.0
    c_area = rho_c * t
    for n in range(1, 11):
        s = fv2d.step_plate(pp, T, C, h)
        T = s.T
        exact = Ta + (T0 - Ta) / (1 + g * h / c_area) ** n
        assert np.allclose(T, exact, atol=1e-9)
        assert abs(s.source_w - sum(s.load_heat_w.values()) - s.stored_w) < 1e-9 * abs(s.stored_w)


def test_decaying_mode_matches_the_heat_equation():
    """Fixed edges at 0 K offset, initial sin·sin mode: T = sin(pi x/Lx) sin(pi y/Ly) exp(-alpha pi^2 (1/Lx^2 + 1/Ly^2) t).
    Error falls with grid and time step together (second order in space, first in time)."""
    lx, ly, t, k, rho_c, T_ref = 0.1, 0.08, 0.001, 50.0, 3.0e6, 300.0
    alpha = k / rho_c
    lam = alpha * math.pi ** 2 * (1 / lx ** 2 + 1 / ly ** 2)
    t_end = 0.5 / lam
    errs = []
    for nx, steps in ((20, 20), (40, 80), (80, 320)):
        ny = int(nx * ly / lx)
        x, y = (np.arange(nx) + 0.5) * lx / nx, (np.arange(ny) + 0.5) * ly / ny
        mode = np.outer(np.sin(np.pi * y / ly), np.sin(np.pi * x / lx))
        edges = {s: fv2d.EdgeBC("fixed", T_ref) for s in "wesn"}
        pp = fv2d.PlateProblem(lx, ly, nx, ny, t, _const_k(k), edges=edges)
        C = np.full((ny, nx), rho_c * t * lx * ly / (nx * ny))
        T = T_ref + mode
        for _ in range(steps):
            T = fv2d.step_plate(pp, T, C, t_end / steps).T
        exact = T_ref + mode * math.exp(-lam * t_end)
        errs.append(float(np.max(np.abs(T - exact))))
    assert errs[-1] < 2e-3 * math.exp(-lam * t_end)
    assert errs[0] / errs[1] > 3.0 and errs[1] / errs[2] > 3.0


def test_masked_step_conserves_energy():
    nx, ny = 24, 16
    act = np.ones((ny, nx), bool)
    act[5:10, 8:14] = False
    src = np.zeros((ny, nx))
    src[2:5, 2:5] = 4e3
    pp = fv2d.PlateProblem(0.12, 0.08, nx, ny, 0.0016, _const_k(20.0), loads=[fv2d.Load("c", np.full((ny, nx), 8.0), 300.0)],
                           source_w_m2=src, active=act, hole_h_w_m2k=6.0, hole_temperature_k=305.0)
    C = np.full((ny, nx), 1.5)
    s = fv2d.step_plate(pp, np.where(act, 300.0, np.nan), C, 5.0)
    out = sum(s.load_heat_w.values()) + s.hole_heat_w
    assert abs(s.source_w - out - s.stored_w) < 1e-8 * s.source_w
    assert np.isnan(s.T[~act]).all() and np.isfinite(s.T[act]).all()


@pytest.fixture(scope="module")
def short_project():
    """Demo with a short run: the field steps with every lumped step (m = 1)."""
    p = advanced_cooling_project()
    p.transient.duration_s, p.transient.time_step_s = 240.0, 4.0
    p.transient.fan_schedules = {}
    return p


def test_isothermal_limit_reproduces_the_lumped_history(short_project):
    r = transient_spatial_analysis(short_project, "component:pcb", 30, k_inplane_w_mk=1e7)
    assert r["time"]["field_step_s"] == short_project.transient.time_step_s
    mean, lumped = np.array(r["series"]["mean_k"]), np.array(r["series"]["lumped_k"])
    assert lumped[-1] - lumped[0] > 5  # it actually heats up
    assert np.max(np.abs(mean - lumped)) < 2e-3
    assert np.max(np.array(r["series"]["max_k"]) - np.array(r["series"]["min_k"])) < 0.02
    tr = run_transient(short_project)
    pcb = next(s for s in tr["series"] if s["node_id"] == "component:pcb")
    assert np.allclose(lumped, pcb["temperature_k"], atol=1e-9)  # same lumped run as the stored one


def test_long_run_approaches_the_steady_field():
    p = advanced_cooling_project()
    p.transient.fan_schedules = {}
    p.transient.duration_s, p.transient.time_step_s = 40_000.0, 100.0
    r = transient_spatial_analysis(p, "component:pcb", 40)
    s = spatial_analysis(p, run_steady(p), "component:pcb", 40)
    Tt = np.array(r["frames"][-1]["temperature_k"], float)
    Ts = np.array(s["temperature_k"], float)
    assert np.max(np.abs(Tt - Ts)) < 0.05
    assert r["stats"]["energy_balance_error"] < 1e-8


def test_demo_field_results_are_consistent(short_project):
    r = transient_spatial_analysis(short_project, "component:pcb", 40)
    st = r["stats"]
    assert st["energy_balance_error"] < 1e-8
    assert st["max_k"] == pytest.approx(max(r["series"]["max_k"]), abs=1e-3)
    assert r["frames"][0]["time_s"] == 0 and r["frames"][-1]["time_s"] == pytest.approx(240.0)
    assert any(f["time_s"] == st["peak_time_s"] for f in r["frames"])
    assert r["grid_convergence"]["estimated_error_k"] is not None
    assert r["time_convergence"]["estimated_error_k"] is not None
    cpu = next(f for f in r["footprints"] if f["ref"] == "component:cpu")
    assert cpu["peak_max_k"] > st["lumped_temperature_k"]  # heat enters under the CPU
    assert cpu["coupling"] == "heat_flow"  # labelled at its peak, not at t = 0 where no heat flows yet


def test_cutouts_and_restrictions(short_project):
    p = short_project.model_copy(deep=True)
    pcb = next(c for c in p.components if c.id == "pcb")
    pcb.cutouts = [Cutout(shape="circle", center_x_m=0.005, center_y_m=0.005, width_m=0.0032),
                   Cutout(shape="rect", center_x_m=0.18, center_y_m=0.13, width_m=0.04, height_m=0.03)]
    r = transient_spatial_analysis(p, "component:pcb", 40)
    assert r["removed_cells"] > 0 and r["stats"]["energy_balance_error"] < 1e-8
    assert any(v is None for row in r["frames"][-1]["temperature_k"] for v in row)
    with pytest.raises(SpatialError):
        transient_spatial_analysis(p, "component:q1")  # block-only part
    with pytest.raises(SpatialError):
        transient_spatial_analysis(p, "heatsink:hs_cpu")
