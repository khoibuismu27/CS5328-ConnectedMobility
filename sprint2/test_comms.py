"""
test_comms.py  --  unit tests for the framing and schema layers

These isolate the two components most likely to be where YOUR code broke
(framing boundaries, numpy/NaN serialization) so you can diff behavior exactly.

Run:  python -m pytest test_comms.py -v
  or: python test_comms.py   (falls back to a plain runner if pytest absent)
"""

from __future__ import annotations

import socket
import threading

from wire import send_frame, recv_frame, ProtocolError
from schema import (
    Message, SchemaError, make_state, make_hello,
    MSG_STATE, SCHEMA_VERSION,
)


# ---- framing ------------------------------------------------------------

def test_two_messages_do_not_glue_together():
    """The core TCP trap: two sends, read back as two distinct messages."""
    a, b = socket.socketpair()
    try:
        send_frame(a, b"first")
        send_frame(a, b"second")
        assert recv_frame(b) == b"first"
        assert recv_frame(b) == b"second"
    finally:
        a.close(); b.close()


def test_large_message_survives_fragmentation():
    """A payload bigger than one TCP segment must reassemble correctly."""
    a, b = socket.socketpair()
    payload = b"x" * 200_000
    try:
        t = threading.Thread(target=send_frame, args=(a, payload))
        t.start()
        got = recv_frame(b)
        t.join()
        assert got == payload
    finally:
        a.close(); b.close()


def test_closed_peer_raises():
    a, b = socket.socketpair()
    a.close()
    try:
        try:
            recv_frame(b)
            assert False, "expected ConnectionError"
        except ConnectionError:
            pass
    finally:
        b.close()


# ---- schema -------------------------------------------------------------

def test_roundtrip_state():
    msg = make_state("car-1", 7, x=1.0, y=2.0, yaw=0.5, speed=0.3)
    back = Message.from_bytes(msg.to_bytes())
    assert back.sender_id == "car-1"
    assert back.seq == 7
    assert back.body["x"] == 1.0
    assert back.schema_version == SCHEMA_VERSION


def test_nan_is_rejected():
    msg = make_state("car-1", 1, x=float("nan"), y=0.0, yaw=0.0)
    try:
        msg.to_bytes()
        assert False, "expected SchemaError for NaN"
    except SchemaError:
        pass


def test_numpy_scalars_serialize():
    """Sensor data arrives as numpy types; they must serialize, not crash."""
    try:
        import numpy as np
    except ImportError:
        return  # numpy optional for this test
    msg = make_state("car-1", 1, x=np.float32(1.5), y=np.float64(2.5),
                     yaw=np.float32(0.0))
    back = Message.from_bytes(msg.to_bytes())
    assert abs(back.body["x"] - 1.5) < 1e-6


def test_unknown_field_rejected():
    raw = b'{"msg_type":"heartbeat","sender_id":"x","seq":1,"bogus":1}'
    try:
        Message.from_bytes(raw)
        assert False, "expected SchemaError for unexpected field"
    except SchemaError:
        pass


def test_bad_json_rejected():
    try:
        Message.from_bytes(b"not json")
        assert False, "expected SchemaError"
    except SchemaError:
        pass


# ---- Sprint 1 runtime regressions (actual sockets, not MockBus) ----------

def test_schema_rejects_invalid_envelopes():
    import json
    base = json.loads(make_state("car-1", 1, 1, 2, 0).to_bytes())
    for key, value in [("msg_type", []), ("seq", True), ("schema_version", False),
                       ("sent_ts", True), ("sent_ts", 10**500), ("dst", []),
                       ("body", {"x": 1, "y": 2, "yaw": 0, "nested": {"bad": float("nan")}})]:
        raw = json.dumps({**base, key: value}).encode()
        try:
            Message.from_bytes(raw)
        except SchemaError:
            continue
        raise AssertionError(f"accepted invalid {key}")
    for key in ("schema_version", "sent_ts", "body"):
        missing = dict(base)
        del missing[key]
        try:
            Message.from_bytes(json.dumps(missing).encode())
        except SchemaError:
            continue
        raise AssertionError(f"accepted missing {key}")


def test_invalid_hello_and_optional_speed():
    for msg in (make_hello("car-1", 0, "127.0.0.1", 0),
                make_state("car-1", 1, 1, 2, 0, speed=float("inf"))):
        try:
            msg.to_bytes()
        except SchemaError:
            continue
        raise AssertionError("invalid message was serialized")


def test_registry_seed_and_defensive_copies():
    from pathlib import Path
    from registry import Registry, Entity
    reg = Registry.from_file(Path(__file__).with_name("registry_seed.example.json"))
    assert reg.live(10) == []
    ent = Entity("new", "127.0.0.1", 9100)
    reg.upsert(ent)
    ent.port = 1
    reg.get("new").port = 2
    reg.all()[-1].port = 3
    assert reg.address_of("new") == ("127.0.0.1", 9100)
    assert [e.entity_id for e in reg.live(10)] == ["new"]


def _wait_for(predicate, timeout=2):
    import time
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("timed out waiting for TCP handler")
        time.sleep(0.005)


def test_tcp_fanout_and_ip_filter():
    from contextlib import ExitStack
    from node import Node
    from registry import Registry, Entity
    from schema import make_heartbeat
    reg = Registry()
    seen = {"a": [], "b": [], "c": []}
    with ExitStack() as stack:
        nodes = []
        for cid, ip in [("a", "192.168.2.11"), ("b", "192.168.2.12"), ("c", "192.168.2.13")]:
            node = stack.enter_context(Node(cid, "127.0.0.1", registry=reg, advertised_host=ip,
                                            handler=lambda msg, peer, cid=cid: seen[cid].append(msg.seq)))
            reg.upsert(Entity(cid, "127.0.0.1", node.actual_port))
            nodes.append(node)
        a, b, c = nodes
        msg = make_heartbeat("a", 1)
        msg.dst = "192.168.2.12"
        assert a.broadcast(msg) == {"b": True, "c": True}
        _wait_for(lambda: seen["b"] == [1])
        # C should ignore the targeted message but receive the broadcast.
        msg = make_heartbeat("a", 2)
        msg.dst = "BROADCAST"
        assert all(a.broadcast(msg).values())
        _wait_for(lambda: 2 in seen["b"] and 2 in seen["c"])
    assert seen == {"a": [], "b": [1, 2], "c": [2]}


def test_node_survives_bad_schema_and_shuts_down_idle_peer():
    import time
    import json
    from node import Node
    from schema import make_heartbeat
    received = []
    n = Node("n", "127.0.0.1", handler=lambda m, a: received.append(m.seq))
    n.start()
    sock = socket.create_connection(("127.0.0.1", n.actual_port), timeout=2)
    try:
        bad = json.loads(make_heartbeat("x", 1).to_bytes())
        bad["msg_type"] = []
        send_frame(sock, json.dumps(bad).encode())
        send_frame(sock, make_heartbeat("x", 2).to_bytes())
        _wait_for(lambda: received == [2])
        begin = time.monotonic()
        n.stop()
        assert time.monotonic() - begin < 2
        assert not n._connections
        n.start()
        assert n.send_to("127.0.0.1", n.actual_port, make_heartbeat("x", 3))
        _wait_for(lambda: received == [2, 3])
    finally:
        sock.close()
        n.stop()


def test_sync_hello_heartbeat_and_pose_freshness():
    import time
    from registry import Registry
    from schema import make_heartbeat
    from sync_channel import SyncChannel
    reg = Registry()
    sync = SyncChannel(None, stale_timeout_s=0.03, registry=reg)
    peer = ("127.0.0.1", 54321)
    sync.handle(make_hello("a", 0, "192.168.1.1", 9101), peer)
    assert reg.address_of("a") == ("127.0.0.1", 9101)
    sync.handle(make_state("a", 1, 1, 2, 0), peer)
    time.sleep(0.05)
    sync.handle(make_heartbeat("a", 2), peer)
    assert sync.status("a")["connected"] and sync.status("a")["stale"]
    assert sync.sweep_stale() == ["a"]
    sync.handle(make_state("a", 1, 99, 99, 0), peer)
    assert sync.latest_state("a")["x"] == 1
    sync.handle(make_state("a", 3, 3, 2, 0), peer)
    assert not sync.status("a")["stale"]


def test_sync_callback_failure_preserves_previous_state_and_allows_retry():
    from sync_channel import SyncChannel
    fail = [False]
    applied = []
    def apply(sid, state):
        if fail[0]:
            raise ConnectionError("twin unavailable")
        applied.append(state["x"])
    sync = SyncChannel(None, apply_to_twin=apply)
    peer = ("127.0.0.1", 1)
    sync.handle(make_state("a", 1, 1, 0, 0), peer)
    fail[0] = True
    sync.handle(make_state("a", 2, 2, 0, 0), peer)
    assert sync.latest_state("a")["x"] == 1
    assert sync.status("a")["last_seq"] == 1
    fail[0] = False
    sync.handle(make_state("a", 0, 0, 0, 0), peer)
    sync.handle(make_state("a", 2, 2, 0, 0), peer)
    assert applied == [1, 2]


def test_sync_concurrent_updates_do_not_regress_twin():
    from sync_channel import SyncChannel
    entered = threading.Event()
    release = threading.Event()
    applied = []
    def apply(sid, state):
        if state["x"] == 1:
            entered.set()
            assert release.wait(2)
        applied.append(state["x"])
    sync = SyncChannel(None, apply_to_twin=apply)
    peer = ("127.0.0.1", 1)
    old = threading.Thread(target=sync.handle, args=(make_state("a", 1, 1, 0, 0), peer))
    new = threading.Thread(target=sync.handle, args=(make_state("a", 2, 2, 0, 0), peer))
    old.start()
    try:
        assert entered.wait(1)
        new.start()
        new.join(0.05)
        assert new.is_alive(), "newer callback must wait for older callback"
    finally:
        release.set()
        old.join(2)
        if new.ident is not None:
            new.join(2)
    assert applied == [1, 2]
    assert sync.latest_state("a")["x"] == 2


def test_log_flushes_snapshots_and_schema_version():
    import json
    import tempfile
    from pathlib import Path
    from sync_channel import MessageLog
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "capture.jsonl"
        msg = make_state("a", 1, 1, 0, 0)
        with MessageLog(path) as log:
            log.record("tx", msg, ("127.0.0.1", 1))
            msg.body["x"] = 2
            log.record("rx", msg, ("127.0.0.1", 2))
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        assert [r["body"]["x"] for r in rows] == [1, 2]
        assert [r["dir"] for r in rows] == ["tx", "rx"]
        assert all(r["schema_version"] == 0 for r in rows)


def test_node_reports_failed_peer_without_aborting_broadcast():
    from node import Node
    from registry import Registry, Entity
    from schema import make_heartbeat
    registry = Registry()
    received = []
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))  # reserved, but not listening
        registry.upsert(Entity("offline", "127.0.0.1", reserved.getsockname()[1]), seen=False)
        with Node("online", "127.0.0.1", handler=lambda m, a: received.append(m.seq)) as online:
            registry.upsert(Entity("online", "127.0.0.1", online.actual_port))
            sender = Node("sender", registry=registry)
            assert sender.broadcast(make_heartbeat("sender", 1), timeout=0.5) == {"offline": False, "online": True}
            _wait_for(lambda: received == [1])


if __name__ == "__main__":
    # Minimal runner so this works without pytest installed.
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for t in tests:
        t()
        print(f"PASS {t.__name__}")
        passed += 1
    print(f"\n{passed}/{len(tests)} tests passed")
