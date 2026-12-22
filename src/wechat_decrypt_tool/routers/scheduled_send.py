"""Local, conversation-scoped scheduling. No request may silently retry a send."""
from __future__ import annotations

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ..access_control import local_only
from ..chat_helpers import _local_month_range_epoch_seconds
from ..native_send.models import (
    IDENTIFIER_RE, MessageReviewResolution, NativeMentionTarget, NativeQuoteAction,
)
from ..native_send.scheduler import (
    MAX_SEGMENTS_PER_JOB, JobVersion, ScheduleType, ScheduledJobStatus, ScheduledSegment, ScheduledSendService,
)
from .ai import NotificationAck
from .chat_send import MentionInput, QuoteInput

router = APIRouter(prefix="/api/chat/scheduled-sends", tags=["scheduled_send"], dependencies=[Depends(local_only)])


def _service(request: Request) -> ScheduledSendService:
    service = request.app.state.scheduled_sends
    service.check_health()
    return service


Queue = Annotated[ScheduledSendService, Depends(_service)]
Identifier = Annotated[str, Field(pattern=IDENTIFIER_RE.pattern)]
JOB_ID_PATTERN = r"^sched-[a-f0-9]{16}$"
JobId = Annotated[str, Path(pattern=JOB_ID_PATTERN)]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class SegmentInput(_Input):
    content: str
    quote: QuoteInput | None = None
    mentions: list[MentionInput] = Field(default_factory=list)

    def segment(self) -> ScheduledSegment:
        return ScheduledSegment(
            content=self.content,
            quote=NativeQuoteAction(**self.quote.model_dump()) if self.quote else None,
            mentions=tuple(NativeMentionTarget(**item.model_dump()) for item in self.mentions),
        )


class CreateInput(_Input):
    account: Identifier
    username: Identifier
    display_name: str | None = None
    schedule_type: ScheduleType
    scheduled_at: float
    weekdays: list[int] | None = None
    segments: list[SegmentInput] = Field(min_length=1, max_length=MAX_SEGMENTS_PER_JOB)

    def job_fields(self):
        return dict(account=self.account, username=self.username, display_name=self.display_name,
                    schedule_type=self.schedule_type, scheduled_at=self.scheduled_at, weekdays=self.weekdays,
                    segments=[item.segment() for item in self.segments])


class ChangeInput(_Input):
    account: Identifier
    username: Identifier
    status: ScheduledJobStatus
    run_count: int = Field(ge=0)
    updated_at: float

    @property
    def version(self) -> JobVersion:
        return self.username, self.status, self.run_count, self.updated_at


class ResumeInput(ChangeInput):
    scheduled_at: float | None = None


class RunInput(ChangeInput):
    resume_remaining: bool = False


class ReviewInput(ChangeInput):
    resolution: MessageReviewResolution
    note: str = ""


@router.get("")
def list_scheduled_sends(queue: Queue, account: Identifier, username: Identifier,
                         limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0, le=2**31 - 1),
                         focus_job_id: str | None = Query(None, pattern=JOB_ID_PATTERN)):
    jobs, total, counts = queue.list_jobs(account=account, username=username, limit=limit, offset=offset,
                                         focus_job_id=focus_job_id)
    return {"jobs": [job.to_api_dict() for job in jobs], "total": total, "counts": counts}


@router.get("/calendar")
def scheduled_calendar(queue: Queue, account: Identifier, year: int = Query(ge=1971, le=9998),
                       month: int = Query(ge=1, le=12)):
    start, end = _local_month_range_epoch_seconds(year=year, month=month)
    return {"account": account, "year": year, "month": month, "jobs": queue.calendar_jobs(account, start, end)}


@router.post("")
def create_scheduled_send(queue: Queue, body: CreateInput):
    job = queue.create_job(**body.job_fields())
    return {"job": job.to_api_dict()}


@router.post("/preview")
def preview_scheduled_send(queue: Queue, body: CreateInput):
    plan = queue.plan_job(**body.job_fields())
    return {"account": plan.account, "username": plan.username, "occurrences": plan.occurrences()}


@router.post("/{job_id}/pause")
def pause(queue: Queue, job_id: JobId, body: ChangeInput):
    return {"job": queue.pause_job(job_id, account=body.account, expected=body.version).to_api_dict()}


@router.post("/{job_id}/resume")
def resume(queue: Queue, job_id: JobId, body: ResumeInput):
    if body.scheduled_at is not None and body.status in ("pending", "failed"):
        job = queue.update_job(job_id, account=body.account, scheduled_at=body.scheduled_at, expected=body.version)
    else:
        job = queue.resume_job(job_id, account=body.account, scheduled_at=body.scheduled_at, expected=body.version)
    return {"job": job.to_api_dict()}


@router.post("/{job_id}/run-now")
async def run_now(request: Request, queue: Queue, job_id: JobId, body: RunInput):
    job = await queue.run_now(job_id, account=body.account, expected=body.version,
                              resume_remaining=body.resume_remaining, request_epoch=request.state.app_lock_request_epoch)
    return {"job": job.to_api_dict()}


@router.post("/{job_id}/review")
def review(queue: Queue, job_id: JobId, body: ReviewInput):
    job = queue.review_job(job_id, account=body.account, expected=body.version,
                           resolution=body.resolution, note=body.note)
    return {"job": job.to_api_dict()}


@router.post("/{job_id}/cancel")
def cancel(queue: Queue, job_id: JobId, body: ChangeInput):
    return {"job": queue.cancel_job(job_id, account=body.account, expected=body.version).to_api_dict()}


@router.delete("/{job_id}")
def delete(queue: Queue, job_id: JobId, body: ChangeInput):
    queue.delete_job(job_id, account=body.account, expected=body.version)
    return {"deleted": job_id}


@router.get("/events")
async def events(request: Request, queue: Queue):
    async def stream():
        cursor = sequence = 0
        while not await request.is_disconnected():
            pending = await asyncio.to_thread(queue.pending_notifications, cursor)
            for event in pending:
                cursor = event["id"]
                yield f"id: {cursor}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            yield ": heartbeat\n\n"
            if len(pending) < 100:
                sequence = await asyncio.to_thread(queue.wait_for_events, sequence, timeout_s=2)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/events/{event_id}/ack")
def acknowledge(queue: Queue, event_id: Annotated[int, Path(gt=0, le=2**63 - 1)], body: NotificationAck):
    queue.acknowledge_notification(event_id, body.account, body.unique_key)
    return {"status": "success"}
