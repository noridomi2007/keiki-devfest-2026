from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any, AsyncIterator
from fastapi import Request

from agent.api import process_document
from agent.schemas import AgentContext, AgentSettings, DocumentRef, Transaction
from backend.app.core.config import settings, vn_today_iso
from backend.app.models import JobEventRecord, JobRecord
from backend.app.repositories.memory import MemoryRepo, repo
from backend.app.services.realtime import realtime_hub

logger = logging.getLogger(__name__)


class JobRunner:
    """Orchestrates asynchronous Gemini Agent jobs and broadcasts real-time SSE events."""

    MAX_STREAMS_PER_JOB = 10
    MAX_KEEPALIVE_ITERATIONS = 40
    MAX_QUEUED_JOBS = 500
    QUEUE_MAXSIZE = 64

    def __init__(self, repository: MemoryRepo) -> None:
        self.repo = repository
        self._queues: dict[str, list[asyncio.Queue[JobEventRecord | None]]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._active_local_jobs: set[str] = set()

    def _broadcast(self, job_id: str, event: JobEventRecord | None) -> None:
        for q in self._queues.get(job_id, []):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def shutdown(self) -> None:
        """Gracefully cancel and await all in-flight background agent jobs on server shutdown."""
        if not self._tasks:
            return
        tasks = list(self._tasks)
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._active_local_jobs.clear()

    def start_job(
        self,
        doc_ref: DocumentRef,
        household_id: str = "",
    ) -> JobRecord:
        job_id = f"job_{uuid.uuid4().hex[:16]}"
        job = JobRecord(
            id=job_id,
            household_id=household_id,
            document_id=doc_ref.document_id,
            status="running",
            events=[],
        )
        self.repo.save_job(job)
        if len(self._queues) >= self.MAX_QUEUED_JOBS:
            for old_id in list(self._queues.keys()):
                old_job = self.repo.get_job(old_id)
                if not old_job or (old_job.status in ("done", "error") and not self._queues.get(old_id)):
                    self._queues.pop(old_id, None)
                if len(self._queues) < self.MAX_QUEUED_JOBS:
                    break
        self._queues[job_id] = []
        self._active_local_jobs.add(job_id)
        task = asyncio.create_task(self._run_agent(job_id, doc_ref, household_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    async def _run_agent(
        self,
        job_id: str,
        doc_ref: DocumentRef,
        household_id: str,
    ) -> None:
        job = self.repo.get_job(job_id)
        if not job:
            return

        ctx = AgentContext(
            household_id=household_id,
            repo=self.repo,
            settings=AgentSettings(
                gemini_api_key=settings.gemini_api_key or None,
                gemini_model=settings.gemini_model,
                reference_date=vn_today_iso(),
            ),
        )

        try:
            async for ev in process_document(doc_ref, ctx):
                if ev.step == "done" and "transaction" in ev.data:
                    tx_dict = dict(ev.data["transaction"])
                    tx_id = f"txn_{uuid.uuid4().hex[:16]}"
                    tx_dict["id"] = tx_id
                    now_iso = tx_dict.get("created_at") or ""
                    tx_date = str(tx_dict.get("date") or "")
                    decision = str(ev.data.get("decision") or tx_dict.get("status") or "needs_review")
                    clarification = ev.data.get("clarification_question") or tx_dict.get("clarification_question")

                    if self.repo.is_period_locked(household_id, tx_date) and decision == "recorded":
                        decision = "needs_review"
                        tx_dict["status"] = "needs_review"
                        month_label = tx_date[:7] if len(tx_date) >= 7 else tx_date
                        lock_msg = (
                            f"Kỳ sổ tháng {month_label} đang chốt khóa. "
                            f"Bút toán được tạm giữ ở mục Cần hỏi lại cho tới khi mở khóa kỳ sổ."
                        )
                        clarification = clarification or lock_msg
                        tx_dict["clarification_question"] = clarification

                    if not tx_dict.get("audit_log"):
                        amt_val = int(tx_dict.get("amount_vnd") or 0)
                        amt_str = f"{amt_val:,}".replace(",", ".") + " đ"
                        tx_dict["audit_log"] = [
                            {
                                "timestamp": now_iso,
                                "action": "created",
                                "actor": "Keiki AI Agent",
                                "summary": f"Trích xuất tự động chứng từ ({amt_str})",
                            }
                        ]

                    tx = Transaction.model_validate(tx_dict)
                    self.repo.save_transaction(tx)
                    job.transaction_id = tx_id
                    realtime_hub.publish(
                        household_id,
                        "transaction_created",
                        {
                            "source": "web",
                            "transaction_id": tx_id,
                            "counterparty": tx.counterparty or "Giao dịch mới",
                            "amount_vnd": tx.amount_vnd,
                            "tx_type": tx.type,
                            "status": tx.status,
                        },
                    )

                    save_ev = JobEventRecord(
                        job_id=job_id,
                        seq=ev.seq,
                        step="save",
                        status="ok",
                        message=f"Đã lưu bút toán (Mã: {tx_id}) vào hệ thống sổ kế toán.",
                        data={"transaction_id": tx_id},
                    )
                    job.events.append(save_ev)
                    self._broadcast(job_id, save_ev)

                    done_ev = JobEventRecord(
                        job_id=job_id,
                        seq=ev.seq + 1,
                        step="done",
                        status="ok" if decision == "recorded" else "warn",
                        message=(
                            ev.message
                            if decision == "recorded"
                            else (clarification or "Đã chuyển vào mục Cần hỏi lại để xác nhận.")
                        ),
                        data={
                            "transaction_id": tx_id,
                            "decision": decision,
                            "clarification_question": clarification,
                            "transaction": tx.model_dump(),
                        },
                    )
                    job.events.append(done_ev)
                    job.status = "done"
                    self.repo.save_job(job)
                    self._broadcast(job_id, done_ev)
                else:
                    rec = JobEventRecord(
                        job_id=job_id,
                        seq=ev.seq,
                        step=ev.step,
                        status=ev.status,
                        message=ev.message,
                        data=ev.data,
                    )
                    job.events = [
                        existing
                        for existing in job.events
                        if not (existing.step == rec.step and existing.status == "running" and rec.status != "running")
                    ]
                    job.events.append(rec)
                    if ev.step == "error" or ev.status == "error":
                        job.status = "error"
                        job.error = ev.message
                    self.repo.save_job(job)
                    self._broadcast(job_id, rec)
        except Exception:
            logger.exception("Unhandled error in _run_agent for job %s (household=%s)", job_id, household_id)
            safe_msg = "Lỗi nội bộ khi xử lý chứng từ. Hệ thống đã ghi nhận để kiểm tra."
            err_ev = JobEventRecord(
                job_id=job_id,
                seq=len(job.events) + 1,
                step="error",
                status="error",
                message=safe_msg,
                data={"code": "INTERNAL_ERROR"},
            )
            job.events.append(err_ev)
            job.status = "error"
            job.error = safe_msg
            self.repo.save_job(job)
            self._broadcast(job_id, err_ev)
        finally:
            self._active_local_jobs.discard(job_id)
            self._broadcast(job_id, None)

    async def stream_events(self, job_id: str, request: Request | None = None) -> AsyncIterator[str]:
        job = self.repo.get_job(job_id)
        if not job:
            return

        job_queues = self._queues.setdefault(job_id, [])
        if len(job_queues) >= self.MAX_STREAMS_PER_JOB:
            err_payload = {
                "job_id": job_id,
                "seq": len(job.events) + 1,
                "step": "error",
                "status": "error",
                "message": "Quá nhiều kết nối theo dõi đồng thời cho tiến trình này.",
                "data": {"code": "TOO_MANY_STREAMS"},
            }
            yield f"data: {json.dumps(err_payload, ensure_ascii=False)}\n\n"
            return

        q: asyncio.Queue[JobEventRecord | None] = asyncio.Queue(maxsize=self.QUEUE_MAXSIZE)
        job_queues.append(q)

        try:
            sent_keys: set[tuple[int, str, str]] = set()
            for existing in list(job.events):
                sent_keys.add((existing.seq, existing.step, existing.status))
                yield f"data: {json.dumps(existing.model_dump(), ensure_ascii=False)}\n\n"

            if job.status in ("done", "error"):
                return

            # Cross-instance Cloud Run support: if this instance did not start the job
            # and Firestore entity storage is active, poll Firestore for live events
            # instead of waiting indefinitely on a local in-memory asyncio.Queue.
            if job_id not in self._active_local_jobs and getattr(self.repo, "_entity_firestore", False):
                poll_ticks = 0
                max_polls = self.MAX_KEEPALIVE_ITERATIONS * 15
                while poll_ticks < max_polls:
                    if request is not None and await request.is_disconnected():
                        break
                    await asyncio.sleep(1.0)
                    poll_ticks += 1
                    refreshed = await asyncio.to_thread(self.repo.get_job, job_id)
                    if not refreshed:
                        break
                    job = refreshed
                    finished = False
                    for ev in list(refreshed.events):
                        ev_key = (ev.seq, ev.step, ev.status)
                        if ev_key not in sent_keys:
                            sent_keys.add(ev_key)
                            yield f"data: {json.dumps(ev.model_dump(), ensure_ascii=False)}\n\n"
                        if ev.step in ("done", "error"):
                            finished = True
                    if finished or refreshed.status in ("done", "error"):
                        break
                    if poll_ticks % 15 == 0:
                        yield ": keep-alive\n\n"
                return

            keepalive_count = 0
            while keepalive_count < self.MAX_KEEPALIVE_ITERATIONS:
                if request is not None and await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    if ev is None:
                        break
                    ev_key = (ev.seq, ev.step, ev.status)
                    if ev_key not in sent_keys:
                        sent_keys.add(ev_key)
                        yield f"data: {json.dumps(ev.model_dump(), ensure_ascii=False)}\n\n"
                    if ev.step in ("done", "error"):
                        break
                except asyncio.TimeoutError:
                    keepalive_count += 1
                    yield ": keep-alive\n\n"
        finally:
            if job_id in self._queues and q in self._queues[job_id]:
                self._queues[job_id].remove(q)
                if not self._queues[job_id] and job.status in ("done", "error"):
                    self._queues.pop(job_id, None)


job_runner = JobRunner(repo)
