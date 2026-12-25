import os
import socket
import threading
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import BackgroundJob
from app.services.governance.audit import redact_summary
from app.services.task_queue.attempt import (
    AttemptAuthority,
    AttemptLeaseLost,
    bind_attempt,
    release_attempt,
)
from app.services.task_queue.base import JobHandler
from app.services.task_queue.idempotency import create_or_get_job


_handlers: dict[str, JobHandler] = {}


def register_job_handler(job_type: str, handler: JobHandler) -> None:
    _handlers[job_type] = handler


def _resolve_handler(job_type: str, handler: JobHandler | None = None) -> JobHandler | None:
    if handler is not None:
        register_job_handler(job_type, handler)
        return handler
    registered = _handlers.get(job_type)
    if registered is not None:
        return registered
    from app.services.task_queue.handlers import resolve_job_handler

    resolved = resolve_job_handler(job_type)
    if resolved is not None:
        register_job_handler(job_type, resolved)
    return resolved


# How long one worker may hold a job before another may take it over (B07).
JOB_LEASE_SECONDS = 900

# A job in one of these states may still be claimed; anything else is a duplicate consumer.
CLAIMABLE_STATUSES = ("queued", "partially_completed")


def resolve_terminal_job_status(result: dict[str, Any]) -> tuple[str, str | None]:
    """Classify terminal job status honestly across success, failure, block, and cancellation."""
    failed = int(result.get("failed_count", 0) or 0)
    succeeded = int(result.get("success_count", 0) or 0)
    blocked = int(result.get("blocked_count", 0) or 0)
    cancelled = int(result.get("cancelled_count", 0) or 0)

    if blocked > 0 and succeeded == 0 and failed == 0 and cancelled == 0:
        reason = str(
            result.get("blocked_reason")
            or result.get("error")
            or "所有任务项均被拦截，未生成新的候选结果"
        )[:2000]
        return "blocked", reason
    if cancelled > 0 and succeeded == 0 and failed == 0 and blocked == 0:
        return "cancelled", None
    if succeeded > 0 and (failed > 0 or blocked > 0 or cancelled > 0):
        return "partially_completed", None
    if failed > 0 and succeeded == 0:
        reason = str(result.get("error") or result.get("blocked_reason") or "All items failed")[:2000]
        return "failed", reason
    return "completed", None


def _lease_owner() -> str:
    # BF02/N02: ``hostname:pid`` alone is shared by every attempt inside one process, so a stale
    # attempt that outlived its lease could pass the terminal fence of its successor (a retry or a
    # same-process takeover).  A per-claim token makes every attempt distinct; the fence compares
    # this exact string, so only the current owner may write.
    return f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:12]}"


def _renew_lease(db: Session, job_id: int, *, owner: str, lease_seconds: int = JOB_LEASE_SECONDS) -> bool:
    """BF02/N02: actively extend the lease while a handler is still running.

    Only the current owner may renew.  Once another runner has taken over (an expired lease was
    reclaimed) or the job reached a terminal state, the update matches nothing and the caller
    must treat this attempt as lost instead of pretending it still owns the job.
    """

    now = datetime.now(UTC)
    renewed = db.execute(
        update(BackgroundJob)
        .where(
            BackgroundJob.id == job_id,
            BackgroundJob.lease_owner == owner,
            BackgroundJob.status == "running",
        )
        .values(lease_expires_at=now + timedelta(seconds=lease_seconds))
        .execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    return renewed == 1

# C05: how the heartbeat handles a *transient* renewal error.
# A single database blip used to end the thread permanently without signalling lease loss, so the
# attempt silently stopped renewing: another worker could take over after the lease expired while
# this attempt still believed it owned the job and later wrote its own outcome.
# The beat now retries inside a bounded safety window (< lease length) and, if it still cannot
# renew, reports the loss explicitly instead of exiting quietly.
HEARTBEAT_RETRY_ATTEMPTS = 3
HEARTBEAT_RETRY_DELAY_SECONDS = 0.25


def _start_lease_heartbeat(db: Session, job_id: int, *, owner: str, lost: threading.Event) -> threading.Event:
    """BF02/N02 + C05: keep the lease alive on a background thread while the handler runs.

    Returns a stop event.  When renewal fails (or keeps failing after bounded retries) the attempt no
    longer owns the job, so the ``lost`` event is set and the caller skips its success write (the
    successor owns the outcome).  A transient error is retried inside the lease safety window; a
    sustained failure is reported rather than silently ending the heartbeat.

    C05: ``job_id`` is captured at start so the thread never touches a detached ORM instance, and the
    beat uses its own Session.
    """

    stop = threading.Event()
    interval = max(JOB_LEASE_SECONDS // 3, 1)
    try:
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    except Exception:  # noqa: BLE001 - a session without a usable bind keeps the old behaviour
        return stop

    def beat_once() -> bool:
        """One renewal with bounded retries for transient errors.

        Returns True when the lease was renewed. Returns False when the attempt must be treated as
        lost -- either another owner holds the job, or renewal kept failing.
        """

        for attempt in range(HEARTBEAT_RETRY_ATTEMPTS):
            if stop.is_set():
                return False
            try:
                with factory() as beat_db:
                    return _renew_lease(beat_db, job_id, owner=owner)
            except Exception:  # noqa: BLE001 - a failed heartbeat is not a handler failure
                if attempt + 1 >= HEARTBEAT_RETRY_ATTEMPTS:
                    return False
                # Stay inside the lease window: bounded backoff, never longer than one interval.
                stop.wait(min(HEARTBEAT_RETRY_DELAY_SECONDS * (attempt + 1), interval / 2))
        return False

    def loop() -> None:
        while not stop.wait(interval):
            if not beat_once():
                lost.set()
                return

    threading.Thread(target=loop, daemon=True).start()
    return stop

def _institution_can_run(db: Session, institution_id: int | None) -> bool:
    """B02: background execution must respect the institution-state guard.

    Mirrors ``PermissionService._institution_is_active`` (a job without an institution keeps its
    previous behaviour) without needing a principal, since workers have none.
    """

    if institution_id is None:
        return True
    from app.models import Institution

    return db.scalar(select(Institution.status).where(Institution.id == institution_id)) == "active"


def _record_terminal_state(db: Session, job: BackgroundJob, *, owner: str) -> bool:
    """C04: write a terminal state only while this attempt still owns the job.

    The claim already proved ownership; this guarded UPDATE closes the remaining window between the
    claim and the write, so a concurrent consumer (or a takeover after an expired lease) cannot be
    overwritten by this attempt. Returns False when the fence did not match.
    """

    written = db.execute(
        update(BackgroundJob)
        .where(BackgroundJob.id == job.id, BackgroundJob.lease_owner == owner)
        .values(
            status=job.status,
            progress=job.progress,
            error_message=job.error_message,
            finished_at=job.finished_at,
            lease_owner=None,
            lease_expires_at=None,
        )
        .execution_options(synchronize_session=False)
    ).rowcount == 1
    if not written:
        db.rollback()
        db.refresh(job)
    return written


def _claim_job(db: Session, job: BackgroundJob, *, owner: str, lease_seconds: int = JOB_LEASE_SECONDS) -> bool:
    """Transition the job to running with a single conditional UPDATE.

    Exactly one consumer can win: the update only matches a queued/partially-completed job or a
    running job whose lease already expired (a crashed runner). A completed, cancelled or
    actively-leased job is never matched, so the handler is not executed twice.
    """

    now = datetime.now(UTC)
    claimed = db.execute(
        update(BackgroundJob)
        .where(
            BackgroundJob.id == job.id,
            or_(
                BackgroundJob.status.in_(CLAIMABLE_STATUSES),
                and_(
                    BackgroundJob.status == "running",
                    or_(BackgroundJob.lease_expires_at.is_(None),
                        BackgroundJob.lease_expires_at < now),
                ),
            ),
        )
        .values(status="running", progress=1, started_at=now,
                lease_owner=owner, lease_expires_at=now + timedelta(seconds=lease_seconds))
        .execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    if claimed != 1:
        return False
    db.refresh(job)
    return True


class InlineTaskQueue:
    def enqueue(self, db: Session, *, job_type: str, institution_id: int | None, project_id: int | None, created_by: int, idempotency_key: str, payload_summary: dict[str, Any], handler: JobHandler | None = None) -> BackgroundJob:
        job, deduplicated = create_or_get_job(
            db,
            job_type=job_type,
            institution_id=institution_id,
            project_id=project_id,
            created_by=created_by,
            idempotency_key=idempotency_key,
            payload_summary=payload_summary,
        )
        if deduplicated:
            return job
        return self._execute(db, job, _resolve_handler(job_type, handler))

    def get_status(self, db: Session, job_id: int) -> BackgroundJob | None:
        return db.get(BackgroundJob, job_id)

    def cancel(self, db: Session, job: BackgroundJob) -> BackgroundJob:
        cancelled = db.execute(
            update(BackgroundJob)
            .where(
                BackgroundJob.id == job.id,
                BackgroundJob.status.in_(("queued", "running")),
            )
            .values(
                status="cancelled",
                finished_at=datetime.now(UTC),
                lease_owner=None,
                lease_expires_at=None,
            )
            .execution_options(synchronize_session=False)
        ).rowcount
        db.commit()
        db.refresh(job)
        if cancelled != 1:
            raise ValueError(f"任务已处于终态（{job.status}），无法取消")
        return job

    def retry(self, db: Session, job: BackgroundJob) -> BackgroundJob:
        if job.status not in {"failed", "partially_completed", "cancelled", "blocked"}:
            raise ValueError("Only failed, blocked, partially completed or cancelled jobs can be retried")
        if job.retry_count >= job.max_retries:
            raise ValueError("Maximum retry count reached")
        job.retry_count += 1
        job.status = "queued"
        job.error_message = None
        job.finished_at = None
        db.commit()
        return self._execute(db, job, _resolve_handler(job.job_type))

    def stage(self, db: Session, *, job_type: str, institution_id: int | None, project_id: int | None, created_by: int, idempotency_key: str, payload_summary: dict[str, Any]) -> tuple[BackgroundJob, bool]:
        """Insert the job row into the caller's transaction without executing it.

        Outbox semantics: the row is flushed but not committed, so a caller can make
        "this job exists" and its own state change atomic. The caller commits and then
        calls :meth:`dispatch_staged`; a crash in between leaves a queued row that
        :meth:`dispatch_undelivered` picks up later.
        """
        return create_or_get_job(
            db,
            job_type=job_type,
            institution_id=institution_id,
            project_id=project_id,
            created_by=created_by,
            idempotency_key=idempotency_key,
            payload_summary=payload_summary,
            commit=False,
        )

    def dispatch_staged(self, db: Session, job: BackgroundJob, handler: JobHandler | None = None) -> BackgroundJob:
        # A deduplicated job belongs to the caller that won the row: running it here would execute
        # the same work twice, and possibly before the winner's transaction is committed.
        if getattr(job, "submission_deduplicated", False):
            return job
        return self._execute(db, job, _resolve_handler(job.job_type, handler))

    def dispatch_undelivered(self, db: Session, *, limit: int = 50) -> dict[str, Any]:
        """Execute queued jobs that were committed but never started (crash recovery).

        Inline delivery executes the handler inside :meth:`enqueue`, so a job that is still
        ``queued`` with no start time means the process died between the committing
        transaction and the dispatch. Re-delivery is safe because :meth:`_execute` claims
        the job atomically first.
        """
        stale_before = datetime.now(UTC) - timedelta(seconds=self.retry_dispatch_grace_seconds)
        candidates = db.scalars(
            select(BackgroundJob)
            .where(
                BackgroundJob.status == "queued",
                BackgroundJob.started_at.is_(None),
                (BackgroundJob.queued_at.is_(None) & (BackgroundJob.created_at < stale_before))
                | (BackgroundJob.queued_at < stale_before),
            )
            .order_by(BackgroundJob.id)
            .limit(limit)
        ).all()
        dispatched: list[int] = []
        failed: list[dict[str, Any]] = []
        for job in candidates:
            try:
                self.dispatch_staged(db, job)
                dispatched.append(job.id)
            except Exception as exc:  # noqa: BLE001 - one bad job must not stop the sweep
                failed.append({"job_id": job.id, "error": str(exc)[:500]})
        return {"candidates": len(candidates), "dispatched": dispatched, "failed": failed}

    retry_dispatch_grace_seconds = 60

    def execute_existing(self, db: Session, job: BackgroundJob, handler: JobHandler | None = None) -> BackgroundJob:
        return self._execute(db, job, _resolve_handler(job.job_type, handler))

    def _execute(self, db: Session, job: BackgroundJob, handler: JobHandler | None) -> BackgroundJob:
        # C04: a job that already reached a terminal state must be a pure no-op on re-delivery.
        # Previously the "handler missing" and "institution inactive" branches wrote failed/cancelled
        # **before** the atomic claim, so re-consuming a completed job rewrote its history (a completed
        # job became cancelled/failed and contradicted its own successful result).
        if job.status not in CLAIMABLE_STATUSES and job.status != "running":
            return job
        if handler is None:
            # C04: fence this failure write too. It must not overwrite a terminal job, and only one
            # concurrent consumer may record it. Claiming first gives us exactly that guarantee.
            owner = _lease_owner()
            if not _claim_job(db, job, owner=owner):
                db.refresh(job)
                return job
            job.status = "failed"
            job.error_message = "No worker handler is registered for this job type"
            job.progress = 100
            job.finished_at = datetime.now(UTC)
            if not _record_terminal_state(db, job, owner=owner):
                db.rollback()
            db.commit()
            db.refresh(job)
            return job
        # B02: a deactivated institution must also stop *background execution*, not just list and
        # direct-ID access. A job enqueued while the institution was active is refused here instead
        # of writing results for an institution that is no longer active. Jobs without an
        # institution keep their previous behaviour, matching the permission guard's semantics.
        if not _institution_can_run(db, job.institution_id):
            # C04: same reasoning as the missing-handler branch -- fence the cancellation write so a
            # re-delivered completed job keeps its successful history.
            owner = _lease_owner()
            if not _claim_job(db, job, owner=owner):
                db.refresh(job)
                return job
            job.status = "cancelled"
            job.progress = 100
            job.error_message = "机构已停用，作业不予执行"[:2000]
            job.finished_at = datetime.now(UTC)
            if not _record_terminal_state(db, job, owner=owner):
                db.rollback()
            db.commit()
            db.refresh(job)
            return job
        # B07: claim the job atomically before running anything. Only a queued, retried or
        # expired-lease job can be claimed, so a duplicate consumer (re-delivery, second worker,
        # or a run that already finished) short-circuits without executing the handler again.
        owner = _lease_owner()
        if not _claim_job(db, job, owner=owner):
            db.refresh(job)
            return job
        # BF02/N02: keep the lease alive while the handler runs.  If renewal ever fails another
        # attempt has taken over, so this one must not write state or claim success afterwards.
        lease_lost = threading.Event()
        stop_heartbeat = _start_lease_heartbeat(db, job.id, owner=owner, lost=lease_lost)
        # R02/C05: 把不可变 attempt token 与失租信号绑定到本次运行的 Session，使领域提交
        # 边界（_complete / _require_attempt）能在同一事务内校验执行权，
        # 而不是等 handler 返回之后才检查（那时领域写入已经落库）。
        authority = AttemptAuthority(job_id=job.id, owner=owner, lost=lease_lost)
        bind_attempt(db, authority)
        next_status: str = "failed"
        next_progress: int = 100
        next_summary: dict[str, Any] = dict(job.result_summary_json or {})
        next_error: str | None = None
        try:
            result = handler(db, job)
            if authority.terminal_committed.is_set():
                db.refresh(job)
                return job
            db.refresh(job)
            if lease_lost.is_set():
                # A newer owner took over; report its state instead of pretending this attempt ran.
                db.rollback()
                db.refresh(job)
                return job
            if job.status == "cancelled":
                # D02: once cancelled, never overwrite summary or status from a late-returning attempt.
                db.rollback()
                db.refresh(job)
                return job
            next_status, next_error = resolve_terminal_job_status(result)
            next_progress = 100
            next_summary = redact_summary(result)
        except AttemptLeaseLost:
            # R02/D02: 本尝试在领域提交前已失租或被取消。领域写入已在栅栏处回滚，
            # 因此不能写 failed 或覆盖 summary，而是如实上报当前状态。
            db.rollback()
            db.refresh(job)
            return job
        except Exception as exc:  # worker boundary records failure instead of leaking it through HTTP
            db.rollback()
            job = db.get(BackgroundJob, job.id)
            if job is None or job.status != "running" or job.lease_owner != owner:
                if job is not None:
                    db.refresh(job)
                return job
            next_status = "failed"
            next_error = str(exc)[:2000]
            next_progress = 100
            next_summary = dict(job.result_summary_json or {})
        finally:
            stop_heartbeat.set()
            # R02: 解绑，避免后续同 Session 的调用误用已结束的尝试身份。
            release_attempt(db)
        # Fencing (B07/W10/D02): only the runner that still holds the lease AND whose job is
        # still ``running`` may record the terminal state. Use local variables rather than mutating
        # the ORM instance before the UPDATE so SQLAlchemy autoflush never flushes the new status
        # prior to evaluating ``BackgroundJob.status == "running"``.
        fenced = db.execute(
            update(BackgroundJob)
            .where(
                BackgroundJob.id == job.id,
                BackgroundJob.lease_owner == owner,
                BackgroundJob.status == "running",
            )
            .values(
                status=next_status,
                progress=next_progress,
                result_summary_json=next_summary,
                error_message=next_error,
                finished_at=datetime.now(UTC),
                lease_owner=None,
                lease_expires_at=None,
            )
            .execution_options(synchronize_session=False)
        ).rowcount == 1
        if not fenced:
            # Lost the lease or cancelled before terminal write: report committed state.
            db.rollback()
        db.commit()
        db.refresh(job)
        return job
