"""Non-rectangular plates: component cut-outs in the lumped model and the 2D plate sub-model."""

import math

import numpy as np
import pytest

from thermolab.demo import demo_project
from thermolab.engine import outline
from thermolab.engine.runner import input_hash, run_steady
from thermolab.engine.spatial import SpatialError, spatial_analysis, spatial_targets
from thermolab.model import Cutout

HOLE_D = 0.0032


def holed_project():
    p = demo_project()
    pcb = next(c for c in p.components if c.id == "pcb")
    pcb.cutouts = [Cutout(shape="circle", center_x_m=x, center_y_m=y, width_m=HOLE_D)
                   for x, y in ((0.005, 0.005), (0.175, 0.005), (0.005, 0.125), (0.150, 0.125))]
    pcb.cutouts.append(Cutout(shape="rect", center_x_m=0.18, center_y_m=0.13, width_m=0.04, height_m=0.03))  # corner
    pcb.cutouts.append(Cutout(shape="rect", center_x_m=0.03, center_y_m=0.10, width_m=0.02, height_m=0.004))  # slot
    return p


@pytest.fixture(scope="module")
def solved():
    p = holed_project()
    st = run_steady(p)
    assert st["status"] == "converged"
    return p, st


def test_outline_area_and_walls():
    p = holed_project()
    pcb = next(c for c in p.components if c.id == "pcb")
    removed = 4 * math.pi * HOLE_D ** 2 / 4 + 0.02 * 0.015 + 0.02 * 0.004
    assert outline.solid_area(pcb) == pytest.approx(0.18 * 0.13 - removed, rel=1e-4)
    w = outline.wall_lengths(pcb)
    assert w["cutouts"] == pytest.approx(4 * math.pi * HOLE_D + (0.02 + 0.015) + 2 * (0.02 + 0.004), rel=1e-3)
    assert w["right"] == pytest.approx(0.13 - 0.015, rel=1e-3) and w["back"] == pytest.approx(0.18 - 0.02, rel=1e-3)


def test_lumped_model_uses_the_reduced_outline(solved):
    p, st = solved
    base = run_steady(demo_project())
    conv = next(e for e in st["edges"] if e["id"] == "conv:comp:pcb")
    faces = {f["face"]: f for f in conv["calc"]["faces"]}
    assert "cutouts" in faces and faces["cutouts"]["exposed_area_m2"] > 0
    conv0 = next(e for e in base["edges"] if e["id"] == "conv:comp:pcb")
    top0 = {f["face"]: f for f in conv0["calc"]["faces"]}["top"]["exposed_area_m2"]
    assert faces["top"]["exposed_area_m2"] < top0


def test_hash_unchanged_without_cutouts():
    p = demo_project()
    data_hash = input_hash(p)
    p.components[0].cutouts = []
    assert input_hash(p) == data_hash
    p.components[0].cutouts = [Cutout(shape="circle", center_x_m=0.01, center_y_m=0.01, width_m=0.003)]
    assert input_hash(p) != data_hash


def test_plate_field_with_cutouts(solved):
    p, st = solved
    r = spatial_analysis(p, st, "component:pcb", 120)
    assert r["removed_cells"] > 0
    flat = [v for row in r["temperature_k"] for v in row]
    assert any(v is None for v in flat) and all(v is None or v > 250 for v in flat)
    assert r["stats"]["energy_balance_error"] < 1e-9
    assert any(x["name"] == "Cut-out walls" and x["heat_out_w"] > 0 for x in r["exchanges"])
    assert any("cut-out" in a for a in r["assumptions"])
    assert r["grid_convergence"]["estimated_error_k"] is not None and np.isfinite(r["grid_convergence"]["estimated_error_k"])


def test_isothermal_limit_with_cutouts(solved):
    """With k -> inf the plate must sit at the lumped temperature: every exchange (faces, edges, hole walls)
    is rescaled to the lumped areas despite the staircase outline."""
    p, st = solved
    r = spatial_analysis(p, st, "component:pcb", 80, k_inplane_w_mk=1e7)
    assert r["stats"]["max_k"] - r["stats"]["min_k"] < 0.01
    assert r["stats"]["mean_k"] == pytest.approx(r["stats"]["lumped_temperature_k"], abs=0.02)


def test_cutouts_keep_both_models_for_a_thin_part(solved):
    p, st = solved  # the block model with cut-outs is validated in test_fv3d_cutouts.py
    tg = next(t for t in spatial_targets(p) if t["ref"] == "component:pcb")
    assert tg["models"] == ["plate", "block"] and tg["model"] == "plate" and tg["cutouts"] == 6
    r = spatial_analysis(p, st, "component:pcb", 40, model="block")
    assert r["model"] == "block" and r["removed_cells"] > 0


def test_invalid_cutouts_fail_validation():
    p = demo_project()
    pcb = next(c for c in p.components if c.id == "pcb")
    pcb.cutouts = [Cutout(shape="rect", center_x_m=0.5, center_y_m=0.5, width_m=0.01, height_m=0.01)]
    st = run_steady(p)
    assert st["status"] == "failed" and any(i["code"] == "invalid_cutout" for i in st["issues"])
    pcb.cutouts = [Cutout(shape="rect", center_x_m=0.09, center_y_m=0.065, width_m=0.2, height_m=0.2)]
    st = run_steady(p)
    assert any("95 %" in i["message"] for i in st["issues"])


def test_two_way_coupling_with_cutouts(solved):
    from thermolab.engine.spatial import coupled_spatial_analysis
    p, st = solved
    r = coupled_spatial_analysis(p, st, "component:pcb", 60)
    assert r["coupling"]["converged"]
