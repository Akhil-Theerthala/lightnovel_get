from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TypedDict

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000002000001e221bc330000000049454e44ae426082"
)
JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300100b0c0e0c0a10"
    "0e0d0e1211101318281a181616183123251d283a333d3c3933383740485c4e40"
    "4457453738506d51575f626768673e4d71797064785c656763ffc0000b080001"
    "000101011100ffc40014000100000000000000000000000000000006ffc40014"
    "100100000000000000000000000000000000ffda0008010100003f0048ffd9"
)


@dataclass(frozen=True)
class Reply:
    status: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)
    repeated_headers: tuple[tuple[str, str], ...] = ()


class LogLine(TypedDict):
    n: int
    path: str
    status: int
    t: float


class FixtureServer:
    def __init__(
        self,
        respond: Callable[[str], Reply],
        *,
        port: int = 0,
        latency: float = 0.0,
        log: Path | None = None,
    ) -> None:
        self.paths: list[str] = []
        self.user_agents: list[str] = []
        self.authorizations: list[str | None] = []
        self._lock = threading.Lock()
        self._started = time.monotonic()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                arrived = time.monotonic() - server._started
                time.sleep(latency)
                with server._lock:
                    reply = respond(self.path)
                    user_agent = self.headers.get("User-Agent", "")
                    server.authorizations.append(self.headers.get("Authorization"))
                    server._record(self.path, user_agent, reply, arrived)
                self.send_response(reply.status)
                for name, value in (*reply.headers.items(), *reply.repeated_headers):
                    self.send_header(name, value)
                if "Content-Length" not in reply.headers:
                    self.send_header("Content-Length", str(len(reply.body)))
                self.end_headers()
                self.wfile.write(reply.body)

            def log_message(self, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._log = log.open("w", encoding="utf-8") if log is not None else None

    def _record(self, path: str, user_agent: str, reply: Reply, arrived: float) -> None:
        self.paths.append(path)
        self.user_agents.append(user_agent)
        if self._log is not None:
            line = LogLine(
                n=len(self.paths), path=path, status=reply.status, t=round(arrived, 6)
            )
            self._log.write(json.dumps(line) + "\n")
            self._log.flush()

    def serve_forever(self) -> None:
        self._server.serve_forever(poll_interval=0.01)

    def start(self) -> FixtureServer:
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._log is not None:
            self._log.close()
