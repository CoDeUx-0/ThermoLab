"""3D block sub-model of a thick component, built from the solved lumped network."""

import pytest

from thermolab.demo import demo_project
from thermolab.engine.runner import run_steady
from thermolab.engine.spatial import SpatialError, spatial_analysis, spatial_targets


@pytest.fixture(scope="module")
def solved():
    p = demo_project()
    st = run_steady(p)
    assert st["status"] == "converged"
    ids = {c.name: c.id for c in p.components}
    return p, st, ids


def run(solved, name, **kw):
    p, st, ids = solved
    return spatial_analysis(p, st, f"component:{ids[name]}", cells_long=kw.pop("cells_long", 40), model="block", **kw)


def test_targets_offer_block_for_thick_parts(solved):
    p, _, ids = solved
    tg = {t["name"]: t for t in spatial_targets(p)}
    assert tg["Power transistor"]["model"] == "block" and tg["Power transistor"]["models"] == ["block"]
    assert "block" in tg["Main PCB"]["models"] and tg["Main PCB"]["model"] == "plate"


@pytest.mark.parametrize("name,face", [("Power transistor", "right"), ("Voltage regulator", "bottom")])
def test_energy_balance_and_footprint_heat_match_lumped(solved, name, face):
    r = run(solved, name, heat_input=face)
    assert r["model"] == "block" and r["heat_input"] == face
    assert r["stats"]["energy_balance_error"] < 1e-9
    for fp in r["footprints"]:
        assert fp["heat_in_w"] == pytest.approx(fp["lumped_heat_in_w"], rel=0.05)
    assert r["grid_convergence"]["estimated_error_k"] < 0.1
    assert {s["face"] for s in r["slices"]} >= {"zmax", "zmin"}


def test_isothermal_limit_reproduces_the_lumped_temperature(solved):
    r = run(solved, "Power transistor", heat_input="right", k_inplane_w_mk=1e6)
    s = r["stats"]
    assert s["max_k"] - s["min_k"] < 0.05
    assert s["mean_k"] == pytest.approx(s["lumped_temperature_k"], abs=0.1)


def test_facing_wall_connection_is_localised(solved):
    r = run(solved, "Power transistor", heat_input="right")
    wall = [fp for fp in r["footprints"] if fp["name"].startswith("Wall right")]
    assert wall and wall[0]["face"] == "xmax"
    assert any("facing that wall" in a for a in r["assumptions"])
    assert wall[0]["spreading_resistance_k_w"] is None  # heat enters on that same face: no spreading R


def test_part_with_junction_to_case_needs_a_heat_input(solved):
    with pytest.raises(SpatialError, match="Choose the face"):
        run(solved, "Power transistor")
    with pytest.raises(SpatialError, match="heat input must be one of"):
        run(solved, "Power transistor", heat_input="inside")
    r = run(solved, "Power transistor", heat_input="volume")
    assert any("volumetric source" in w for w in r["warnings"])


def test_heat_input_on_the_far_face_raises_the_body_temperature(solved):
    """Heat entering opposite the wall must cross the body: hotter than entering at the wall face."""
    near = run(solved, "Power transistor", heat_input="right")["stats"]["max_k"]
    far = run(solved, "Power transistor", heat_input="left")["stats"]["max_k"]
    assert far > near + 1.0


TAB = {"name": "Cu tab", "thickness_m": 0.0013, "k_w_mk": 390.0}
ATTACH = {"name": "Die attach", "thickness_m": 0.00005, "k_w_mk": 30.0}
DIE = {"name": "Die", "thickness_m": 0.0003, "k_w_mk": 150.0, "heated": True}


def test_layer_fractions_preserve_the_stack_resistance():
    from thermolab.engine.spatial3d import _layer_fractions
    layers = [TAB, ATTACH, DIE]
    k = [390.0, 30.0, 150.0, 0.8]
    for n in (7, 18, 41):
        F = _layer_fractions(layers, 0.0045, n)
        r = sum((0.0045 / n) * sum(F[i, j] / k[j] for j in range(4)) for i in range(n))
        exact = 0.0013 / 390 + 0.00005 / 30 + 0.0003 / 150 + (0.0045 - 0.00165) / 0.8
        assert r == pytest.approx(exact, rel=1e-12)


def test_heated_die_layer_on_a_copper_tab(solved):
    r = run(solved, "Power transistor", heat_input="right", layers=[TAB, ATTACH, DIE], heat_area_fraction=0.25)
    assert r["stats"]["energy_balance_error"] < 1e-8
    die = r["heated_layer"]
    assert die["name"] == "Die" and die["lumped_junction_k"] is not None
    assert die["max_k"] == pytest.approx(r["stats"]["max_k"])  # the die is the hottest part
    assert any("layered block" in a for a in r["assumptions"])
    assert any("heated layer" in w.lower() for w in r["warnings"])


def test_copper_tab_spreads_a_small_heat_patch(solved):
    bare = run(solved, "Power transistor", heat_input="right", heat_area_fraction=0.1)["stats"]["max_k"]
    full_face = run(solved, "Power transistor", heat_input="right")["stats"]["max_k"]
    tab = run(solved, "Power transistor", heat_input="right", heat_area_fraction=0.1, layers=[TAB])["stats"]["max_k"]
    assert bare > full_face + 0.5  # concentrated input is hotter
    assert tab < bare - 0.5  # a copper layer under the patch spreads it


@pytest.mark.parametrize("kw,msg", [
    ({"heat_input": "volume", "layers": [TAB]}, "stacked from a face"),
    ({"heat_input": "right", "layers": [{**TAB, "thickness_m": 0.01}]}, "more than the part"),
    ({"heat_input": "right", "layers": [DIE, {**DIE, "name": "x"}]}, "at most one layer"),
    ({"heat_input": "volume", "heat_area_fraction": 0.5}, "heated area fraction"),
])
def test_layer_validation(solved, kw, msg):
    with pytest.raises(SpatialError, match=msg):
        run(solved, "Power transistor", **kw)


def test_plate_model_rejects_layers(solved):
    p, st, ids = solved
    with pytest.raises(SpatialError, match="3D block"):
        spatial_analysis(p, st, f"component:{ids['Main PCB']}", 40, None, "plate", None, [TAB])


def test_mounted_sink_acts_on_the_face_it_sits_on():
    from thermolab.demo import advanced_cooling_project
    p = advanced_cooling_project()
    st = run_steady(p)
    r = spatial_analysis(p, st, "component:cpu", 30, None, "block", "bottom")
    sink = [f for f in r["footprints"] if f["ref"].startswith("heatsink:")]
    assert sink and sink[0]["face"] == "zmax"
    assert any("acts on the zmax face" in a for a in r["assumptions"])


def test_layered_die_temperature_is_grid_independent(solved):
    """The stack axis is refined to resolve the layers, so the die temperature does not depend on the preset."""
    layers = [TAB, ATTACH, DIE]
    a = run(solved, "Power transistor", heat_input="right", layers=layers, heat_area_fraction=0.25, cells_long=30)
    b = run(solved, "Power transistor", heat_input="right", layers=layers, heat_area_fraction=0.25, cells_long=60)
    assert a["cells_3d"][0] >= 4 * 0.0045 / 0.0003  # >= 4 cells across the die
    assert abs(a["heated_layer"]["max_k"] - b["heated_layer"]["max_k"]) < 0.05
    assert b["grid_convergence"]["estimated_error_k"] < 0.5


def test_cell_budget_presets_give_distinct_grids(solved):
    p, st, ids = solved
    sizes = []
    for budget in (20_000, 60_000, 150_000):
        r = spatial_analysis(p, st, f"component:{ids['Power transistor']}", 400, None, "block", "right", max_cells=budget)
        n = r["cells_3d"][0] * r["cells_3d"][1] * r["cells_3d"][2]
        assert 0.6 * budget < n <= budget
        sizes.append(n)
    assert sizes[0] < sizes[1] < sizes[2]
