from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests

from lightnovel_get import __version__

AGENT = "lightnovel-get"
MIN_DELAY = 0.5

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_CHALLENGE_MARKERS = ("<title>just a moment...</title>", "/cdn-cgi/challenge-platform/")
_LOGIN_PART = re.compile(r"(?!authors?(?![a-z]))(?:login|auth)", re.IGNORECASE)
_FRACTION = re.compile(r"\s*(\d*\.\d+|\d+\.)\s*")
_MAX_REDIRECTS = 5
_TOO_MANY_REDIRECTS = f"the site sent more than {_MAX_REDIRECTS} redirects"
_UNREADABLE_LOCATION = "the site sent a redirect with a Location that is not an address"
_LOST = (
    requests.Timeout,
    requests.ConnectionError,
    requests.exceptions.ChunkedEncodingError,
)


class FetchError(Exception):
    def __init__(self, url: str, reason: str) -> None:
        super().__init__(f"{url}: {reason}")
        self.url = url
        self.reason = reason


class NotFoundError(FetchError):
    pass


class BlockedError(FetchError):
    pass


class BotCheckError(BlockedError):
    pass


class LoginWallError(BlockedError):
    pass


class RobotsError(BlockedError):
    pass


@dataclass(frozen=True)
class Retry:
    wait: float | None


@dataclass(frozen=True)
class Waiting:
    url: str
    seconds: float
    reason: str


def classify(
    status: int, headers: Mapping[str, str], requested: str, final: str, head: str
) -> FetchError | Retry | None:
    if headers.get("cf-mitigated", "").lower() == "challenge" or (
        status in (403, 503) and _is_challenge(head)
    ):
        return BotCheckError(requested, f"HTTP {status}, a bot check")
    if _login_parts(final) - _login_parts(requested):
        return LoginWallError(requested, f"the site sent the request to {final}")
    if status in (429, 503):
        return Retry(_retry_wait(headers))
    if status >= 500:
        return Retry(None)
    if status == 404:
        return NotFoundError(requested, "HTTP 404, the page does not exist")
    if status >= 400:
        return FetchError(requested, f"HTTP {status}")
    return None


def parse_retry_after(value: str | None, now: datetime) -> float | None:
    seconds = _seconds(value)
    if seconds is not None or value is None:
        return seconds
    then = _http_date(value)
    if then is None:
        return None
    return max(0.0, (then - _utc(now)).total_seconds())


def _login_parts(url: str) -> set[str]:
    parts = urlsplit(url).path.split("/")
    return {part.lower() for part in parts if _LOGIN_PART.match(part)}


def _is_challenge(head: str) -> bool:
    start = head.lower()
    return any(marker in start for marker in _CHALLENGE_MARKERS)


def _retry_wait(headers: Mapping[str, str]) -> float | None:
    value = headers.get("Retry-After")
    sent = _http_date(headers.get("Date", ""))
    return _seconds(value) if sent is None else parse_retry_after(value, sent)


def _seconds(value: str | None) -> float | None:
    text = (value or "").strip()
    return float(text) if text.isascii() and text.isdigit() else None


def _http_date(value: str) -> datetime | None:
    try:
        return _utc(parsedate_to_datetime(value))
    except (TypeError, ValueError):
        return None


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


class Fetcher:
    def __init__(
        self,
        delay: float = 1.0,
        timeout: float = 30.0,
        retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_wait: float = 120.0,
        on_wait: Callable[[Waiting], None] | None = None,
    ) -> None:
        self._delay = delay
        self._timeout = timeout
        self._retries = retries
        self._sleep = sleep
        self._clock = clock
        self._max_wait = max_wait
        self._on_wait = on_wait
        self._session = _Session()
        self._session.headers["User-Agent"] = f"{AGENT}/{__version__}"
        self._paces: dict[str, _Pace] = {}
        self._rules: dict[str, RobotFileParser] = {}

    def text(self, url: str) -> str:
        response = self._get(url)
        # Without a charset, requests decodes text as ISO-8859-1, which damages UTF-8 pages.
        if "charset" not in response.headers.get("Content-Type", "").lower():
            response.encoding = "utf-8"
        return response.text

    def content(self, url: str) -> bytes:
        return self._get(url).content

    def _get(self, url: str) -> requests.Response:
        for hop in range(_MAX_REDIRECTS + 1):
            if not self._robots(url).can_fetch(AGENT, url):
                raise RobotsError(url, "does not permit this address")
            response = self._answer(url)
            target = _redirect(response, url)
            if target is None:
                return response
            if hop == _MAX_REDIRECTS:
                break
            url = target
        raise FetchError(url, _TOO_MANY_REDIRECTS)

    def _answer(self, url: str) -> requests.Response:
        attempts = self._retries + 1
        for attempt in range(attempts):
            try:
                response = self._send(url)
            except _LOST as error:
                failure, wait = _describe(error), None
            except requests.RequestException as error:
                raise FetchError(url, str(error)) from error
            else:
                decision = _classify(response, url)
                if decision is None:
                    return response
                if isinstance(decision, FetchError):
                    raise decision
                failure, wait = f"HTTP {response.status_code}", decision.wait
            if attempt == self._retries:
                break
            if wait is None:
                self._sleep(2.0**attempt)
                continue
            if wait > self._max_wait:
                raise FetchError(
                    url,
                    f"the site asks for a wait of {wait:g} seconds,"
                    f" more than {self._max_wait:g} seconds",
                )
            if wait > 0 and self._on_wait is not None:
                self._on_wait(Waiting(url, wait, failure))
            self._sleep(wait)
        raise FetchError(url, f"{failure} (after {attempts} attempts)")

    def _robots(self, url: str) -> RobotFileParser:
        origin = _origin(url)
        if origin not in self._rules:
            self._rules[origin] = self._read_robots(origin, url)
        return self._rules[origin]

    def _read_robots(self, origin: str, url: str) -> RobotFileParser:
        address = origin + "/robots.txt"
        for hop in range(_MAX_REDIRECTS + 1):
            try:
                response = self._send(address)
                decision = _classify(response, address)
            except requests.RequestException as error:
                reason = f"could not be read: {_describe(error)}"
                raise RobotsError(url, reason) from error
            except FetchError as error:
                raise RobotsError(url, f"could not be read: {error.reason}") from error
            if isinstance(decision, BlockedError):
                raise decision
            target = _redirect(response, address)
            if target is None:
                break
            if hop == _MAX_REDIRECTS:
                raise RobotsError(url, f"could not be read: {_TOO_MANY_REDIRECTS}")
            address = target
        if response.status_code >= 500:
            raise RobotsError(url, f"could not be read: HTTP {response.status_code}")
        lines = response.text.splitlines() if response.ok else []
        robots = RobotFileParser()
        robots.parse([_whole_crawl_delay(line) for line in lines])
        pace = self._pace(origin)
        pace.interval = max(pace.interval, float(robots.crawl_delay(AGENT) or 0))
        return robots

    def _pace(self, url: str) -> _Pace:
        origin = _origin(url)
        if origin not in self._paces:
            floor = 0.0 if urlsplit(url).hostname in _LOCAL_HOSTS else MIN_DELAY
            self._paces[origin] = _Pace(max(self._delay, floor))
        return self._paces[origin]

    def _send(self, url: str) -> requests.Response:
        pace = self._pace(url)
        if pace.last_start is not None:
            wait = pace.last_start + pace.interval - self._clock()
            if wait > 0:
                self._sleep(wait)
        pace.last_start = self._clock()
        return self._session.get(url, timeout=self._timeout, allow_redirects=False)


class _Session(requests.Session):
    # Session.send resolves the Location even with allow_redirects=False, and a Location
    # that is not an address then raises out of get.
    def get_redirect_target(self, resp: requests.Response) -> str | None:
        return None


@dataclass
class _Pace:
    interval: float
    last_start: float | None = None


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _redirect(response: requests.Response, url: str) -> str | None:
    if not response.is_redirect:
        return None
    try:
        # http.client reads header bytes as Latin-1, and sites send a UTF-8 Location.
        location = response.headers["Location"].encode("latin-1").decode("utf-8")
        return urljoin(url, location)
    except ValueError as error:
        raise FetchError(url, _UNREADABLE_LOCATION) from error


def _classify(response: requests.Response, url: str) -> FetchError | Retry | None:
    final = _redirect(response, url) or url
    head = response.content[:1024].decode("utf-8", "replace")
    return classify(response.status_code, response.headers, url, final, head)


def _whole_crawl_delay(line: str) -> str:
    # RobotFileParser ignores a Crawl-delay with a fraction, so round it up first.
    field, _, value = line.partition("#")[0].partition(":")
    number = _FRACTION.fullmatch(value)
    if field.strip().lower() != "crawl-delay" or number is None:
        return line
    return f"Crawl-delay: {math.ceil(float(number[1]))}"


def _describe(error: requests.RequestException) -> str:
    if isinstance(error, requests.Timeout):
        return "the request timed out"
    return "the connection failed"
