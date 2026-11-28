"""API integration: project lifecycle, runs, reproducibility, report."""

import importlib
import os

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
