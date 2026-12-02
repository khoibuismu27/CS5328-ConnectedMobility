"""Sprint 1 TCP endpoint: framed JSON, registry fan-out and destination filtering.

TCP has no network broadcast primitive: broadcast() sends one frame to each
registered peer (except self). A destination is a logical entity ID or IPv4
address; absent dst and BROADCAST are accepted by all peers. This is routing,
not authentication. Run on the trusted lab network, not the public internet.
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Callable

from registry import Registry
from schema import Message, SchemaError
from wire import send_frame, recv_frame, ProtocolError

Handler = Callable[[Message, tuple[str, int]], None]
MessageRecorder = Callable[[str, Message, tuple[str, int]], None]


class Node:
    def __init__(self, node_id: str, bind_host: str = "0.0.0.0",
                 bind_port: int = 0, handler: Handler | None = None,
                 on_log: Callable[[str], None] | None = None, *,
                 advertised_host: str | None = None,
                 registry: Registry | None = None,
                 on_message: MessageRecorder | None = None,
                 read_timeout: float = 3.0, max_connections: int = 32,
                 frame_handler: Callable[[bytes, tuple[str, int]], bytes | None] | None = None) -> None:
        if read_timeout <= 0 or max_connections < 1:
            raise ValueError("read_timeout and max_connections must be positive")
        self.node_id = node_id
        self.bind_host = bind_host
        self.bind_port = bind_port
        self.advertised_host = advertised_host
        self.registry = registry
        self._handler = handler or (lambda msg, addr: None)
        self._log = on_log or (lambda line: None)
        self._record = on_message or (lambda direction, msg, peer: None)
        self._frame_handler = frame_handler
        self._read_timeout = read_timeout
        self._max_connections = max_connections
        self._listen_sock: socket.socket | None = None
        self._listen_thread: threading.Thread | None = None
        self._connections: dict[socket.socket, threading.Thread] = {}
        self._conn_lock = threading.Lock()
        self._stop = threading.Event()
        self.actual_port: int | None = None

    def start(self) -> None:
        """Start the endpoint. Call lifecycle methods from the owning thread."""
        if self._listen_sock is not None or self._listen_thread is not None:
            raise RuntimeError("node already started or not fully stopped")
        with self._conn_lock:
            if self._connections:
                raise RuntimeError("previous handlers are still running")
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.bind_host, self.bind_port))
            sock.listen(16)
            sock.settimeout(0.2)  # accept wakes periodically even on platforms where close does not interrupt it
        except BaseException:
            sock.close()
            raise
        self._stop.clear()
        self.actual_port = sock.getsockname()[1]
        self._listen_sock = sock
        self._listen_thread = threading.Thread(target=self._accept_loop, args=(sock,),
                                               name=f"{self.node_id}-accept", daemon=True)
        self._listen_thread.start()
        self._log(f"[{self.node_id}] listening on {self.bind_host}:{self.actual_port}")

    def stop(self) -> None:
        self._stop.set()
        if self._listen_sock is not None:
            self._listen_sock.close()
            self._listen_sock = None
        deadline = time.monotonic() + 3.0
        if self._listen_thread is not None:
            self._listen_thread.join(max(0, deadline - time.monotonic()))
            if self._listen_thread.is_alive():
                raise RuntimeError("listener did not stop")
            self._listen_thread = None
        with self._conn_lock:
            connections = list(self._connections.items())
        for conn, _ in connections:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()
        for _, thread in connections:
            if thread is not threading.current_thread():
                thread.join(max(0, deadline - time.monotonic()))
        if any(t.is_alive() and t is not threading.current_thread() for _, t in connections):
            raise RuntimeError("one or more handlers did not stop; check blocked callbacks")
        self.actual_port = None
        self._log(f"[{self.node_id}] stopped")

    def __enter__(self) -> Node:
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def _accept_loop(self, listener: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                conn, addr = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.settimeout(self._read_timeout)
            with self._conn_lock:
                if self._stop.is_set() or len(self._connections) >= self._max_connections:
                    conn.close()
                    continue
                thread = threading.Thread(target=self._serve_conn, args=(conn, addr),
                                          name=f"{self.node_id}-conn", daemon=True)
                self._connections[conn] = thread
                thread.start()

    def _accepts(self, msg: Message) -> bool:
        if msg.dst in (None, "BROADCAST", self.node_id):
            return True
        # Explicit local IP, not 0.0.0.0 or the ephemeral source port.
        local = self.advertised_host or self.bind_host
        if self.registry is not None:
            ent = self.registry.get(self.node_id)
            if ent is not None and self.advertised_host is None:
                local = ent.host
        return local != "0.0.0.0" and msg.dst == local

    def _serve_conn(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        try:
            with conn:
                while not self._stop.is_set():
                    try:
                        raw = recv_frame(conn)
                    except ConnectionError:
                        break
                    except (ProtocolError, OSError) as exc:
                        if not self._stop.is_set():
                            self._log(f"[{self.node_id}] frame/connection error from {addr}: {exc}")
                        break
                    if self._frame_handler is not None:
                        try:
                            reply = self._frame_handler(raw, addr)
                            if reply is not None:
                                send_frame(conn, reply)
                        except Exception as exc:
                            self._log(f"[{self.node_id}] request failed: {exc}")
                        break  # one RPC per connection; None deliberately sends no ACK
                    try:
                        msg = Message.from_bytes(raw)
                    except SchemaError as exc:
                        self._log(f"[{self.node_id}] dropped bad message from {addr}: {exc}")
                        continue
                    try:
                        self._record("rx", msg, addr)
                        if self._accepts(msg):
                            self._handler(msg, addr)
                        else:
                            self._log(f"[{self.node_id}] filtered destination {msg.dst!r}")
                    except Exception as exc:
                        self._log(f"[{self.node_id}] handler/record error on {msg.msg_type} from {msg.sender_id}: {exc}")
        finally:
            with self._conn_lock:
                self._connections.pop(conn, None)

    def send_to(self, host: str, port: int, msg: Message, timeout: float = 3.0) -> bool:
        """True means frame sent to socket, NOT remote acceptance or ACK."""
        try:
            payload = msg.to_bytes()
            with socket.create_connection((host, port), timeout=timeout) as sock:
                send_frame(sock, payload)
        except (OSError, ProtocolError, SchemaError) as exc:
            self._log(f"[{self.node_id}] send to {host}:{port} failed: {exc}")
            return False
        try:
            self._record("tx", msg, (host, port))
        except Exception as exc:
            self._log(f"[{self.node_id}] sent but recording failed: {exc}")
        return True

    def broadcast(self, msg: Message, timeout: float = 3.0) -> dict[str, bool]:
        """Fan out to registered peers; each receiver applies its destination filter."""
        if self.registry is None:
            raise RuntimeError("broadcast requires a registry")
        return {ent.entity_id: self.send_to(ent.host, ent.port, msg, timeout)
                for ent in self.registry.all() if ent.entity_id != self.node_id}
