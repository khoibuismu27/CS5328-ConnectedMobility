"""Sprint 2 reliable telemetry RPC. Reuses Sprint 1 TCP framing, Node and schema v0.
Trusted lab only; no authentication, physical commands or durable exactly-once guarantee.
"""
from __future__ import annotations
import hashlib
import json
import math
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from node import Node
from registry import Registry
from schema import Message, SchemaError, MSG_STATE, MSG_HEARTBEAT, MSG_HELLO
from wire import send_frame, recv_frame, ProtocolError

PROTOCOL = 'cm-rpc/1'
MAX_RPC_BYTES = 65536
OK = {'accepted', 'duplicate'}
TERMINAL = {'rejected', 'superseded', 'expired'}


def encode(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if len(raw) > MAX_RPC_BYTES:
        raise ValueError('RPC payload too large')
    return raw


def decode(raw):
    if len(raw) > MAX_RPC_BYTES:
        raise ValueError('RPC payload too large')
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise ValueError('duplicate JSON key')
            result[k] = v
        return result
    obj = json.loads(raw, object_pairs_hook=pairs,
                     parse_constant=lambda v: (_ for _ in ()).throw(ValueError('non-finite JSON')))
    if not isinstance(obj, dict):
        raise ValueError('RPC object required')
    return obj


class Observability:
    """Thread-safe counters and structured event capture. No background queue."""
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else None
        self.lock = threading.Lock()
        self.counts = {}

    def event(self, kind, **fields):
        with self.lock:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            if self.path is not None:
                try:
                    with self.path.open('a', encoding='utf-8') as f:
                        f.write(json.dumps({'ts': time.time(), 'event': kind, **fields}, allow_nan=False)+'\n')
                except (OSError, ValueError, TypeError):
                    self.counts['log_errors'] = self.counts.get('log_errors', 0) + 1

    def snapshot(self):
        with self.lock:
            return dict(self.counts)


@dataclass(frozen=True)
class Request:
    session_id: str
    started_ns: int
    message: Message

    def to_bytes(self):
        return encode({'protocol': PROTOCOL, 'session_id': self.session_id,
                       'started_ns': self.started_ns, 'message': json.loads(self.message.to_bytes())})

    @classmethod
    def parse(cls, raw):
        obj = decode(raw)
        if set(obj) != {'protocol','session_id','started_ns','message'} or obj['protocol'] != PROTOCOL:
            raise ValueError('unsupported request envelope')
        session = obj['session_id']
        if not isinstance(session, str) or str(uuid.UUID(session)) != session:
            raise ValueError('invalid session UUID')
        epoch = obj['started_ns']
        if type(epoch) is not int or epoch <= 0:
            raise ValueError('invalid session epoch')
        msg = Message.from_bytes(encode(obj['message']))
        return cls(session, epoch, msg)


class Publisher:
    """One serialized sequence stream per logical sender and process session."""
    def __init__(self, sender_id):
        self.sender_id = sender_id
        self.session_id = str(uuid.uuid4())
        self.started_ns = time.time_ns()
        self.seq = 0
        self.lock = threading.Lock()

    def request(self, kind, body=None, dst=None):
        with self.lock:
            self.seq += 1
            msg = Message(kind, self.sender_id, self.seq, body=body or {}, dst=dst)
            return Request(self.session_id, self.started_ns, msg)


@dataclass(frozen=True)
class Delivery:
    status: str
    attempts: int
    detail: str = ''

    @property
    def ok(self):
        return self.status in OK


class ReliableClient:
    def __init__(self, registry: Registry, obs: Observability, *, attempts=3, timeout=.25, backoff=.04):
        if type(attempts) is not int or attempts < 1 or not math.isfinite(timeout) or timeout <= 0 or not math.isfinite(backoff) or backoff < 0:
            raise ValueError('invalid retry policy')
        self.registry, self.obs = registry, obs
        self.attempts, self.timeout, self.backoff = attempts, timeout, backoff

    def send(self, target, request: Request):
        raw = request.to_bytes()  # identical bytes for every attempt
        msg = request.message
        last = 'no ACK'
        for i in range(1, self.attempts+1):
            self.obs.event('tx_attempt', target=target, sender=msg.sender_id, seq=msg.seq, attempt=i)
            try:
                with socket.create_connection(self.registry.address_of(target), timeout=self.timeout) as sock:
                    sock.settimeout(self.timeout)
                    send_frame(sock, raw)
                    ack = decode(recv_frame(sock))
                expected = {'protocol': PROTOCOL, 'session_id': request.session_id,
                            'sender_id': msg.sender_id, 'seq': msg.seq, 'receiver_id': target,
                            'digest': hashlib.sha256(raw).hexdigest()}
                if any(ack.get(k) != v for k, v in expected.items()) or type(ack.get('seq')) is not int:
                    raise ValueError('ACK correlation mismatch')
                status = ack.get('status')
                if not isinstance(status, str) or status not in OK | TERMINAL | {'retry'}:
                    raise ValueError('invalid ACK status')
                last = str(ack.get('detail', ''))
                self.obs.event('ack_received', target=target, seq=msg.seq, status=status)
                if status in OK | TERMINAL:
                    return Delivery(status, i, last)
            except (OSError, ConnectionError, ValueError, KeyError, ProtocolError, RecursionError) as exc:
                last = str(exc)
                self.obs.event('tx_error', target=target, seq=msg.seq, detail=last)
            if i < self.attempts:
                self.obs.event('retry', target=target, seq=msg.seq)
                time.sleep(self.backoff * 2**min(i-1, 4))
        self.obs.event('delivery_failed', target=target, seq=msg.seq, detail=last)
        return Delivery('failed', self.attempts, last)

    def broadcast(self, request, sender_id):
        return {e.entity_id: self.send(e.entity_id, request) for e in self.registry.all()
                if e.entity_id != sender_id and (request.message.dst in (None,'BROADCAST',e.entity_id,e.host))}


@dataclass
class Stream:
    session_id: str
    started_ns: int
    seq: int
    digest: str
    forwarded: bool = False


class Receiver:
    """Validate, apply once, ACK; retry forwarding without reapplying locally.
    Relay callback must not synchronously send back to this receiver.
    A newer message can supersede an incomplete older relay; latest-state semantics.
    """
    def __init__(self, node_id, registry, obs, apply: Callable[[Request], None], *,
                 relay=None, max_age=2., future_skew=.5, drop_ack=None):
        if not math.isfinite(max_age) or max_age <= 0 or not math.isfinite(future_skew) or future_skew < 0:
            raise ValueError('invalid clock policy')
        self.node_id, self.registry, self.obs, self.apply = node_id, registry, obs, apply
        self.relay, self.max_age, self.future_skew = relay, max_age, future_skew
        self.drop_ack = drop_ack  # optional test-only fault injection
        self.lock = threading.Lock()
        self.streams = {}

    def handle(self, raw, peer):
        try:
            request = Request.parse(raw)
        except (ValueError, TypeError, AttributeError, SchemaError, RecursionError, OverflowError) as exc:
            self.obs.event('invalid_request', receiver=self.node_id, detail=str(exc))
            return None
        msg = request.message
        digest = hashlib.sha256(raw).hexdigest()
        self.obs.event('rx_request', receiver=self.node_id, peer=peer[0], sender=msg.sender_id,
                       session=request.session_id, seq=msg.seq, message=json.loads(msg.to_bytes()))
        with self.lock:
            status, detail = self._process(request, digest)
        self.obs.event('rx_result', receiver=self.node_id, sender=msg.sender_id, seq=msg.seq, status=status, detail=detail)
        if self.drop_ack and self.drop_ack(request, status):
            self.obs.event('ack_dropped_test', receiver=self.node_id, seq=msg.seq)
            return None
        return encode({'protocol': PROTOCOL, 'session_id': request.session_id, 'sender_id': msg.sender_id,
                       'seq': msg.seq, 'receiver_id': self.node_id, 'digest': digest, 'status': status, 'detail': detail})

    def _process(self, req, digest):
        msg = req.message
        sender = self.registry.get(msg.sender_id)
        own = self.registry.get(self.node_id)
        if sender is None or own is None or msg.sender_id == self.node_id:
            return 'rejected', 'unknown or self sender'
        if msg.dst not in (None, 'BROADCAST', self.node_id, own.host) and self.relay is None:
            return 'rejected', 'wrong destination'
        if self.relay is not None and msg.dst not in (None, 'BROADCAST', self.node_id, own.host) and not any(
                msg.dst in (e.entity_id,e.host) for e in self.registry.all() if e.entity_id != msg.sender_id):
            return 'rejected', 'unknown destination'
        now = time.time()
        if msg.sent_ts > now + self.future_skew or req.started_ns > int((msg.sent_ts+self.future_skew)*1e9):
            return 'rejected', 'future timestamp or invalid session epoch'
        st = self.streams.get(msg.sender_id)
        if st:
            if req.started_ns < st.started_ns or (req.started_ns == st.started_ns and req.session_id != st.session_id):
                return 'superseded', 'retired session'
            if req.session_id == st.session_id and req.started_ns != st.started_ns:
                return 'rejected', 'session epoch changed'
            if req.session_id == st.session_id:
                if msg.seq < st.seq:
                    return 'superseded', 'older sequence'
                if msg.seq == st.seq:
                    if digest != st.digest:
                        return 'rejected', 'sequence reused with different payload'
                    if st.forwarded:
                        return 'duplicate', 'already applied and delivered'
                    if now - msg.sent_ts > self.max_age:
                        return 'expired', 'incomplete relay expired'
                    return self._forward(req, st, duplicate=True)
        if now - msg.sent_ts > self.max_age:
            return 'expired', 'telemetry too old'
        # Relay sees targeted traffic for capture only; only addressed traffic updates local twin.
        try:
            if msg.dst in (None, 'BROADCAST', self.node_id, own.host):
                self.apply(req)
        except Exception as exc:
            return 'retry', 'local adapter failed: '+str(exc)[:300]
        st = Stream(req.session_id, req.started_ns, msg.seq, digest)
        self.streams[msg.sender_id] = st
        self.registry.touch(msg.sender_id)
        self.obs.event('applied', receiver=self.node_id, sender=msg.sender_id, seq=msg.seq)
        return self._forward(req, st)

    def _forward(self, req, st, duplicate=False):
        try:
            if self.relay is not None and not self.relay(req):
                return 'retry', 'one or more relay destinations not acknowledged'
        except Exception as exc:
            return 'retry', 'relay error: '+str(exc)[:300]
        st.forwarded = True
        return ('duplicate' if duplicate else 'accepted'), 'delivery confirmed'


class Relay:
    def __init__(self, node_id, registry, client):
        self.node_id, self.registry, self.client = node_id, registry, client

    def __call__(self, req):
        msg = req.message
        targets = [e.entity_id for e in self.registry.all() if e.entity_id not in (self.node_id, msg.sender_id)
                   and msg.dst in (None,'BROADCAST',e.entity_id,e.host)]
        results = [self.client.send(t, req) for t in targets]
        return all(r.ok for r in results)


def endpoint(node_id, registry, receiver, host='127.0.0.1', port=0):
    return Node(node_id, bind_host=host, bind_port=port, registry=registry,
                frame_handler=receiver.handle, on_log=lambda line: receiver.obs.event('transport_log', node=node_id, detail=line))
