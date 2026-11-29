"""API integration: project lifecycle, runs, reproducibility, report."""

import base64
import importlib
import os
import re

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path):
    os.environ["THERMOLAB_DATA"] = str(tmp_path)
    import thermolab.api.app as app_module
    importlib.reload(app_module)
    return TestClient(app_module.app)


def test_project_lifecycle_and_runs(client):
    p = client.post("/api/projects", json={"template": "demo"}).json()
    pid = p["id"]
    assert p["illustrative"] is True
    assert len(client.get("/api/projects").json()) == 1

    # rename / duplicate / archive
    assert client.patch(f"/api/projects/{pid}", json={"name": "Renamed"}).json()["name"] == "Renamed"
    dup = client.post(f"/api/projects/{pid}/duplicate").json()
    assert dup["id"] != pid and dup["name"] == "Renamed (copy)"
    client.patch(f"/api/projects/{dup['id']}", json={"archived": True})
    assert len(client.get("/api/projects").json()) == 1
    assert len(client.get("/api/projects", params={"include_archived": True}).json()) == 2
    assert len(client.get("/api/projects", params={"q": "renamed"}).json()) == 1

    # steady run on stored project
    run = client.post(f"/api/projects/{pid}/runs", json={"type": "steady"}).json()
    assert run["result"]["status"] == "converged"
    assert run["project_snapshot"]["id"] == pid

    # modify, re-run, compare: stored snapshot reproduces the earlier result
    doc = client.get(f"/api/projects/{pid}").json()
    doc["fans"][0]["operating_airflow_m3_s"] *= 2
    assert client.put(f"/api/projects/{pid}", json=doc).status_code == 200
    run2 = client.post(f"/api/projects/{pid}/runs", json={"type": "steady"}).json()
    assert run2["input_hash"] != run["input_hash"]
    assert run2["result"]["summary"]["max_component_temperature_k"] < run["result"]["summary"]["max_component_temperature_k"]
    listing = client.get(f"/api/projects/{pid}/runs").json()
    assert [r["id"] for r in listing] == [run2["id"], run["id"]]

    replay = client.post("/api/solve/steady", json=run["project_snapshot"]).json()
    assert replay["summary"]["max_component_temperature_k"] == pytest.approx(
        run["result"]["summary"]["max_component_temperature_k"], abs=1e-9)

    tr = client.post(f"/api/projects/{pid}/runs", json={"type": "transient"}).json()
    assert tr["result"]["status"] == "converged"
    html = client.get(f"/api/projects/{pid}/runs/{run2['id']}/report", params={"transient": tr["id"]}).text
    assert "Assumptions and limitations" in html and "illustrative" in html


def test_schema_rejects_unknown_fields_and_bad_runs_fail_cleanly(client):
    p = client.post("/api/projects", json={"name": "Blank"}).json()
    bad = dict(p, bogus=1)
    assert client.put(f"/api/projects/{p['id']}", json=bad).status_code == 422
    doc = dict(p)
    doc["enclosure"]["wall_thickness_m"] = -1
    client.put(f"/api/projects/{p['id']}", json=doc)
    run = client.post(f"/api/projects/{p['id']}/runs", json={"type": "steady"}).json()
    assert run["result"]["status"] == "failed"
    assert any(i["code"] == "invalid_geometry" for i in run["result"]["issues"])


def test_store_survives_data_folder_removed_at_runtime(client, tmp_path):
    import shutil
    shutil.rmtree(tmp_path)
    assert client.get("/api/projects").json() == []
    p = client.post("/api/projects", json={"template": "demo"})
    assert p.status_code == 201
    pid = p.json()["id"]
    shutil.rmtree(tmp_path / "runs", ignore_errors=True)
    assert client.post(f"/api/projects/{pid}/runs", json={"type": "steady"}).json()["result"]["status"] == "converged"


def test_advanced_demo_and_airflow_endpoint(client):
    p = client.post("/api/projects", json={"template": "demo_advanced"}).json()
    assert p["schema_version"] == 2 and p["illustrative"] and p["heat_sinks"] and p["vents"]
    run = client.post(f"/api/projects/{p['id']}/runs", json={"type": "steady"}).json()
    res = run["result"]
    assert res["status"] == "converged"
    assert res["summary"]["energy_balance_error"] < 1e-6
    assert {s["id"] for s in res["heat_sinks"]} == {"hs_cpu", "hs_wall"}
    a = client.post("/api/airflow", json=p).json()
    assert a["status"] == "ok"
    fan = a["fans"][0]
    assert 0 < fan["flow_m3_s"] < fan["free_air_flow_m3_s"]  # installed flow below free-air flow
    assert a["operating_pressure_pa"] == pytest.approx(a["system_coefficient_pa_s2_m6"] * a["total_flow_m3_s"] ** 2)
    assert res["airflow"]["total_flow_m3_s"] == pytest.approx(a["total_flow_m3_s"])
    rep = client.get(f"/api/projects/{p['id']}/runs/{run['id']}/report")
    assert rep.status_code == 200 and "Heat-sink results" in rep.text and "Airflow" in rep.text
    # broken curve -> airflow endpoint fails cleanly
    p["fans"][0]["curve"] = [{"flow_m3_s": 0.0, "pressure_pa": 5.0}]
    bad = client.post("/api/airflow", json=p).json()
    assert bad["status"] == "failed" and bad["issues"][0]["code"] == "invalid_fan_curve"


def test_spatial_run_requires_current_converged_steady_run(client):
    p = client.post("/api/projects", json={"template": "demo_advanced"}).json()
    pid = p["id"]
    body = {"target": "component:pcb", "cells_long": 60}
    assert client.post(f"/api/projects/{pid}/spatial", json=body).status_code == 409  # no steady run yet
    targets = client.get(f"/api/projects/{pid}/spatial/targets").json()
    assert "component:pcb" in {t["ref"] for t in targets}
    steady = client.post(f"/api/projects/{pid}/runs", json={"type": "steady"}).json()
    res = client.post(f"/api/projects/{pid}/spatial", json=body)
    assert res.status_code == 201
    run = res.json()
    assert run["type"] == "spatial" and run["base_run_id"] == steady["id"]
    assert run["input_hash"] == steady["input_hash"]
    field = run["result"]
    assert len(field["temperature_k"]) == field["cells"][1] and len(field["temperature_k"][0]) == field["cells"][0]
    listed = client.get(f"/api/projects/{pid}/runs").json()
    assert listed[0]["type"] == "spatial" and listed[0]["summary"]["target"] == "component:pcb"
    two = client.post(f"/api/projects/{pid}/spatial", json={**body, "coupling": "two_way"}).json()
    assert two["result"]["coupling"]["mode"] == "two_way" and two["result"]["coupling"]["converged"]
    rep2 = client.get(f"/api/projects/{pid}/runs/{steady['id']}/report", params={"spatial": two["id"]})
    assert "Two-way coupling" in rep2.text
    assert client.post(f"/api/projects/{pid}/spatial", json={"target": "heatsink:hs_cpu", "coupling": "two_way"}).status_code == 422
    # bad requests
    assert client.post(f"/api/projects/{pid}/spatial", json={"target": "component:nope"}).status_code == 422
    assert client.post(f"/api/projects/{pid}/spatial", json={**body, "cells_long": 4}).status_code == 422
    assert client.post(f"/api/projects/{pid}/spatial", json={**body, "k_inplane_w_mk": -1}).status_code == 422
    # report on the steady run can include the field
    rep = client.get(f"/api/projects/{pid}/runs/{steady['id']}/report", params={"spatial": run["id"]})
    assert rep.status_code == 200 and "Spatial temperature field" in rep.text
    # a spatial run is not a report base
    assert client.get(f"/api/projects/{pid}/runs/{run['id']}/report").status_code == 400
    # edit the project -> steady run is stale -> 409
    doc = client.get(f"/api/projects/{pid}").json()
    doc["components"][1]["power_w"] += 1
    client.put(f"/api/projects/{pid}", json=doc)
    stale = client.post(f"/api/projects/{pid}/spatial", json=body)
    assert stale.status_code == 409 and "out of date" in stale.json()["detail"]


def test_block_spatial_run_and_report(client):
    p = client.post("/api/projects", json={"template": "demo_advanced"}).json()
    pid = p["id"]
    targets = client.get(f"/api/projects/{pid}/spatial/targets").json()
    block = next(t for t in targets if t["model"] == "block")
    assert block["models"][-1] == "block"
    steady = client.post(f"/api/projects/{pid}/runs", json={"type": "steady"}).json()
    body = {"target": block["ref"], "cells_long": 30, "model": "block", "heat_input": "volume"}
    run = client.post(f"/api/projects/{pid}/spatial", json=body)
    assert run.status_code == 201, run.text
    res = run.json()["result"]
    assert res["model"] == "block" and res["summary"]["model"] == "block"
    assert len(res["cells_3d"]) == 3 and {s["face"] for s in res["slices"]} >= {"zmax"}
    rep = client.get(f"/api/projects/{pid}/runs/{steady['id']}/report", params={"spatial": run.json()["id"]})
    assert rep.status_code == 200 and "3D block" in rep.text and "Through-thickness" in rep.text
    two = client.post(f"/api/projects/{pid}/spatial", json={**body, "coupling": "two_way"})
    assert two.status_code == 422 and "plate" in two.json()["detail"]
    bad = client.post(f"/api/projects/{pid}/spatial", json={**body, "heat_input": "inside"})
    assert bad.status_code == 422
    layered = {**body, "target": "component:q1", "heat_input": "right", "heat_area_fraction": 0.25,
               "layers": [{"name": "Tab", "thickness_m": 0.0013, "k_w_mk": 390},
                          {"name": "Die", "thickness_m": 0.0003, "k_w_mk": 150, "heated": True}]}
    lr = client.post(f"/api/projects/{pid}/spatial", json=layered)
    assert lr.status_code == 201, lr.text
    assert lr.json()["result"]["heated_layer"]["name"] == "Die"
    rep = client.get(f"/api/projects/{pid}/runs/{steady['id']}/report", params={"spatial": lr.json()["id"]})
    assert "Internal layers" in rep.text and "Heated layer max" in rep.text
    for bad_layer in ({"thickness_m": 0, "k_w_mk": 1}, {"thickness_m": 0.001, "k_w_mk": -1}):
        assert client.post(f"/api/projects/{pid}/spatial", json={**layered, "layers": [bad_layer]}).status_code == 422
    assert client.post(f"/api/projects/{pid}/spatial", json={**layered, "heat_area_fraction": 0}).status_code == 422


def test_cutouts_round_trip_and_report(client):
    p = client.post("/api/projects", json={"template": "demo"}).json()
    pid = p["id"]
    doc = client.get(f"/api/projects/{pid}").json()
    pcb = next(c for c in doc["components"] if c["id"] == "pcb")
    pcb["cutouts"] = [{"shape": "circle", "center_x_m": 0.005, "center_y_m": 0.005, "width_m": 0.0032},
                      {"shape": "rect", "center_x_m": 0.18, "center_y_m": 0.13, "width_m": 0.04, "height_m": 0.03}]
    assert client.put(f"/api/projects/{pid}", json=doc).status_code == 200
    saved = client.get(f"/api/projects/{pid}").json()
    assert len(next(c for c in saved["components"] if c["id"] == "pcb")["cutouts"]) == 2
    steady = client.post(f"/api/projects/{pid}/runs", json={"type": "steady"}).json()
    assert steady["result"]["status"] == "converged"
    run = client.post(f"/api/projects/{pid}/spatial", json={"target": "component:pcb", "cells_long": 60}).json()
    assert run["result"]["removed_cells"] > 0
    rep = client.get(f"/api/projects/{pid}/runs/{steady['id']}/report", params={"spatial": run["id"]})
    assert rep.status_code == 200 and "Cut-out cells removed" in rep.text
    block = client.post(f"/api/projects/{pid}/spatial", json={"target": "component:pcb", "cells_long": 40, "model": "block"})
    assert block.status_code == 201, block.text  # cut-outs extrude through the 3D block
    b = block.json()["result"]
    assert b["model"] == "block" and b["removed_cells"] > 0
    assert any(v is None for row in b["slices"][0]["temperature_k"] for v in row)
    rep = client.get(f"/api/projects/{pid}/runs/{steady['id']}/report", params={"spatial": block.json()["id"]})
    assert rep.status_code == 200 and "Cut-out cell columns removed" in rep.text


def test_transient_spatial_run_requires_current_transient_run(client):
    p = client.post("/api/projects", json={"template": "demo_advanced"}).json()
    pid = p["id"]
    doc = client.get(f"/api/projects/{pid}").json()
    doc["transient"].update(duration_s=120.0, time_step_s=4.0)
    client.put(f"/api/projects/{pid}", json=doc)
    body = {"target": "component:pcb", "cells_long": 30, "analysis": "transient"}
    assert client.post(f"/api/projects/{pid}/spatial", json=body).status_code == 409  # no transient run
    tr = client.post(f"/api/projects/{pid}/runs", json={"type": "transient"}).json()
    res = client.post(f"/api/projects/{pid}/spatial", json=body)
    assert res.status_code == 201
    run = res.json()
    r = run["result"]
    assert run["base_run_id"] == tr["id"] and r["analysis"] == "transient"
    assert len(r["times_s"]) == r["time"]["field_steps"] + 1 == 31
    assert r["frames_encoding"] == "u16-base64"
    assert len(base64.b64decode(r["frames"][0]["q"])) == 2 * r["cells"][0] * r["cells"][1]
    assert r["summary"]["analysis"] == "transient"
    tw = client.post(f"/api/projects/{pid}/spatial", json={**body, "coupling": "two_way"})
    assert tw.status_code == 201
    c = tw.json()["result"]["coupling"]
    assert c["mode"] == "two_way" and tw.json()["result"]["summary"]["coupling"] == "two_way"
    assert c["components"] and {"network_peak_k", "coupled_peak_k", "coupled_peak_time_s", "status"} <= set(c["components"][0])
    hs = client.post(f"/api/projects/{pid}/spatial", json={**body, "target": "heatsink:hs_cpu"})
    assert hs.status_code == 201 and hs.json()["result"]["target"] == "heatsink:hs_cpu"
    bad = client.post(f"/api/projects/{pid}/spatial", json={**body, "target": "heatsink:hs_cpu", "coupling": "two_way"})
    assert bad.status_code == 422 and "heat-sink base" in bad.json()["detail"]
    assert client.post(f"/api/projects/{pid}/spatial",
                       json={**body, "model": "block", "coupling": "two_way"}).status_code == 422  # 3D: one-way
    assert client.post(f"/api/projects/{pid}/spatial", json={**body, "target": "component:q1"}).status_code == 422
    assert client.post(f"/api/projects/{pid}/spatial", json={**body, "field_steps": 10}).status_code == 422
    doc = client.get(f"/api/projects/{pid}").json()
    doc["transient"]["duration_s"] = 160.0
    client.put(f"/api/projects/{pid}", json=doc)
    stale = client.post(f"/api/projects/{pid}/spatial", json=body)
    assert stale.status_code == 409 and "out of date" in stale.json()["detail"]


def _poll_job(client, pid, jid, timeout_s=120.0):
    import time
    deadline = time.monotonic() + timeout_s
    while True:
        j = client.get(f"/api/projects/{pid}/spatial/jobs/{jid}").json()
        if j["status"] in ("done", "failed", "cancelled") or time.monotonic() > deadline:
            return j
        time.sleep(0.05)


def _transient_project(client, duration_s, step_s):
    pid = client.post("/api/projects", json={"template": "demo_advanced"}).json()["id"]
    doc = client.get(f"/api/projects/{pid}").json()
    doc["transient"].update(duration_s=duration_s, time_step_s=step_s)
    client.put(f"/api/projects/{pid}", json=doc)
    return pid


def test_transient_spatial_job_lifecycle(client):
    pid = _transient_project(client, 120.0, 4.0)
    body = {"target": "component:pcb", "cells_long": 30, "analysis": "transient"}
    start = client.post(f"/api/projects/{pid}/spatial/jobs", json=body)
    assert start.status_code == 409  # no transient run: reported immediately, no job created
    tr = client.post(f"/api/projects/{pid}/runs", json={"type": "transient"}).json()
    assert client.post(f"/api/projects/{pid}/spatial/jobs", json={**body, "target": "component:q1"}).status_code == 422
    assert client.post(f"/api/projects/{pid}/spatial/jobs",
                       json={**body, "target": "heatsink:hs_cpu", "coupling": "two_way"}).status_code == 422
    assert client.post(f"/api/projects/{pid}/spatial/jobs", json={**body, "analysis": "steady"}).status_code == 422
    start = client.post(f"/api/projects/{pid}/spatial/jobs", json=body)
    assert start.status_code == 202
    jid = start.json()["job_id"]
    j = _poll_job(client, pid, jid)
    assert j["status"] == "done" and j["progress"] == 1.0 and j["error"] is None and j["elapsed_s"] > 0
    assert j["work_fraction"] == 1.0 and j["round"] is None and j["rounds_expected"] is None  # one-way: no rounds
    run = j["run"]
    assert run["type"] == "spatial" and run["base_run_id"] == tr["id"] and run["result"]["analysis"] == "transient"
    assert len(run["result"]["times_s"]) == 31
    stored = [r for r in client.get(f"/api/projects/{pid}/runs").json() if r["type"] == "spatial"]
    assert [r["id"] for r in stored] == [run["id"]]
    assert client.get(f"/api/projects/{pid}/spatial/jobs/job_missing").status_code == 404
    other = client.post("/api/projects", json={"template": "demo"}).json()["id"]
    assert client.get(f"/api/projects/{other}/spatial/jobs/{jid}").status_code == 404  # jobs belong to a project
    assert client.delete(f"/api/projects/{pid}/spatial/jobs/{jid}").json()["status"] == "done"  # finished: unchanged


def test_transient_spatial_job_cancel_stores_nothing(client):
    pid = _transient_project(client, 3600.0, 1.0)
    client.post(f"/api/projects/{pid}/runs", json={"type": "transient"})
    jid = client.post(f"/api/projects/{pid}/spatial/jobs",
                      json={"target": "component:pcb", "cells_long": 30, "analysis": "transient"}).json()["job_id"]
    assert client.delete(f"/api/projects/{pid}/spatial/jobs/{jid}").json()["cancel_requested"] is True
    j = _poll_job(client, pid, jid, timeout_s=30.0)
    assert j["status"] == "cancelled" and j["run"] is None
    assert not [r for r in client.get(f"/api/projects/{pid}/runs").json() if r["type"] == "spatial"]
def _short_transient_field(client, template="demo_advanced", edit=None):
    p = client.post("/api/projects", json={"template": template}).json()
    pid = p["id"]
    doc = client.get(f"/api/projects/{pid}").json()
    doc["transient"].update(duration_s=120.0, time_step_s=4.0)
    if edit:
        edit(doc)
    assert client.put(f"/api/projects/{pid}", json=doc).status_code == 200
    steady = client.post(f"/api/projects/{pid}/runs", json={"type": "steady"}).json()
    tr = client.post(f"/api/projects/{pid}/runs", json={"type": "transient"}).json()
    res = client.post(f"/api/projects/{pid}/spatial", json={"target": "component:pcb", "cells_long": 30,
                                                            "analysis": "transient"})
    assert res.status_code == 201, res.text
    return pid, steady, tr, res.json()


def test_report_includes_transient_field(client):
    pid, steady, tr, field = _short_transient_field(client)
    url = f"/api/projects/{pid}/runs/{steady['id']}/report"
    rep = client.get(url, params={"transient": tr["id"], "transient_spatial": field["id"]})
    assert rep.status_code == 200, rep.text
    html = rep.text
    assert "Transient temperature field" in html and "Transient response" in html
    assert "Shared colour scale" in html and "Estimated time-step error" in html and "Peak max (°C)" in html
    assert html.count("<figure>") == 3 and not re.search(r"nan|inf", html, re.I)
    assert "role='img'" in html and "Plate max" in html and "Lumped node" in html
    # without the parameter the section is absent; a transient field passed as `spatial` is ignored (not this base)
    assert "Transient temperature field" not in client.get(url, params={"transient": tr["id"]}).text
    assert "Transient temperature field" not in client.get(url, params={"spatial": field["id"]}).text
    # missing / mismatched / wrong-kind runs
    miss = client.get(url, params={"transient_spatial": field["id"]})
    assert miss.status_code == 400 and "'transient'" in miss.json()["detail"]
    tr2 = client.post(f"/api/projects/{pid}/runs", json={"type": "transient"}).json()
    bad = client.get(url, params={"transient": tr2["id"], "transient_spatial": field["id"]})
    assert bad.status_code == 400 and tr["id"] in bad.json()["detail"]
    assert client.get(url, params={"transient": steady["id"], "transient_spatial": field["id"]}).status_code == 400
    steady_field = client.post(f"/api/projects/{pid}/spatial", json={"target": "component:pcb", "cells_long": 30}).json()
    assert client.get(url, params={"transient": tr["id"], "transient_spatial": steady_field["id"]}).status_code == 400
    # the steady `spatial` behaviour is unchanged alongside
    both = client.get(url, params={"spatial": steady_field["id"], "transient": tr["id"], "transient_spatial": field["id"]})
    assert "9c. Transient response" in both.text and "9d. Spatial temperature field" in both.text
    assert "9e. Transient temperature field" in both.text
    # without the steady field the transient field moves up to 9d: numbering stays consecutive
    assert "9d. Transient temperature field" in client.get(url, params={"transient": tr["id"],
                                                                         "transient_spatial": field["id"]}).text


def test_report_transient_field_with_cutouts(client):
    def holes(doc):
        pcb = next(c for c in doc["components"] if c["id"] == "pcb")
        pcb["cutouts"] = [{"shape": "rect", "center_x_m": pcb["size_m"]["x"] / 2, "center_y_m": pcb["size_m"]["y"] / 2,
                           "width_m": pcb["size_m"]["x"] / 4, "height_m": pcb["size_m"]["y"] / 4}]
    pid, steady, tr, field = _short_transient_field(client, edit=holes)
    assert field["result"]["removed_cells"] > 0
    rep = client.get(f"/api/projects/{pid}/runs/{steady['id']}/report",
                     params={"transient": tr["id"], "transient_spatial": field["id"]})
    assert rep.status_code == 200 and "Transient temperature field" in rep.text and "Cut-out cells removed" in rep.text


def test_frame_grid_decodes_encoded_frames():
    import base64
    import struct

    from thermolab.report import _frame_grid
    nx, ny, lo, sc = 3, 2, 300.0, 0.01
    q = [0, 100, 65535, 2000, 65534, 7]
    frame = {"time_s": 4.0, "lo_k": lo, "scale_k": sc, "q": base64.b64encode(struct.pack(f"<{nx * ny}H", *q)).decode()}
    res = {"cells": [nx, ny], "frames_encoding": "u16-base64", "frames": [frame]}
    G = _frame_grid(res, 0)
    assert len(G) == ny and all(len(r) == nx for r in G)
    assert G[0][0] == pytest.approx(300.0) and G[0][1] == pytest.approx(301.0) and G[0][2] is None
    assert G[1][0] == pytest.approx(320.0) and G[1][1] == pytest.approx(300 + 655.34) and G[1][2] == pytest.approx(300.07)
    plain = {"cells": [2, 1], "frames": [{"time_s": 0.0, "temperature_k": [[301.0, None]]}]}
    assert _frame_grid(plain, 0) == [[301.0, None]]


def test_transient_block_field_through_the_api(client):
    p = client.post("/api/projects", json={"template": "demo_advanced"}).json()
    pid = p["id"]
    doc = client.get(f"/api/projects/{pid}").json()
    doc["transient"].update(duration_s=120.0, time_step_s=4.0)
    client.put(f"/api/projects/{pid}", json=doc)
    client.post(f"/api/projects/{pid}/runs", json={"type": "transient"})
    body = {"target": "component:q1", "model": "block", "analysis": "transient", "cells_long": 400, "max_cells": 4000,
            "field_steps": 600, "heat_input": "right",
            "layers": [{"name": "Die", "thickness_m": 0.0003, "k_w_mk": 150, "heated": True, "rho_cp_j_m3k": 1.63e6}]}
    res = client.post(f"/api/projects/{pid}/spatial", json=body)
    assert res.status_code == 201, res.text
    r = res.json()["result"]
    assert r["model"] == "block" and r["analysis"] == "transient" and r["summary"]["model"] == "block"
    assert r["time"]["max_field_steps"] == 200 and r["time"]["requested_field_steps"] == 600  # 3D cap ...
    assert any("Requested 600 field time steps" in n for n in r["notes"])  # ... stated in the result
    quiet = client.post(f"/api/projects/{pid}/spatial", json={k: v for k, v in body.items() if k != "field_steps"})
    assert quiet.status_code == 201 and quiet.json()["result"]["time"]["requested_field_steps"] == 200
    assert not any("capped" in n for n in quiet.json()["result"]["notes"])  # 2D default 300 not taken as a request
    assert set(r["frames"][0]["slices"]) == {"top", "mid", "bottom", "xz", "yz"}
    assert r["heated_layer"]["lumped_junction_k"] is not None and "junction_k" in r["series"]
    bad = [{**body, "heat_input": None}, {**body, "max_cells": 150_000}, {**body, "coupling": "two_way"},
           {**body, "layers": [{**body["layers"][0], "rho_cp_j_m3k": -1}]}]
    for b in bad:
        assert client.post(f"/api/projects/{pid}/spatial", json=b).status_code == 422
    plate = {"target": "component:pcb", "model": "plate", "analysis": "transient", "cells_long": 30, "heat_area_fraction": 0.5}
    assert client.post(f"/api/projects/{pid}/spatial", json=plate).status_code == 422


def test_job_view_keeps_the_bar_monotone_and_reports_the_latest_work_fraction():
    import threading
    import time

    from thermolab.api.jobs import JobRegistry
    reg = JobRegistry(workers=1)
    reported, release = threading.Event(), threading.Event()

    def work(progress, should_cancel):
        progress(0.5, "Coupling round 2: stepping", {"round": 2, "rounds_expected": 3, "round_fraction": 0.5})
        progress(0.4, "Coupling round 2: stepping", {"round": 2, "rounds_expected": 4, "round_fraction": 0.6})
        reported.set()
        release.wait(5)
        return {}

    job = reg.submit("p1", work, lambda r: {"id": "run"})
    assert reported.wait(5)
    v = job.view()
    assert v["progress"] == 0.5 and v["work_fraction"] == 0.4  # the estimate grew: the bar holds, the fraction steps back
    assert (v["round"], v["rounds_expected"]) == (2, 4)
    release.set()
    for _ in range(100):
        if job.status == "done":
            break
        time.sleep(0.02)
    assert job.view()["work_fraction"] == 1.0 and job.view()["progress"] == 1.0
