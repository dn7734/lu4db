"""Thread-safe real-time event broker (SSE ring buffer + optional Centrifugo HTTP push)."""

import asyncio
from collections import deque
from dataclasses import dataclass, field
import json
import threading
import time
from typing import Any, Deque, Dict, List, Optional, Tuple

import httpx

from app.config import settings


@dataclass
class _Subscriber:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue
    user_id: Optional[str] = None
    channels: Optional[set] = None


class RealtimeBroker:
    """In-process ordered delta stream with recovery buffer + optional Centrifugo upstream publish."""

    def __init__(self, maxlen: int = 500) -> None:
        self._lock = threading.Lock()
        self._seq: int = 0
        self._history: Deque[Dict[str, Any]] = deque(maxlen=maxlen)
        self._subs: List[_Subscriber] = []

    @property
    def current_seq(self) -> int:
        with self._lock:
            return self._seq

    def publish(self, channel: str, event: str, data: Dict[str, Any], target_user_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            self._seq += 1
            msg = {
                "seq": self._seq,
                "channel": channel,
                "event": event,
                "ts": int(time.time()),
                "data": data,
                "targetUserId": target_user_id,
            }
            self._history.append(msg)
            subs_snap = list(self._subs)

        for sub in subs_snap:
            if target_user_id and sub.user_id != target_user_id:
                continue
            if sub.channels and channel not in sub.channels:
                continue
            try:
                sub.loop.call_soon_threadsafe(sub.queue.put_nowait, msg)
            except Exception:
                pass

        if settings.centrifugo_api_url and settings.centrifugo_api_key:
            self._push_centrifugo_fire_and_forget(channel, msg)
        return msg

    def events_since(self, since_seq: int, user_id: Optional[str] = None, channels: Optional[set] = None) -> List[Dict[str, Any]]:
        with self._lock:
            out: List[Dict[str, Any]] = []
            for m in self._history:
                if int(m["seq"]) <= since_seq:
                    continue
                t_uid = m.get("targetUserId")
                if t_uid and t_uid != user_id:
                    continue
                if channels and m["channel"] not in channels:
                    continue
                out.append(m)
            return out

    def subscribe(self, loop: asyncio.AbstractEventLoop, user_id: Optional[str] = None, channels: Optional[set] = None) -> _Subscriber:
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        sub = _Subscriber(loop=loop, queue=q, user_id=user_id, channels=channels)
        with self._lock:
            self._subs.append(sub)
        return sub

    def unsubscribe(self, sub: _Subscriber) -> None:
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)

    def _push_centrifugo_fire_and_forget(self, channel: str, payload: Dict[str, Any]) -> None:
        def _send() -> None:
            try:
                httpx.post(
                    f"{settings.centrifugo_api_url.rstrip('/')}/publish",
                    headers={
                        "X-API-Key": settings.centrifugo_api_key,
                        "Content-Type": "application/json",
                    },
                    content=json.dumps({"channel": channel, "data": payload}, ensure_ascii=False),
                    timeout=1.5,
                )
            except Exception:
                pass

        threading.Thread(target=_send, name="CentrifugoPush", daemon=True).start()


broker = RealtimeBroker()
