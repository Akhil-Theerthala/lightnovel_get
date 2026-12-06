from __future__ import annotations

import socket
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from support import FixtureServer, Reply

NOT_FOUND = Reply(status=404)


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "home"
    monkeypatch.setenv("LIGHTNOVEL_GET_HOME", str(folder))
    return folder


@pytest.fixture
def serve() -> Iterator[Callable[..., FixtureServer]]:
    """Start a 127.0.0.1 server that answers with the given replies in order.

    A request for /robots.txt gets the robots reply and takes no reply from the queue.
    """
    servers: list[FixtureServer] = []

    def start(*replies: Reply, robots: Reply = NOT_FOUND) -> FixtureServer:
        queue = list(replies)

        def respond(path: str) -> Reply:
            if path == "/robots.txt":
                return robots
            return queue.pop(0) if queue else Reply(status=599)

        server = FixtureServer(respond).start()
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.close()


@pytest.fixture
def closed_port_url() -> str:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"
