"""Transient plate field: the backward-Euler step against exact discrete and analytical solutions, and the
co-stepped sub-model against the lumped transient it follows."""

import math

import numpy as np
import pytest

from thermolab.demo import advanced_cooling_project, demo_project
from thermolab.engine import fv2d
from thermolab.engine.runner import run_steady, run_transient
from thermolab.engine.spatial import SpatialError, spatial_analysis
from thermolab.engine.spatial_transient import (FRAME_STEP_K, decode_frame, field_pair_ends,
                                                 field_step_ends, transient_spatial_analysis, work_fraction)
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
    Tt = decode_frame(r["frames"][-1], r["cells"][1], r["cells"][0])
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
    F = decode_frame(r["frames"][-1], r["cells"][1], r["cells"][0])
    assert np.isnan(F).sum() == r["removed_cells"]
    with pytest.raises(SpatialError):
        transient_spatial_analysis(p, "component:q1")  # block-only part


def test_field_step_schedule():
    starts = [0, 2699]
    ends = field_step_ends(5400, 18, starts)
    steps = np.diff([0] + ends)
    assert ends[-1] == 5400 and np.all(steps >= 1) and steps.max() == 18
    assert 2699 in ends and steps[0] == 1  # a field step ends just before the event, then restarts at 1
    k = ends.index(2699)
    assert steps[k + 1] == 1 and steps[k + 1] == steps[k + 2]
    assert len(ends) <= 2 * 300
    assert field_step_ends(5400, 18, starts, None) == list(range(18, 5401, 18))  # uniform
    pairs = field_pair_ends(ends, starts)
    assert set(pairs) <= set(ends) and 2699 in pairs and pairs[-1] == 5400


def test_adaptive_steps_cut_the_time_step_error_after_a_power_step():
    """Demo: 90 min, CPU 12 -> 4 W at 45 min, 1 s lumped steps (m = 18). Uniform 18 s field steps miss the
    start-up and the power step; adaptive steps restart at 1 s after each and ramp back."""
    p = demo_project()
    u = transient_spatial_analysis(p, "component:cpu", 30, adaptive=False)
    a = transient_spatial_analysis(p, "component:cpu", 30)
    eu, ea = u["time_convergence"]["estimated_error_k"], a["time_convergence"]["estimated_error_k"]
    assert u["time"]["adaptive"] is False and a["time"]["adaptive"] is True
    assert a["time"]["events_s"] == [0.0, 2700.0]
    assert a["time"]["field_step_min_s"] == 1.0 and a["time"]["field_step_max_s"] == 18.0
    assert u["time"]["field_steps"] == 300 < a["time"]["field_steps"] <= 600
    assert eu > 1.0 and eu / ea >= 4.0  # observed ~6x (2.19 K -> 0.36 K at 40 cells)
    assert a["stats"]["energy_balance_error"] < 1e-8
    assert a["stats"]["max_k"] == pytest.approx(u["stats"]["max_k"], abs=0.05)
    ft = [f["time_s"] for f in a["frames"]]
    assert ft[0] == 0 and ft[-1] == pytest.approx(5400.0) and len(ft) <= 42


def test_frames_decode_within_the_quantisation_step(short_project):
    p = short_project.model_copy(deep=True)
    pcb = next(c for c in p.components if c.id == "pcb")
    pcb.cutouts = [Cutout(shape="rect", center_x_m=0.18, center_y_m=0.13, width_m=0.04, height_m=0.03)]
    r = transient_spatial_analysis(p, "component:pcb", 30)
    assert r["frames_encoding"] == "u16-base64"
    nx, ny = r["cells"]
    peak = next(f for f in r["frames"] if f["time_s"] == r["stats"]["peak_time_s"])
    step = peak["scale_k"]
    assert 0 < step <= FRAME_STEP_K
    F = decode_frame(peak, ny, nx)
    ref = np.array([[np.nan if v is None else v for v in row] for row in r["temperature_k"]], float)
    assert np.array_equal(np.isnan(F), np.isnan(ref)) and np.isnan(F).sum() == r["removed_cells"] > 0
    assert np.nanmax(np.abs(F - ref)) <= step / 2 + 1e-4  # peak field is rounded to 1e-4 K


def test_kept_factor_steps_match_direct_steps():
    """step_plate with a factor cache (CG preconditioned by an earlier step's factor) gives the direct solution to
    round-off while the boundary data and the step change, and factors far fewer times than it steps."""
    nx, ny = 30, 20
    act = np.ones((ny, nx), bool)
    act[6:11, 10:16] = False
    src = np.zeros((ny, nx))
    src[2:6, 2:6] = 5e3
    C = np.full((ny, nx), 1.2)
    T_d = T_c = np.where(act, 300.0, np.nan)
    cache: dict = {}
    for i, h in enumerate([1, 1, 2, 2, 3, 3, 5, 5, 8, 8] + [10] * 10):
        g = 6.0 + 0.05 * i  # convection drifting as in a run
        pp = fv2d.PlateProblem(0.12, 0.08, nx, ny, 0.0016, _const_k(20.0),
                               loads=[fv2d.Load("c", np.full((ny, nx), g), 300.0 + 0.2 * i)],
                               source_w_m2=src, active=act, hole_h_w_m2k=6.0, hole_temperature_k=305.0)
        d = fv2d.step_plate(pp, T_d, C, float(h))
        c = fv2d.step_plate(pp, T_c, C, float(h), cache)
        T_d, T_c = d.T, c.T
        assert np.nanmax(np.abs(T_c - T_d)) < 1e-9
        out = sum(c.load_heat_w.values()) + c.hole_heat_w
        assert abs(c.source_w - out - c.stored_w) < 1e-10 * c.source_w
    assert cache["factorizations"] <= 8 and cache["cg_iterations"] > 0


def test_work_fraction_weighs_steps_by_their_measured_cost():
    # 3600 lumped steps at 1 ms; 360 field steps, 300 of them clustered early, at 10 ms
    assert work_fraction(0, 3600, 0, 360, 0.0, 0.0) == 0.0
    f = work_fraction(400, 3600, 300, 360, 0.4, 3.0)
    assert f == pytest.approx(3.4 / (3.4 + 3.2 + 0.6))  # done / (done + 3200 x 1 ms + 60 x 10 ms)
    assert 400 / 3600 < f  # the simulated-time fraction would understate the work done
    assert work_fraction(3600, 3600, 360, 360, 3.6, 3.6) == pytest.approx(1.0)
    # before any field step is timed it counts as a lumped step
    assert work_fraction(10, 100, 0, 10, 0.01, 0.0) == pytest.approx(10 / 110)


def test_progress_reports_the_work_fraction(short_project):
    seen = []
    transient_spatial_analysis(short_project, "component:pcb", 20, progress=lambda f, ph: seen.append(f))
    assert len(seen) == 61 and seen[0] == 0.0 and seen[-1] == pytest.approx(1.0, abs=0.05)
    assert all(0.0 <= f <= 1.0 for f in seen)
