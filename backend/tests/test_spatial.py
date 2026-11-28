"""Spatial sub-model: consistency with the lumped solution it is driven by, spreading resistance vs.
Lee et al. (1995), and the API contract (needs a current, converged steady run)."""

import pytest

from thermolab.demo import advanced_cooling_project
from thermolab.engine.runner import run_steady
from thermolab.engine.spatial import SpatialError, spatial_analysis, spatial_targets


@pytest.fixture(scope="module")
def solved():
    p = advanced_cooling_project()
    r = run_steady(p)
    assert r["status"] == "converged"
    return p, r


def test_targets_are_plate_like_parts_and_sink_bases(solved):
    p, _ = solved
    refs = {t["ref"] for t in spatial_targets(p)}
    assert {"component:pcb", "heatsink:hs_cpu", "heatsink:hs_wall"} <= refs
    for t in spatial_targets(p):
        if t["kind"] == "component":
            c = next(c for c in p.components if f"component:{c.id}" == t["ref"])
            thin = c.size_m.z <= 0.25 * min(c.size_m.x, c.size_m.y)
            assert ("plate" in t["models"]) == thin and "block" in t["models"]
        else:
            assert t["models"] == ["plate"]


@pytest.mark.parametrize("target", ["component:pcb", "component:cpu", "heatsink:hs_cpu", "heatsink:hs_wall"])
def test_isothermal_limit_reproduces_the_lumped_temperature(solved, target):
    """With a very large in-plane conductivity the plate is isothermal, i.e. exactly the lumped node.
    The transferred boundary conditions must then give back the lumped temperature: this checks that
    every exchange (face convection, edges, footprints, uniform connections) was carried over with the
    lumped conductance and heat flow."""
    p, r = solved
    s = spatial_analysis(p, r, target, 40, k_inplane_w_mk=1e7)
    st = s["stats"]
    assert st["max_k"] - st["min_k"] < 1e-3
    assert st["mean_k"] == pytest.approx(st["lumped_temperature_k"], abs=2e-3)


@pytest.mark.parametrize("target", ["component:pcb", "component:cpu", "heatsink:hs_cpu"])
def test_energy_balance_and_grid_convergence(solved, target):
    p, r = solved
    s = spatial_analysis(p, r, target, 100)
    assert s["status"] == "converged"
    assert s["stats"]["energy_balance_error"] < 1e-8
    assert sum(e["heat_out_w"] for e in s["exchanges"]) == pytest.approx(
        next(c.power_w for c in p.components if f"component:{c.id}" == target) if target.startswith("component")
        else 0.0, abs=1e-6)
    g = s["grid_convergence"]
    assert g["coarse_cells"] == [s["cells"][0] // 2, s["cells"][1] // 2]
    assert g["estimated_error_k"] < 0.5
    # finer grid moves the peak by no more than the estimate suggests (second-order, error ~ diff/3)
    f = spatial_analysis(p, r, target, 200)
    assert abs(f["stats"]["max_k"] - s["stats"]["max_k"]) < max(0.02, 1.5 * g["estimated_error_k"])


def test_board_resolves_hot_spots_under_sources(solved):
    p, r = solved
    s = spatial_analysis(p, r, "component:pcb", 100)
    fp = {f["ref"]: f for f in s["footprints"]}
    cpu = fp["component:cpu"]
    assert cpu["coupling"] == "heat_flow" and cpu["heat_in_w"] > 0
    assert cpu["rise_above_plate_mean_k"] > 1.0  # finite in-plane conductivity: footprint hotter than the mean
    assert s["stats"]["max_k"] > s["stats"]["lumped_temperature_k"]
    hx, hy = s["stats"]["hotspot_m"]
    x0, y0, x1, y1 = cpu["rect_m"]
    vx0, vy0, vx1, vy1 = fp["component:vrm"]["rect_m"]
    assert (x0 <= hx <= x1 and y0 <= hy <= y1) or (vx0 <= hx <= vx1 and vy0 <= hy <= vy1)
    assert any("spreading resistance" in n for n in s["notes"])
    # higher in-plane k spreads better: lower peak and lower footprint rise
    s2 = spatial_analysis(p, r, "component:pcb", 100, k_inplane_w_mk=200.0)
    assert s2["stats"]["max_k"] < s["stats"]["max_k"]
    assert s2["footprints"][0]["rise_above_plate_mean_k"] < cpu["rise_above_plate_mean_k"]


def test_heat_sink_base_spreading_matches_lee_1995(solved):
    """The resolved in-plane spreading of a sink base (uniform h on the fin side, centred source)
    is what Lee et al.'s closed form approximates; a thin base keeps the 2D model valid."""
    p, r = solved
    s = spatial_analysis(p, r, "heatsink:hs_cpu", 120)
    fp = s["footprints"][0]
    assert fp["coupling"] == "heat_flow"
    assert fp["spreading_resistance_k_w"] == pytest.approx(fp["lumped_spreading_k_w"], rel=0.25)
    # uniform exchange on the fin side: plate mean equals the lumped base temperature
    assert s["stats"]["mean_k"] == pytest.approx(s["stats"]["lumped_temperature_k"], abs=1e-6)


def test_invalid_requests(solved):
    p, r = solved
    with pytest.raises(SpatialError, match="unknown"):
        spatial_analysis(p, r, "component:nope")
    with pytest.raises(SpatialError, match="positive"):
        spatial_analysis(p, r, "component:pcb", k_inplane_w_mk=0.0)
    with pytest.raises(SpatialError, match="exceeds"):
        spatial_analysis(p, r, "component:pcb", 2000)
    with pytest.raises(SpatialError, match="converged"):
        spatial_analysis(p, {**r, "status": "failed"}, "component:pcb")
    thick = next(c for c in p.components if f"component:{c.id}" not in {t["ref"] for t in spatial_targets(p)}) \
        if any(f"component:{c.id}" not in {t["ref"] for t in spatial_targets(p)} for c in p.components) else None
    if thick is not None:
        with pytest.raises(SpatialError, match="plate-like"):
            spatial_analysis(p, r, f"component:{thick.id}")


# ---- two-way coupling ------------------------------------------------------------------
from thermolab.engine.spatial import coupled_spatial_analysis  # noqa: E402


def test_two_way_coupling_converges_to_a_consistent_state(solved):
    """At the fixed point each feeding part's case temperature equals the resolved footprint mean plus
    Q/G of its connection (to within the plate-mean vs lumped-node offset)."""
    p, r = solved
    f = coupled_spatial_analysis(p, r, "component:pcb", 100)
    c = f["coupling"]
    assert c["converged"] and c["iterations"] <= 6
    assert c["summary"]["energy_balance_error"] < 1e-6
    G = {e["id"]: e["conductance_w_k"] for e in r["edges"]}
    comps = {x["id"]: x for x in c["components"]}
    fps = {x["ref"]: x for x in f["footprints"]}
    offset = abs(f["stats"]["mean_minus_lumped_k"])
    for cid, eid in (("cpu", "conn:c_cpu_pcb"), ("vrm", "conn:c_vrm_pcb")):
        comp = next(x for x in p.components if x.id == cid)
        case = comps[cid]["coupled_k"] - comp.power_w * comp.junction_to_case_k_w
        fp = fps[f"component:{cid}"]
        assert case == pytest.approx(fp["mean_temperature_k"] + fp["heat_in_w"] / G[eid], abs=offset + 0.05)
    # spreading makes the board path worse: feeding parts get hotter, less heat goes into the board
    assert comps["cpu"]["delta_k"] > 1.0 and comps["vrm"]["delta_k"] > 1.0
    for e in c["edges"]:
        assert e["added_resistance_k_w"] > 0 and e["coupled_heat_w"] < e["lumped_heat_w"]
    assert not any("between 0 and" in n for n in f["notes"])


def test_two_way_coupling_vanishes_in_the_isothermal_limit_and_shrinks_with_k(solved):
    p, r = solved
    iso = coupled_spatial_analysis(p, r, "component:pcb", 40, k_inplane_w_mk=1e7)
    assert max(abs(x["delta_k"]) for x in iso["coupling"]["components"]) < 0.01
    lo = coupled_spatial_analysis(p, r, "component:pcb", 60, k_inplane_w_mk=20.0)
    hi = coupled_spatial_analysis(p, r, "component:pcb", 60, k_inplane_w_mk=80.0)
    d = lambda f: next(x["delta_k"] for x in f["coupling"]["components"] if x["id"] == "cpu")
    assert 0 < d(hi) < d(lo)


def test_two_way_coupling_rejects_heat_sink_bases(solved):
    p, r = solved
    with pytest.raises(SpatialError, match="Lee"):
        coupled_spatial_analysis(p, r, "heatsink:hs_cpu")
