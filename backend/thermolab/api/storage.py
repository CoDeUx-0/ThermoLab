"""Project persistence.

Development storage: one JSON document per project and per run under ``data/``. The
:class:`ProjectStore` interface is deliberately small so a PostgreSQL implementation
(projects table with a JSONB document column, runs table keyed by project) can replace it
without touching the API layer.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Protocol

from ..model import Project


class ProjectStore(Protocol):
    def list_projects(self) -> list[Project]: ...
    def get(self, project_id: str) -> Project | None: ...
    def save(self, project: Project) -> None: ...
    def list_runs(self, project_id: str) -> list[dict]: ...
    def get_run(self, project_id: str, run_id: str) -> dict | None: ...
    def save_run(self, project_id: str, run: dict) -> None: ...


class JsonFileStore:
    def __init__(self, root: Path):
        self.root = root
        (root / "projects").mkdir(parents=True, exist_ok=True)
        (root / "runs").mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _ppath(self, pid: str) -> Path:
        if not pid.replace("_", "").isalnum():
            raise KeyError(pid)
        return self.root / "projects" / f"{pid}.json"

    def _rdir(self, pid: str) -> Path:
        if not pid.replace("_", "").isalnum():
            raise KeyError(pid)
        return self.root / "runs" / pid

    def _write(self, path: Path, data: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)  # survive the data folder being removed at runtime
        tmp = path.with_suffix(".tmp")
        tmp.write_text(data, encoding="utf-8")
        os.replace(tmp, path)  # atomic on the same volume

    def list_projects(self) -> list[Project]:
        out = []
        for f in (self.root / "projects").glob("*.json"):
            try:
                out.append(Project.model_validate_json(f.read_text(encoding="utf-8")))
            except Exception:  # unreadable file: skip rather than break the listing
                continue
        return sorted(out, key=lambda p: p.updated_at, reverse=True)

    def get(self, project_id: str) -> Project | None:
        try:
            path = self._ppath(project_id)
        except KeyError:
            return None
        if not path.exists():
            return None
        return Project.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, project: Project) -> None:
        with self._lock:
            self._write(self._ppath(project.id), project.model_dump_json(indent=2))

    def list_runs(self, project_id: str) -> list[dict]:
        d = self._rdir(project_id)
        if not d.exists():
            return []
        runs = [json.loads(f.read_text(encoding="utf-8")) for f in d.glob("*.json")]
        return sorted(runs, key=lambda r: r["created_at"], reverse=True)

    def get_run(self, project_id: str, run_id: str) -> dict | None:
        if not run_id.replace("_", "").isalnum():
            return None
        f = self._rdir(project_id) / f"{run_id}.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None

    def save_run(self, project_id: str, run: dict) -> None:
        d = self._rdir(project_id)
        d.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._write(d / f"{run['id']}.json", json.dumps(run))
