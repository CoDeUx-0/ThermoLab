"""Transient field of heat-sink bases, and two-way coupling of the transient field with the lumped transient."""

import numpy as np
import pytest

from thermolab.demo import advanced_cooling_project
from thermolab.engine.enclosure import build
from thermolab.engine.runner import run_steady, run_transient
from thermolab.engine.solver import TransientSettings, solve_transient
from thermolab.engine.spatial import SpatialError, spatial_analysis
from thermolab.engine.spatial_coupled import coupled_transient_spatial_analysis
from thermolab.engine.spatial_transient import decode_frame, transient_spatial_analysis


@pytest.fixture(scope="module")
def short_project():
    p = advanced_cooling_project()
    p.transient.duration_s, p.transient.time_step_s = 240.0, 4.0
    p.transient.fan_schedules = {}
    return p


def _lumped_history(p, node):
    tc = p.transient
    net = build(p, transient=tc).network
    res = solve_transient(net, TransientSettings(duration_s=tc.duration_s, time_step_s=tc.time_step_s,
                                                 initial_temperature_k=p.environment.ambient_temperature_k,
                                                 tolerance_k=1e-5, max_iterations=60, output_every=1))
    return np.array(res.temperatures_k[node])


@pytest.mark.parametrize("hid", ["hs_cpu", "hs_wall"])
def test_sink_isothermal_limit_reproduces_the_lumped_history(short_project, hid):
    """k -> infinity: the base is isothermal and, with capacitance total = lumped capacitance (fins included), its
    mean follows the lumped heat-sink node step for step (m = 1)."""
    r = transient_spatial_analysis(short_project, f"heatsink:{hid}", 30, k_inplane_w_mk=1e7)
    assert r["time"]["field_step_s"] == short_project.transient.time_step_s
    mean, lumped = np.array(r["series"]["mean_k"]), np.array(r["series"]["lumped_k"])
    assert lumped[-1] - lumped[0] > 3
    assert np.max(np.abs(mean - lumped)) < 2e-3
    assert np.allclose(lumped, _lumped_history(short_project, f"heatsink:{hid}"), atol=1e-4)
    assert any("fins' share" in a for a in r["assumptions"])


@pytest.mark.parametrize("hid", ["hs_cpu", "hs_wall"])
def test_sink_long_run_approaches_the_steady_field(hid):
    p = advanced_cooling_project()
    p.transient.fan_schedules = {}
    p.transient.duration_s, p.transient.time_step_s = 40_000.0, 100.0
    r = transient_spatial_analysis(p, f"heatsink:{hid}", 40)
    s = spatial_analysis(p, run_steady(p), f"heatsink:{hid}", 40)
    assert r["plane_axes"] == s["plane_axes"] and r["cells"] == s["cells"]
    nx, ny = r["cells"]
    Tt = decode_frame(r["frames"][-1], ny, nx)
    Ts = np.array(s["temperature_k"], float)
    assert np.max(np.abs(Tt - Ts)) < 0.05
    assert r["stats"]["energy_balance_error"] < 1e-8


def test_sink_field_energy_balance_and_spreading(short_project):
    r = transient_spatial_analysis(short_project, "heatsink:hs_cpu", 40)
    assert r["stats"]["energy_balance_error"] < 1e-8
    assert r["stats"]["max_k"] > r["stats"]["min_k"]  # heat enters over the CPU footprint and spreads
    fp = r["footprints"][0]
    assert fp["ref"] == "component:cpu" and fp["coupling"] == "heat_flow"
    assert fp["peak_max_k"] >= r["stats"]["max_k"] - 1e-9 and fp["spreading_resistance_k_w"] > 0


def test_two_way_correction_vanishes_when_the_plate_is_isothermal(short_project):
    r = coupled_transient_spatial_analysis(short_project, "component:pcb", 30, k_inplane_w_mk=1e7)
    c = r["coupling"]
    assert c["mode"] == "two_way" and c["converged"]
    assert all(e["added_resistance_k_w"] < 1e-3 for e in c["edges"])
    assert max(abs(x["delta_k"]) for x in c["components"]) < 0.01


@pytest.fixture(scope="module")
def demo_two_way():
    p = advanced_cooling_project()
    p.transient.time_step_s = 6.0  # the demo's hour with its fan switch-off, at a coarser step to keep the test short
    base = run_transient(p)
    return p, base, coupled_transient_spatial_analysis(p, "component:pcb", 30, max_field_steps=120,
                                                       base_transient=base)


def test_two_way_converges_on_the_demo(demo_two_way):
    p, base, r = demo_two_way
    c = r["coupling"]
    assert c["converged"] and 2 <= c["iterations"] <= 8
    assert c["history"][-1]["max_relative_change"] < 0.01
    assert {e["edge_id"] for e in c["edges"]} == {"conn:c_cpu_pcb", "conn:c_vrm_pcb"}
    assert r["stats"]["energy_balance_error"] < 1e-8
    # the network peaks are those of the stored run, unchanged
    cpu_j = next(s for s in base["series"] if s["node_id"] == "junction:cpu")
    cpu = next(x for x in c["components"] if x["id"] == "cpu")
    assert cpu["network_peak_k"] == pytest.approx(cpu_j["max_k"])
    assert {"network_peak_time_s", "coupled_peak_time_s", "status", "network_status", "limit_k"} <= set(cpu)


def test_two_way_raises_the_cpu_peak(demo_two_way):
    _, _, r = demo_two_way
    c = r["coupling"]
    assert next(e for e in c["edges"] if e["edge_id"] == "conn:c_cpu_pcb")["added_resistance_k_w"] > 0
    cpu = next(x for x in c["components"] if x["id"] == "cpu")
    assert cpu["coupled_peak_k"] >= cpu["network_peak_k"] and cpu["delta_k"] > 1.0
    pcb = next(x for x in c["components"] if x["id"] == "pcb")
    assert pcb["delta_k"] < 0  # with the spreading resistance less heat reaches the board node


def test_two_way_restrictions(short_project):
    with pytest.raises(SpatialError):
        coupled_transient_spatial_analysis(short_project, "heatsink:hs_cpu")
