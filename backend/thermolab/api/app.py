"""ThermoLab HTTP API (FastAPI). Thin layer: validation of the document schema, persistence,
and dispatch to the engine. No engineering logic lives here."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from ..demo import advanced_cooling_project, demo_project
from ..engine.enclosure import validate
from ..engine.runner import ENGINE_VERSION, airflow_analysis, input_hash, run_steady, run_transient
from ..engine.spatial import SpatialError, coupled_spatial_analysis, spatial_analysis, spatial_targets
from ..engine.spatial_coupled import coupled_transient_spatial_analysis
from ..engine.spatial3d_transient import MAX_FIELD_STEPS_3D, transient_block_analysis
from ..engine.spatial_transient import transient_spatial_analysis
from ..materials import LIBRARY
from ..model import Enclosure, Environment, Project, Vec3, new_id
from ..report import render_report
from .jobs import JobRegistry
from .storage import JsonFileStore

DATA_DIR = Path(os.environ.get("THERMOLAB_DATA", Path(__file__).resolve().parents[2] / "data"))
store = JsonFileStore(DATA_DIR)
jobs = JobRegistry(workers=2)

app = FastAPI(title="ThermoLab API", version=ENGINE_VERSION)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get(pid: str) -> Project:
    p = store.get(pid)
    if p is None:
        raise HTTPException(404, f"Project '{pid}' not found")
    return p


def _summary(p: Project) -> dict:
    runs = store.list_runs(p.id)
    last = next((r for r in runs if r["type"] == "steady"), None)
    return {
        "id": p.id, "name": p.name, "description": p.description, "created_at": p.created_at,
        "updated_at": p.updated_at, "archived": p.archived, "illustrative": p.illustrative,
        "component_count": len(p.components), "total_power_w": sum(c.power_w for c in p.components),
        "thumbnail": {
            "enclosure": p.enclosure.size_m.model_dump(), "wall_m": p.enclosure.wall_thickness_m,
            "components": [{"kind": c.kind, "x": c.position_m.x, "y": c.position_m.y, "sx": c.size_m.x,
                            "sy": c.size_m.y, "z": c.position_m.z} for c in p.components],
        },
        "run_count": len(runs),
        "last_steady": None if not last else {
            "status": last["result"]["status"], "created_at": last["created_at"],
            "max_component_temperature_k": last["result"].get("summary", {}).get("max_component_temperature_k"),
            "stale": last["input_hash"] != input_hash(p),
        },
    }


@app.get("/api/health")
def health():
    return {"status": "ok", "engine_version": ENGINE_VERSION}


@app.get("/api/materials")
def materials():
    return [m.model_dump(mode="json") for m in LIBRARY]


class CreateProject(BaseModel):
    name: str = "Untitled enclosure"
    template: Literal["blank", "demo", "demo_advanced"] = "blank"


@app.get("/api/projects")
def list_projects(include_archived: bool = False, q: str | None = Query(None)):
    out = []
    for p in store.list_projects():
        if p.archived and not include_archived:
            continue
        if q and q.lower() not in (p.name + " " + p.description).lower():
            continue
        out.append(_summary(p))
    return out


@app.post("/api/projects", status_code=201)
def create_project(body: CreateProject):
    if body.template == "demo":
        p = demo_project(body.name if body.name != "Untitled enclosure" else "Demo — Embedded controller enclosure")
    elif body.template == "demo_advanced":
        p = advanced_cooling_project(body.name if body.name != "Untitled enclosure"
                                     else "Demo — Vented enclosure with heat sinks")
    else:
        p = Project(
            name=body.name,
            enclosure=Enclosure(size_m=Vec3(x=0.2, y=0.15, z=0.08), wall_thickness_m=0.002, material_id="al-6061-t6"),
            environment=Environment(ambient_temperature_k=298.15),
        )
    store.save(p)
    return p.model_dump(mode="json")


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    return _get(pid).model_dump(mode="json")


@app.put("/api/projects/{pid}")
def put_project(pid: str, project: Project):
    existing = _get(pid)
    if project.id != pid:
        raise HTTPException(400, "Project id in body does not match URL")
    project.created_at = existing.created_at
    project.updated_at = _now()
    store.save(project)
    return {"updated_at": project.updated_at, "input_hash": input_hash(project)}


@app.get("/api/projects/{pid}/hash")
def project_hash(pid: str):
    """Hash of the engineering inputs; equals a run's input_hash when its results are current."""
    return {"input_hash": input_hash(_get(pid))}


class PatchProject(BaseModel):
    name: str | None = None
    description: str | None = None
    archived: bool | None = None


@app.patch("/api/projects/{pid}")
def patch_project(pid: str, body: PatchProject):
    p = _get(pid)
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(422, "Project name cannot be empty")
        p.name = body.name.strip()
    if body.description is not None:
        p.description = body.description
    if body.archived is not None:
        p.archived = body.archived
    p.updated_at = _now()
    store.save(p)
    return _summary(p)


@app.post("/api/projects/{pid}/duplicate", status_code=201)
def duplicate_project(pid: str):
    p = _get(pid)
    copy = p.model_copy(deep=True)
    copy.id = new_id("prj")
    copy.name = f"{p.name} (copy)"
    copy.created_at = copy.updated_at = _now()
    copy.archived = False
    store.save(copy)
    return _summary(copy)


@app.post("/api/projects/{pid}/validate")
def validate_project(pid: str):
    return [i.as_dict() for i in validate(_get(pid))]


@app.post("/api/validate")
def validate_document(project: Project):
    return [i.as_dict() for i in validate(project)]


class RunRequest(BaseModel):
    type: Literal["steady", "transient"] = "steady"
    label: str | None = None


@app.post("/api/projects/{pid}/runs", status_code=201)
async def create_run(pid: str, body: RunRequest):
    """Runs the solver on the *saved* project. Phase-1 networks solve in milliseconds, so the
    run executes in a worker thread and returns directly; the run record format already
    carries a status so a queued background-job runner can be introduced without API changes."""
    p = _get(pid)
    fn = run_steady if body.type == "steady" else run_transient
    result = await run_in_threadpool(fn, p)
    existing = store.list_runs(pid)
    run = {
        "id": new_id("run"), "project_id": pid, "type": body.type, "created_at": _now(),
        "label": body.label or f"{'Steady' if body.type == 'steady' else 'Transient'} #{1 + sum(r['type'] == body.type for r in existing)}",
        "input_hash": result["input_hash"], "engine_version": ENGINE_VERSION,
        "project_snapshot": p.model_dump(mode="json"), "result": result,
    }
    store.save_run(pid, run)
    return run


@app.get("/api/projects/{pid}/runs")
def list_runs(pid: str):
    _get(pid)
    out = []
    for r in store.list_runs(pid):
        res = r["result"]
        out.append({"id": r["id"], "type": r["type"], "label": r["label"], "created_at": r["created_at"],
                    "input_hash": r["input_hash"], "status": res["status"], "summary": res.get("summary")})
    return out


@app.get("/api/projects/{pid}/runs/{rid}")
def get_run(pid: str, rid: str):
    r = store.get_run(pid, rid)
    if r is None:
        raise HTTPException(404, "Run not found")
    return r


class LayerSpec(BaseModel):
    name: str = Field("", max_length=60)
    thickness_m: float = Field(gt=0)
    k_w_mk: float = Field(gt=0)
    heated: bool = False
    rho_cp_j_m3k: float | None = Field(None, gt=0)  # transient 3D: volumetric heat capacity (default: the body's)


class SpatialRequest(BaseModel):
    target: str
    cells_long: int = Field(100, ge=8, le=400)
    k_inplane_w_mk: float | None = Field(None, gt=0)
    coupling: Literal["one_way", "two_way"] = "one_way"
    model: Literal["auto", "plate", "block"] = "auto"
    heat_input: Literal["volume", "left", "right", "front", "back", "top", "bottom"] | None = None
    layers: list[LayerSpec] = Field(default_factory=list, max_length=8)
    heat_area_fraction: float = Field(1.0, gt=0, le=1)
    max_cells: int | None = Field(None, ge=1000, le=150_000)  # 3D block: cell budget (the grid fills it)
    analysis: Literal["steady", "transient"] = "steady"
    field_steps: int = Field(300, ge=50, le=1200)  # transient: most field time steps
    label: str | None = None


@app.get("/api/projects/{pid}/spatial/targets")
def spatial_target_list(pid: str):
    return spatial_targets(_get(pid))


@app.post("/api/projects/{pid}/spatial", status_code=201)
async def create_spatial_run(pid: str, body: SpatialRequest):
    """2D finite-volume field of one planar part, driven by the latest steady run. The steady run must be
    converged and current (same input hash as the saved project), otherwise 409: a field built on stale
    boundary conditions would be presented as a result of the current design."""
    p = _get(pid)
    if body.analysis == "transient":
        return await _transient_spatial_run(pid, p, body)
    base = next((r for r in store.list_runs(pid) if r["type"] == "steady"), None)
    if base is None or base["result"]["status"] != "converged":
        raise HTTPException(409, "Run a converged steady-state analysis first; the spatial model takes its "
                                 "boundary conditions from it.")
    h = input_hash(p)
    if base["input_hash"] != h:
        raise HTTPException(409, "The latest steady run is out of date with the saved project. Re-run the steady "
                                 "analysis first.")
    try:
        if body.coupling == "two_way":
            if body.model == "block" or body.layers or body.heat_area_fraction < 1:
                raise SpatialError("two-way coupling is available for board and plate (2D) models only")
            result = await run_in_threadpool(coupled_spatial_analysis, p, base["result"], body.target,
                                             body.cells_long, body.k_inplane_w_mk)
        else:
            result = await run_in_threadpool(spatial_analysis, p, base["result"], body.target, body.cells_long,
                                             body.k_inplane_w_mk, body.model, body.heat_input,
                                             [ly.model_dump() for ly in body.layers], body.heat_area_fraction,
                                             body.max_cells)
    except SpatialError as exc:
        raise HTTPException(422, str(exc)) from exc
    result["base_run_id"] = base["id"]
    result["input_hash"] = h
    result.setdefault("coupling", {"mode": "one_way"})
    result["summary"] = {"target": result["target"], "name": result["name"], "model": result.get("model", "plate"),
                         "coupling": result["coupling"]["mode"],
                         "max_temperature_k": result["stats"]["max_k"], "cells": result["cells"]}
    existing = store.list_runs(pid)
    run = {
        "id": new_id("run"), "project_id": pid, "type": "spatial", "created_at": _now(),
        "label": body.label or f"Field #{1 + sum(r['type'] == 'spatial' for r in existing)} · {result['name']}",
        "input_hash": h, "engine_version": ENGINE_VERSION, "base_run_id": base["id"],
        "request": body.model_dump(), "project_snapshot": p.model_dump(mode="json"), "result": result,
    }
    store.save_run(pid, run)
    return run


def _transient_base(pid: str, p, body: SpatialRequest) -> tuple[dict, str]:
    """Checks shared by the synchronous and the job endpoints (409 / 422 before any solving): the latest
    transient run must be converged and current, and the request must describe a 2D plate field of a board, plate
    or heat-sink base (two-way coupling for boards and plates) or a 3D block field (one-way, at most
    MAX_FIELD_STEPS_3D field steps, a cell budget of at most 60k, default 20k)."""
    base = next((r for r in store.list_runs(pid) if r["type"] == "transient"), None)
    if base is None or base["result"]["status"] != "converged":
        raise HTTPException(409, "Run a converged transient analysis first; the transient field follows it step by "
                                 "step.")
    h = input_hash(p)
    if base["input_hash"] != h:
        raise HTTPException(409, "The latest transient run is out of date with the saved project. Re-run the "
                                 "transient analysis first.")
    tg = next((t for t in spatial_targets(p) if t["ref"] == body.target), None)  # the engine re-checks these
    if tg is None:
        raise HTTPException(422, f"unknown spatial target '{body.target}'")
    model = _transient_model(p, body)
    if model == "block":
        if body.coupling == "two_way":
            raise HTTPException(422, "two-way coupling applies to 2D board and plate fields; 3D block transients are "
                                     "one-way")
        comp = next((c for c in p.components if f"component:{c.id}" == body.target), None)
        if comp is not None and comp.power_w > 0 and comp.junction_to_case_k_w is not None and body.heat_input is None:
            raise HTTPException(422, f"{comp.name}: choose the face its heat enters through (heat_input); the part has "
                                     "a junction-to-case resistance, so a volumetric default would overstate the rise")
    else:
        if body.layers or body.heat_area_fraction < 1:
            raise HTTPException(422, "internal layers and a heated patch apply to the 3D block model")
        if "plate" not in tg["models"]:
            raise HTTPException(422, f"{tg['name']}: the 2D plate model does not apply; use the 3D block model")
        if body.coupling == "two_way" and not body.target.startswith("component:"):
            raise HTTPException(422, "two-way coupling applies to boards and plates; a heat-sink base already carries a "
                                     "spreading resistance in the network")
    return base, h


def _transient_model(p, body: SpatialRequest) -> str:
    if body.model != "auto":
        return body.model
    tg = next((t for t in spatial_targets(p) if t["ref"] == body.target), None)
    return (tg.get("model") or "plate") if tg else "plate"


def _solve_transient_field(p, body: SpatialRequest, base: dict, progress=None, should_cancel=None) -> dict:
    if _transient_model(p, body) == "block":  # same heat-input / layer validation as the steady block model
        # an explicit request above MAX_FIELD_STEPS_3D is capped by the engine, with a note in the result; when the
        # request leaves field_steps out (2D default 300), the 3D default is the cap itself, without a note
        steps = body.field_steps if "field_steps" in body.model_fields_set else MAX_FIELD_STEPS_3D
        return transient_block_analysis(p, body.target, body.cells_long, body.k_inplane_w_mk, body.heat_input,
                                        [ly.model_dump() for ly in body.layers], body.heat_area_fraction,
                                        body.max_cells, steps, progress=progress, should_cancel=should_cancel)
    if body.coupling == "two_way":
        return coupled_transient_spatial_analysis(p, body.target, body.cells_long, body.k_inplane_w_mk,
                                                  body.field_steps, base["result"], progress=progress,
                                                  should_cancel=should_cancel)
    return transient_spatial_analysis(p, body.target, body.cells_long, body.k_inplane_w_mk, body.field_steps,
                                      progress=progress, should_cancel=should_cancel)


def _store_transient_spatial(pid: str, p, body: SpatialRequest, base: dict, h: str, result: dict) -> dict:
    result["base_run_id"] = base["id"]
    result["input_hash"] = h
    result.setdefault("coupling", {"mode": "one_way"})
    result["summary"] = {"target": result["target"], "name": result["name"], "model": result.get("model", "plate"),
                         "analysis": "transient",
                         "coupling": result["coupling"]["mode"], "max_temperature_k": result["stats"]["max_k"],
                         "peak_time_s": result["stats"]["peak_time_s"], "cells": result["cells"]}
    existing = store.list_runs(pid)
    run = {
        "id": new_id("run"), "project_id": pid, "type": "spatial", "created_at": _now(),
        "label": body.label or f"Transient field #{1 + sum(r['type'] == 'spatial' for r in existing)} · {result['name']}",
        "input_hash": h, "engine_version": ENGINE_VERSION, "base_run_id": base["id"],
        "request": body.model_dump(), "project_snapshot": p.model_dump(mode="json"), "result": result,
    }
    store.save_run(pid, run)
    return run


async def _transient_spatial_run(pid: str, p, body: SpatialRequest):
    """Transient 2D field of a board, plate or heat-sink base, co-stepped with the lumped transient (two-way coupling
    for boards and plates). The latest transient run must be converged and current: the field is presented alongside
    it and must describe the same design."""
    base, h = _transient_base(pid, p, body)
    try:
        result = await run_in_threadpool(_solve_transient_field, p, body, base)
    except SpatialError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _store_transient_spatial(pid, p, body, base, h, result)


@app.post("/api/projects/{pid}/spatial/jobs", status_code=202)
def start_spatial_job(pid: str, body: SpatialRequest):
    """Background transient field (5-20 s typical): validates like POST /spatial (404 / 409 / 422 now), then
    solves in a worker. Poll GET .../jobs/{job_id}; DELETE cancels. Steady fields solve in well under a second
    and stay on the synchronous endpoint."""
    p = _get(pid)
    if body.analysis != "transient":
        raise HTTPException(422, "background jobs are for transient fields; steady fields use POST /spatial")
    base, h = _transient_base(pid, p, body)

    def work(progress, should_cancel):
        return _solve_transient_field(p, body, base, progress, should_cancel)

    job = jobs.submit(pid, work, lambda result: _store_transient_spatial(pid, p, body, base, h, result))
    return {"job_id": job.id, "status": job.status}


def _job(pid: str, job_id: str):
    _get(pid)
    job = jobs.get(pid, job_id)
    if job is None:
        raise HTTPException(404, f"Job '{job_id}' not found (jobs are kept in memory for an hour)")
    return job


@app.get("/api/projects/{pid}/spatial/jobs/{job_id}")
def get_spatial_job(pid: str, job_id: str):
    return _job(pid, job_id).view()


@app.delete("/api/projects/{pid}/spatial/jobs/{job_id}")
def cancel_spatial_job(pid: str, job_id: str):
    """Requests cancellation. The solver stops at its next time step and nothing is stored; poll until the
    status is 'cancelled'. A job that already finished is returned unchanged."""
    _job(pid, job_id)
    return jobs.cancel(pid, job_id).view()


@app.post("/api/airflow")
def airflow_document(project: Project):
    """Fan operating point and flow-path curves for an unsaved document (no thermal solve)."""
    return airflow_analysis(project)


@app.post("/api/solve/steady")
async def solve_document(project: Project):
    """Stateless solve of an unsaved document (no run record is stored)."""
    return await run_in_threadpool(run_steady, project)


@app.get("/api/projects/{pid}/runs/{rid}/report", response_class=HTMLResponse)
def report(pid: str, rid: str, transient: str | None = None, spatial: str | None = None,
           transient_spatial: str | None = None):
    """Steady run report. Optional: `transient` (a transient run), `spatial` (a steady field solved from this
    steady run; silently omitted otherwise) and `transient_spatial` (a transient field solved from the
    `transient` run; requires `transient`, 400 when it does not match)."""
    r = store.get_run(pid, rid)
    if r is None:
        raise HTTPException(404, "Run not found")
    if r["type"] != "steady":
        raise HTTPException(400, "Reports are generated from a steady run; pass transient and spatial runs as "
                                 "the 'transient', 'spatial' and 'transient_spatial' parameters.")
    tr = store.get_run(pid, transient) if transient else None
    sr = store.get_run(pid, spatial) if spatial else None
    if sr is not None and (sr["type"] != "spatial" or sr.get("base_run_id") != r["id"]):
        sr = None  # only include a field that was computed from this steady run
    tsr = None
    if transient_spatial:
        if not transient:
            raise HTTPException(400, "'transient_spatial' requires the 'transient' run the field was solved from.")
        if tr is None or tr["type"] != "transient":
            raise HTTPException(400, f"'transient' must be a transient run of this project; '{transient}' is not.")
        tsr = store.get_run(pid, transient_spatial)
        if tsr is None or tsr["type"] != "spatial" or tsr["result"].get("analysis") != "transient":
            raise HTTPException(400, f"'transient_spatial' must be a transient spatial field run; "
                                     f"'{transient_spatial}' is not.")
        if tsr.get("base_run_id") != tr["id"]:
            raise HTTPException(400, f"Transient field '{transient_spatial}' was solved from transient run "
                                     f"'{tsr.get('base_run_id')}', not from '{tr['id']}'.")
    return render_report(r, tr, sr, tsr)
