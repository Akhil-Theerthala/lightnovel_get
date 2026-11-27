from __future__ import annotations

import socket
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from support import LocalServer, Reply


@pytest.fixture
def serve() -> Iterator[Callable[..., LocalServer]]:
    """Start a 127.0.0.1 server that answers with the given replies in order."""
    servers: list[ThreadingHTTPServer] = []

    def start(*replies: Reply) -> LocalServer:
        queue = list(replies)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                local.paths.append(self.path)
                local.user_agents.append(self.headers.get("User-Agent", ""))
                reply = queue.pop(0) if queue else Reply(status=599)
                self.send_response(reply.status)
                for name, value in reply.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(reply.body)))
                self.end_headers()
                self.wfile.write(reply.body)

            def log_message(self, *args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        servers.append(server)
        local = LocalServer(url=f"http://127.0.0.1:{server.server_address[1]}")
        threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()
        return local

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def closed_port_url() -> str:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"
