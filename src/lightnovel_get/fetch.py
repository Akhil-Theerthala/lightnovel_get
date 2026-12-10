from __future__ import annotations

import fcntl
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urljoin, urlparse, urlsplit, urlunparse
from urllib.robotparser import RobotFileParser

import requests
from requests.structures import CaseInsensitiveDict
from urllib3.exceptions import LocationValueError

from lightnovel_get import __version__

AGENT = "lightnovel-get"
MIN_DELAY = 0.5

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_DEFAULT_PORTS = {"http": 80, "https": 443}
_CHALLENGE_MARKERS = ("<title>just a moment...</title>", "/cdn-cgi/challenge-platform/")
_LOGIN_PART = re.compile(r"(?!authors?(?![a-z]))(?:login|auth)", re.IGNORECASE)
_FRACTION = re.compile(r"\s*(\d*\.\d+|\d+\.)\s*")
_LONE_SURROGATE = re.compile(r"[\ud800-\udfff]")
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec"
_HTTP_DATE = re.compile(
    rf"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), (\d\d) ({_MONTHS.replace(' ', '|')}) (\d{{4}})"
    r" (\d\d):(\d\d):(\d\d) GMT",
    re.ASCII,
)
_MAX_REDIRECTS = 5
_PREPARATIONS = 5
_TOO_MANY_REDIRECTS = f"the site sent more than {_MAX_REDIRECTS} redirects"
_UNREADABLE_LOCATION = "the site sent a redirect with a Location that is not an address"
_UNREADABLE_ADDRESS = "the tool cannot read the address"
_UNUSABLE_ROBOTS = "could not be read: the tool cannot use the content of the file"
_NOT_HTTP = "the address does not start with http:// or https://"
_USER = "the address has a user name or a password"
_UNREADABLE_ANSWER = "the site sent an answer that the tool cannot read"
_LOST = (
    requests.Timeout,
    requests.ConnectionError,
    requests.exceptions.ChunkedEncodingError,
)
_ADDRESS_ERRORS = (
    requests.exceptions.InvalidURL,
    requests.exceptions.MissingSchema,
    requests.exceptions.InvalidSchema,
    LocationValueError,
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


class HostBusyError(FetchError):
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
    mitigated = headers.get("cf-mitigated", "").split(",")
    if "challenge" in {value.strip().lower() for value in mitigated} or (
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
    form = _HTTP_DATE.fullmatch(value.strip())
    if form is None:
        return None
    day, month, year, hour, minute, second = form.groups()
    try:
        return datetime(
            int(year),
            _MONTHS.split().index(month) + 1,
            int(day),
            int(hour),
            int(minute),
            int(second),
            tzinfo=UTC,
        )
    except ValueError:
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
        lock_dir: Path | None = None,
        on_wait: Callable[[Waiting], None] | None = None,
    ) -> None:
        self._delay = delay
        self._timeout = timeout
        self._retries = retries
        self._sleep = sleep
        self._clock = clock
        self._max_wait = max_wait
        self._lock_dir = lock_dir
        self._locks: dict[str, BinaryIO] = {}
        self._on_wait = on_wait
        self._session = _Session()
        self._session.headers["User-Agent"] = f"{AGENT}/{__version__}"
        # With no auth set, Session.prepare_request sends the password of a netrc file.
        self._session.auth = lambda request: request
        self._paces: dict[str, _Pace] = {}
        self._rules: dict[tuple[str, str, int], RobotFileParser] = {}

    def text(self, url: str) -> str:
        response = self._get(url)
        charset = _charset(response.headers.get("Content-Type", "")) or "utf-8"
        try:
            text = response.content.decode(charset, "replace")
        except (LookupError, ValueError):
            # Some charsets that Python knows, such as idna, cannot decode a page.
            text = response.content.decode("utf-8", "replace")
        return _LONE_SURROGATE.sub("\ufffd", text)

    def content(self, url: str) -> bytes:
        return self._get(url).content

    def close(self) -> None:
        for file in self._locks.values():
            file.close()
        self._locks.clear()
        self._session.close()

    def _lock(self, address: _Address) -> None:
        if self._lock_dir is None or address.host in self._locks:
            return
        path = self._lock_dir / f"{address.host}.lock"
        try:
            self._lock_dir.mkdir(parents=True, exist_ok=True)
            file = path.open("ab")
        except OSError as error:
            reason = f"the lock file {path} cannot be opened: {error.strerror}"
            raise FetchError(address.url, reason) from error
        try:
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            file.close()
            reason = f"a second lightnovel-get run uses {address.host} now"
            raise HostBusyError(address.url, reason) from error
        except OSError as error:
            file.close()
            reason = f"the lock file {path} cannot be locked: {error.strerror}"
            raise FetchError(address.url, reason) from error
        self._locks[address.host] = file

    def _get(self, url: str) -> requests.Response:
        address = _address(url)
        for hop in range(_MAX_REDIRECTS + 1):
            self._lock(address)
            if not self._robots(address).can_fetch(AGENT, address.url):
                raise RobotsError(address.url, "does not permit this address")
            response = self._answer(address)
            target = _redirect(response, address.url)
            if target is None:
                return response
            if hop == _MAX_REDIRECTS:
                break
            address = target
        raise FetchError(address.url, _TOO_MANY_REDIRECTS)

    def _answer(self, address: _Address) -> requests.Response:
        url = address.url
        attempts = self._retries + 1
        for attempt in range(attempts):
            try:
                response = self._send(address)
            except _LOST as error:
                failure, wait = _describe(error), None
            except (requests.RequestException, ValueError) as error:
                raise FetchError(url, _describe(error)) from error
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

    def _robots(self, page: _Address) -> RobotFileParser:
        if page.origin not in self._rules:
            self._rules[page.origin] = self._read_robots(page)
        return self._rules[page.origin]

    def _read_robots(self, page: _Address) -> RobotFileParser:
        url = page.url
        address = page.robots
        for hop in range(_MAX_REDIRECTS + 1):
            try:
                response = self._send(address)
                decision = _classify(response, address.url)
            except (requests.RequestException, ValueError) as error:
                reason = f"could not be read: {_describe(error)}"
                raise RobotsError(url, reason) from error
            except HostBusyError:
                raise
            except FetchError as error:
                raise RobotsError(url, f"could not be read: {error.reason}") from error
            if isinstance(decision, BlockedError):
                raise decision
            target = _redirect(response, address.url)
            if target is None:
                break
            if hop == _MAX_REDIRECTS:
                raise RobotsError(url, f"could not be read: {_TOO_MANY_REDIRECTS}")
            address = target
        if response.status_code >= 500:
            raise RobotsError(url, f"could not be read: HTTP {response.status_code}")
        try:
            robots, crawl_delay = _robots_file(response.content if response.ok else b"")
        except ValueError as error:
            raise RobotsError(url, _UNUSABLE_ROBOTS) from error
        if crawl_delay > self._max_wait:
            raise RobotsError(
                url,
                f"asks for more than {self._max_wait:g} seconds between two requests",
            )
        pace = self._pace(page)
        pace.interval = max(pace.interval, float(crawl_delay))
        return robots

    def _pace(self, address: _Address) -> _Pace:
        if address.host not in self._paces:
            floor = 0.0 if address.host in _LOCAL_HOSTS else MIN_DELAY
            self._paces[address.host] = _Pace(max(self._delay, floor))
        return self._paces[address.host]

    def _send(self, address: _Address) -> requests.Response:
        self._lock(address)
        pace = self._pace(address)
        if pace.last_start is not None:
            wait = pace.last_start + pace.interval - self._clock()
            if wait > 0:
                self._sleep(wait)
        pace.last_start = self._clock()
        response = self._session.get(
            address.url, timeout=self._timeout, allow_redirects=False
        )
        if response.status_code < 200:
            # http.client gives a 1xx answer as the last one and leaves the real answer
            # on a connection that requests already put back in its pool.
            self._session.close()
            raise FetchError(address.url, _UNREADABLE_ANSWER)
        return response


class _Session(requests.Session):
    # Session.send resolves the Location even with allow_redirects=False, and a Location
    # that is not an address then raises out of get.
    def get_redirect_target(self, resp: requests.Response) -> str | None:
        return None


@dataclass
class _Pace:
    interval: float
    last_start: float | None = None


@dataclass(frozen=True)
class _Address:
    url: str
    scheme: str
    netloc: str
    host: str
    port: int

    @property
    def origin(self) -> tuple[str, str, int]:
        return self.scheme, self.host, self.port

    @property
    def robots(self) -> _Address:
        return replace(self, url=f"{self.scheme}://{self.netloc}/robots.txt")


def _address(url: str) -> _Address:
    try:
        normal = _form_that_requests_sends(url)
        parts = urlsplit(normal)
        port = parts.port
        _refuse_a_host_that_urllib3_refuses(parts.hostname or "")
    except ValueError as error:
        raise FetchError(url, _UNREADABLE_ADDRESS) from error
    if parts.scheme not in _DEFAULT_PORTS:
        raise FetchError(url, _NOT_HTTP)
    if parts.username is not None or parts.password is not None:
        raise FetchError(url, _USER)
    if not parts.hostname:
        raise FetchError(url, _UNREADABLE_ADDRESS)
    port = _DEFAULT_PORTS[parts.scheme] if port is None else port
    host = parts.hostname.lower().rstrip(".")
    return _Address(normal, parts.scheme, parts.netloc, host, port)


def _form_that_requests_sends(url: str) -> str:
    text = url
    for _ in range(_PREPARATIONS):
        prepared = requests.PreparedRequest()
        prepared.prepare_url(text, None)
        # Through an http proxy, requests sends the address after urlparse and urlunparse.
        sent = urlunparse(urlparse(prepared.url or "")._replace(fragment=""))
        if sent == text:
            return text
        text = sent
    raise ValueError(url)


def _refuse_a_host_that_urllib3_refuses(host: str) -> None:
    host.encode("idna")


def _redirect(response: requests.Response, url: str) -> _Address | None:
    if not response.is_redirect:
        return None
    try:
        # http.client reads header bytes as Latin-1, and sites send a UTF-8 Location.
        location = response.headers["Location"].encode("latin-1").decode("utf-8")
        target = urljoin(url, location)
    except ValueError as error:
        raise FetchError(url, _UNREADABLE_LOCATION) from error
    try:
        return _address(target)
    except FetchError as error:
        shown = _printable(target)
        reason = f"the site sent a redirect to {shown}, and {error.reason}"
        raise FetchError(url, reason) from error


def _printable(text: str) -> str:
    return "".join(char if char.isprintable() else "\ufffd" for char in text)


def _classify(response: requests.Response, url: str) -> FetchError | Retry | None:
    target = _redirect(response, url)
    final = url if target is None else target.url
    head = response.content[:1024].decode("utf-8", "replace")
    return classify(response.status_code, response.headers, url, final, head)


def _charset(content_type: str) -> str | None:
    # requests gives a text type with no charset parameter the charset ISO-8859-1.
    parameters = content_type.partition(";")[2]
    neutral = CaseInsensitiveDict(
        {"Content-Type": f"application/octet-stream;{parameters}"}
    )
    return requests.utils.get_encoding_from_headers(neutral)


def _robots_file(content: bytes) -> tuple[RobotFileParser, int]:
    text = content.decode("utf-8", "surrogateescape").removeprefix("\ufeff")
    robots = RobotFileParser()
    robots.parse([_whole_crawl_delay(line) for line in text.splitlines()])
    return robots, int(robots.crawl_delay(AGENT) or 0)


def _whole_crawl_delay(line: str) -> str:
    # RobotFileParser ignores a Crawl-delay with a fraction, so round it up first.
    field, _, value = line.partition("#")[0].partition(":")
    number = _FRACTION.fullmatch(value)
    if field.strip().lower() != "crawl-delay" or number is None:
        return line
    return f"Crawl-delay: {Decimal(number[1]).to_integral_value(ROUND_CEILING)}"


def _describe(error: Exception) -> str:
    if isinstance(error, requests.Timeout):
        return "the request timed out"
    if isinstance(error, _LOST):
        return "the connection failed"
    if isinstance(error, _ADDRESS_ERRORS):
        return _UNREADABLE_ADDRESS
    return _UNREADABLE_ANSWER


def same_origin(first: str, second: str) -> bool:
    return _address(first).origin == _address(second).origin
