"""A gDown that stalls: a local TCP server speaking just enough Bolt 4.4 to go silent where a test wants it to."""

from __future__ import annotations

import contextlib
import socket
import threading

HELLO, PULL = 0x01, 0x3F
NO_ANSWER_EXPECTED = 0x02  # GOODBYE
BOLT_4_4 = b"\x00\x00\x04\x04"


def _text(s: str) -> bytes:
    return bytes([0x80 + len(s)]) + s.encode() if len(s) < 16 else b"\xd0" + bytes([len(s)]) + s.encode()


def _chunk(message: bytes) -> bytes:
    return len(message).to_bytes(2) + message + b"\x00\x00"


# the hint gDown really sends: 300 s, far above every bound of the application
SIGNED_IN = _chunk(
    b"\xb1\x70\xa3"
    + (_text("server") + _text("Neo4j/5.0.0"))
    + (_text("connection_id") + _text("bolt-1"))
    + (_text("hints") + b"\xa1" + _text("connection.recv_timeout_seconds") + b"\xc9\x01\x2c")
)
SUCCESS = _chunk(b"\xb1\x70\xa1" + _text("fields") + b"\x91" + _text("ok"))
RECORD = _chunk(b"\xb1\x71\x91\x01")


class BoltServer:
    """``signs_in``: completes the handshake and the sign-in; ``answers``: also answers the queries (one record, ``ok`` = 1).

    ``queried`` is set when a query arrives and stays without an answer, ``abandoned`` when a client closes its connection.
    """

    def __init__(self, *, signs_in: bool = False, answers: bool = False) -> None:
        self.signs_in, self.answers = signs_in, answers
        self.reached = threading.Event()
        self.queried = threading.Event()
        self.abandoned = threading.Event()
        self._connections: list[socket.socket] = []
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.address = f"127.0.0.1:{self._listener.getsockname()[1]}"
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        for s in [self._listener, *self._connections]:
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)
            s.close()

    def _accept(self) -> None:
        with contextlib.suppress(OSError):  # the listener was closed: the test is over
            while True:
                connection, _ = self._listener.accept()
                self._connections.append(connection)
                threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection: socket.socket) -> None:
        self.reached.set()
        with contextlib.suppress(OSError), connection.makefile("rb") as received:
            if self.signs_in:
                received.read(20)  # the magic number and four proposed versions
                connection.sendall(BOLT_4_4)
                self._messages(connection, received)
            while received.read(1):
                pass  # silent: reads and never answers
        self.abandoned.set()

    def _messages(self, connection: socket.socket, received: object) -> None:
        while size := int.from_bytes(received.read(2)):  # type: ignore[attr-defined]
            tag = received.read(size)[1]  # type: ignore[attr-defined]
            received.read(2)  # type: ignore[attr-defined]
            if tag == HELLO:
                connection.sendall(SIGNED_IN)
            elif not self.answers:
                self.queried.set()
                return
            elif tag == PULL:
                connection.sendall(RECORD + SUCCESS)
            elif tag != NO_ANSWER_EXPECTED:
                connection.sendall(SUCCESS)
