"""Sprint 1 central state sync and JSONL capture.

One strictly increasing sequence stream per sender, including hello/heartbeat.
Heartbeats indicate connectivity, not fresh pose. A failed twin callback does
not advance the accepted sequence. No automatic retry or session reset yet.
"""
from __future__ import annotations

import copy
import json
import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from registry import Registry
from schema import Message, MSG_STATE, MSG_HELLO, MSG_HEARTBEAT


class MessageLog:
    """Append-only JSONL writer. record() snapshots messages before enqueueing.

    The queue is bounded; a full queue or writer failure raises visibly rather
    than silently discarding capture. Stop producers before closing the log.
    """
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._q: queue.Queue[str | None] = queue.Queue(maxsize=4096)
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._error: Exception | None = None
        self._started = False
        self._closed = False

    def start(self) -> None:
        with self._lock:
            if self._started or self._closed:
                raise RuntimeError("logger cannot be started twice")
            stream = self.path.open("a", encoding="utf-8")  # fail before starting producers
            self._started = True
            self._thread = threading.Thread(target=self._run, args=(stream,), name="msglog", daemon=True)
            self._thread.start()

    def record(self, direction: str, msg: Message, peer: tuple[str, int] | None = None) -> None:
        data = json.loads(msg.to_bytes())
        line = json.dumps({"logged_ts": time.time(), "dir": direction,
                           "peer": f"{peer[0]}:{peer[1]}" if peer else None, **data}, allow_nan=False)
        with self._lock:
            if not self._started or self._closed:
                raise RuntimeError("logger is not running")
            if self._error is not None:
                raise RuntimeError("message log writer failed") from self._error
            try:
                self._q.put_nowait(line)
            except queue.Full as exc:
                raise RuntimeError("message log queue full") from exc

    def stop(self) -> None:
        with self._lock:
            if not self._started or self._closed:
                return
            self._closed = True
        assert self._thread is not None
        # Avoid hanging if the writer died with a full queue.
        deadline = time.monotonic() + 5
        while self._thread.is_alive():
            try:
                self._q.put(None, timeout=0.1)
                break
            except queue.Full:
                if time.monotonic() >= deadline:
                    raise RuntimeError("message log failed to drain")
        self._thread.join(max(0, deadline - time.monotonic()))
        if self._thread.is_alive():
            raise RuntimeError("message log failed to stop")
        if self._error is not None:
            raise RuntimeError("message log writer failed") from self._error

    def _run(self, stream) -> None:
        try:
            with stream:
                while True:
                    line = self._q.get()
                    if line is None:
                        return
                    stream.write(line + "\n")
                    stream.flush()
        except Exception as exc:
            with self._lock:
                self._error = exc

    def __enter__(self) -> MessageLog:
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()


@dataclass
class SenderState:
    sender_id: str
    last_seq: int = -1
    last_update_ts: float = 0.0  # monotonic receipt time of last accepted message
    latest: dict = field(default_factory=dict)
    stale: bool = False
    last_state_ts: float | None = None  # monotonic receipt time of last applied pose
    last_state_seq: int | None = None


class SyncChannel:
    def __init__(self, log: MessageLog | None, stale_timeout_s: float = 2.0,
                 apply_to_twin: Callable[[str, dict], None] | None = None,
                 on_log: Callable[[str], None] | None = None, *,
                 registry: Registry | None = None) -> None:
        if stale_timeout_s <= 0:
            raise ValueError("stale_timeout_s must be positive")
        self._log = log
        self._stale_timeout = stale_timeout_s
        self._senders: dict[str, SenderState] = {}
        # Serialized callback+commit prevents an older concurrent update from
        # reaching the twin after a newer one. Keep callbacks short; don't
        # wait for another thread that calls this channel from inside apply.
        self._lock = threading.RLock()
        self._diag = on_log or (lambda line: None)
        self._apply = apply_to_twin or self._default_apply
        self.registry = registry

    def _default_apply(self, sender_id: str, state: dict) -> None:
        self._diag(f"[twin] would update {sender_id} -> x={state['x']:.3f} y={state['y']:.3f} yaw={state['yaw']:.3f}")

    def handle(self, msg: Message, peer: tuple[str, int]) -> None:
        """Accept validated frames. If Node already records RX, pass log=None."""
        msg.validate()
        if self._log is not None:
            self._log.record("rx", msg, peer)
        with self._lock:
            st = self._senders.setdefault(msg.sender_id, SenderState(msg.sender_id))
            if msg.seq <= st.last_seq:
                self._diag(f"[sync] drop stale/dup seq {msg.seq} from {msg.sender_id} (have {st.last_seq})")
                return
            received = time.monotonic()
            if msg.msg_type == MSG_HELLO:
                if self.registry is not None:
                    old = self.registry.get(msg.sender_id)
                    # Use actual TCP source IP, not an arbitrary advertised host.
                    self.registry.register_from_hello(msg.sender_id, peer[0], msg.body["port"], old.kind if old else "car")
                self._diag(f"[sync] hello from {msg.sender_id} @ {peer[0]}:{msg.body['port']}")
            elif msg.msg_type == MSG_STATE:
                state = copy.deepcopy(msg.body)
                try:
                    self._apply(msg.sender_id, copy.deepcopy(state))
                except Exception as exc:
                    self._diag(f"[sync] twin update failed for {msg.sender_id} seq={msg.seq}: {exc}")
                    return  # same sequence may be retried; previous state remains
                st.latest = state
                st.last_state_ts = received
                st.last_state_seq = msg.seq
                st.stale = False
            st.last_seq = msg.seq
            st.last_update_ts = received
            if self.registry is not None:
                self.registry.touch(msg.sender_id)

    def sweep_stale(self) -> list[str]:
        """Return newly stale poses (or silent senders that never sent pose)."""
        now = time.monotonic()
        newly_stale = []
        with self._lock:
            for st in self._senders.values():
                reference = st.last_state_ts if st.last_state_ts is not None else st.last_update_ts
                if not st.stale and reference > 0 and now - reference > self._stale_timeout:
                    st.stale = True
                    newly_stale.append(st.sender_id)
        for sid in newly_stale:
            self._diag(f"[sync] sender {sid} is STALE (>{self._stale_timeout}s without fresh state)")
        return newly_stale

    def latest_state(self, sender_id: str) -> dict | None:
        """Last known pose, even when stale; use status() for freshness."""
        with self._lock:
            st = self._senders.get(sender_id)
            return copy.deepcopy(st.latest) if st and st.latest else None

    def status(self, sender_id: str) -> dict | None:
        """Receipt-clock freshness; never confuse heartbeat with current pose."""
        with self._lock:
            st = self._senders.get(sender_id)
            if st is None:
                return None
            now = time.monotonic()
            age = None if st.last_state_ts is None else now - st.last_state_ts
            return {"last_seq": st.last_seq, "state_seq": st.last_state_seq,
                    "connected": st.last_update_ts > 0 and now - st.last_update_ts <= self._stale_timeout,
                    "stale": age is None or age > self._stale_timeout,
                    "state_age_s": age}
