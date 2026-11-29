"""Transient 3D block field co-stepped with the lumped transient: isothermal limit, steady limit, energy
balance, heated layer vs lumped junction, payload limits and validation."""

import numpy as np
import pytest

from thermolab.demo import demo_project
from thermolab.engine.runner import run_steady, run_transient
from thermolab.engine.spatial import SpatialError, spatial_analysis
from thermolab.engine.spatial3d_transient import MAX_FIELD_STEPS_3D, MAX_FRAMES_3D, transient_block_analysis

TAB = {"name": "Copper tab", "thickness_m": 0.0013, "k_w_mk": 390}
ATTACH = {"name": "Attach", "thickness_m": 0.00005, "k_w_mk": 30}
DIE = {"name": "Die", "thickness_m": 0.0003, "k_w_mk": 150, "heated": True, "rho_cp_j_m3k": 1.63e6}


def _quiet(p):
    """No fan or power schedule: a long run then settles to the steady state."""
    p.transient.fan_schedules = {}
    p.transient.power_schedules = {}
    return p


@pytest.fixture(scope="module")
def short():
    """Demo with a short run: the field steps with every lumped step (m = 1)."""
    p = _quiet(demo_project())
    p.transient.duration_s, p.transient.time_step_s = 240.0, 4.0
    ids = {c.name: c.id for c in p.components}
    return p, f"component:{ids['Power transistor']}"


def test_isothermal_limit_reproduces_the_lumped_history(short):
    p, tgt = short
    r = transient_block_analysis(p, tgt, 40, k_override=1e6, heat_input="right", max_cells=4000)
    assert r["time"]["field_step_s"] == p.transient.time_step_s and r["time"]["field_steps"] == 60
    mean, lumped = np.array(r["series"]["mean_k"]), np.array(r["series"]["lumped_k"])
    assert lumped[-1] - lumped[0] > 5  # it actually heats up
    assert np.max(np.abs(mean - lumped)) < 2e-3
    assert np.max(np.array(r["series"]["max_k"]) - np.array(r["series"]["min_k"])) < 0.02
    tr = run_transient(p)
    node = next(s for s in tr["series"] if s["node_id"] == tgt)
    assert np.allclose(lumped, node["temperature_k"], atol=1e-4)  # same lumped run as the stored one


def test_layered_run_is_consistent(short):
    p, tgt = short
    r = transient_block_analysis(p, tgt, heat_input="right", layers=[TAB, ATTACH, DIE], heat_area_fraction=0.25)
    st = r["stats"]
    n = r["cells_3d"][0] * r["cells_3d"][1] * r["cells_3d"][2]
    assert 0.6 * 20_000 < n <= 20_000  # default transient budget, CG path
    assert st["energy_balance_error"] < 1e-8
    assert r["solver"]["mean_cg_iterations"] is not None
    assert st["max_k"] == pytest.approx(max(r["series"]["max_k"]), abs=1e-3)
    die = r["heated_layer"]
    assert die["name"] == "Die" and die["max_k"] == pytest.approx(st["max_k"], abs=1e-3)  # the die is hottest
    assert die["lumped_junction_k"] == pytest.approx(max(r["series"]["junction_k"]), abs=1e-3)
    assert len(r["series"]["heated_max_k"]) == len(r["times_s"])
    assert any("lumped junction" in nt for nt in r["notes"])
    assert len(r["frames"]) <= MAX_FRAMES_3D
    assert r["frames"][0]["time_s"] == 0 and r["frames"][-1]["time_s"] == pytest.approx(240.0)
    assert any(f["time_s"] == st["peak_time_s"] for f in r["frames"])
    fr = r["frames"][-1]["slices"]
    nx, ny, nz = r["cells_3d"]
    assert np.shape(fr["top"]) == (ny, nx) and np.shape(fr["xz"]) == (nz, nx) and np.shape(fr["yz"]) == (nz, ny)
    assert {s["id"] for s in r["slices"]} == {"top", "mid", "bottom", "xz", "yz"}
    assert r["grid_convergence"]["estimated_error_k"] is not None
    assert r["time_convergence"]["estimated_error_k"] is not None
    assert any("ρc_p = 1.63e+06" in a for a in r["assumptions"])


def test_long_run_reaches_the_steady_block_field():
    p = _quiet(demo_project())
    p.transient.duration_s, p.transient.time_step_s = 40_000.0, 100.0
    tgt = next(f"component:{c.id}" for c in p.components if c.name == "Power transistor")
    r = transient_block_analysis(p, tgt, 30, heat_input="right", max_cells=4000)
    assert r["time"]["field_steps"] == MAX_FIELD_STEPS_3D and r["time"]["field_step_s"] == 200.0
    s = spatial_analysis(p, run_steady(p), tgt, 30, None, "block", "right", max_cells=4000)
    assert r["cells_3d"] == s["cells_3d"]
    for sl in s["slices"]:
        if sl["id"] in ("top", "mid", "bottom"):
            Tt = np.array(r["frames"][-1]["slices"][sl["id"]], float)
            assert np.max(np.abs(Tt - np.array(sl["temperature_k"], float))) < 0.05
    assert r["stats"]["energy_balance_error"] < 1e-8


def test_validation(short):
    p, tgt = short
    with pytest.raises(SpatialError, match="Choose the face"):
        transient_block_analysis(p, tgt, max_cells=4000)  # R_jc: heat input required, as in the steady model
    with pytest.raises(SpatialError, match="cell budget"):
        transient_block_analysis(p, tgt, heat_input="right", max_cells=150_000)
    with pytest.raises(SpatialError, match="at most one layer"):
        transient_block_analysis(p, tgt, heat_input="right", layers=[DIE, {**DIE, "name": "x"}], max_cells=4000)
    with pytest.raises(SpatialError, match="heat capacity"):
        transient_block_analysis(p, tgt, heat_input="right", layers=[{**TAB, "rho_cp_j_m3k": -1.0}], max_cells=4000)
    with pytest.raises(SpatialError, match="unknown spatial target"):
        transient_block_analysis(p, "component:nope")
