"""Cut-outs in the 3D block model: the plate's outline mask extruded through z (fv3d active mask, spatial3d,
spatial3d_transient). Validated against the masked 2D plate, energy balance, symmetry, rejection of empty or
split masks, grid convergence, and the isothermal limits of the steady and transient sub-models."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from thermolab.demo import demo_project
from thermolab.engine import fv2d, fv3d, outline
from thermolab.engine.runner import run_steady
from thermolab.engine.spatial import SpatialError, spatial_analysis, spatial_targets
from thermolab.engine.spatial3d_transient import transient_block_analysis
from thermolab.model import Cutout

from test_cutouts import holed_project

T_AIR, T_HOLE = 300.0, 310.0


def _plate_and_block(nx=24, ny=16, nz=2, kz=20.0):
    """The same masked problem as a 2D plate and as a thin block: top / bottom convection, a heated patch on top,
    a convecting west edge and convecting hole walls."""
    lx, ly, t, k = 0.06, 0.04, 0.002, 20.0
    act = np.ones((ny, nx), bool)
    act[6:10, 9:14] = False   # interior hole
    act[-3:, -4:] = False     # cut corner
    act[:2, 3:5] = False      # notch in the south edge
    patch = fv2d.rect_mask(lx, ly, nx, ny, 0.005, 0.02, 0.01, 0.03) * act
    q = 4000.0 * patch                                    # W/m^2 on the top face
    g_top, g_bot, h_edge, h_hole = 12.0, 6.0, 9.0, 8.0
    plate = fv2d.PlateProblem(
        lx=lx, ly=ly, nx=nx, ny=ny, thickness=t, conductivity=lambda T: np.full_like(T, k),
        loads=[fv2d.Load("top", np.full((ny, nx), g_top), T_AIR), fv2d.Load("bottom", np.full((ny, nx), g_bot), T_AIR)],
        source_w_m2=q, edges={"w": fv2d.EdgeBC("convection", T_AIR, h_edge), "e": fv2d.EdgeBC("adiabatic"),
                              "s": fv2d.EdgeBC("adiabatic"), "n": fv2d.EdgeBC("adiabatic")},
        active=act, hole_h_w_m2k=h_hole, hole_temperature_k=T_HOLE)
    act3 = np.broadcast_to(act[None], (nz, ny, nx)).copy()

    def kfn(T):
        return np.full(T.shape, k), np.full(T.shape, k), np.full(T.shape, kz)
    block = fv3d.BlockProblem(
        lx=lx, ly=ly, lz=t, nx=nx, ny=ny, nz=nz, conductivity=kfn,
        loads=[fv3d.FaceLoad("top", "zmax", np.full((ny, nx), g_top), T_AIR),
               fv3d.FaceLoad("bottom", "zmin", np.full((ny, nx), g_bot), T_AIR),
               fv3d.FaceLoad("west", "xmin", np.full((nz, ny), h_edge), T_AIR)],
        fluxes=[fv3d.FaceFlux("patch", "zmax", q)], active=act3, hole_h_w_m2k=h_hole, hole_temperature_k=T_HOLE)
    return plate, block, act


def test_thin_block_with_cutouts_equals_the_masked_plate():
    """With kz -> inf the block's through-thickness mean is the plate solution: same mask, same hole-wall and
    edge conductances (the plate's half cell over t = the sum over the block's z layers). The difference falls
    as 1/kz (the through-thickness resistance) until round-off."""
    err = {}
    for kz in (1e3, 1e5):
        plate, block, act = _plate_and_block(kz=kz)
        ps = fv2d.solve_plate(plate)
        bs = fv3d.solve_block(block)
        Tb = bs.T.mean(axis=0)
        assert np.array_equal(np.isnan(Tb), ~act) and np.array_equal(np.isnan(ps.T), ~act)
        span = np.nanmax(ps.T) - np.nanmin(ps.T)
        assert span > 5
        err[kz] = np.nanmax(np.abs(Tb - ps.T)) / span
        assert bs.energy_balance_error < 1e-8 and ps.energy_balance_error < 1e-10
    assert err[1e5] < 1e-6 and err[1e3] / err[1e5] > 80
    assert bs.hole_heat_w == pytest.approx(ps.hole_heat_w, rel=1e-6)
    assert bs.load_heat_w[2] == pytest.approx(ps.edge_heat_w["w"], rel=1e-6)  # west edge = xmin face


def test_removed_cells_carry_no_heat():
    """Loads, fluxes and sources given over removed cells must not act: the totals count active cells only."""
    _, block, act = _plate_and_block()
    block.source_w_m3 = np.full((block.nz, block.ny, block.nx), 1e5)
    block.fluxes[0] = fv3d.FaceFlux("everywhere", "zmax", np.full((block.ny, block.nx), 1000.0))
    s = fv3d.solve_block(block)
    dx, dy = block.lx / block.nx, block.ly / block.ny
    assert s.flux_heat_w[0] == pytest.approx(1000.0 * act.sum() * dx * dy, rel=1e-12)
    assert s.source_w == pytest.approx(1e5 * act.sum() * dx * dy * block.lz, rel=1e-12)
    assert s.energy_balance_error < 1e-10
    assert np.all(np.isnan(s.face_temperature_k["zmax"][~act])) and np.all(np.isfinite(s.face_temperature_k["zmax"][act]))


@pytest.mark.parametrize("nz", [4, 16])  # 1,536 cells: direct solve; 6,144 cells: CG with a kept factor
def test_transient_step_energy_balance_with_cutouts(nz):
    _, block, act = _plate_and_block(nz=nz, kz=20.0)
    C = np.full((nz, block.ny, block.nx), 2.0)
    T = np.full(C.shape, 300.0)
    T[~block.active] = np.nan
    cache: dict = {}
    for _ in range(4):
        s = fv3d.step_block(block, T, C, 5.0, cache)
        assert s.energy_balance_error < 1e-9
        assert np.all(np.isnan(s.T[~block.active])) and np.all(np.isfinite(s.T[block.active]))
        T = s.T
    assert s.hole_heat_w != 0 and s.stored_w > 0


def test_symmetric_cutout_gives_a_symmetric_field():
    """A centred round hole (rasterised by engine.outline, as the plate) on a square block with symmetric loads:
    the field must be symmetric under x and y mirrors and the x <-> y swap."""
    L, n, nz = 0.04, 24, 6
    part = SimpleNamespace(size_m=SimpleNamespace(x=L, y=L, z=0.01),
                           cutouts=[Cutout(shape="circle", center_x_m=L / 2, center_y_m=L / 2, width_m=0.013)])
    act = outline.solid_fraction(part, n, n) >= 0.5
    assert (~act).sum() > 0
    act3 = np.broadcast_to(act[None], (nz, n, n)).copy()
    side = np.full((nz, n), 4.0)
    pp = fv3d.BlockProblem(
        lx=L, ly=L, lz=0.01, nx=n, ny=n, nz=nz, conductivity=lambda T: np.full_like(T, 5.0),
        loads=[fv3d.FaceLoad("top", "zmax", np.full((n, n), 15.0), T_AIR)]
              + [fv3d.FaceLoad(f, f, side, T_AIR) for f in ("xmin", "xmax", "ymin", "ymax")],
        source_w_m3=np.full((nz, n, n), 2e5), active=act3, hole_h_w_m2k=6.0, hole_temperature_k=T_HOLE)
    T = fv3d.solve_block(pp).T
    span = np.nanmax(T) - np.nanmin(T)
    assert span > 1
    for M in (T[:, :, ::-1], T[:, ::-1, :], np.swapaxes(T, 1, 2)):
        assert np.array_equal(np.isnan(M), np.isnan(T))
        assert np.nanmax(np.abs(M - T)) < 1e-9 * span


def test_empty_or_split_masks_are_rejected():
    _, block, _ = _plate_and_block()
    block.active = np.zeros_like(block.active)
    with pytest.raises(ValueError, match="at least one cell"):
        fv3d.solve_block(block)
    _, block, _ = _plate_and_block()
    block.active[:, :, 12] = False  # a slot across the whole part
    with pytest.raises(ValueError, match="separate pieces"):
        fv3d.solve_block(block)
    C = np.ones(block.active.shape)
    with pytest.raises(ValueError, match="separate pieces"):
        fv3d.step_block(block, np.full(C.shape, 300.0), C, 1.0)


def test_grid_convergence_on_a_holed_block():
    """A rectangular hole whose edges lie on cell faces at every level (the staircase is exact). The hole-wall
    heat converges at second order (change ~4x smaller per refinement); the block mean at the order 4/3 that the
    re-entrant hole corners allow (2^(4/3) = 2.52), as for the masked plate."""
    lx, ly, lz = 0.04, 0.02, 0.01

    def solve(n):
        nx, ny, nz = 8 * n, 4 * n, 2 * n
        xc = (np.arange(nx) + 0.5) * lx / nx
        yc = (np.arange(ny) + 0.5) * ly / ny
        hole = (np.abs(xc[None, :] - 0.02) < 0.005) & (np.abs(yc[:, None] - 0.01) < 0.005)
        act3 = np.broadcast_to(~hole[None], (nz, ny, nx)).copy()
        q = fv2d.rect_mask(lx, ly, nx, ny, 0.0, 0.01, 0.0, ly) * 5e4
        pp = fv3d.BlockProblem(
            lx=lx, ly=ly, lz=lz, nx=nx, ny=ny, nz=nz, conductivity=lambda T: np.full_like(T, 3.0),
            loads=[fv3d.FaceLoad("bottom", "zmin", np.full((ny, nx), 50.0), T_AIR),
                   fv3d.FaceLoad("east", "xmax", np.full((nz, ny), 20.0), T_AIR)],
            fluxes=[fv3d.FaceFlux("in", "zmax", q)], active=act3, hole_h_w_m2k=30.0, hole_temperature_k=T_AIR)
        s = fv3d.solve_block(pp)
        assert s.energy_balance_error < 1e-9
        return float(np.nanmean(s.T)), s.hole_heat_w

    r = [solve(n) for n in (1, 2, 4, 8)]
    for q, lo in ((0, 2.4), (1, 3.8)):
        d = [abs(r[i + 1][q] - r[i][q]) for i in range(3)]
        assert all(d[i] / d[i + 1] > lo for i in range(2)), (q, d)


# ---------------------------------------------------------------------------------- sub-model (spatial3d)
@pytest.fixture(scope="module")
def holed_pcb():
    p = holed_project()
    st = run_steady(p)
    assert st["status"] == "converged"
    return p, st


def test_cut_out_parts_offer_the_block_model(holed_pcb):
    p, _ = holed_pcb
    tg = next(t for t in spatial_targets(p) if t["ref"] == "component:pcb")
    assert tg["models"] == ["plate", "block"] and tg["model"] == "plate" and tg["cutouts"] == 6


def test_holed_board_block_matches_the_plate(holed_pcb):
    """Thin board, high isotropic k: the block (4 cell layers) and the plate sub-models agree, with the same
    removed cells, energy closing and every lumped exchange kept (hole walls included)."""
    p, st = holed_pcb
    pl = spatial_analysis(p, st, "component:pcb", 80, 50.0, "plate")
    bl = spatial_analysis(p, st, "component:pcb", 80, 50.0, "block")
    assert bl["cells"] == pl["cells"] and bl["removed_cells"] == pl["removed_cells"] > 0
    top = np.array([[np.nan if v is None else v for v in row] for row in bl["temperature_k"]])
    pt = np.array([[np.nan if v is None else v for v in row] for row in pl["temperature_k"]])
    assert np.array_equal(np.isnan(top), np.isnan(pt))
    span = pl["stats"]["max_k"] - pl["stats"]["min_k"]
    assert bl["stats"]["mean_k"] == pytest.approx(pl["stats"]["mean_k"], abs=0.005 * span)
    assert bl["stats"]["max_k"] == pytest.approx(pl["stats"]["max_k"], abs=0.01 * span)
    assert bl["stats"]["energy_balance_error"] < 1e-9
    walls = {r["model"]: next(x["heat_out_w"] for x in r["exchanges"] if x["name"] == "Cut-out walls") for r in (pl, bl)}
    assert walls["block"] == pytest.approx(walls["plate"], rel=0.03) and walls["block"] > 0
    assert any("extruded through the full height" in a for a in bl["assumptions"])
    assert all(sl["removed_cells"] > 0 for sl in bl["slices"] if sl["id"] in ("top", "mid", "bottom"))
    json.dumps(bl, allow_nan=False)  # removed cells are null, never NaN
    from thermolab.report import _spatial_section
    html = _spatial_section({"result": {**bl, "base_run_id": "steady"}, "label": "holed block"})
    assert "Cut-out cell columns removed (through the height)" in html


def test_holed_block_isothermal_limit(holed_pcb):
    """k -> inf: every exchange keeps its lumped total on the remaining material, so the block sits at the
    lumped temperature."""
    p, st = holed_pcb
    r = spatial_analysis(p, st, "component:pcb", 60, 1e7, "block")
    assert r["stats"]["max_k"] - r["stats"]["min_k"] < 0.01
    assert r["stats"]["mean_k"] == pytest.approx(r["stats"]["lumped_temperature_k"], abs=0.02)


def test_block_split_by_a_slot_is_rejected(holed_pcb):
    p, _ = holed_pcb
    q = p.model_copy(deep=True)
    pcb = next(c for c in q.components if c.id == "pcb")
    pcb.cutouts = [Cutout(shape="rect", center_x_m=0.09, center_y_m=0.065, width_m=0.01, height_m=0.2)]
    st = run_steady(q)
    assert st["status"] == "converged"
    for model in ("plate", "block"):  # same behaviour as the plate
        with pytest.raises(SpatialError, match="separate pieces"):
            spatial_analysis(q, st, "component:pcb", 40, None, model)


def _holed_transistor():
    p = demo_project()
    p.transient.fan_schedules = {}
    p.transient.power_schedules = {}
    p.transient.duration_s, p.transient.time_step_s = 240.0, 4.0
    q1 = next(c for c in p.components if c.name == "Power transistor")
    q1.cutouts = [Cutout(shape="circle", center_x_m=0.00225, center_y_m=0.005, width_m=0.002)]  # mounting hole
    return p, f"component:{q1.id}"


def test_thick_part_with_a_hole_steady_and_transient():
    p, tgt = _holed_transistor()
    st = run_steady(p)
    assert st["status"] == "converged"
    s = spatial_analysis(p, st, tgt, 40, None, "block", "right", max_cells=4000)
    assert s["removed_cells"] > 0 and s["stats"]["energy_balance_error"] < 1e-9
    assert next(x["heat_out_w"] for x in s["exchanges"] if x["name"] == "Cut-out walls") > 0
    # transient, k -> inf: the remaining cells hold the lumped capacitance, so the mean follows the lumped node
    r = transient_block_analysis(p, tgt, 40, k_override=1e6, heat_input="right", max_cells=4000)
    mean, lumped = np.array(r["series"]["mean_k"]), np.array(r["series"]["lumped_k"])
    assert lumped[-1] - lumped[0] > 5
    assert np.max(np.abs(mean - lumped)) < 3e-4  # series rounded to 0.1 mK
    # transient, material k: energy per step, removed cells null in every frame
    r = transient_block_analysis(p, tgt, 40, heat_input="right", max_cells=4000)
    assert r["stats"]["energy_balance_error"] < 1e-8 and r["removed_cells"] == s["removed_cells"]
    for fr in r["frames"]:
        flat = [v for row in fr["slices"]["top"] for v in row]
        assert sum(v is None for v in flat) == r["removed_cells"] and all(v is None or v > 290 for v in flat)
    assert np.isfinite(r["grid_convergence"]["estimated_error_k"])
    assert any("extruded through the full height" in a for a in r["assumptions"])
    json.dumps(r, allow_nan=False)
