from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any, AsyncIterator
from fastapi import Request


class HouseholdEventHub:
    """
    Lightweight tenant-isolated Server-Sent Events (SSE) broadcaster.
    Pushes live updates (e.g., Telegram Bot /ghi, photo OCR, inline approvals,
    or cross-tab mutations) immediately to all open Web UI tabs of the same household.
    """

    MAX_CLIENTS_PER_HOUSEHOLD = 10
    MAX_HOUSEHOLDS = 5000
    QUEUE_MAXSIZE = 64

    def __init__(self) -> None:
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}

    def publish(
        self,
        household_id: str,
        event_type: str,
        data: dict[str, Any] | None = None,
    ) -> int:
        hid = (household_id or "").strip()
        if not hid:
            return 0
        queues = self._subscribers.get(hid)
        if not queues:
            return 0

        payload: dict[str, Any] = {
            "type": event_type,
            "household_id": hid,
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            **(data or {}),
        }
        delivered = 0
        for q in list(queues):
            try:
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                q.put_nowait(payload)
                delivered += 1
            except Exception:
                continue
        return delivered

    async def stream(
        self,
        household_id: str,
        request: Request | None = None,
    ) -> AsyncIterator[str]:
        hid = (household_id or "").strip()
        if not hid:
            return

        if len(self._subscribers) >= self.MAX_HOUSEHOLDS and hid not in self._subscribers:
            empty_keys = [k for k, v in self._subscribers.items() if not v]
            for k in empty_keys:
                self._subscribers.pop(k, None)

        queues = self._subscribers.setdefault(hid, [])
        if len(queues) >= self.MAX_CLIENTS_PER_HOUSEHOLD:
            # Evict oldest idle subscriber cleanly via a close sentinel so its SSE generator exits
            evicted_q = queues.pop(0)
            if evicted_q.full():
                try:
                    evicted_q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                evicted_q.put_nowait({"type": "__close__"})
            except Exception:
                pass

        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self.QUEUE_MAXSIZE)
        queues.append(q)

        try:
            hello = {
                "type": "connected",
                "household_id": hid,
                "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            yield f"data: {json.dumps(hello, ensure_ascii=False)}\n\n"

            while True:
                if request is not None and await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=20.0)
                    if ev.get("type") == "__close__":
                        break
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        except asyncio.CancelledError:
            return
        finally:
            sub_list = self._subscribers.get(hid)
            if sub_list and q in sub_list:
                sub_list.remove(q)
                if not sub_list:
                    self._subscribers.pop(hid, None)


realtime_hub = HouseholdEventHub()
