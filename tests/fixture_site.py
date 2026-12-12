"""A local Novelfull site with invented pages, a request log and planned faults."""

from __future__ import annotations

import argparse
import contextlib
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from novelfull_pages import (
    DUST_COVER_PATH,
    DUST_URL,
    NOVEL_URL,
    chapter_links,
    chapter_page,
    chapter_path,
    chapter_title,
    dust_site,
    search_page,
    site,
)
from support import PNG, FixtureServer, Reply

COVER_PATH = "/uploads/thumbs/lantern-archivist.jpg"
COVER_PATHS = frozenset({COVER_PATH, DUST_COVER_PATH})
NOVEL_PATHS = frozenset({urlsplit(NOVEL_URL).path, urlsplit(DUST_URL).path})
LOGIN_PATH = "/auth/login"
HTML = {"Content-Type": "text/html; charset=utf-8"}
CHALLENGE = Reply(
    status=403,
    body=b"<!DOCTYPE html><title>Just a moment...</title>",
    headers={**HTML, "cf-mitigated": "challenge"},
)
CHALLENGE_PAGE = Reply(status=503, body=CHALLENGE.body, headers=HTML)
LOGIN_WALL = Reply(status=302, headers={"Location": LOGIN_PATH})
LOGIN_PAGE = b"<!DOCTYPE html><title>Log in</title><form>Log in</form>"


def _empty_chapter() -> bytes:
    soup = BeautifulSoup(chapter_page([]), "lxml")
    soup.select_one("#chapter-content").clear()
    return str(soup).encode()


EMPTY_CHAPTER = _empty_chapter()


@dataclass(frozen=True)
class Failure:
    status: int
    times: int | None


@dataclass(frozen=True)
class Faults:
    fail: dict[int, Failure]
    challenge: int | None
    retry_after: dict[int, int]
    empty: frozenset[int]
    no_cover: bool
    bad_title: int | None
    challenge_page: int | None
    login_wall: int | None
    robots: bytes | None
    robots_status: int | None
    challenge_novel: bool


class FixtureSite:
    def __init__(
        self, chapters: int, faults: Faults, insert_before: Sequence[int] = ()
    ) -> None:
        self._pages = {
            _path(url): _with_bad_title(html, faults.bad_title).encode()
            for url, html in {**site(chapters, insert_before), **dust_site()}.items()
        }
        links = chapter_links(chapters, insert_before)
        self._lantern_latest = links[-1][1] if links else ""
        self._numbers = {
            chapter_path(number): number for number in range(1, chapters + 1)
        }
        self._faults = faults
        self._pages[LOGIN_PATH] = LOGIN_PAGE
        if faults.robots is not None:
            self._pages["/robots.txt"] = faults.robots
        self._requests: Counter[int] = Counter()
        self._blocked: Reply | None = None

    def respond(self, path: str) -> Reply:
        number = self._numbers.get(path)
        if number is not None:
            self._requests[number] += 1
            if number == self._faults.challenge:
                self._blocked = CHALLENGE
            if number == self._faults.challenge_page:
                self._blocked = CHALLENGE_PAGE
        if self._blocked is not None:
            return self._blocked
        route, _, query = path.partition("?")
        if self._faults.challenge_novel and route in NOVEL_PATHS:
            return CHALLENGE
        if path == "/robots.txt" and self._faults.robots_status is not None:
            return Reply(status=self._faults.robots_status)
        if number is not None and (fault := self._chapter_fault(number)):
            return fault
        if path in COVER_PATHS and not self._faults.no_cover:
            return Reply(body=PNG, headers={"Content-Type": "image/png"})
        if route == "/search":
            keyword = parse_qs(query).get("keyword", [""])[0]
            page = search_page(keyword, self._lantern_latest)
            return Reply(
                body=_with_bad_title(page, self._faults.bad_title).encode(),
                headers=HTML,
            )
        if path in self._pages:
            return Reply(body=self._pages[path], headers=HTML)
        return Reply(status=404)

    def _chapter_fault(self, number: int) -> Reply | None:
        if number == self._faults.login_wall:
            return LOGIN_WALL
        count = self._requests[number]
        failure = self._faults.fail.get(number)
        if failure is not None and (failure.times is None or count <= failure.times):
            return Reply(status=failure.status)
        if number in self._faults.retry_after and count == 1:
            return Reply(
                status=429,
                headers={"Retry-After": str(self._faults.retry_after[number])},
            )
        if number in self._faults.empty:
            return Reply(body=EMPTY_CHAPTER, headers=HTML)
        return None


def _with_bad_title(html: str, position: int | None) -> str:
    if position is None:
        return html
    title = chapter_title(position)
    return html.replace(title, title.replace(" ", "\x01 ", 1))


def _path(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.path}?{parts.query}" if parts.query else parts.path


def _failure(text: str) -> tuple[int, Failure]:
    numbers = _integers(text, "POSITION:STATUS[:TIMES]", (2, 3))
    times = numbers[2] if len(numbers) == 3 else None
    return numbers[0], Failure(numbers[1], times)


def _retry_after(text: str) -> tuple[int, int]:
    position, seconds = _integers(text, "POSITION:SECONDS", (2,))
    return position, seconds


def _integers(text: str, form: str, sizes: tuple[int, ...]) -> list[int]:
    try:
        numbers = [int(part) for part in text.split(":")]
    except ValueError:
        numbers = []
    if len(numbers) not in sizes:
        raise argparse.ArgumentTypeError(f"'{text}' is not {form}")
    return numbers


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--chapters", type=int, default=120)
    parser.add_argument("--log", type=Path, help="write one JSON line for each request")
    parser.add_argument(
        "--latency",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="wait before each answer",
    )
    parser.add_argument(
        "--fail",
        type=_failure,
        action="append",
        default=[],
        metavar="POSITION:STATUS[:TIMES]",
        help="answer the chapter with STATUS, TIMES times or each time",
    )
    parser.add_argument(
        "--challenge",
        type=int,
        metavar="POSITION",
        help="answer the chapter and each later request with a bot check",
    )
    parser.add_argument(
        "--retry-after",
        type=_retry_after,
        action="append",
        default=[],
        metavar="POSITION:SECONDS",
        help="answer the first request for the chapter with 429 and Retry-After",
    )
    parser.add_argument(
        "--empty",
        type=int,
        action="append",
        default=[],
        metavar="POSITION",
        help="serve the chapter with an empty content element",
    )
    parser.add_argument(
        "--no-cover", action="store_true", help="answer 404 for the cover image"
    )
    parser.add_argument(
        "--bad-title",
        type=int,
        metavar="POSITION",
        help="put the control character U+0001 into the title of the chapter",
    )
    parser.add_argument(
        "--challenge-page",
        type=int,
        metavar="POSITION",
        help="answer the chapter and each later request with 503 and a challenge page",
    )
    parser.add_argument(
        "--login-wall",
        type=int,
        metavar="POSITION",
        help=f"answer the chapter with a redirect to {LOGIN_PATH}",
    )
    parser.add_argument(
        "--robots", type=Path, metavar="FILE", help="serve FILE as /robots.txt"
    )
    parser.add_argument(
        "--robots-status",
        type=int,
        metavar="STATUS",
        help="answer /robots.txt with STATUS",
    )
    parser.add_argument(
        "--challenge-novel",
        action="store_true",
        help="answer the page of each novel and each list page of it with a bot check",
    )
    parser.add_argument(
        "--insert-before",
        type=int,
        action="append",
        default=[],
        metavar="POSITION",
        help="put a new chapter before the chapter at POSITION of the list with no insert",
    )
    return parser


def build(argv: Sequence[str]) -> FixtureServer:
    parser = _parser()
    args = parser.parse_args(argv)
    if any(not 1 <= position <= args.chapters + 1 for position in args.insert_before):
        parser.error(f"--insert-before: a POSITION is not in 1-{args.chapters + 1}")
    faults = Faults(
        fail=dict(args.fail),
        challenge=args.challenge,
        retry_after=dict(args.retry_after),
        empty=frozenset(args.empty),
        no_cover=args.no_cover,
        bad_title=args.bad_title,
        challenge_page=args.challenge_page,
        login_wall=args.login_wall,
        robots=args.robots.read_bytes() if args.robots is not None else None,
        robots_status=args.robots_status,
        challenge_novel=args.challenge_novel,
    )
    novel_site = FixtureSite(args.chapters, faults, args.insert_before)
    return FixtureServer(
        novel_site.respond, port=args.port, latency=args.latency, log=args.log
    )


def main(argv: Sequence[str]) -> None:
    server = build(argv)
    print(f"listening on {server.url}", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()


if __name__ == "__main__":
    main(sys.argv[1:])
