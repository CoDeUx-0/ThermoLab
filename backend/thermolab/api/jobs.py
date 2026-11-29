"""In-process background jobs for long solves (transient spatial fields).

A small thread pool runs the work; each job is addressed by id and belongs to one project. The work
function receives a `progress(fraction, phase, detail=None)` callback and a `should_cancel()` predicate to pass
to the engine. `fraction` is the engine's expected fraction of the work done (not of simulated time); it can step
back when the engine revises its estimate (two-way coupling: more rounds than expected), so the view carries it
as `work_fraction` (for a time-left estimate) next to the monotone `progress` (for the bar). `detail` (two-way
coupling: round, rounds_expected, round_fraction) is passed through. A cancelled job raises
engine.errors.Cancelled from inside the solver and stores nothing.

Jobs live in memory only: a server restart forgets them (the stored runs are unaffected). Finished jobs
are kept for JOB_TTL_S so a client that polls late still sees the outcome.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from ..engine.errors import Cancelled
from ..model import new_id

JOB_TTL_S = 3600.0
FINAL = ("done", "failed", "cancelled")


@dataclass
class Job:
    id: str
    project_id: str
    status: str = "queued"  # queued | running | done | failed | cancelled
    progress: float = 0.0  # monotone, for the bar
    work_fraction: float = 0.0  # latest engine estimate, may step back
    detail: dict | None = None
    phase: str = "Queued"
    error: str | None = None
    run: dict | None = None
    submitted: float = field(default_factory=time.monotonic)
    started: float | None = None
    finished: float | None = None
    cancel: threading.Event = field(default_factory=threading.Event)

    def view(self) -> dict:
        end = self.finished if self.finished is not None else time.monotonic()
        return {
            "job_id": self.id, "project_id": self.project_id, "status": self.status,
            "progress": round(self.progress, 4), "work_fraction": round(self.work_fraction, 4),
            "round": (self.detail or {}).get("round"), "rounds_expected": (self.detail or {}).get("rounds_expected"),
            "phase": self.phase,
            "elapsed_s": round(end - self.started, 2) if self.started is not None else 0.0,
            "cancel_requested": self.cancel.is_set(), "error": self.error,
            "run": self.run if self.status == "done" else None,
        }


class JobRegistry:
    def __init__(self, workers: int = 2):
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="thermolab-job")
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def submit(self, project_id: str,
               work: Callable[[Callable[[float, str], None], Callable[[], bool]], dict],
               store: Callable[[dict], dict]) -> Job:
        """`work(progress, should_cancel)` computes; `store(result)` persists and returns the run. `store` is
        skipped when cancellation was requested, even if the solve had already finished."""
        self._prune()
        job = Job(id=new_id("job"), project_id=project_id)
        with self._lock:
            self._jobs[job.id] = job
        self._pool.submit(self._execute, job, work, store)
        return job

    def _execute(self, job: Job, work, store) -> None:
        if job.cancel.is_set():
            self._finish(job, "cancelled", "Cancelled before it started")
            return
        job.status, job.phase, job.started = "running", "Building the model", time.monotonic()

        def progress(fraction: float, phase: str, detail: dict | None = None) -> None:
            f = min(1.0, max(0.0, float(fraction)))
            job.work_fraction = f
            job.progress = max(job.progress, f)
            job.detail = detail
            job.phase = "Cancelling" if job.cancel.is_set() else phase

        try:
            result = work(progress, job.cancel.is_set)
            if job.cancel.is_set():
                raise Cancelled()
            job.phase = "Saving the run"
            job.run = store(result)
            job.progress = job.work_fraction = 1.0
            self._finish(job, "done", "Done")
        except Cancelled:
            self._finish(job, "cancelled", "Cancelled; nothing was stored")
        except Exception as exc:  # reported to the client; the job never takes the server down
            job.error = getattr(exc, "detail", None) or getattr(exc, "message", None) or str(exc) or type(exc).__name__
            self._finish(job, "failed", "Failed")

    @staticmethod
    def _finish(job: Job, status: str, phase: str) -> None:
        job.finished = time.monotonic()
        if job.started is None:
            job.started = job.finished
        job.phase = phase
        job.status = status

    def get(self, project_id: str, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
        return job if job is not None and job.project_id == project_id else None

    def cancel(self, project_id: str, job_id: str) -> Job | None:
        job = self.get(project_id, job_id)
        if job is not None and job.status not in FINAL:
            job.cancel.set()
            if job.status == "running":
                job.phase = "Cancelling"
        return job

    def _prune(self) -> None:
        now = time.monotonic()
        with self._lock:
            for jid in [j.id for j in self._jobs.values() if j.finished is not None and now - j.finished > JOB_TTL_S]:
                del self._jobs[jid]
