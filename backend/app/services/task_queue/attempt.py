"""R02/C05/D02: 单次尝试的**执行权协议**（attempt execution authority）。

背景（复核 R02 / D02）：租约可能在 handler **运行期间**丢失，或任务在等待模型返回期间被
用户取消（``status='cancelled'``）。领域 handler 必须在提交业务数据前的**同一短事务**内
锁住 ``background_jobs`` 行，核对 ``status == 'running'`` 且 ``lease_owner == owner``，
并在单任务草稿路径下把业务写入、审计与任务终态（``completed``）在同一事务中原子提交。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import BackgroundJob
from app.services.governance.audit import redact_summary

# 绑定在 Session.info 上的键。用 Session 承载执行权，使领域代码在多线程/asyncio 边界之后
# 仍然能拿到同一个 attempt 的身份，而不依赖线程局部状态。
ATTEMPT_INFO_KEY = "ybt_attempt_authority"


class AttemptLeaseLost(RuntimeError):
    """本尝试已不再持有该 job（失租、被接管或已取消）；调用方必须回滚且不得落库。"""


@dataclass(frozen=True)
class AttemptAuthority:
    """一次尝试的执行权：不可变的 owner token + 失租信号 + 原子终态标记。"""

    job_id: int
    owner: str
    lost: threading.Event = field(default_factory=threading.Event)
    terminal_committed: threading.Event = field(default_factory=threading.Event)
    atomic_terminal_summary: dict[str, Any] | None = None

    def _committed_state(self, db: Session) -> tuple[str | None, str | None]:
        """在**新事务**中读取已提交的 (lease_owner, status)。"""

        try:
            factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        except Exception:  # noqa: BLE001 - 无法开新会话时退回当前会话
            row = db.execute(
                select(BackgroundJob.lease_owner, BackgroundJob.status).where(
                    BackgroundJob.id == self.job_id
                )
            ).first()
            return (row[0], row[1]) if row else (None, None)
        with factory() as probe:
            row = probe.execute(
                select(BackgroundJob.lease_owner, BackgroundJob.status).where(
                    BackgroundJob.id == self.job_id
                )
            ).first()
            return (row[0], row[1]) if row else (None, None)

    def _committed_owner(self, db: Session) -> str | None:
        owner, _status = self._committed_state(db)
        return owner

    def still_owns(self, db: Session) -> bool:
        """只读预检：本尝试是否仍持有该 job 且任务仍处于 running（读取已提交状态）。"""

        if self.lost.is_set():
            return False
        owner, status = self._committed_state(db)
        return owner == self.owner and status == "running"

    def lock_and_verify_running(self, db: Session) -> BackgroundJob:
        """D02: 在调用方的短写事务内锁定 BackgroundJob 行并核对执行权与运行状态。

        在 PostgreSQL 上 ``FOR UPDATE`` 与 ``cancel()`` 的条件 UPDATE 直接串行竞争同一行：
        * 若取消先提交：此处读到 ``status='cancelled'``（且 ``lease_owner=None``），立即抛出
          ``AttemptLeaseLost``，调用方事务整体回滚，业务写入为零；
        * 若本事务先拿到锁：``cancel()`` 阻塞至本事务提交，随后看到 ``status='completed'``
          并返回明确的终态冲突。
        """

        if self.lost.is_set():
            raise AttemptLeaseLost("Job lease was already lost before commit")
        locked_job = db.scalar(
            select(BackgroundJob)
            .where(BackgroundJob.id == self.job_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            locked_job is None
            or locked_job.status != "running"
            or locked_job.lease_owner != self.owner
        ):
            raise AttemptLeaseLost("Job is no longer running under this attempt owner")
        return locked_job

    def mark_completed_in_transaction(
        self,
        locked_job: BackgroundJob,
        result_summary: dict[str, Any] | None = None,
    ) -> None:
        """D02: 在当前写事务中与业务数据一并写入任务终态，由外层事务原子提交。"""

        summary = result_summary if result_summary is not None else self.atomic_terminal_summary
        if summary is None:
            return
        locked_job.status = "completed"
        locked_job.progress = 100
        locked_job.result_summary_json = redact_summary(summary)
        locked_job.error_message = None
        locked_job.finished_at = datetime.now(UTC)
        locked_job.lease_owner = None
        locked_job.lease_expires_at = None

    def fence_commit(self, db: Session) -> bool:
        """只有当本尝试仍持有 job 且仍处于 running 时，才提交挂起的领域写入。"""

        if self.lost.is_set():
            db.rollback()
            return False
        db.flush()
        owner, status = self._committed_state(db)
        if owner != self.owner or status != "running":
            db.rollback()
            return False
        guarded = db.execute(
            update(BackgroundJob)
            .where(
                BackgroundJob.id == self.job_id,
                BackgroundJob.lease_owner == self.owner,
                BackgroundJob.status == "running",
            )
            .values(lease_expires_at=BackgroundJob.lease_expires_at)
            .execution_options(synchronize_session=False)
        ).rowcount
        if guarded != 1:
            db.rollback()
            return False
        db.commit()
        return True


def bind_attempt(db: Session, authority: AttemptAuthority) -> None:
    db.info[ATTEMPT_INFO_KEY] = authority


def release_attempt(db: Session) -> None:
    db.info.pop(ATTEMPT_INFO_KEY, None)


def current_attempt(db: Session) -> AttemptAuthority | None:
    if db is None:
        return None
    return db.info.get(ATTEMPT_INFO_KEY)
