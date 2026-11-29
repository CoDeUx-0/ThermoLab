"""Transient field of heat-sink bases, and two-way coupling of the transient field with the lumped transient."""

import numpy as np
import pytest

from thermolab.demo import advanced_cooling_project
from thermolab.engine.enclosure import build
from thermolab.engine.runner import run_steady, run_transient
from thermolab.engine.solver import TransientSettings, solve_transient
from thermolab.engine.spatial import SpatialError, spatial_analysis
from thermolab.engine.spatial_coupled import _peaks, coupled_transient_spatial_analysis, expected_rounds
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


def test_corrected_peaks_are_those_of_the_transient_with_the_added_resistances(demo_two_way):
    """The corrected peaks come from the lumped solution co-stepped in the last round (no separate re-run): they must
    equal a plain transient run with the converged resistances, part by part, each from its own series."""
    p, _, r = demo_two_way
    extra = {e["edge_id"]: e["added_resistance_k_w"] for e in r["coupling"]["edges"]}
    tr = run_transient(p, extra)
    for x in r["coupling"]["components"]:
        comp = next(c for c in p.components if c.id == x["id"])
        role = comp.limit_basis if any(s["component_id"] == comp.id and s["role"] == comp.limit_basis
                                       for s in tr["series"]) else "case"
        own = next(s for s in tr["series"] if s["component_id"] == comp.id and s["role"] == role)
        assert x["basis"] == role
        assert x["coupled_peak_k"] == pytest.approx(own["max_k"], abs=1e-9)
        assert x["coupled_peak_time_s"] == tr["times_s"][own["temperature_k"].index(own["max_k"])]


def test_parts_on_one_board_are_corrected_independently(demo_two_way):
    """Regression for near-equal corrections of the CPU and VRM junctions (+22.4 K each on the full demo): each part's
    rise comes from its own series and its own added resistance. With a resistance on the VRM attach only, the VRM
    junction rises by about q R while the CPU barely moves; the near-equal totals are a coincidence of q R minus the
    board cooling caused by the CPU's own resistance."""
    p, base, r = demo_two_way
    R = {e["edge_id"]: e["added_resistance_k_w"] for e in r["coupling"]["edges"]}
    b = _peaks(p, base)
    only_vrm = _peaks(p, run_transient(p, {"conn:c_vrm_pcb": R["conn:c_vrm_pcb"]}))
    d_vrm = only_vrm["vrm"]["peak_k"] - b["vrm"]["peak_k"]
    d_cpu = only_vrm["cpu"]["peak_k"] - b["cpu"]["peak_k"]
    assert d_vrm > 10 and abs(d_cpu) < 0.05 * d_vrm
    vrm_q = next(e for e in r["coupling"]["edges"] if e["edge_id"] == "conn:c_vrm_pcb")["coupled_peak_heat_w"]
    assert d_vrm == pytest.approx(vrm_q * R["conn:c_vrm_pcb"], rel=0.25)  # ~ q R, less the board cooling
    synthetic = {"times_s": [0.0, 1.0, 2.0], "series": [
        {"component_id": "cpu", "role": "junction", "temperature_k": [300.0, 340.0, 330.0]},
        {"component_id": "cpu", "role": "case", "temperature_k": [300.0, 335.0, 325.0]},
        {"component_id": "vrm", "role": "junction", "temperature_k": [300.0, 310.0, 320.0]},
        {"component_id": "vrm", "role": "case", "temperature_k": [300.0, 308.0, 318.0]}]}
    pk = _peaks(p, synthetic)
    assert (pk["cpu"]["peak_k"], pk["cpu"]["time_s"]) == (340.0, 1.0)
    assert (pk["vrm"]["peak_k"], pk["vrm"]["time_s"]) == (320.0, 2.0)


def test_expected_rounds():
    assert expected_rounds([], 0.01, 8) == 3 and expected_rounds([1.0], 0.01, 8) == 3
    assert expected_rounds([1.0], 0.01, 2) == 2  # never beyond max_iter
    assert expected_rounds([1.0, 0.1], 0.01, 8) == 3  # contraction 0.1: one more round reaches 0.01
    assert expected_rounds([1.0, 0.5], 0.01, 8) == 2 + 6  # 0.5^6 x 0.5 < 0.01
    assert expected_rounds([1.0, 0.1, 0.003], 0.01, 8) == 3  # converged
    assert expected_rounds([1.0, 0.1, 0.2], 0.01, 8) == 8  # diverging: the cap


def test_two_way_progress_spans_the_rounds(short_project):
    seen = []
    r = coupled_transient_spatial_analysis(short_project, "component:pcb", 20,
                                           progress=lambda f, ph, d: seen.append((f, ph, d)))
    n = r["coupling"]["iterations"]
    assert {d["round"] for _, _, d in seen} == set(range(1, n + 1))
    assert all(ph.startswith(f"Coupling round {d['round']}: ") for _, ph, d in seen)
    assert all(0.0 <= f <= 1.0 and d["rounds_expected"] >= d["round"] for f, _, d in seen)
    first = [f for f, _, d in seen if d["round"] == 1]
    assert max(first) <= 1.0 / 3 + 1e-9  # round 1 of an expected 3 covers at most a third of the bar
    assert seen[-1][0] > 0.9


def test_two_way_restrictions(short_project):
    with pytest.raises(SpatialError):
        coupled_transient_spatial_analysis(short_project, "heatsink:hs_cpu")
