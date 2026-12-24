"""What bounds the store: a gDown that stalls, and the notes kept in memory."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from bolt_server import BoltServer
from conftest import FakeCharm, client
from fastapi.testclient import TestClient
from gluonify import GluonifyServices

from gluonify_source.main import build

STORE = "gluonify_source.notes.store."
SHORT = 0.5  # the bound given to the application, in seconds
MARGIN = 20.0  # what the test waits: far above SHORT (a slow machine), below the driver's own 60 s and gDown's 300 s hint
W = "source:write"


@pytest.fixture
def servers() -> Iterator[list[BoltServer]]:
    opened: list[BoltServer] = []
    yield opened
    for s in opened:
        s.close()


@pytest.fixture
def app(servers: list[BoltServer]) -> Iterator[Callable[..., TestClient]]:
    """The application with its real driver (nothing faked), in front of a ``BoltServer``."""
    clients: list[TestClient] = []

    def start(server: BoltServer, scheme: str = "bolt") -> TestClient:
        servers.append(server)
        env = {
            "SOURCE_DEV": "1",
            "SOURCE_STORE": "gdown",
            "GLUONIFY_GDOWN_BOLT_URL": f"{scheme}://{server.address}",
            "GLUONIFY_GDOWN_DATABASE": "d",
            "GLUONIFY_GDOWN_USER": "u",
            "GLUONIFY_GDOWN_PASSWORD": "made-up",
        }
        clients.append(TestClient(build(GluonifyServices(env)), raise_server_exceptions=False))
        return clients[-1]

    yield start
    for c in clients:
        c.app.state.notes.driver.close()  # type: ignore[attr-defined]


def within_the_margin(call: Callable[[], Any]) -> Any:
    """The result of ``call``, which must end by itself: its thread is not left blocked."""
    results: list[Any] = []
    t = threading.Thread(target=lambda: results.append(call()), daemon=True)
    t.start()
    t.join(MARGIN)
    assert not t.is_alive(), f"the call still holds its thread after {MARGIN} s"
    return results[0]


@pytest.mark.parametrize("scheme", ["bolt", "bolt+s"])
def test_a_request_gives_up_on_a_gdown_that_never_answers_the_handshake(
    app: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, scheme: str
) -> None:
    monkeypatch.setattr(STORE + "QUERY_TIMEOUT", SHORT, raising=False)
    server = BoltServer()
    api = app(server, scheme)
    assert within_the_margin(lambda: api.get("/api/notes")).status_code == 500
    assert server.reached.is_set()
    assert server.abandoned.wait(MARGIN)  # the connection is closed, not left behind


def test_a_request_gives_up_on_a_gdown_that_stalls_after_the_sign_in(
    app: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(STORE + "QUERY_TIMEOUT", SHORT, raising=False)
    server = BoltServer(signs_in=True)
    api = app(server)
    assert within_the_margin(lambda: api.post("/api/notes", json={"title": "t"})).status_code == 500
    assert server.abandoned.wait(MARGIN)


@pytest.mark.parametrize("signs_in", [False, True])
def test_the_readiness_probe_has_its_own_bound(
    app: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, signs_in: bool
) -> None:
    monkeypatch.setattr(STORE + "READY_TIMEOUT", SHORT, raising=False)
    monkeypatch.setattr(STORE + "QUERY_TIMEOUT", 10 * MARGIN, raising=False)
    api = app(BoltServer(signs_in=signs_in))
    r = within_the_margin(lambda: api.get("/health/ready"))
    assert r.status_code == 503
    assert r.json()["checks"] == [{"name": "notes storage", "status": "DOWN", "data": {"store": "gdown"}}]
    assert "gDown is not ready: TimeoutError" in caplog.text


def test_opening_a_connection_has_its_own_bound(
    app: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    short = {"connection_timeout": SHORT, "connection_acquisition_timeout": SHORT, "max_transaction_retry_time": 0.0}
    monkeypatch.setattr("gluonify_source.notes.gdown.BOUNDS", short, raising=False)
    monkeypatch.setattr(STORE + "READY_TIMEOUT", 10 * MARGIN, raising=False)
    api = app(BoltServer())
    assert within_the_margin(lambda: api.get("/health/ready")).status_code == 503
    # the driver's own error, not the bound of the call; which one depends on where the time ran out
    assert re.search("gDown is not ready: (ServiceUnavailable|ConnectionAcquisitionTimeoutError)", caplog.text)


def test_closing_the_driver_ends_a_call_in_flight(
    app: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(STORE + "READY_TIMEOUT", 10 * MARGIN)
    server = BoltServer(signs_in=True)
    api = app(server)
    driver = api.app.state.notes.driver  # type: ignore[attr-defined]

    def close_during_the_call() -> None:
        server.queried.wait(MARGIN)
        driver.close()

    threading.Thread(target=close_during_the_call, daemon=True).start()
    assert within_the_margin(lambda: api.get("/health/ready")).status_code == 503
    assert within_the_margin(lambda: api.get("/health/ready")).status_code == 503  # a call after the close fails at once
    assert caplog.text.count("gDown is not ready: ServiceUnavailable") == 2


def test_no_thread_starts_before_the_first_call(app: Callable[..., TestClient]) -> None:
    before = set(threading.enumerate())
    server = BoltServer()
    app(server)
    assert [t for t in set(threading.enumerate()) - before if t.name == "gdown"] == []  # a process forked now can call gDown


def test_the_store_is_ready_again_once_gdown_answers(app: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(STORE + "QUERY_TIMEOUT", SHORT, raising=False)
    monkeypatch.setattr(STORE + "READY_TIMEOUT", 10 * MARGIN, raising=False)
    server = BoltServer(signs_in=True)
    api = app(server)
    assert within_the_margin(lambda: api.get("/api/notes")).status_code == 500
    server.answers = True
    assert within_the_margin(lambda: api.get("/health/ready")).status_code == 200


def test_notes_in_memory_are_bounded_per_person_and_in_total(charm: FakeCharm, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(STORE + "MAX_NOTES_PER_PERSON", 2, raising=False)
    monkeypatch.setattr(STORE + "MAX_NOTES", 3, raising=False)
    api = client({"SOURCE_STORE": "memory"}, charm)

    def create(person: str) -> Any:
        return api.post("/api/notes", json={"title": person}, headers={"Authorization": f"Bearer {charm.token(W, sub=person)}"})

    first = create("ada")
    assert [first.status_code, create("ada").status_code] == [201, 201]
    refused = create("ada")
    assert refused.status_code == 409
    assert refused.json() == {"error": "too many notes in memory: 2 per person at most, delete one first"}
    assert create("bob").status_code == 201  # another person, until the total
    refused = create("bob")
    assert refused.status_code == 409
    assert refused.json() == {"error": "too many notes in memory: 3 in total at most, delete one first"}
    listed = api.get("/api/notes", headers=charm.bearer("source:read")).json()
    assert sorted(n["author"] for n in listed) == ["ada", "ada", "bob"]  # nothing was evicted
    assert api.delete("/api/notes/" + first.json()["id"], headers=charm.bearer(W)).status_code == 204
    assert create("ada").status_code == 201  # a deletion makes room
