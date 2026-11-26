"""Long-running work (backups, exports, pairing) runs as jobs the UI can poll."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from .errors import friendly_error

log = logging.getLogger(__name__)


class JobStopped(BaseException):
    """Raised inside a job's own work (also in a worker thread) at its next progress update after Stop.
    A BaseException, so the many `except Exception` blocks in the work do not swallow it."""


@dataclass
class Job:
    id: str
    kind: str
    title: str
    target: str = ""  # device UDID or backup path the job works on
    status: str = "running"  # running | done | failed | cancelled
    progress: Optional[float] = None  # 0..100, None while unknown
    detail: str = ""
    result: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    started: float = field(default_factory=time.time)
    finished: Optional[float] = None
    task: Optional[asyncio.Task] = field(default=None, repr=False)
    # False while stopping would do harm (a restore onto a phone): the window hides Stop and the server refuses it
    cancellable: bool = True
    stop_requested: bool = False
    threaded: bool = False  # the work runs in a worker thread (exports, conversions): cancelling the task would not stop it

    def update(self, progress: Optional[float] = None, detail: Optional[str] = None) -> None:
        if self.stop_requested and self.cancellable:
            raise JobStopped()
        if progress is not None:
            self.progress = max(0.0, min(100.0, float(progress)))
        if detail is not None:
            self.detail = detail

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "target": self.target,
            "status": self.status,
            "progress": self.progress,
            "detail": self.detail,
            "result": self.result,
            "error": self.error,
            "started": self.started,
            "finished": self.finished,
            "cancellable": self.cancellable,
        }


class Jobs:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def start(
        self,
        kind: str,
        title: str,
        work: Callable[[Job], Awaitable[Optional[dict[str, Any]]]],
        target: str = "",
        threaded: bool = False,
        cancellable: bool = True,
    ) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, title=title, target=target, threaded=threaded, cancellable=cancellable)

        async def runner() -> None:
            try:
                result = await work(job)
                job.result = result or {}
                job.status = "done"
                job.progress = 100.0
            except (asyncio.CancelledError, JobStopped):
                job.status = "cancelled"
                job.detail = "Stopped."
            except Exception as exc:  # noqa: BLE001 - every failure must reach the UI
                log.exception("job %s (%s) failed", job.id, kind)
                job.status = "failed"
                job.error = friendly_error(exc)
            finally:
                job.finished = time.time()

        job.task = asyncio.create_task(runner(), name=f"job-{kind}-{job.id}")
        self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Optional[Job]:
        return self._jobs.get(job_id)

    def running(self, kind: str, target: str = "") -> Optional[Job]:
        for job in self._jobs.values():
            if job.kind == kind and job.status == "running" and (not target or job.target == target):
                return job
        return None

    def list(self, limit: int = 30) -> list[dict[str, Any]]:
        jobs = sorted(self._jobs.values(), key=lambda j: j.started, reverse=True)[:limit]
        return [j.to_dict() for j in jobs]

    def busy(self, kinds: tuple = ("backup", "transfer")) -> list[Job]:
        """Running jobs of these kinds."""
        return [j for j in self._jobs.values() if j.kind in kinds and j.status == "running"]

    def cancel(self, job_id: str) -> bool:
        """Ask a job to stop. Work that runs in a thread stops at its next progress update (JobStopped), so the
        job shows "Stopping…" until it has really stopped. Refused while the job is not cancellable."""
        job = self._jobs.get(job_id)
        if not (job and job.task and job.status == "running") or not job.cancellable:
            return False
        job.stop_requested = True
        job.detail = "Stopping…"
        if not job.threaded:
            job.task.cancel()
        return True
