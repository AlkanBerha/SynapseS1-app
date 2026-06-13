from __future__ import annotations

import copy
import time
import uuid
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Dict, List, Optional


FINAL_JOB_STATUSES = ("completed", "error", "cancelled")
_JOB_TTL_SECONDS = 86_400
_MAX_COMPLETED_JOBS = 100


@dataclass
class GenerationJobEvent:
    progress: int
    stage: str
    message: str
    created_at: float
    detail: Dict[str, Any] = field(default_factory=dict)


@dataclass
class GenerationJob:
    job_id: str
    request_payload: Dict[str, Any]
    status: str = "queued"
    progress: int = 0
    stage: str = "queued"
    message: str = "Generation queued."
    error: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    duration_seconds: Optional[float] = None
    result: Any = None
    response_payload: Optional[Dict[str, Any]] = None
    cancel_requested: bool = False
    events: List[GenerationJobEvent] = field(default_factory=list)


class GenerationJobStore:
    def __init__(self, max_events_per_job: int = 60) -> None:
        self.max_events_per_job = max_events_per_job
        self._jobs: Dict[str, GenerationJob] = {}
        self._lock = Lock()

    def _evict_expired(self) -> None:
        cutoff = time.time() - _JOB_TTL_SECONDS
        expired = [
            jid for jid, job in self._jobs.items()
            if job.status in FINAL_JOB_STATUSES and job.created_at < cutoff
        ]
        for jid in expired:
            del self._jobs[jid]

    def _evict_oldest_finished(self) -> None:
        finished = sorted(
            [(jid, job) for jid, job in self._jobs.items() if job.status in FINAL_JOB_STATUSES],
            key=lambda item: item[1].created_at,
        )
        while len(finished) > _MAX_COMPLETED_JOBS:
            del self._jobs[finished.pop(0)[0]]

    def _append_event(
        self,
        job: GenerationJob,
        *,
        progress: int,
        stage: str,
        message: str,
        detail: Optional[Dict[str, Any]] = None,
    ) -> None:
        event = GenerationJobEvent(
            progress=max(0, min(int(progress), 100)),
            stage=stage,
            message=message,
            created_at=time.time(),
            detail=copy.deepcopy(detail or {}),
        )
        if not job.events or (
            job.events[-1].progress != event.progress
            or job.events[-1].stage != event.stage
            or job.events[-1].message != event.message
        ):
            job.events.append(event)
            if len(job.events) > self.max_events_per_job:
                job.events = job.events[-self.max_events_per_job :]

    def create_job(self, request_payload: Dict[str, Any]) -> GenerationJob:
        job = GenerationJob(
            job_id=f"job_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}",
            request_payload=copy.deepcopy(request_payload),
        )
        job.events.append(
            GenerationJobEvent(
                progress=0,
                stage="queued",
                message="Generation queued.",
                created_at=job.created_at,
            )
        )
        with self._lock:
            self._evict_expired()
            self._evict_oldest_finished()
            self._jobs[job.job_id] = job
        return copy.deepcopy(job)

    def get(self, job_id: str) -> GenerationJob:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(f"Unknown job_id: {job_id}")
            return copy.deepcopy(job)

    def is_cancel_requested(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(f"Unknown job_id: {job_id}")
            return bool(job.cancel_requested)

    def request_cancel(self, job_id: str, message: str = "Generation cancelled by user.") -> GenerationJob:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(f"Unknown job_id: {job_id}")
            if job.status in FINAL_JOB_STATUSES:
                return copy.deepcopy(job)

            job.cancel_requested = True
            if job.status == "queued":
                now = time.time()
                job.status = "cancelled"
                job.stage = "cancelled"
                job.message = message
                job.error = None
                job.finished_at = now
                job.duration_seconds = 0.0
                job.response_payload = None
                self._append_event(job, progress=job.progress, stage="cancelled", message=message)
            else:
                job.stage = "cancelling"
                job.message = "Cancellation requested."
                self._append_event(job, progress=job.progress, stage="cancelling", message=job.message)
            return copy.deepcopy(job)

    def mark_running(
        self,
        job_id: str,
        progress: int,
        stage: str,
        message: str,
        detail: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.update(job_id, progress=progress, stage=stage, message=message, detail=detail, status="running")

    def update(
        self,
        job_id: str,
        progress: int,
        stage: str,
        message: str,
        detail: Optional[Dict[str, Any]] = None,
        status: Optional[str] = None,
    ) -> None:
        with self._lock:
            job = self._jobs[job_id]
            if job.status in FINAL_JOB_STATUSES:
                return

            now = time.time()
            next_status = status or job.status
            if next_status == "running" and job.started_at is None:
                job.started_at = now
            job.status = next_status
            job.progress = max(0, min(int(progress), 100))
            job.stage = stage
            job.message = message
            self._append_event(job, progress=job.progress, stage=stage, message=message, detail=detail)

    def complete(
        self,
        job_id: str,
        *,
        result: Any,
        response_payload: Optional[Dict[str, Any]],
        duration_seconds: float,
    ) -> None:
        with self._lock:
            job = self._jobs[job_id]
            now = time.time()
            job.status = "completed"
            job.progress = 100
            job.stage = "completed"
            job.message = "Generation completed."
            job.error = None
            job.finished_at = now
            job.duration_seconds = float(duration_seconds)
            job.result = result
            job.response_payload = copy.deepcopy(response_payload)
            self._append_event(job, progress=100, stage="completed", message=job.message)

    def update_response(
        self,
        job_id: str,
        *,
        response_payload: Optional[Dict[str, Any]],
        result: Any = None,
    ) -> None:
        with self._lock:
            job = self._jobs[job_id]
            if job.status in FINAL_JOB_STATUSES:
                return
            job.response_payload = copy.deepcopy(response_payload)
            if result is not None:
                job.result = result

    def fail(
        self,
        job_id: str,
        error: str,
        *,
        result: Any = None,
        response_payload: Optional[Dict[str, Any]] = None,
        duration_seconds: Optional[float] = None,
    ) -> None:
        with self._lock:
            job = self._jobs[job_id]
            now = time.time()
            job.status = "error"
            job.progress = min(max(job.progress, 0), 100)
            job.stage = "error"
            job.message = error
            job.error = error
            job.finished_at = now
            job.duration_seconds = float(duration_seconds) if duration_seconds is not None else None
            job.result = result
            job.response_payload = copy.deepcopy(response_payload)
            self._append_event(job, progress=job.progress, stage="error", message=error)

    def cancel(
        self,
        job_id: str,
        message: str = "Generation cancelled by user.",
        *,
        duration_seconds: Optional[float] = None,
    ) -> None:
        with self._lock:
            job = self._jobs[job_id]
            if job.status in FINAL_JOB_STATUSES:
                return
            now = time.time()
            job.status = "cancelled"
            job.stage = "cancelled"
            job.message = message
            job.error = None
            job.finished_at = now
            job.duration_seconds = float(duration_seconds) if duration_seconds is not None else job.duration_seconds
            job.result = None
            job.response_payload = None
            self._append_event(job, progress=job.progress, stage="cancelled", message=message)
