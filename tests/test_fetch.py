import encodings
import errno
import itertools
import os
import pkgutil
import random
import re
import socket
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from encodings.aliases import aliases
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import pytest
import requests
from support import FixtureServer, Reply
from urllib3.exceptions import LocationParseError

from lightnovel_get import __version__
from lightnovel_get.fetch import (
    BlockedError,
    BotCheckError,
    Fetcher,
    FetchError,
    HostBusyError,
    LoginWallError,
    NotFoundError,
    Retry,
    RobotsError,
    Waiting,
    classify,
    parse_retry_after,
    same_origin,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def quiet_fetcher(**options) -> tuple[Fetcher, list[float]]:
    clock = options.pop("clock", None) or FakeClock()
    return Fetcher(sleep=clock.sleep, clock=clock, **options), clock.sleeps


def test_bot_check_raises_after_exactly_one_request(serve):
    server = serve(
        Reply(status=403, headers={"cf-mitigated": "challenge"}),
        Reply(body=b"must not be requested"),
    )
    fetcher, _ = quiet_fetcher()

    with pytest.raises(BotCheckError) as raised:
        fetcher.text(server.url + "/novel.html")

    assert server.paths == ["/robots.txt", "/novel.html"]
    assert raised.value.url == server.url + "/novel.html"


def test_bot_check_header_wins_over_a_retryable_status(serve):
    server = serve(
        Reply(status=503, headers={"cf-mitigated": "challenge"}), Reply(body=b"late")
    )
    fetcher, _ = quiet_fetcher()

    with pytest.raises(BotCheckError):
        fetcher.text(server.url + "/")

    assert server.paths == ["/robots.txt", "/"]


def test_server_error_then_success_returns_the_page(serve):
    server = serve(Reply(status=500), Reply(body=b"<p>ok</p>"))
    fetcher, sleeps = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/page") == "<p>ok</p>"
    assert server.paths == ["/robots.txt", "/page", "/page"]
    assert sleeps == [1.0]


def test_too_many_requests_is_retried(serve):
    server = serve(Reply(status=429), Reply(status=429), Reply(body=b"ok"))
    fetcher, sleeps = quiet_fetcher(delay=0)

    assert fetcher.content(server.url + "/") == b"ok"
    assert server.paths == ["/robots.txt", "/", "/", "/"]
    assert sleeps == [1.0, 2.0]


def test_not_found_raises_without_a_retry(serve):
    server = serve(Reply(status=404), Reply(body=b"late"))
    fetcher, _ = quiet_fetcher()

    with pytest.raises(NotFoundError):
        fetcher.text(server.url + "/missing")

    assert server.paths == ["/robots.txt", "/missing"]


def test_plain_forbidden_is_a_fetch_error_and_not_a_bot_check(serve):
    server = serve(Reply(status=403), Reply(body=b"late"))
    fetcher, _ = quiet_fetcher()

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/")

    assert not isinstance(raised.value, (BlockedError, NotFoundError))
    assert server.paths == ["/robots.txt", "/"]


def test_repeated_server_errors_stop_after_the_retry_limit(serve):
    server = serve(*[Reply(status=502)] * 5)
    fetcher, _ = quiet_fetcher(retries=2)

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/")

    assert server.paths == ["/robots.txt", "/", "/", "/"]
    assert "after 3 attempts" in raised.value.reason


def test_refused_connection_raises_fetch_error(serve):
    server = serve(Reply(body=b"a"))
    waits: list[Waiting] = []
    fetcher, sleeps = quiet_fetcher(
        retries=1, timeout=2.0, delay=0, on_wait=waits.append
    )
    fetcher.text(server.url + "/a")
    server.close()

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/b")

    assert not isinstance(raised.value, BlockedError)
    assert raised.value.reason == "the connection failed (after 2 attempts)"
    assert sleeps == [1.0]
    assert waits == []


def test_delay_is_slept_between_requests_but_not_before_the_first(serve):
    server = serve(Reply(body=b"a"), Reply(body=b"b"), Reply(body=b"c"))
    fetcher, sleeps = quiet_fetcher(delay=0.25)

    for path in ("/1", "/2", "/3"):
        fetcher.content(server.url + path)

    assert server.paths == ["/robots.txt", "/1", "/2", "/3"]
    assert sleeps == [0.25, 0.25, 0.25]


def test_user_agent_names_the_tool(serve):
    server = serve(Reply(body=b"ok"))
    fetcher, _ = quiet_fetcher()

    fetcher.text(server.url + "/")

    assert server.user_agents[0].startswith("lightnovel-get/")


def test_text_without_a_charset_is_read_as_utf8(serve):
    server = serve(Reply(body="Zoë 蚕".encode(), headers={"Content-Type": "text/html"}))
    fetcher, _ = quiet_fetcher()

    assert fetcher.text(server.url + "/") == "Zoë 蚕"


def test_robots_reply_does_not_take_a_reply_from_the_queue(serve):
    server = serve(Reply(body=b"page"), robots=Reply(body=b"User-agent: *"))
    fetcher, _ = quiet_fetcher()

    assert fetcher.text(server.url + "/robots.txt") == "User-agent: *"
    assert fetcher.text(server.url + "/page") == "page"
    assert server.paths == ["/robots.txt", "/robots.txt", "/page"]


PAGE = "https://novel.test/the-lantern-archivist/chapter-5.html"
CHALLENGE_PAGE = (
    '<!DOCTYPE html><html lang="en-US"><head><title>Just a moment...</title>'
)


def test_classify_header_challenge():
    for status in (403, 503, 200):
        decision = classify(status, {"cf-mitigated": "challenge"}, PAGE, PAGE, "")

        assert isinstance(decision, BotCheckError)
        assert decision.url == PAGE


def test_classify_challenge_page_with_no_header():
    for status in (403, 503):
        assert isinstance(
            classify(status, {}, PAGE, PAGE, CHALLENGE_PAGE), BotCheckError
        )
    assert classify(200, {}, PAGE, PAGE, CHALLENGE_PAGE) is None


def test_classify_knows_a_challenge_page_by_its_cdn_cgi_marker():
    head = '<html><script src="/cdn-cgi/challenge-platform/h/b/orchestrate/v1">'

    for status in (403, 503):
        assert isinstance(classify(status, {}, PAGE, PAGE, head), BotCheckError)
    assert classify(200, {}, PAGE, PAGE, head) is None


def test_classify_login_redirect():
    login = "https://novel.test/auth/login?next=/the-lantern-archivist"
    author = "https://novel.test/author/mira-okonkwo-vale"
    login_page = "https://novel.test/login"

    assert isinstance(classify(200, {}, PAGE, login, ""), LoginWallError)
    assert isinstance(classify(404, {}, PAGE, login_page, ""), LoginWallError)
    assert classify(200, {}, PAGE, author, "") is None
    assert classify(200, {}, login_page, login_page, "") is None


@pytest.mark.parametrize(
    ("part", "login"),
    [
        ("login", True),
        ("login.php", True),
        ("loginpage", True),
        ("LOGIN", True),
        ("auth", True),
        ("Auth", True),
        ("authenticate", True),
        ("authorize", True),
        ("authorization", True),
        ("authority-x", True),
        ("author", False),
        ("authors", False),
        ("author-list", False),
        ("authors-note", False),
        ("oauth", False),
        ("signin", False),
        ("wp-login.php", False),
    ],
)
def test_classify_reads_a_path_part_that_starts_with_login_or_auth_as_a_login_address(
    part, login
):
    for final in (f"https://novel.test/{part}", f"https://novel.test/a/{part}/b?c=d"):
        decision = classify(302, {}, PAGE, final, "")

        assert isinstance(decision, LoginWallError) if login else decision is None


def test_classify_finds_a_login_redirect_from_a_path_with_a_login_part():
    requested = "https://novel.test/authentic-x/chapter-5.html"
    same_part = "https://novel.test/authentic-x/chapter-5/"

    assert isinstance(
        classify(302, {}, requested, "https://novel.test/auth/login", ""),
        LoginWallError,
    )
    assert classify(302, {}, requested, same_part, "") is None
    assert classify(302, {}, requested, same_part.upper(), "") is None
    assert classify(302, {}, PAGE, "https://novel.test/n/5?next=/login", "") is None


def test_a_redirect_from_a_path_with_a_login_part_stops_only_at_a_new_one(serve):
    chapter = "/authentic-x/chapter-5.html"
    server = serve(
        moved("/auth/login"), moved("/authentic-x/chapter-5/"), Reply(body=b"five")
    )
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(LoginWallError):
        fetcher.text(server.url + chapter)
    assert fetcher.text(server.url + chapter) == "five"

    assert server.paths == ["/robots.txt", chapter, chapter, "/authentic-x/chapter-5/"]


def test_a_redirect_to_a_longer_login_word_gets_no_request(serve):
    server = serve(moved("/authenticate?next=/n/5"), Reply(body=b"<form>Log in</form>"))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(LoginWallError):
        fetcher.text(server.url + "/n/5")

    assert server.paths == ["/robots.txt", "/n/5"]


def test_classify_429_gives_retry_with_the_wait():
    assert classify(429, {"Retry-After": "3"}, PAGE, PAGE, "") == Retry(3.0)
    assert classify(429, {}, PAGE, PAGE, "") == Retry(None)


def test_classify_503_gives_retry():
    assert classify(503, {}, PAGE, PAGE, "") == Retry(None)
    assert classify(503, {"Retry-After": "7"}, PAGE, PAGE, "<p>Busy</p>") == Retry(7.0)


def test_classify_other_5xx_gives_retry_with_no_wait():
    for status in (500, 502, 504):
        assert classify(status, {"Retry-After": "9"}, PAGE, PAGE, "") == Retry(None)


def test_classify_404():
    decision = classify(404, {}, PAGE, PAGE, "")

    assert isinstance(decision, NotFoundError)
    assert decision.url == PAGE


def test_classify_other_4xx():
    for status in (400, 403, 410):
        decision = classify(status, {}, PAGE, PAGE, "<p>No</p>")

        assert isinstance(decision, FetchError)
        assert not isinstance(decision, (BlockedError, NotFoundError))
        assert str(status) in decision.reason


def test_classify_200_gives_none():
    assert classify(200, {}, PAGE, PAGE, "<p>The text</p>") is None
    assert classify(304, {}, PAGE, PAGE, "") is None


def test_retry_after_seconds_and_http_date():
    now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)
    later = format_datetime(now + timedelta(seconds=30), usegmt=True)
    earlier = format_datetime(now - timedelta(seconds=30), usegmt=True)

    assert parse_retry_after("3", now) == 3.0
    assert parse_retry_after(later, now) == 30.0
    assert parse_retry_after(earlier, now) == 0.0
    assert parse_retry_after(None, now) is None
    assert parse_retry_after("soon", now) is None
    assert parse_retry_after("-5", now) is None


def test_classify_reads_an_http_date_against_the_date_header():
    date = "Sun, 06 Dec 2026 12:00:00 GMT"
    headers = {"Date": date, "Retry-After": "Sun, 06 Dec 2026 12:00:20 GMT"}

    assert classify(429, headers, PAGE, PAGE, "") == Retry(20.0)


def test_classify_reads_no_date_with_a_zone_that_is_not_gmt():
    headers = {
        "Date": "Sun, 06 Dec 2026 12:00:00 GMT",
        "Retry-After": "Sun, 06 Dec 2026 12:00:20 -0000",
    }

    assert classify(429, headers, PAGE, PAGE, "") == Retry(None)


def test_classify_without_a_date_header_reads_only_seconds():
    date = {"Retry-After": "Sun, 06 Dec 2026 12:00:20 GMT"}

    assert classify(429, date, PAGE, PAGE, "") == Retry(None)
    assert classify(429, {"Retry-After": "4"}, PAGE, PAGE, "") == Retry(4.0)


def test_interval_runs_from_start_to_start_with_a_fake_clock():
    clock = FakeClock()

    def respond(path: str) -> Reply:
        clock.now += 0.3
        return Reply(body=b"page")

    server = FixtureServer(respond).start()
    try:
        fetcher, sleeps = quiet_fetcher(delay=1.0, clock=clock)
        for path in ("/1", "/2", "/3"):
            fetcher.text(server.url + path)
    finally:
        server.close()

    assert server.paths == ["/robots.txt", "/1", "/2", "/3"]
    assert sleeps == pytest.approx([0.7, 0.7, 0.7])


def test_the_default_interval_is_one_second(serve):
    server = serve(Reply(body=b"a"), Reply(body=b"b"))
    fetcher, sleeps = quiet_fetcher()

    fetcher.text(server.url + "/a")
    fetcher.text(server.url + "/b")

    assert sleeps == [1.0, 1.0]


def test_a_wait_that_the_site_asks_for_is_kept_and_reported(serve):
    server = serve(Reply(status=429, headers={"Retry-After": "3"}), Reply(body=b"ok"))
    waits: list[Waiting] = []
    fetcher, sleeps = quiet_fetcher(delay=0, on_wait=waits.append)

    assert fetcher.text(server.url + "/5") == "ok"

    assert server.paths == ["/robots.txt", "/5", "/5"]
    assert sleeps == [3.0]
    assert waits == [Waiting(server.url + "/5", 3.0, "HTTP 429")]


@pytest.mark.parametrize(
    "reply",
    [
        Reply(status=500),
        Reply(status=503),
        Reply(status=429),
        Reply(status=503, headers={"Retry-After": "0"}),
    ],
)
def test_a_wait_that_the_site_does_not_ask_for_is_not_reported(serve, reply):
    server = serve(reply, Reply(body=b"ok"))
    waits: list[Waiting] = []
    fetcher, sleeps = quiet_fetcher(delay=0, on_wait=waits.append)

    assert fetcher.text(server.url + "/5") == "ok"

    assert server.paths == ["/robots.txt", "/5", "/5"]
    assert waits == []
    assert sleeps == ([0.0] if "Retry-After" in reply.headers else [1.0])


def test_a_wait_above_max_wait_stops(serve):
    server = serve(
        Reply(status=503, headers={"Retry-After": "600"}), Reply(body=b"late")
    )
    waits: list[Waiting] = []
    fetcher, sleeps = quiet_fetcher(delay=0, max_wait=120.0, on_wait=waits.append)

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/")

    assert "600 seconds" in raised.value.reason
    assert server.paths == ["/robots.txt", "/"]
    assert sleeps == [] and waits == []


@pytest.fixture
def novel_test(monkeypatch) -> list[str]:
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    resolve = socket.getaddrinfo
    lookups: list[str] = []

    def loopback(host, *args, **kwargs):
        lookups.append(host)
        assert host in ("localhost", "::1", "127.0.0.1") or host.endswith(".test"), (
            f"a lookup of {host} must not leave the machine"
        )
        return resolve("127.0.0.1", *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", loopback)
    return lookups


def test_delay_below_the_minimum_is_raised_for_a_real_host(serve, novel_test):
    server = serve(Reply(body=b"a"), Reply(body=b"b"))
    site = server.url.replace("127.0.0.1", "novel.test")
    fetcher, sleeps = quiet_fetcher(delay=0.1)

    fetcher.text(site + "/a")
    fetcher.text(site + "/b")

    assert server.paths == ["/robots.txt", "/a", "/b"]
    assert sleeps == [0.5, 0.5]


@pytest.mark.parametrize("name", ["127.0.0.1", "localhost", "[::1]"])
def test_delay_zero_is_kept_for_the_local_host(serve, novel_test, name):
    server = serve(Reply(body=b"a"), Reply(body=b"b"))
    site = server.url.replace("127.0.0.1", name)
    fetcher, sleeps = quiet_fetcher(delay=0)

    fetcher.text(site + "/a")
    fetcher.text(site + "/b")

    assert server.paths == ["/robots.txt", "/a", "/b"]
    assert sleeps == []


def test_each_host_has_its_own_robots_txt_and_interval(serve):
    first = serve(Reply(body=b"a"), Reply(body=b"c"))
    second = serve(Reply(body=b"b"), robots=robots("User-agent: *\nDisallow: /\n"))
    fetcher, sleeps = quiet_fetcher(delay=1.0)

    fetcher.text(first.url + "/a")
    with pytest.raises(RobotsError):
        fetcher.text(second.url + "/b")
    fetcher.text(first.url + "/c")

    assert first.paths == ["/robots.txt", "/a", "/c"]
    assert second.paths == ["/robots.txt"]
    assert sleeps == [1.0, 1.0, 1.0]


def robots(text: str) -> Reply:
    return Reply(body=text.encode(), headers={"Content-Type": "text/plain"})


def test_robots_disallow_stops_with_no_page_request(serve):
    rules = robots("User-agent: *\nDisallow: /the-lantern-archivist/\n")
    server = serve(Reply(body=b"open"), robots=rules)
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/the-lantern-archivist/chapter-1.html")
    assert fetcher.text(server.url + "/the-lantern-archivist.html") == "open"

    assert raised.value.url == server.url + "/the-lantern-archivist/chapter-1.html"
    assert server.paths == ["/robots.txt", "/the-lantern-archivist.html"]


def test_robots_disallow_applies_after_a_permitted_first_request(serve):
    rules = robots("User-agent: *\nDisallow: /the-lantern-archivist/\n")
    server = serve(Reply(body=b"open"), Reply(body=b"late"), robots=rules)
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/the-lantern-archivist.html") == "open"
    with pytest.raises(RobotsError):
        fetcher.text(server.url + "/the-lantern-archivist/chapter-1.html")

    assert server.paths == ["/robots.txt", "/the-lantern-archivist.html"]


def test_robots_rules_for_the_tool_name_apply(serve):
    rules = robots(
        "User-agent: lightnovel-get\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
    )
    server = serve(Reply(body=b"late"), robots=rules)
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError):
        fetcher.text(server.url + "/page")

    assert server.paths == ["/robots.txt"]


def test_robots_404_permits_each_path(serve):
    server = serve(Reply(body=b"a"), Reply(body=b"b"))
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/private/a") == "a"
    assert fetcher.text(server.url + "/b") == "b"

    assert server.paths == ["/robots.txt", "/private/a", "/b"]


@pytest.mark.parametrize("status", [401, 403, 410, 429])
def test_robots_plain_4xx_permits_each_path(serve, status):
    server = serve(Reply(body=b"a"), robots=Reply(status=status, body=b"<p>No</p>"))
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/private/a") == "a"

    assert server.paths == ["/robots.txt", "/private/a"]


def test_robots_503_stops(serve):
    server = serve(Reply(body=b"late"), robots=Reply(status=503))
    fetcher, sleeps = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/page")

    assert "HTTP 503" in raised.value.reason
    assert server.paths == ["/robots.txt"]
    assert sleeps == []


@pytest.mark.parametrize(
    "answer",
    [
        Reply(status=403, headers={"cf-mitigated": "challenge"}),
        Reply(status=503, body=CHALLENGE_PAGE.encode()),
    ],
)
def test_a_bot_check_for_robots_txt_stops_with_no_page_request(serve, answer):
    server = serve(Reply(body=b"late"), robots=answer)
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(BotCheckError):
        fetcher.text(server.url + "/page")

    assert server.paths == ["/robots.txt"]


def test_a_login_redirect_for_robots_txt_stops_with_no_request(serve):
    server = serve(Reply(body=b"<form>Log in</form>"), robots=moved("/auth/login"))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(LoginWallError):
        fetcher.text(server.url + "/page")

    assert server.paths == ["/robots.txt"]


def test_robots_with_no_connection_stops(closed_port_url):
    fetcher, sleeps = quiet_fetcher(timeout=2.0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(closed_port_url + "/page")

    assert "the connection failed" in raised.value.reason
    assert sleeps == []


def test_crawl_delay_raises_the_interval(serve):
    rules = robots("User-agent: *\nCrawl-delay: 2\n")
    server = serve(Reply(body=b"a"), Reply(body=b"b"), robots=rules)
    fetcher, sleeps = quiet_fetcher(delay=0)

    fetcher.text(server.url + "/a")
    fetcher.text(server.url + "/b")

    assert sleeps == [2.0, 2.0]


def test_a_crawl_delay_below_the_delay_keeps_the_delay(serve):
    rules = robots("User-agent: *\nCrawl-delay: 1\n")
    server = serve(Reply(body=b"a"), Reply(body=b"b"), robots=rules)
    fetcher, sleeps = quiet_fetcher(delay=3.0)

    fetcher.text(server.url + "/a")
    fetcher.text(server.url + "/b")

    assert sleeps == [3.0, 3.0]


def test_a_crawl_delay_applies_to_a_host_that_is_not_local(serve, novel_test):
    rules = robots("User-agent: *\nCrawl-delay: 2\n")
    server = serve(Reply(body=b"a"), Reply(body=b"b"), robots=rules)
    site = server.url.replace("127.0.0.1", "novel.test")
    fetcher, sleeps = quiet_fetcher(delay=0)

    fetcher.text(site + "/a")
    fetcher.text(site + "/b")

    assert server.paths == ["/robots.txt", "/a", "/b"]
    assert sleeps == [2.0, 2.0]


@pytest.mark.parametrize(
    ("rules", "interval"),
    [
        ("User-agent: *\nCrawl-delay: 2.5\n", 3.0),
        ("User-agent: *\ncrawl-delay : .25 # a comment\n", 1.0),
        (
            (
                "User-agent: other\nCrawl-delay: 9.5\n\n"
                "User-agent: lightnovel-get\nCrawl-delay: 1.5\n"
            ),
            2.0,
        ),
    ],
)
def test_a_crawl_delay_with_a_fraction_counts_as_the_next_whole_second(
    serve, rules, interval
):
    server = serve(Reply(body=b"a"), Reply(body=b"b"), robots=robots(rules))
    fetcher, sleeps = quiet_fetcher(delay=0)

    fetcher.text(server.url + "/a")
    fetcher.text(server.url + "/b")

    assert sleeps == [interval, interval]


def test_the_standard_parser_matches_a_star_in_a_path(serve):
    rules = robots("User-agent: *\nDisallow: /*/chapter-\n")
    server = serve(Reply(body=b"open"), robots=rules)
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError):
        fetcher.text(server.url + "/the-lantern-archivist/chapter-1.html")
    assert fetcher.text(server.url + "/the-lantern-archivist.html") == "open"

    assert server.paths == ["/robots.txt", "/the-lantern-archivist.html"]


def test_a_challenge_page_gets_one_request(serve):
    page = Reply(
        status=503, body=CHALLENGE_PAGE.encode(), headers={"Content-Type": "text/html"}
    )
    server = serve(page, page, page, page)
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(BotCheckError):
        fetcher.text(server.url + "/5")

    assert server.paths == ["/robots.txt", "/5"]


def test_a_login_redirect_stops_with_no_second_try(serve):
    server = serve(
        Reply(status=302, headers={"Location": "/auth/login"}),
        Reply(body=b"<form>Log in</form>"),
        Reply(body=b"late"),
    )
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(LoginWallError) as raised:
        fetcher.text(server.url + "/5")

    assert raised.value.url == server.url + "/5"
    assert server.paths == ["/robots.txt", "/5"]


def moved(location: str, status: int = 302) -> Reply:
    return Reply(status=status, headers={"Location": location})


def test_a_redirect_is_a_new_request_through_the_interval(serve):
    server = serve(moved("/m/x"), moved("y"), Reply(body=b"y"))
    fetcher, sleeps = quiet_fetcher(delay=1.0)

    assert fetcher.text(server.url + "/n/a") == "y"

    assert server.paths == ["/robots.txt", "/n/a", "/m/x", "/m/y"]
    assert sleeps == [1.0, 1.0, 1.0]


def test_a_redirect_to_a_utf8_path_is_followed(serve):
    server = serve(moved("/café".encode().decode("latin-1")), Reply(body=b"ok"))
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/a") == "ok"

    assert server.paths == ["/robots.txt", "/a", "/caf%C3%A9"]


UNREADABLE_LOCATION = "the site sent a redirect with a Location that is not an address"


def test_a_redirect_with_an_address_that_is_not_utf8_stops_with_a_fetch_error(serve):
    server = serve(moved("/caf\xe9"), Reply(body=b"late"))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/a")

    assert not isinstance(raised.value, BlockedError)
    assert raised.value.url == server.url + "/a"
    assert raised.value.reason == UNREADABLE_LOCATION
    assert server.paths == ["/robots.txt", "/a"]


def test_a_redirect_with_an_address_that_cannot_be_resolved_stops_with_a_fetch_error(
    serve,
):
    server = serve(moved("http://[::1"), Reply(body=b"late"))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.content(server.url + "/a")

    assert not isinstance(raised.value, BlockedError)
    assert raised.value.url == server.url + "/a"
    assert raised.value.reason == UNREADABLE_LOCATION
    assert server.paths == ["/robots.txt", "/a"]


@pytest.mark.parametrize("location", ["/caf\xe9", "http://[::1"])
def test_a_robots_txt_redirect_with_an_address_that_cannot_be_read_stops(
    serve, location
):
    server = serve(Reply(body=b"late"), robots=moved(location))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/page")

    assert raised.value.url == server.url + "/page"
    assert raised.value.reason == f"could not be read: {UNREADABLE_LOCATION}"
    assert server.paths == ["/robots.txt"]


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_each_redirect_status_is_followed(serve, status):
    server = serve(moved("/b", status), Reply(body=b"b"))
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.content(server.url + "/a") == b"b"

    assert server.paths == ["/robots.txt", "/a", "/b"]


@pytest.mark.parametrize(
    "reply",
    [
        Reply(status=302, body=b"moved"),
        Reply(status=300, body=b"moved", headers={"Location": "/b"}),
    ],
)
def test_an_answer_that_is_not_a_redirect_is_returned(serve, reply):
    server = serve(reply, Reply(body=b"late"))
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/a") == "moved"

    assert server.paths == ["/robots.txt", "/a"]


def test_a_redirect_to_a_disallowed_path_stops_with_no_request(serve):
    rules = robots("User-agent: *\nDisallow: /secret/\n")
    server = serve(moved("/secret/x"), Reply(body=b"secret"), robots=rules)
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/p")

    assert raised.value.url == server.url + "/secret/x"
    assert server.paths == ["/robots.txt", "/p"]


def test_a_redirect_to_a_second_host_reads_its_robots_txt_and_interval(serve):
    second = serve(Reply(body=b"other"))
    first = serve(moved(second.url + "/x"))
    fetcher, sleeps = quiet_fetcher(delay=1.0)

    assert fetcher.text(first.url + "/p") == "other"

    assert first.paths == ["/robots.txt", "/p"]
    assert second.paths == ["/robots.txt", "/x"]
    assert sleeps == [1.0, 1.0, 1.0]


def test_a_redirect_to_a_second_host_follows_its_robots_txt(serve):
    second = serve(Reply(body=b"late"), robots=robots("User-agent: *\nDisallow: /\n"))
    first = serve(moved(second.url + "/x"))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError):
        fetcher.text(first.url + "/p")

    assert first.paths == ["/robots.txt", "/p"]
    assert second.paths == ["/robots.txt"]


def test_five_redirects_give_the_last_answer(serve):
    server = serve(*[moved(f"/{n + 1}") for n in range(5)], Reply(body=b"end"))
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.content(server.url + "/0") == b"end"

    assert server.paths == ["/robots.txt", "/0", "/1", "/2", "/3", "/4", "/5"]


def test_a_sixth_redirect_stops_with_a_fetch_error(serve):
    server = serve(*[moved(f"/{n + 1}") for n in range(6)], Reply(body=b"late"))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/0")

    assert not isinstance(raised.value, BlockedError)
    assert raised.value.url == server.url + "/5"
    assert "more than 5 redirects" in raised.value.reason
    assert server.paths == ["/robots.txt", "/0", "/1", "/2", "/3", "/4", "/5"]


def test_a_robots_txt_redirect_is_followed_through_the_interval(serve, novel_test):
    rules = robots("User-agent: *\nDisallow: /secret/\n")
    server = serve(rules, Reply(body=b"open"), robots=moved("/real-robots.txt", 301))
    site = server.url.replace("127.0.0.1", "novel.test")
    fetcher, sleeps = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError):
        fetcher.text(site + "/secret/x")
    assert fetcher.text(site + "/open") == "open"

    assert server.paths == ["/robots.txt", "/real-robots.txt", "/open"]
    assert sleeps == [0.5, 0.5]


def test_a_robots_txt_redirect_to_a_second_host_gives_the_rules_of_the_first(serve):
    rules = robots("User-agent: *\nDisallow: /secret/\nCrawl-delay: 2\n")
    second = serve(rules)
    first = serve(
        Reply(body=b"a"), Reply(body=b"b"), robots=moved(second.url + "/rules.txt")
    )
    fetcher, sleeps = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError):
        fetcher.text(first.url + "/secret/x")
    fetcher.text(first.url + "/a")
    fetcher.text(first.url + "/b")

    assert first.paths == ["/robots.txt", "/a", "/b"]
    assert second.paths == ["/rules.txt"]
    assert sleeps == [2.0, 2.0]


def test_five_robots_txt_redirects_give_the_last_file(serve):
    hops = [moved(f"/r{n + 1}") for n in range(1, 5)]
    rules = robots("User-agent: *\nDisallow: /secret/\n")
    server = serve(*hops, rules, Reply(body=b"open"), robots=moved("/r1"))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError):
        fetcher.text(server.url + "/secret/x")
    assert fetcher.text(server.url + "/open") == "open"

    assert server.paths == ["/robots.txt", "/r1", "/r2", "/r3", "/r4", "/r5", "/open"]


def test_a_sixth_robots_txt_redirect_stops(serve):
    server = serve(Reply(body=b"late"), robots=moved("/robots.txt"))
    fetcher, sleeps = quiet_fetcher(delay=1.0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/page")

    assert "more than 5 redirects" in raised.value.reason
    assert server.paths == ["/robots.txt"] * 6
    assert sleeps == [1.0] * 5


class FakeSession:
    def __init__(
        self, *answers: requests.Response | Exception, clock: FakeClock | None = None
    ) -> None:
        self.answers = list(answers)
        self.clock = clock or FakeClock()
        self.urls: list[str] = []
        self.starts: list[tuple[float, str]] = []
        self.headers: dict[str, str] = {}

    def get(self, url: str, timeout: float, allow_redirects: bool) -> requests.Response:
        self.urls.append(url)
        self.starts.append((self.clock(), url))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def close(self) -> None:
        pass


def answer(
    status: int = 200, body: bytes = b"", location: str | None = None
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = body
    response.encoding = "utf-8"
    if location is not None:
        response.headers["Location"] = location
    return response


def replaced(
    *answers: requests.Response | Exception, delay: float, **options
) -> tuple[Fetcher, FakeSession]:
    clock = FakeClock()
    fetcher, _ = quiet_fetcher(delay=delay, clock=clock, **options)
    session = FakeSession(*answers, clock=clock)
    fetcher._session = session
    return fetcher, session


def port_of(server: FixtureServer) -> str:
    return server.url.rsplit(":", 1)[1]


def test_the_tool_and_the_client_read_one_host_from_an_address_with_a_backslash(
    serve, novel_test
):
    target = serve(Reply(body=b"x"))
    start = serve(moved(f"http://evil.test:{port_of(target)}\\@127.0.0.1/x"))
    fetcher, sleeps = quiet_fetcher(delay=0.1)

    assert fetcher.text(f"http://evil.test:{port_of(start)}/a") == "x"

    assert set(novel_test) == {"evil.test"}
    assert target.paths == ["/robots.txt", "/%5C@127.0.0.1/x"]
    assert sleeps == [0.5, 0.5, 0.5]

    def respond(path: str) -> Reply:
        if path == "/robots.txt":
            return Reply(status=404)
        if path == "/a":
            return moved(f"http://127.0.0.1:{port_of(local)}\\@evil.test/x")
        return Reply(body=b"y")

    novel_test.clear()
    local = FixtureServer(respond).start()
    try:
        assert fetcher.text(local.url + "/a") == "y"
    finally:
        local.close()

    assert set(novel_test) == {"127.0.0.1"}
    assert local.paths == ["/robots.txt", "/a", "/%5C@evil.test/x"]


def test_an_ipv6_address_of_this_machine_passes_the_check():
    fetcher, session = replaced(
        answer(404), answer(body=b"a"), answer(body=b"b"), delay=0
    )

    assert fetcher.content("http://[::1]:8000/a") == b"a"
    assert fetcher.content("http://[::1]:8000/b") == b"b"

    assert session.starts == [
        (0.0, "http://[::1]:8000/robots.txt"),
        (0.0, "http://[::1]:8000/a"),
        (0.0, "http://[::1]:8000/b"),
    ]


@pytest.mark.parametrize(
    "location",
    [
        "http://user:pass@127.0.0.1:{port}/z",
        "http://u@127.0.0.1:{port}/z",
        "http://evil.test%40@127.0.0.1:{port}/z",
    ],
)
def test_a_redirect_to_an_address_with_a_user_name_gets_no_request(
    serve, novel_test, location
):
    target = serve(Reply(body=b"late"))
    start = serve(moved(location.format(port=port_of(target))))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.text(start.url + "/a")

    assert not isinstance(raised.value, BlockedError)
    assert raised.value.url == start.url + "/a"
    assert "a user name or a password" in raised.value.reason
    assert start.paths == ["/robots.txt", "/a"]
    assert target.paths == []
    assert set(novel_test) == {"127.0.0.1"}


@pytest.mark.parametrize(
    "location",
    [
        "file:///etc/passwd",
        "FILE:///etc/hosts",
        "file://localhost/etc/passwd",
        "ftp://127.0.0.1/x",
        "mailto:a@b.test",
        "data:text/plain,hi",
        "javascript:alert(1)",
    ],
)
def test_a_redirect_to_a_scheme_that_is_not_http_gets_no_request(serve, location):
    page = serve(moved(location), Reply(body=b"late"))
    rules = serve(Reply(body=b"late"), robots=moved(location))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.text(page.url + "/a")
    with pytest.raises(RobotsError) as robots_raised:
        fetcher.text(rules.url + "/a")

    assert not isinstance(raised.value, BlockedError)
    assert raised.value.url == page.url + "/a"
    assert location in raised.value.reason
    assert "http:// or https://" in raised.value.reason
    assert robots_raised.value.reason.startswith("could not be read: ")
    assert "http:// or https://" in robots_raised.value.reason
    assert page.paths == ["/robots.txt", "/a"]
    assert rules.paths == ["/robots.txt"]


@pytest.mark.parametrize("location", ["http://a..b/x", f"http://{'a' * 64}.test/x"])
def test_a_redirect_to_a_host_name_that_is_not_valid_stops_with_a_fetch_error(
    serve, novel_test, location
):
    server = serve(moved(location), Reply(body=b"late"))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/a")

    assert not isinstance(raised.value, BlockedError)
    assert raised.value.url == server.url + "/a"
    assert "connection" not in raised.value.reason
    assert server.paths == ["/robots.txt", "/a"]
    assert set(novel_test) == {"127.0.0.1"}


@pytest.mark.parametrize(
    ("read", "address"),
    [
        (Fetcher.content, "http://[::1"),
        (Fetcher.text, "http:///nohost"),
        (Fetcher.content, "http://127.0.0.1:abc/x"),
        (Fetcher.text, "ftp://127.0.0.1/x"),
    ],
)
def test_an_address_that_cannot_be_read_stops_with_a_fetch_error(
    novel_test, read, address
):
    fetcher, sleeps = quiet_fetcher(delay=0)

    with pytest.raises(FetchError) as raised:
        read(fetcher, address)

    assert not isinstance(raised.value, BlockedError)
    assert raised.value.url == address
    assert novel_test == []
    assert sleeps == []


@pytest.mark.parametrize("robots_fails", [True, False])
def test_an_address_error_of_the_client_at_connect_time_is_a_fetch_error(
    robots_fails,
):
    error = LocationParseError("'a..b', label empty or too long")
    answers = (error,) if robots_fails else (answer(404), error)
    fetcher, _ = replaced(*answers, delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.content("http://novel.test/a")

    assert isinstance(raised.value, RobotsError) == robots_fails
    assert raised.value.reason.endswith("the tool cannot read the address")


HOSTILE_LOCATIONS = [
    b"\xe9",
    b"\xff\xfe/x",
    "http://[::1",
    "",
    "novel.test/x",
    "no-scheme/x",
    "//other.test:{port}/x",
    "\\\\other.test:{port}/x",
    "//127.0.0.1:{closed}/x",
    "file:///etc/passwd",
    "file://localhost/etc/passwd",
    "FILE:///etc/hosts",
    "ftp://novel.test:{port}/x",
    "ftp://127.0.0.1:{port}/x",
    "mailto:a@b.test",
    "data:text/plain,hi",
    "javascript:alert(1)",
    "http:///nohost",
    "http://a..b:{port}/x",
    f"http://{'a' * 64}.test:{{port}}/x",
    "http://novel.test:99999999/x",
    "http://novel.test:abc/x",
    "http://127.0.0.1:99999999/x",
    "http://127.0.0.1:abc/x",
    "http://ex ample.test:{port}/x",
    "http://℀.test:{port}/x",
    "http:\\\\127.0.0.1:{port}\\x",
    "/\\/127.0.0.2:{port}/x",
    "http://user:pass@127.0.0.1:{port}/z",
]


@pytest.mark.parametrize("location", HOSTILE_LOCATIONS)
def test_each_hostile_location_gives_a_fetch_error_or_an_answer(
    serve, novel_test, closed_port_url, location
):
    target = serve(Reply(body=b"z"))
    closed = closed_port_url.rsplit(":", 1)[1]
    raw = (
        location
        if isinstance(location, bytes)
        else location.replace("{port}", port_of(target))
        .replace("{closed}", closed)
        .encode()
    )
    start = serve(moved(raw.decode("latin-1")), Reply(body=b"z"))
    fetcher, _ = quiet_fetcher(delay=0, timeout=2.0)

    try:
        assert fetcher.content(start.url + "/a") == b"z"
    except FetchError:
        pass


def test_a_redirect_from_http_to_https_on_one_host_waits_the_interval():
    fetcher, session = replaced(
        answer(404),
        answer(301, location="https://novel.test/a"),
        answer(404),
        answer(body=b"a"),
        delay=1.0,
    )

    assert fetcher.content("http://novel.test/a") == b"a"

    assert session.starts == [
        (0.0, "http://novel.test/robots.txt"),
        (1.0, "http://novel.test/a"),
        (2.0, "https://novel.test/robots.txt"),
        (3.0, "https://novel.test/a"),
    ]


def test_one_host_in_capital_letters_or_with_its_default_port_is_the_same_origin():
    fetcher, session = replaced(
        answer(404),
        answer(302, location="http://NOVEL.test/b"),
        answer(body=b"b"),
        answer(302, location="http://novel.test:80/b"),
        answer(body=b"b"),
        delay=1.0,
    )

    assert fetcher.content("http://novel.test/a") == b"b"
    assert fetcher.content("http://novel.test/c") == b"b"

    assert session.starts == [
        (0.0, "http://novel.test/robots.txt"),
        (1.0, "http://novel.test/a"),
        (2.0, "http://novel.test/b"),
        (3.0, "http://novel.test/c"),
        (4.0, "http://novel.test:80/b"),
    ]


def test_the_origin_of_an_address_ignores_the_letter_case_and_the_default_port():
    assert same_origin("HTTP://H/x", "http://h/y")
    assert same_origin("https://h:443/x", "https://h/y")
    assert not same_origin("http://h/x", "https://h/x")
    assert not same_origin("http://h:8080/x", "http://h/x")
    assert not same_origin("http://h:443/x", "https://h/x")
    with pytest.raises(FetchError):
        same_origin("http://[::1", "http://h/x")


def test_the_largest_crawl_delay_of_two_origins_of_one_host_applies():
    fetcher, session = replaced(
        answer(body=b"User-agent: *\nCrawl-delay: 3\n"),
        answer(body=b"a"),
        answer(body=b"User-agent: *\nCrawl-delay: 2\n"),
        answer(body=b"b"),
        answer(body=b"c"),
        delay=0,
    )

    fetcher.content("http://novel.test/a")
    fetcher.content("https://novel.test/b")
    fetcher.content("http://novel.test/c")

    assert [start for start, _ in session.starts] == [0.0, 3.0, 6.0, 9.0, 12.0]


def prepared(url: str) -> str:
    request = requests.PreparedRequest()
    request.prepare_url(url, None)
    return request.url


SECRET = robots("User-agent: *\nDisallow: /secret\n")


@pytest.mark.parametrize(
    ("path", "sent"),
    [
        ("/a/%2e%2e/secret/page", None),
        ("/a/.%2E/secret/page", None),
        ("/%2e%2e/secret/page", None),
        ("/secret/%2e/page", None),
        ("/a/%2e/secret/page", "/a/secret/page"),
    ],
)
def test_an_encoded_dot_part_does_not_pass_a_robots_txt_rule(serve, path, sent):
    server = serve(Reply(body=b"open"), robots=SECRET)
    fetcher, _ = quiet_fetcher(delay=0)

    if sent is None:
        with pytest.raises(RobotsError) as raised:
            fetcher.text(server.url + path)
        assert raised.value.url == server.url + "/secret/page"
        assert server.paths == ["/robots.txt"]
    else:
        assert fetcher.text(server.url + path) == "open"
        assert server.paths == ["/robots.txt", sent]


def test_a_redirect_to_an_encoded_dot_part_does_not_pass_a_robots_txt_rule(serve):
    server = serve(moved("/a/%2e%2e/secret/page"), Reply(body=b"late"), robots=SECRET)
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/start")

    assert raised.value.url == server.url + "/secret/page"
    assert server.paths == ["/robots.txt", "/start"]


@pytest.mark.parametrize(
    ("path", "sent"),
    [("/secret#x", None), ("/file.pdf#page=2", None), ("/open#x", "/open")],
)
def test_a_fragment_does_not_change_the_robots_txt_decision(serve, path, sent):
    rules = robots("User-agent: *\nDisallow: /secret$\nDisallow: /*.pdf$\n")
    server = serve(Reply(body=b"open"), robots=rules)
    fetcher, _ = quiet_fetcher(delay=0)

    if sent is None:
        with pytest.raises(RobotsError):
            fetcher.text(server.url + path)
        assert server.paths == ["/robots.txt"]
    else:
        assert fetcher.text(server.url + path) == "open"
        assert server.paths == ["/robots.txt", sent]


PATH_FORMS = [
    "/a/%2e%2e/secret/page",
    "/a/.%2E/secret/page",
    "/a/%2e/secret/page",
    "/%2e%2e/secret/page",
    "/secret/%2e/page",
    "/a/%2e%2e/%2e%2e/%2e%2e/x",
    "/%2E%2E",
    "/a/%2e%2e",
    "/%2e%2e%2e%2e/x",
    "/a/b/%2e%2e%2f%2e%2e/c",
    "/a/../b",
    "/a/./b",
    "/a//b",
    "/x y",
    "/x%20y",
    "/x\\y",
    "/%7Euser/%41",
    "/a/%252e%252e/b",
    "/.%252e/x",
    "/%25%32%65",
    "/a/..%2Fb",
    "/x?q=%2e%2e/y",
    "/x?q=a b#f",
    "/x?",
    "/x?#",
    "/x#f",
    "/x#f#g",
    "/[x]",
    "/x;p",
    "/x;",
    "/x;?q=1",
    "/%23x",
    "/x?%23",
    "/caf\xe9",
]


@pytest.mark.parametrize("path", PATH_FORMS)
def test_the_request_has_the_text_that_the_tool_checked(serve, monkeypatch, path):
    server = serve(Reply(body=b"open"))
    checked: list[str] = []
    given: list[str] = []
    sent: list[str] = []
    can_fetch = RobotFileParser.can_fetch
    get = requests.Session.get
    send = requests.Session.send

    def check(self, agent, url):
        checked.append(url)
        return can_fetch(self, agent, url)

    def take(self, url, **options):
        given.append(url)
        return get(self, url, **options)

    def prepare_and_send(self, request, **options):
        sent.append(request.url)
        return send(self, request, **options)

    monkeypatch.setattr(RobotFileParser, "can_fetch", check)
    monkeypatch.setattr(requests.Session, "get", take)
    monkeypatch.setattr(requests.Session, "send", prepare_and_send)
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + path) == "open"

    (address,) = checked
    target = server.paths[-1]
    assert server.paths == ["/robots.txt", target]
    assert given == sent == [server.url + "/robots.txt", address]
    parts = urlsplit(address)
    assert target.partition("?")[::2] == (parts.path, parts.query), (target, address)


@pytest.mark.parametrize(
    "address",
    [
        "http://A.TEST./x",
        "HTTP://a.test:80/x",
        "https://a.test:443/x",
        "http://caf\xe9.test/x",
        "http://[::1]:8000/x",
        "http://%61.test/x",
        "http://127.0.0.%31/x",
        "http://a.test%2e/x",
        "http://Localhost.:8000/x",
        "http://a.test",
        "http://a.test?q",
        "http://a.test#f",
        *(f"http://a.test{path}" for path in PATH_FORMS),
    ],
)
def test_the_client_makes_the_same_text_again_from_a_normal_form(address):
    fetcher, session = replaced(answer(404), answer(body=b"page"), delay=0)

    assert fetcher.content(address) == b"page"

    rules, page = session.urls
    for normal in (rules, page):
        assert "#" not in normal
        assert prepared(normal) == normal
    assert urlsplit(rules)[1:3] == (urlsplit(page).netloc, "/robots.txt")


def test_an_address_that_does_not_settle_stops_with_a_fetch_error(
    serve, novel_test, monkeypatch
):
    server = serve(Reply(body=b"late"))
    prepare_url = requests.PreparedRequest.prepare_url

    def drift(self, url, params):
        prepare_url(self, url, params)
        self.url += "a"

    monkeypatch.setattr(requests.PreparedRequest, "prepare_url", drift)
    fetcher, sleeps = quiet_fetcher(delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/x")

    assert not isinstance(raised.value, BlockedError)
    assert raised.value.url == server.url + "/x"
    assert raised.value.reason == "the tool cannot read the address"
    assert server.paths == []
    assert novel_test == []
    assert sleeps == []


def test_a_host_name_with_a_dot_at_its_end_is_the_same_host():
    fetcher, session = replaced(
        answer(404), answer(body=b"a"), answer(body=b"b"), delay=1.0
    )

    assert fetcher.content("http://novel.test/a") == b"a"
    assert fetcher.content("http://novel.test./b") == b"b"

    assert session.starts == [
        (0.0, "http://novel.test/robots.txt"),
        (1.0, "http://novel.test/a"),
        (2.0, "http://novel.test./b"),
    ]
    assert same_origin("http://h./x", "http://h/y")
    assert same_origin("http://H.:80/x", "http://h/y")


def test_localhost_with_a_dot_at_its_end_is_this_machine():
    fetcher, session = replaced(
        answer(404), answer(body=b"a"), answer(body=b"b"), delay=0
    )

    assert fetcher.content("http://localhost.:8000/a") == b"a"
    assert fetcher.content("http://localhost.:8000/b") == b"b"

    assert session.starts == [
        (0.0, "http://localhost.:8000/robots.txt"),
        (0.0, "http://localhost.:8000/a"),
        (0.0, "http://localhost.:8000/b"),
    ]


@pytest.mark.parametrize("entry", ["machine 127.0.0.1", "default"])
def test_the_tool_sends_no_password_from_a_netrc_file(
    serve, tmp_path, monkeypatch, entry
):
    netrc = tmp_path / "netrc"
    netrc.write_text(f"{entry} login reader password hidden\n")
    monkeypatch.setenv("NETRC", str(netrc))
    server = serve(Reply(body=b"open"))
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/a") == "open"

    assert server.paths == ["/robots.txt", "/a"]
    assert server.authorizations == [None, None]


def test_the_tool_sends_its_requests_through_the_proxy_of_the_environment(
    serve, novel_test, monkeypatch
):
    proxy = serve(Reply(status=404), Reply(body=b"open"))
    monkeypatch.setenv("http_proxy", proxy.url)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    site = f"http://novel.test:{port_of(proxy)}"
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(site + "/a") == "open"

    assert proxy.paths == [site + "/robots.txt", site + "/a"]
    assert set(novel_test) == {"127.0.0.1"}


@pytest.mark.parametrize(
    "path", ["/x;", "/x;?q=1", "/x;p", "/a/%2e%2e/b", "/x#f", "//x"]
)
def test_a_request_through_a_proxy_has_the_text_that_the_tool_checked(
    serve, novel_test, monkeypatch, path
):
    proxy = serve(Reply(status=404), Reply(body=b"open"))
    monkeypatch.setenv("http_proxy", proxy.url)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    checked: list[str] = []
    can_fetch = RobotFileParser.can_fetch

    def check(self, agent, url):
        checked.append(url)
        return can_fetch(self, agent, url)

    monkeypatch.setattr(RobotFileParser, "can_fetch", check)
    site = f"http://novel.test:{port_of(proxy)}"
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(site + path) == "open"

    assert proxy.paths == [site + "/robots.txt", *checked]


TOO_SLOW = "asks for more than 120 seconds between two requests"


@pytest.mark.parametrize("value", ["121", "120.5", "10000000000"])
def test_a_crawl_delay_above_the_limit_stops_before_the_first_page_request(
    serve, value
):
    rules = robots(f"User-agent: *\nCrawl-delay: {value}\n")
    server = serve(Reply(body=b"late"), robots=rules)
    fetcher, sleeps = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/a")

    assert raised.value.reason == TOO_SLOW
    assert server.paths == ["/robots.txt"]
    assert sleeps == []


def test_a_crawl_delay_at_the_limit_is_used():
    fetcher, session = replaced(
        answer(body=b"User-agent: *\nCrawl-delay: 120\n"), answer(body=b"a"), delay=0
    )

    assert fetcher.content("http://novel.test/a") == b"a"

    assert [start for start, _ in session.starts] == [0.0, 120.0]


def test_a_crawl_delay_above_the_limit_changes_no_interval():
    fetcher, session = replaced(
        answer(body=b"User-agent: *\nCrawl-delay: 300\n"),
        answer(404),
        answer(body=b"a"),
        answer(body=b"b"),
        delay=1.0,
    )

    with pytest.raises(RobotsError):
        fetcher.content("https://novel.test/a")
    assert fetcher.content("http://novel.test/a") == b"a"
    assert fetcher.content("http://novel.test/b") == b"b"

    assert session.starts == [
        (0.0, "https://novel.test/robots.txt"),
        (1.0, "http://novel.test/robots.txt"),
        (2.0, "http://novel.test/a"),
        (3.0, "http://novel.test/b"),
    ]


CAFE = "User-agent: *\nDisallow: /café\n".encode()
UNUSABLE = "could not be read: the tool cannot use the content of the file"


@pytest.mark.parametrize(
    "content_type",
    [
        None,
        "text/plain",
        "text/plain; charset=iso-8859-1",
        "text/plain; charset=utf-16",
        "text/plain; charset=undefined",
        "text/plain; charset=idna",
        "text/html",
    ],
)
def test_a_robots_txt_file_is_read_as_utf_8_whatever_the_headers_say(
    serve, content_type
):
    headers = {} if content_type is None else {"Content-Type": content_type}
    server = serve(Reply(body=b"late"), robots=Reply(body=CAFE, headers=headers))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/café")

    assert raised.value.reason == "does not permit this address"
    assert server.paths == ["/robots.txt"]


@pytest.mark.parametrize("agent", ["*", "lightnovel-get"])
def test_a_byte_order_mark_at_the_start_of_a_robots_txt_file_is_ignored(serve, agent):
    rules = f"\N{BYTE ORDER MARK}User-agent: {agent}\nDisallow: /private\n".encode()
    utf_8 = {"Content-Type": "text/plain; charset=utf-8"}
    server = serve(Reply(body=b"late"), robots=Reply(body=rules, headers=utf_8))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError):
        fetcher.text(server.url + "/private")

    assert server.paths == ["/robots.txt"]


def test_a_byte_that_is_not_utf_8_in_a_robots_txt_rule_stays_that_byte(serve):
    rules = Reply(
        body=b"User-agent: *\nDisallow: /caf\xe9\n",
        headers={"Content-Type": "text/plain"},
    )
    server = serve(Reply(body=b"open"), robots=rules)
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError):
        fetcher.text(server.url + "/caf%E9")
    assert fetcher.text(server.url + "/caf%C3%A9") == "open"

    assert server.paths == ["/robots.txt", "/caf%C3%A9"]


@pytest.mark.parametrize(
    ("rules", "reason"),
    [
        (b"User-agent: *\nCrawl-delay: 1" + b"0" * 400 + b"\n", TOO_SLOW),
        (b"User-agent: *\nCrawl-delay: 1" + b"0" * 400 + b".5\n", TOO_SLOW),
        (b"User-agent: *\nCrawl-delay: " + b"7" * 5000 + b"\n", UNUSABLE),
        (b"User-agent: otherbot\nRequest-rate: 1/" + b"7" * 5000 + b"\n", UNUSABLE),
    ],
    ids=["C 401 digits", "D 401 digits and .5", "E 5000 digits", "E2 request rate"],
)
def test_a_number_that_the_tool_cannot_use_in_a_robots_txt_file_stops_the_run(
    serve, rules, reason
):
    plain = {"Content-Type": "text/plain"}
    server = serve(Reply(body=b"late"), robots=Reply(body=rules, headers=plain))
    fetcher, sleeps = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/x")

    assert raised.value.reason == reason
    assert server.paths == ["/robots.txt"]
    assert sleeps == []


LINE_ENDS = [
    *(b"\n", b"\r\n", b"\r", b"\x0b", b"\x0c", b"\x1c", b"\x1d", b"\x1e"),
    *(
        end.encode()
        for end in ("\x85", "\N{LINE SEPARATOR}", "\N{PARAGRAPH SEPARATOR}")
    ),
]
BYTE_ORDER_MARK = "\N{BYTE ORDER MARK}".encode()
RULE_PATHS = [
    *(b"", b"/", b"/x", b"/*", b"/*.pdf$", b"/a$b", b"/$", b"$", b"*", b"/a*b**c"),
    *(b"/caf\xe9", "/café".encode(), b"/%E9", b"/%e9", b"/%zz", b"/%", b"/%2F"),
    *(b"/x?q=%2e", b"/private", b"/\x00", b"\xff\xfe", b"/" + b"*a" * 300),
]
PAGE_PATHS = [
    *("/x", "/", "/caf%E9", "/caf%C3%A9", "/private", "/a*b", "/x.pdf"),
    *("/%2e%2e/x", "/x?q=..", "/%25", "/a$b", "/robots.txt"),
]


def a_number(rng: random.Random) -> bytes:
    size = rng.choice([1, 2, 3, 4, 120, 400, 4300, 4301, 6000])
    digits = bytes(rng.choice(b"0123456789") for _ in range(size))
    return rng.choice(
        [
            *(digits, digits + b".5", b"." + digits, digits + b".", b"0." + digits),
            *(b"-" + digits, b"+" + digits, digits + b"e3", b"1e400", b"inf", b"nan"),
            *(b"0x1F", b"12abc", b"", b" ", b"120", b"120.0", b"120.5", b"121"),
            *("١٢".encode(), "١٢٠.٥".encode(), "１２".encode(), "²".encode()),
            *(digits + b"/" + digits, b"1/0", b"/", digits + b"/"),
        ]
    )


def a_robots_line(rng: random.Random) -> bytes:
    agent = rng.choice([b"*", b"lightnovel-get", b"LightNovel-Get/1.0", b"otherbot"])
    choice = rng.randrange(9)
    if choice == 0:
        return rng.choice([b"User-agent: ", b"user-agent:", b"USER-AGENT : "]) + agent
    if choice == 1:
        field = rng.choice([b"Disallow: ", b"Allow: ", b"disallow:"])
        return field + rng.choice(RULE_PATHS)
    if choice == 2:
        return rng.choice([b"Crawl-delay: ", b"crawl-delay :"]) + a_number(rng)
    if choice == 3:
        return b"Request-rate: " + a_number(rng)
    if choice == 4:
        return rng.choice([b"# a comment", b"Sitemap: /s.xml", b"Host: a.test", b""])
    if choice == 5:
        return bytes(rng.randrange(256) for _ in range(rng.randrange(40)))
    if choice == 6:
        return rng.choice([b"Disallow /x", b":", b"::", b"\x00", b"Crawl-delay"])
    if choice == 7:
        return b"Crawl-delay: " + a_number(rng) + b" # " + a_number(rng)
    return a_number(rng)


def a_robots_file(rng: random.Random) -> bytes:
    content = b""
    for _ in range(rng.randrange(12)):
        content += a_robots_line(rng) + rng.choice(LINE_ENDS)
        if rng.random() < 0.1:
            content += BYTE_ORDER_MARK
        if rng.random() < 0.05:
            content += b"\x00"
    if rng.random() < 0.1:
        at = rng.randrange(len(content) + 1)
        content = content[:at] + BYTE_ORDER_MARK + content[at:]
    if rng.random() < 0.3:
        content = BYTE_ORDER_MARK * rng.randrange(1, 3) + content
    return content


def test_no_content_of_a_robots_txt_file_gives_an_error_that_is_not_a_robots_error():
    rng = random.Random(20261207)
    results: set[str] = set()

    for _ in range(300):
        fetcher, _ = replaced(
            answer(body=a_robots_file(rng)), answer(body=b"page"), delay=0
        )
        try:
            assert fetcher.text("http://novel.test" + rng.choice(PAGE_PATHS)) == "page"
            results.add("answer")
        except RobotsError as error:
            results.add(error.reason)

    assert {"answer", "does not permit this address", UNUSABLE, TOO_SLOW} <= results


UNREADABLE_ANSWER = "the site sent an answer that the tool cannot read"
UNREADABLE_ANSWERS = pytest.mark.parametrize(
    "reply",
    [
        Reply(body=b"hello", headers={"Content-Length": "5, 6"}),
        Reply(body=b"hello", headers={"Content-Encoding": "gzip"}),
        Reply(body=b"hello", headers={"Content-Encoding": "deflate"}),
    ],
    ids=["Content-Length 5, 6", "gzip", "deflate"],
)


@UNREADABLE_ANSWERS
def test_an_answer_that_the_client_cannot_read_gives_a_true_cause(serve, reply):
    server = serve(reply, Reply(body=b"late"))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/page")

    assert type(raised.value) is FetchError
    assert raised.value.reason == UNREADABLE_ANSWER
    assert server.paths == ["/robots.txt", "/page"]


@UNREADABLE_ANSWERS
def test_a_robots_txt_answer_that_the_client_cannot_read_gives_a_true_cause(
    serve, reply
):
    server = serve(Reply(body=b"late"), robots=reply)
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/page")

    assert raised.value.reason == "could not be read: " + UNREADABLE_ANSWER
    assert server.paths == ["/robots.txt"]


@pytest.mark.parametrize("robots_fails", [True, False])
def test_an_error_of_the_client_that_the_tool_does_not_know_gets_no_python_text(
    robots_fails,
):
    error = requests.RequestException("a text of the client library")
    answers = (error,) if robots_fails else (answer(404), error)
    fetcher, _ = replaced(*answers, delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.content("http://novel.test/a")

    start = "could not be read: " if robots_fails else ""
    assert raised.value.reason == start + UNREADABLE_ANSWER


@pytest.mark.parametrize(
    ("value", "bot_check"),
    [
        ("challenge, challenge", True),
        ("Challenge , other", True),
        ("other,CHALLENGE", True),
        ("challenged", False),
        ("no-challenge", False),
        ("other", False),
    ],
)
def test_classify_reads_each_value_of_a_cf_mitigated_header(value, bot_check):
    decision = classify(200, {"cf-mitigated": value}, PAGE, PAGE, "<p>Chapter</p>")

    if bot_check:
        assert isinstance(decision, BotCheckError)
    else:
        assert decision is None


def test_a_cf_mitigated_header_that_comes_two_times_is_a_bot_check(serve):
    two_times = (("cf-mitigated", "challenge"),) * 2
    server = serve(Reply(body=b"page", repeated_headers=two_times), Reply(body=b"late"))
    fetcher, _ = quiet_fetcher(delay=0)

    with pytest.raises(BotCheckError):
        fetcher.text(server.url + "/page")

    assert server.paths == ["/robots.txt", "/page"]


@pytest.mark.parametrize("charset", ["undefined", "idna"])
def test_a_charset_that_python_cannot_use_gives_the_page_as_utf_8(serve, charset):
    page = Reply(
        body="café".encode(), headers={"Content-Type": f"text/html; charset={charset}"}
    )
    server = serve(page)
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/page") == "café"


CODEC_NAMES = sorted(
    {
        *aliases,
        *aliases.values(),
        *(module.name for module in pkgutil.iter_modules(encodings.__path__)),
    }
)


@pytest.mark.parametrize(
    "charset",
    [*CODEC_NAMES, "", "x" * 5000, "utf\x00-8"],
    ids=lambda charset: ascii(charset[:20]),
)
def test_no_charset_of_a_page_gives_an_error(charset):
    page = answer(body=b"\xff\xfe\x00+AGE-\x80 caf\xc3\xa9 \xe9\xc3")
    page.headers["Content-Type"] = f"text/html; charset={charset}"
    page.encoding = requests.utils.get_encoding_from_headers(page.headers)
    fetcher, _ = replaced(answer(404), page, delay=0)

    assert isinstance(fetcher.text("http://novel.test/page"), str)


def test_a_charset_that_python_can_use_is_used(serve):
    latin_1 = {"Content-Type": "text/html; charset=iso-8859-1"}
    server = serve(Reply(body=b"\xe9", headers=latin_1))
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/page") == "é"


@pytest.mark.parametrize(
    ("address", "starts"),
    [
        (
            "http://novel.test\\@127.0.0.1/a",
            [
                (0.0, "http://novel.test/robots.txt"),
                (0.5, "http://novel.test/%5C@127.0.0.1/a"),
            ],
        ),
        (
            "http://127.0.0.1\\@novel.test/a",
            [
                (0.0, "http://127.0.0.1/robots.txt"),
                (0.0, "http://127.0.0.1/%5C@novel.test/a"),
            ],
        ),
    ],
)
def test_the_floor_of_the_first_address_reads_the_host_of_the_normal_form(
    address, starts
):
    fetcher, session = replaced(answer(404), answer(body=b"a"), delay=0)

    assert fetcher.content(address) == b"a"

    assert session.starts == starts


@pytest.mark.parametrize("method", ["text", "content"])
@pytest.mark.parametrize("status", [101, 102, 103, 199])
def test_an_interim_answer_is_not_a_page(status, method):
    fetcher, session = replaced(
        answer(404), answer(status), answer(body=b"late"), delay=0
    )

    with pytest.raises(FetchError) as raised:
        getattr(fetcher, method)("http://novel.test/page")

    assert type(raised.value) is FetchError
    assert raised.value.reason == UNREADABLE_ANSWER
    assert raised.value.url == "http://novel.test/page"
    assert session.urls == ["http://novel.test/robots.txt", "http://novel.test/page"]


@pytest.mark.parametrize("status", [101, 103, 199])
def test_an_interim_answer_for_robots_txt_stops_the_run(status):
    fetcher, session = replaced(answer(status), answer(body=b"late"), delay=0)

    with pytest.raises(RobotsError) as raised:
        fetcher.text("http://novel.test/page")

    assert raised.value.reason == "could not be read: " + UNREADABLE_ANSWER
    assert session.urls == ["http://novel.test/robots.txt"]


@pytest.mark.parametrize("host", ["other.test", "novel.test"])
def test_an_interim_answer_for_the_target_of_a_redirect_names_the_target(host):
    target = f"http://{host}/next"
    rules = [answer(404)] if host != "novel.test" else []
    fetcher, session = replaced(
        answer(404),
        answer(302, location=target),
        *rules,
        answer(103),
        answer(body=b"late"),
        delay=0,
    )

    with pytest.raises(FetchError) as raised:
        fetcher.text("http://novel.test/page")

    assert type(raised.value) is FetchError
    assert raised.value.reason == UNREADABLE_ANSWER
    assert raised.value.url == target
    assert session.urls == [
        "http://novel.test/robots.txt",
        "http://novel.test/page",
        *([f"http://{host}/robots.txt"] if rules else []),
        target,
    ]


def test_an_interim_answer_for_the_target_of_a_robots_txt_redirect_stops_the_run():
    fetcher, session = replaced(
        answer(302, location="http://other.test/robots.txt"),
        answer(103),
        answer(body=b"late"),
        delay=0,
    )

    with pytest.raises(RobotsError) as raised:
        fetcher.text("http://novel.test/page")

    assert raised.value.reason == "could not be read: " + UNREADABLE_ANSWER
    assert session.urls == [
        "http://novel.test/robots.txt",
        "http://other.test/robots.txt",
    ]


@pytest.mark.parametrize(
    ("statuses", "stop"),
    [((404, 103, 200), FetchError), ((103, 404, 200), RobotsError)],
)
def test_the_request_after_an_interim_answer_keeps_the_interval(statuses, stop):
    answers = [answer(status, b"page" if status == 200 else b"") for status in statuses]
    fetcher, session = replaced(*answers, delay=2)

    with pytest.raises(FetchError) as raised:
        fetcher.text("http://novel.test/a")
    page = fetcher.text("http://novel.test/b")

    assert type(raised.value) is stop
    assert raised.value.reason.endswith(UNREADABLE_ANSWER)
    assert page == "page"
    assert session.clock.sleeps == [2.0, 2.0]


EARLY_HINTS = b"HTTP/1.1 103 Early Hints\r\nLink: </s.css>; rel=preload\r\n\r\n"
DISALLOW_ALL = b"User-agent: *\nDisallow: /\n"


def interim(status: int) -> bytes:
    return f"HTTP/1.1 {status} Interim\r\nLink: </s.css>; rel=preload\r\n\r\n".encode()


def raw_answer(body: bytes, status: str = "200 OK", headers: str = "") -> bytes:
    head = f"HTTP/1.1 {status}\r\n{headers}Content-Length: {len(body)}\r\n\r\n"
    return head.encode() + body


class RawServer:
    def __init__(self, respond: Callable[[str], tuple[bytes, bytes]]) -> None:
        self.requests: list[tuple[int, str]] = []
        self.headers: list[dict[str, str]] = []
        self._respond = respond
        self._lock = threading.Lock()
        self._listener = socket.create_server(("127.0.0.1", 0))
        self._listener.settimeout(0.1)
        self.url = f"http://127.0.0.1:{self._listener.getsockname()[1]}"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        for number in itertools.count(1):
            try:
                connection, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            threading.Thread(
                target=self._serve, args=(connection, number), daemon=True
            ).start()

    def _serve(self, connection: socket.socket, number: int) -> None:
        connection.settimeout(10)
        held = b""
        with connection:
            for path, headers in requests_of(connection):
                with self._lock:
                    self.requests.append((number, path))
                    self.headers.append(headers)
                now, later = self._respond(path)
                connection.sendall(held + now)
                held = later

    def close(self) -> None:
        self._listener.close()


def requests_of(connection: socket.socket) -> Iterator[tuple[str, dict[str, str]]]:
    buffer = b""
    while True:
        while b"\r\n\r\n" not in buffer:
            try:
                data = connection.recv(65536)
            except OSError:
                return
            if not data:
                return
            buffer += data
        head, _, buffer = buffer.partition(b"\r\n\r\n")
        line, *fields = head.decode("latin-1").split("\r\n")
        yield line.split(" ")[1], dict(field.split(": ", 1) for field in fields)


@pytest.fixture
def raw_serve() -> Iterator[Callable[..., RawServer]]:
    servers: list[RawServer] = []

    def start(respond: Callable[[str], tuple[bytes, bytes]]) -> RawServer:
        servers.append(RawServer(respond))
        return servers[-1]

    yield start
    for server in servers:
        server.close()


def test_a_103_before_a_robots_txt_file_stops_the_run(raw_serve):
    def respond(path: str) -> tuple[bytes, bytes]:
        if path == "/robots.txt":
            return EARLY_HINTS + raw_answer(DISALLOW_ALL), b""
        return raw_answer(b"page"), b""

    server = raw_serve(respond)
    fetcher, _ = quiet_fetcher(delay=0, timeout=5)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/page")

    assert raised.value.reason == "could not be read: " + UNREADABLE_ANSWER
    assert [path for _, path in server.requests] == ["/robots.txt"]


def test_a_103_before_a_block_is_not_an_empty_page(raw_serve):
    def respond(path: str) -> tuple[bytes, bytes]:
        if path == "/robots.txt":
            return raw_answer(b"", "404 Not Found"), b""
        block = raw_answer(b"", "403 Forbidden", "cf-mitigated: challenge\r\n")
        return EARLY_HINTS + block, b""

    server = raw_serve(respond)
    fetcher, _ = quiet_fetcher(delay=0, timeout=5)

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/page")

    assert raised.value.reason == UNREADABLE_ANSWER
    assert [path for _, path in server.requests] == ["/robots.txt", "/page"]


@pytest.mark.parametrize("status", [101, 102, 103, 199])
def test_the_tool_does_not_use_a_connection_again_after_an_interim_answer(
    raw_serve, status
):
    robots_requests = []

    def respond(path: str) -> tuple[bytes, bytes]:
        if path != "/robots.txt":
            return raw_answer(b"page"), b""
        robots_requests.append(path)
        if len(robots_requests) == 1:
            return interim(status), raw_answer(DISALLOW_ALL)
        return raw_answer(b"User-agent: *\nDisallow: /private\n"), b""

    server = raw_serve(respond)
    fetcher, _ = quiet_fetcher(delay=0, timeout=5)

    with pytest.raises(RobotsError) as raised:
        fetcher.text(server.url + "/page")
    assert fetcher.text(server.url + "/page") == "page"

    assert raised.value.reason == "could not be read: " + UNREADABLE_ANSWER
    first = server.requests[0][0]
    assert [path for number, path in server.requests if number == first] == [
        "/robots.txt"
    ]
    assert [path for number, path in server.requests if number != first] == [
        "/robots.txt",
        "/page",
    ]


@pytest.mark.parametrize("method", ["text", "content"])
@pytest.mark.parametrize("status", [101, 103, 199])
def test_the_tool_does_not_use_a_connection_again_after_an_interim_answer_for_a_page(
    raw_serve, status, method
):
    def respond(path: str) -> tuple[bytes, bytes]:
        if path == "/robots.txt":
            return raw_answer(b"", "404 Not Found"), b""
        if path == "/first":
            return interim(status), raw_answer(b"held")
        return raw_answer(b"second"), b""

    server = raw_serve(respond)
    fetcher, _ = quiet_fetcher(delay=0, timeout=5)
    read = getattr(fetcher, method)

    with pytest.raises(FetchError) as raised:
        read(server.url + "/first")
    second = read(server.url + "/second")

    assert type(raised.value) is FetchError
    assert raised.value.reason == UNREADABLE_ANSWER
    assert raised.value.url == server.url + "/first"
    assert second == (b"second" if method == "content" else "second")
    first = server.requests[0][0]
    assert [path for number, path in server.requests if number == first] == [
        "/robots.txt",
        "/first",
    ]
    assert [path for number, path in server.requests if number != first] == ["/second"]


def test_the_request_after_an_interim_answer_is_a_request_of_the_tool(
    raw_serve, tmp_path, monkeypatch
):
    netrc = tmp_path / "netrc"
    netrc.write_text("machine 127.0.0.1 login reader password hidden\n")
    monkeypatch.setenv("NETRC", str(netrc))

    def respond(path: str) -> tuple[bytes, bytes]:
        if path == "/robots.txt":
            return raw_answer(b"", "404 Not Found"), b""
        if path == "/first":
            return interim(103), b""
        return raw_answer(b"second"), b""

    server = raw_serve(respond)
    fetcher, _ = quiet_fetcher(delay=0, timeout=5)

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/first")

    assert raised.value.reason == UNREADABLE_ANSWER
    assert fetcher.text(server.url + "/second") == "second"
    assert [path for _, path in server.requests] == ["/robots.txt", "/first", "/second"]
    second = server.headers[2]
    assert second["User-Agent"] == f"lightnovel-get/{__version__}"
    assert "Authorization" not in second


@pytest.mark.parametrize(
    "content_type",
    [
        "text/html; charset",
        "text/html; charset:utf-8",
        "text/html; xcharset=utf-8",
        "text/html; name=charset",
        "text/charset-test",
        "text/html; charset*=utf-8''",
        "text/html; charset=",
        "charset=gbk",
    ],
)
def test_a_content_type_with_no_charset_parameter_gives_the_page_as_utf_8(
    serve, content_type
):
    page = Reply(body="Café 第一章".encode(), headers={"Content-Type": content_type})
    server = serve(page)
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/page") == "Café 第一章"


@pytest.mark.parametrize(
    "content_type",
    [
        'text/html; charset="windows-1251"',
        "text/html; charset='windows-1251'",
        "text/html; CHARSET=WINDOWS-1251",
        "text/html;charset=windows-1251",
        "text/html ; charset = windows-1251",
        "text/html; a=b; charset=windows-1251",
        "text/html; charset=utf-8; charset=windows-1251",
    ],
)
def test_a_charset_parameter_in_each_spelling_of_the_client_is_used(
    serve, content_type
):
    page = Reply(
        body="Привет".encode("windows-1251"), headers={"Content-Type": content_type}
    )
    server = serve(page)
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/page") == "Привет"


USABLE_CHARSETS = {"utf-8", "windows-1251", "gbk", "big5"}
MIXED_BODY = "Привет 中文".encode("gbk") + "é".encode()


def a_content_type(rng: random.Random) -> str:
    parameters = [
        rng.choice(["charset", "Charset", "CHARSET", "xcharset", "charset*", "name"])
        + rng.choice(["=", " = ", ":", ""])
        + rng.choice(
            ["utf-8", "windows-1251", '"gbk"', "'big5'", "undefined", "charset", ""]
        )
        for _ in range(rng.randint(1, 3))
    ]
    kind = rng.choice(["text/html", "text/plain", "application/xhtml+xml"])
    return kind + "".join(rng.choice([";", "; "]) + part for part in parameters)


def test_the_tool_and_the_client_read_the_same_charset_parameter():
    rng = random.Random(7)
    pages = []
    for _ in range(2000):
        page = answer(body=MIXED_BODY)
        page.headers["Content-Type"] = a_content_type(rng)
        page.encoding = requests.utils.get_encoding_from_headers(page.headers)
        pages.append(page)
    fetcher, _ = replaced(answer(404), *pages, delay=0)

    for page in pages:
        parameters = page.headers["Content-Type"].partition(";")[2]
        neutral = {"content-type": "application/octet-stream;" + parameters}
        name = requests.utils.get_encoding_from_headers(neutral)
        charset = name if name in USABLE_CHARSETS else "utf-8"

        assert fetcher.text("http://novel.test/page") == MIXED_BODY.decode(
            charset, "replace"
        ), page.headers["Content-Type"]


@pytest.mark.parametrize(
    ("charset", "body", "text"),
    [
        ("unicode_escape", b"a\\ud800b", "a�b"),
        ("raw_unicode_escape", b"a\\ud800b", "a�b"),
        ("utf-7", b"a+2AA-b", "a�b"),
        ("utf-8", "a😀b".encode(), "a😀b"),
        ("unicode_escape", b"a\\ud7ffb", "a\ud7ffb"),
        ("unicode_escape", b"a\\udbffb", "a\ufffdb"),
        ("unicode_escape", b"a\\udc00b", "a\ufffdb"),
        ("unicode_escape", b"a\\udfffb", "a\ufffdb"),
        ("unicode_escape", b"a\\ue000b", "a\ue000b"),
        ("unicode_escape", b"a" + b"\\ud800" + b"\\udc00" + b"b", "a\ufffd\ufffdb"),
    ],
)
def test_the_text_of_a_page_has_no_lone_surrogate(serve, charset, body, text):
    page = Reply(body=body, headers={"Content-Type": f"text/html; charset={charset}"})
    server = serve(page)
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/page") == text


@pytest.mark.parametrize(
    ("content_type", "body", "text"),
    [
        (
            "text/html; charset=gbk",
            "中文".encode("gbk") + b"\xff" + "夜灯".encode("gbk"),
            "中文\ufffd夜灯",
        ),
        (
            "text/html; charset=windows-1251",
            "Привет".encode("windows-1251") + b"\x98" + "мир".encode("windows-1251"),
            "Привет\ufffdмир",
        ),
        (
            "text/html; charset=shift_jis",
            "夜".encode("shift_jis") + b"\xff" + "灯".encode("shift_jis"),
            "夜\ufffd灯",
        ),
    ],
)
def test_a_wrong_byte_in_the_charset_of_the_header_becomes_u_fffd(
    serve, content_type, body, text
):
    server = serve(Reply(body=body, headers={"Content-Type": content_type}))
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/page") == text


@pytest.mark.parametrize("status", [404, 410, 403])
def test_a_robots_txt_body_of_a_4xx_answer_gives_no_rules(serve, status):
    rules = Reply(status=status, body=DISALLOW_ALL)
    server = serve(Reply(body=b"page"), robots=rules)
    fetcher, _ = quiet_fetcher(delay=0)

    assert fetcher.text(server.url + "/page") == "page"

    assert server.paths == ["/robots.txt", "/page"]


D0 = "Wed, 09 Dec 2026 08:00:00 GMT"
D60 = "Wed, 09 Dec 2026 08:01:00 GMT"
D200 = "Wed, 09 Dec 2026 08:03:20 GMT"
ARABIC_INDIC_09 = chr(0x0660) + chr(0x0669)


def waits_of_a_503(headers: dict[str, str]) -> tuple[list[float], list[Waiting]]:
    busy = answer(503)
    busy.headers.update(headers)
    waits: list[Waiting] = []
    fetcher, session = replaced(
        answer(404), busy, answer(body=b"page"), delay=0, on_wait=waits.append
    )

    assert fetcher.text("http://novel.test/page") == "page"

    return session.clock.sleeps, waits


@pytest.mark.parametrize(
    ("retry_after", "date", "wait"),
    [
        (D60, D0, 60.0),
        (f" {D60} ", D0, 60.0),
        ("Thu, 09 Dec 2026 08:01:00 GMT", D0, 60.0),
        (f"{D60}, {D60}", D0, None),
        (f"{D60}, 7", D0, None),
        (f"7, {D60}", D0, None),
        (f"{D60} and more", D0, None),
        (f"{D200}, {D60}", D0, None),
        ("Wed, 09 Dec 2026 08:01:00 +0000", D0, None),
        ("Wednesday, 09-Dec-26 08:01:00 GMT", D0, None),
        ("Wed Dec  9 08:01:00 2026", D0, None),
        ("09 Dec 2026 08:01:00 GMT", D0, None),
        ("wed, 09 dec 2026 08:01:00 gmt", D0, None),
        ("Wed, 31 Feb 2026 08:01:00 GMT", D0, None),
        ("Wed, 09 Dec 2026 25:01:00 GMT", D0, None),
        (D60.replace("09", ARABIC_INDIC_09), D0, None),
        (D60, f"{D0}, {D0}", None),
        (D60, f"{D0} and more", None),
        (D60, D0.replace("GMT", "+0000"), None),
        ("7", f"{D0}, {D0}", 7.0),
    ],
)
def test_a_retry_after_date_counts_only_in_the_form_of_http(retry_after, date, wait):
    sleeps, waits = waits_of_a_503({"Retry-After": retry_after, "Date": date})

    if wait is None:
        assert sleeps == [0.5, 1.0]
        assert waits == []
    else:
        assert sleeps == [0.5, wait]
        assert waits == [Waiting("http://novel.test/page", wait, "HTTP 503")]


HTTP_DATE_FORM = re.compile(
    r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), ([0-9]{2})"
    r" (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) ([0-9]{4})"
    r" ([0-9]{2}):([0-9]{2}):([0-9]{2}) GMT"
)
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec"


def a_date_value(rng: random.Random) -> str:
    def pick(right: str, *others: str) -> str:
        return right if rng.random() < 0.9 else rng.choice(others)

    seconds = f"{rng.randint(0, 1):02d}:{rng.randint(2, 39):02d}"
    parts = [
        pick("Wed", "Thu", "Wednesday", "wed", "") + pick(",", ""),
        pick("09", "9", ARABIC_INDIC_09),
        pick("Dec", "December", "12", "dec"),
        pick("2026", "26"),
        pick("08", "8", "25") + ":" + pick(seconds, seconds[:2]),
        pick("GMT", "gmt", "UTC", "+0000", "Z", ""),
    ]
    value = parts[0]
    for part in filter(None, parts[1:]):
        value += pick(" ", "  ") + part
    if rng.random() < 0.25:
        value += ", " + a_date_value(rng)
    return value


def the_wait_to(value: str) -> float | None:
    form = HTTP_DATE_FORM.fullmatch(value.strip())
    if form is None:
        return None
    day, month, year, hour, minute, second = form.groups()
    try:
        then = datetime(
            int(year),
            MONTHS.split().index(month) + 1,
            int(day),
            int(hour),
            int(minute),
            int(second),
            tzinfo=UTC,
        )
    except ValueError:
        return None
    return (then - datetime(2026, 12, 9, 8, tzinfo=UTC)).total_seconds()


def test_the_tool_reads_a_date_only_in_the_form_of_http():
    rng = random.Random(11)
    values = [a_date_value(rng) for _ in range(2000)]
    dates = 0
    for value in values:
        wait = the_wait_to(value)
        dates += wait is not None

        sleeps, waits = waits_of_a_503({"Retry-After": value, "Date": D0})

        assert sleeps == [0.5, 1.0 if wait is None else wait], value
        assert len(waits) == (wait is not None), value
    assert dates >= 100
    assert len(values) - dates >= 100


NOT_HTTP = "the address does not start with http:// or https://"
REDIRECT_TARGETS = [
    (
        "ftp://a.test/" + chr(27) + "]0;pwned" + chr(7) + chr(27) + "[2J",
        "ftp://a.test/�]0;pwned��[2J",
    ),
    ("ftp://a.test/a" + chr(0x9B) + "2Jb", "ftp://a.test/a�2Jb"),
    (
        "ftp://a.test/a" + chr(0x202E) + "b" + chr(0x2028) + "c",
        "ftp://a.test/a�b�c",
    ),
    ("ftp://a.test/第一章 é", "ftp://a.test/第一章 é"),
]


@pytest.mark.parametrize(("target", "shown"), REDIRECT_TARGETS)
@pytest.mark.parametrize("redirected", ["page", "robots.txt"])
def test_the_target_of_a_redirect_in_a_text_has_no_control_character(
    redirected, target, shown
):
    redirect = answer(302, location=target.encode().decode("latin-1"))
    first = (answer(404), redirect) if redirected == "page" else (redirect,)
    fetcher, session = replaced(*first, answer(body=b"late"), delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.text("http://novel.test/page")

    reason = f"the site sent a redirect to {shown}, and {NOT_HTTP}"
    if redirected == "page":
        assert type(raised.value) is FetchError
        assert raised.value.reason == reason
        assert session.urls == [
            "http://novel.test/robots.txt",
            "http://novel.test/page",
        ]
    else:
        assert type(raised.value) is RobotsError
        assert raised.value.reason == "could not be read: " + reason
        assert session.urls == ["http://novel.test/robots.txt"]


DAY_NAME_ROWS = [
    pytest.param(
        f"{name}, {day} Dec 2026 08:00:00 GMT",
        f"{name}, {day} Dec 2026 08:01:00 GMT",
        id=name,
    )
    for name, day in [
        ("Mon", "07"),
        ("Tue", "08"),
        ("Wed", "09"),
        ("Thu", "10"),
        ("Fri", "11"),
        ("Sat", "12"),
        ("Sun", "13"),
    ]
]
MONTH_BORDER_ROWS = [
    pytest.param(date, retry_after, id=f"{date[8:11]}-{retry_after[8:11]}")
    for date, retry_after in [
        ("Sat, 31 Jan 2026 23:59:30 GMT", "Sun, 01 Feb 2026 00:00:30 GMT"),
        ("Sat, 28 Feb 2026 23:59:30 GMT", "Sun, 01 Mar 2026 00:00:30 GMT"),
        ("Tue, 31 Mar 2026 23:59:30 GMT", "Wed, 01 Apr 2026 00:00:30 GMT"),
        ("Thu, 30 Apr 2026 23:59:30 GMT", "Fri, 01 May 2026 00:00:30 GMT"),
        ("Sun, 31 May 2026 23:59:30 GMT", "Mon, 01 Jun 2026 00:00:30 GMT"),
        ("Tue, 30 Jun 2026 23:59:30 GMT", "Wed, 01 Jul 2026 00:00:30 GMT"),
        ("Fri, 31 Jul 2026 23:59:30 GMT", "Sat, 01 Aug 2026 00:00:30 GMT"),
        ("Mon, 31 Aug 2026 23:59:30 GMT", "Tue, 01 Sep 2026 00:00:30 GMT"),
        ("Wed, 30 Sep 2026 23:59:30 GMT", "Thu, 01 Oct 2026 00:00:30 GMT"),
        ("Sat, 31 Oct 2026 23:59:30 GMT", "Sun, 01 Nov 2026 00:00:30 GMT"),
        ("Mon, 30 Nov 2026 23:59:30 GMT", "Tue, 01 Dec 2026 00:00:30 GMT"),
        ("Thu, 31 Dec 2026 23:59:30 GMT", "Fri, 01 Jan 2027 00:00:30 GMT"),
    ]
]


@pytest.mark.parametrize(("date", "retry_after"), DAY_NAME_ROWS + MONTH_BORDER_ROWS)
def test_each_day_name_and_each_month_name_of_the_form_counts(date, retry_after):
    headers = {"Retry-After": retry_after, "Date": date}

    assert classify(503, headers, PAGE, PAGE, "") == Retry(60.0)


ONE_CHANGE_CHARACTERS = [
    " ",
    chr(9),
    chr(0xA0),
    "0",
    "9",
    "A",
    "a",
    ",",
    ":",
    "-",
    chr(0x0660),
]


def values_with_one_change(value: str) -> list[str]:
    changed = []
    for place, old in enumerate(value):
        before, after = value[:place], value[place + 1 :]
        changed += [before + new + after for new in ONE_CHANGE_CHARACTERS if new != old]
        changed.append(before + after)
    for place in range(len(value) + 1):
        changed += [
            value[:place] + new + value[place:] for new in ONE_CHANGE_CHARACTERS
        ]
    return changed


def test_a_date_with_one_changed_character_counts_only_in_the_form_of_http():
    values = values_with_one_change(D60)
    wrong = []
    dates = 0
    for value in values:
        wait = the_wait_to(value)
        dates += wait is not None
        expected = Retry(None if wait is None else max(0.0, wait))

        got = classify(503, {"Retry-After": value, "Date": D0}, PAGE, PAGE, "")

        if got != expected:
            wrong.append((value, got, expected))
    assert wrong == []
    assert dates >= 15
    assert len(values) - dates >= 500


def code_point_blocks() -> Iterator[str]:
    for start in range(0, 0x110000, 4096):
        numbers = range(start, start + 4096)
        yield "".join(chr(n) for n in numbers if not 0xD800 <= n <= 0xDFFF)


@pytest.mark.parametrize(
    ("redirected", "stop", "prefix"),
    [("page", FetchError, ""), ("robots.txt", RobotsError, "could not be read: ")],
    ids=["page", "robots.txt"],
)
def test_each_character_of_a_redirect_target_that_is_not_printable_becomes_u_fffd(
    redirected, stop, prefix
):
    urls = ["http://novel.test/robots.txt", "http://novel.test/page"]
    if redirected == "robots.txt":
        urls = urls[:1]
    wrong = []
    for block in code_point_blocks():
        target = "ftp://a.test/" + block
        shown = "".join(c if c.isprintable() else chr(0xFFFD) for c in target)
        redirect = answer(302, location=target.encode().decode("latin-1"))
        first = (answer(404), redirect) if redirected == "page" else (redirect,)
        fetcher, session = replaced(*first, answer(body=b"late"), delay=0)

        with pytest.raises(FetchError) as raised:
            fetcher.text("http://novel.test/page")

        reason = f"{prefix}the site sent a redirect to {shown}, and {NOT_HTTP}"
        got = (type(raised.value), raised.value.reason, session.urls)
        if got != (stop, reason, urls):
            wrong.append(f"U+{ord(block[0]):04X}")
    assert wrong == []


@pytest.mark.parametrize(
    ("retry_after", "date"),
    [
        pytest.param("Wed, 09 Dec 0000 08:01:00 GMT", D0, id="retry-after-year-0000"),
        pytest.param("Wed, 09 Dec 2026 24:00:00 GMT", D0, id="retry-after-hour-24"),
        pytest.param("Wed, 09 Dec 2026 08:00:60 GMT", D0, id="retry-after-second-60"),
        pytest.param(D60, "Wed, 09 Dec 0000 08:00:00 GMT", id="date-year-0000"),
        pytest.param(D60, "Tue, 08 Dec 2026 24:00:00 GMT", id="date-hour-24"),
        pytest.param(D60, "Wed, 09 Dec 2026 07:59:60 GMT", id="date-second-60"),
    ],
)
def test_a_date_that_python_refuses_counts_as_none(retry_after, date):
    headers = {"Retry-After": retry_after, "Date": date}

    assert classify(503, headers, PAGE, PAGE, "") == Retry(None)


@pytest.mark.parametrize("redirected", ["page", "robots.txt"])
def test_the_text_of_a_redirect_names_the_target_after_the_join(redirected):
    redirect = answer(302, location="//reader@a.test/x")
    first = (answer(404), redirect) if redirected == "page" else (redirect,)
    fetcher, session = replaced(*first, answer(body=b"late"), delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.text("http://novel.test/page")

    reason = (
        "the site sent a redirect to http://reader@a.test/x,"
        " and the address has a user name or a password"
    )
    if redirected == "page":
        assert type(raised.value) is FetchError
        assert raised.value.reason == reason
        assert session.urls == [
            "http://novel.test/robots.txt",
            "http://novel.test/page",
        ]
    else:
        assert type(raised.value) is RobotsError
        assert raised.value.reason == "could not be read: " + reason
        assert session.urls == ["http://novel.test/robots.txt"]


def test_each_character_that_str_strip_removes_at_an_end_of_a_date_does_not_count():
    characters = [chr(n) for n in range(0x110000) if n <= 0xFF or chr(n).isspace()]
    values = [c + D60 for c in characters] + [D60 + c for c in characters]
    wrong = []
    dates = 0
    for value in values:
        wait = the_wait_to(value)
        dates += wait is not None
        expected = Retry(None if wait is None else max(0.0, wait))

        got = classify(503, {"Retry-After": value, "Date": D0}, PAGE, PAGE, "")

        if got != expected:
            wrong.append((value, got, expected))
    assert wrong == []
    assert dates == 2 * sum(c.isspace() for c in characters)


def test_the_request_for_a_redirect_target_keeps_each_character():
    target = "http://novel.test/next" + chr(0x7F) + chr(0xA0) + chr(0x202E)
    fetcher, session = replaced(
        answer(404),
        answer(302, location=target.encode().decode("latin-1")),
        answer(body=b"next"),
        delay=0,
    )

    assert fetcher.text("http://novel.test/page") == "next"

    assert session.urls == [
        "http://novel.test/robots.txt",
        "http://novel.test/page",
        "http://novel.test/next%7F%C2%A0%E2%80%AE",
    ]


HAS_USER = "the address has a user name or a password"
UNREADABLE_ADDRESS = "the tool cannot read the address"
NOT_PRINTABLE = [
    chr(n)
    for n in [
        0x00,
        0x07,
        0x1B,
        0x1F,
        0x7F,
        0x85,
        0x9B,
        0xA0,
        0x200B,
        0x202E,
        0x2028,
        0x2029,
        0x3000,
        0xE000,
        0xFEFF,
        0xFFFE,
        0xF0000,
        0x10FFFF,
    ]
]
REDIRECT_TARGET_FORMS = [
    pytest.param("ftp://a.test/x{}y", NOT_HTTP, id="not-http-path"),
    pytest.param("ftp://rea{}der@a.test/x", NOT_HTTP, id="not-http-user-name"),
    pytest.param("ftp://a.test/x?q={}y", NOT_HTTP, id="not-http-query"),
    pytest.param("ftp://a.test/x#{}y", NOT_HTTP, id="not-http-fragment"),
    pytest.param("http://reader@a.test/x{}y", HAS_USER, id="user-path"),
    pytest.param("http://rea{}der@a.test/x", HAS_USER, id="user-user-name"),
    pytest.param("http://reader:se{}cret@a.test/x", HAS_USER, id="user-password"),
    pytest.param("http://reader@a.test/x?q={}y", HAS_USER, id="user-query"),
    pytest.param("http://reader@a.test/x#{}y", HAS_USER, id="user-fragment"),
    pytest.param("https://reader@a.test/x{}y", HAS_USER, id="https-user-path"),
    pytest.param("https://rea{}der@a.test/x", HAS_USER, id="https-user-user-name"),
    pytest.param(
        "https://reader:se{}cret@a.test/x", HAS_USER, id="https-user-password"
    ),
    pytest.param("http://a.test:99999/x{}y", UNREADABLE_ADDRESS, id="port-path"),
    pytest.param("http://a.test:99999/x?q={}y", UNREADABLE_ADDRESS, id="port-query"),
    pytest.param("http://a.test:99999/x#{}y", UNREADABLE_ADDRESS, id="port-fragment"),
    pytest.param("https://a.test:99999/x{}y", UNREADABLE_ADDRESS, id="https-port-path"),
    pytest.param("http://a..test/x{}y", UNREADABLE_ADDRESS, id="empty-label-path"),
    pytest.param(
        "https://a..test/x{}y", UNREADABLE_ADDRESS, id="https-empty-label-path"
    ),
    pytest.param("http://a{}b.test/x", UNREADABLE_ADDRESS, id="host"),
    pytest.param("https://a{}b.test/x", UNREADABLE_ADDRESS, id="https-host"),
    pytest.param("https:///x{}y", UNREADABLE_ADDRESS, id="https-no-host-path"),
]
REDIRECTS = pytest.mark.parametrize(
    ("redirected", "stop", "prefix"),
    [("page", FetchError, ""), ("robots.txt", RobotsError, "could not be read: ")],
    ids=["page", "robots.txt"],
)


def result_of_a_redirect_to(
    location: str, redirected: str, status: int = 302
) -> tuple[type[FetchError], str, list[str]]:
    redirect = answer(status, location=location.encode().decode("latin-1"))
    first = (answer(404), redirect) if redirected == "page" else (redirect,)
    fetcher, session = replaced(*first, answer(body=b"late"), delay=0)

    with pytest.raises(FetchError) as raised:
        fetcher.text("http://novel.test/page")

    return type(raised.value), raised.value.reason, session.urls


def requests_before_a_redirect(redirected: str) -> list[str]:
    urls = ["http://novel.test/robots.txt", "http://novel.test/page"]
    return urls if redirected == "page" else urls[:1]


def printable(target: str) -> str:
    return "".join(c if c.isprintable() else chr(0xFFFD) for c in target)


@REDIRECTS
@pytest.mark.parametrize(("form", "cause"), REDIRECT_TARGET_FORMS)
def test_a_character_that_is_not_printable_in_each_part_of_a_redirect_target_becomes_u_fffd(
    form, cause, redirected, stop, prefix
):
    urls = requests_before_a_redirect(redirected)
    wrong = []
    for character in NOT_PRINTABLE:
        target = form.format(character)
        reason = f"{prefix}the site sent a redirect to {printable(target)}, and {cause}"

        got = result_of_a_redirect_to(target, redirected)

        if got != (stop, reason, urls):
            wrong.append((f"U+{ord(character):04X}", got))
    assert wrong == []
    assert not any(c.isprintable() for c in NOT_PRINTABLE)


@REDIRECTS
def test_each_character_of_a_redirect_target_with_a_wrong_port_that_is_not_printable_becomes_u_fffd(
    redirected, stop, prefix
):
    urls = requests_before_a_redirect(redirected)
    wrong = []
    for block in code_point_blocks():
        target = "https://a.test:99999/" + block
        shown = printable(target)
        reason = (
            f"{prefix}the site sent a redirect to {shown}, and {UNREADABLE_ADDRESS}"
        )

        got = result_of_a_redirect_to(target, redirected)

        if got != (stop, reason, urls):
            wrong.append(f"U+{ord(block[0]):04X}")
    assert wrong == []


def characters_for_an_end() -> list[str]:
    return [chr(n) for n in range(0x110000) if n <= 0xFF or chr(n).isspace()]


def test_each_character_that_str_strip_removes_at_an_end_of_the_date_header_does_not_count():
    characters = characters_for_an_end()
    wrong = []
    for character in characters:
        expected = Retry(60.0 if character.isspace() else None)
        for date in (character + D0, D0 + character):
            got = classify(503, {"Retry-After": D60, "Date": date}, PAGE, PAGE, "")

            if got != expected:
                wrong.append((date, got))
    assert wrong == []
    assert sum(c.isspace() for c in characters) >= 25
    headers = {"Retry-After": f" {D60} ", "Date": chr(0xA0) + D0 + chr(0x2028)}
    assert classify(503, headers, PAGE, PAGE, "") == Retry(60.0)


@pytest.mark.parametrize(
    "date",
    [{}, {"Date": D0}, {"Date": "x"}, {"Date": f" {D0} "}],
    ids=["no-date-header", "a-date", "not-a-date", "a-date-with-a-space-at-each-end"],
)
def test_each_character_that_str_strip_removes_at_an_end_of_a_number_does_not_count(
    date,
):
    characters = characters_for_an_end()
    wrong = []
    for character in characters:
        for value in (character + "7", "7" + character):
            if character.isspace():
                expected = Retry(7.0)
            elif character in "0123456789":
                expected = Retry(float(value))
            else:
                expected = Retry(None)

            got = classify(503, {"Retry-After": value, **date}, PAGE, PAGE, "")

            if got != expected:
                wrong.append((value, got))
    assert wrong == []
    assert sum(c.isspace() for c in characters) >= 25


@REDIRECTS
@pytest.mark.parametrize(
    ("status", "location", "form", "cause"),
    [
        pytest.param(
            302,
            "//reader@a.test/x{}y",
            "http://reader@a.test/x{}y",
            HAS_USER,
            id="no-scheme",
        ),
        pytest.param(
            302,
            "mailto:reader{}@a.test",
            "mailto:reader{}@a.test",
            NOT_HTTP,
            id="mailto",
        ),
        pytest.param(
            302, "FTP://a.test/x{}y", "FTP://a.test/x{}y", NOT_HTTP, id="capital-scheme"
        ),
        *[
            pytest.param(
                status,
                "ftp://a.test/x{}y",
                "ftp://a.test/x{}y",
                NOT_HTTP,
                id=str(status),
            )
            for status in [301, 303, 307, 308]
        ],
    ],
)
def test_a_character_that_is_not_printable_in_a_redirect_target_of_each_other_form_becomes_u_fffd(
    status, location, form, cause, redirected, stop, prefix
):
    urls = requests_before_a_redirect(redirected)
    wrong = []
    for character in NOT_PRINTABLE:
        target = form.format(character)
        reason = f"{prefix}the site sent a redirect to {printable(target)}, and {cause}"

        got = result_of_a_redirect_to(location.format(character), redirected, status)

        if got != (stop, reason, urls):
            wrong.append((f"U+{ord(character):04X}", got))
    assert wrong == []


@REDIRECTS
@pytest.mark.parametrize(
    "form",
    [
        pytest.param("http://reader@a.test/x{}y", id="path"),
        pytest.param("http://rea{}der@a.test/x", id="user-name"),
        pytest.param("http://reader:se{}cret@a.test/x", id="password"),
        pytest.param("http://reader@a.test/x?q={}y", id="query"),
        pytest.param("http://reader@a.test/x#{}y", id="fragment"),
    ],
)
def test_each_character_of_a_redirect_target_with_a_user_name_that_is_not_printable_becomes_u_fffd(
    form, redirected, stop, prefix
):
    characters = "".join(
        c
        for c in map(chr, range(0x10000))
        if not c.isprintable()
        and not 0xD800 <= ord(c) <= 0xDFFF
        and c not in (chr(9), chr(10), chr(13))
    )
    target = form.format(characters)
    reason = f"{prefix}the site sent a redirect to {printable(target)}, and {HAS_USER}"

    got = result_of_a_redirect_to(target, redirected)

    assert got == (stop, reason, requests_before_a_redirect(redirected))
    assert len(characters) >= 7000


@pytest.mark.parametrize(
    "date",
    [{}, {"Date": D0}, {"Date": "x"}, {"Date": f" {D0} "}],
    ids=["no-date-header", "a-date", "not-a-date", "a-date-with-a-space-at-each-end"],
)
def test_only_white_space_at_the_two_ends_of_a_number_does_not_count(date):
    rows = [
        (" 7 ", 7.0),
        ("  7", 7.0),
        ("7  ", 7.0),
        (chr(9) + " 7", 7.0),
        (chr(9) + chr(9) + "7" + chr(10) + chr(10), 7.0),
        (chr(0xA0) + "7" + chr(0x2028), 7.0),
        ("7 7", None),
        ("1" + chr(9) + "2", None),
        ("1" + chr(0xA0) + "2", None),
    ]
    wrong = []
    for value, wait in rows:
        got = classify(503, {"Retry-After": value, **date}, PAGE, PAGE, "")

        if got != Retry(wait):
            wrong.append((value, got))
    assert wrong == []


@pytest.mark.parametrize(
    ("date", "wait"),
    [
        pytest.param(f"  {D0}  ", 60.0, id="two-spaces-at-each-end"),
        pytest.param(
            chr(9) + " " + D0 + chr(10) + chr(0xA0),
            60.0,
            id="two-characters-at-each-end",
        ),
        pytest.param(D0.replace(" ", "  ", 1), None, id="two-spaces-in-the-middle"),
        pytest.param(D0.replace(" 08", chr(9) + "08"), None, id="a-tab-in-the-middle"),
        pytest.param(
            D0.replace(" 08", chr(0xA0) + "08"), None, id="u-00a0-in-the-middle"
        ),
    ],
)
def test_only_white_space_at_the_two_ends_of_the_date_header_does_not_count(date, wait):
    headers = {"Retry-After": D60, "Date": date}

    assert classify(503, headers, PAGE, PAGE, "") == Retry(wait)


ONE_PAGE = Reply(body=b"<p>page</p>")


def test_a_second_fetcher_on_the_same_host_gets_host_busy(serve, tmp_path):
    first_site, second_site = serve(ONE_PAGE), serve(ONE_PAGE)
    locks = tmp_path / "locks"
    first, _ = quiet_fetcher(lock_dir=locks)
    second, _ = quiet_fetcher(lock_dir=locks)
    try:
        assert first.text(first_site.url + "/a") == "<p>page</p>"
        for url in (first_site.url + "/b", second_site.url + "/c"):
            with pytest.raises(HostBusyError) as raised:
                second.text(url)
            assert raised.value.url == url
            assert (
                raised.value.reason == "a second lightnovel-get run uses 127.0.0.1 now"
            )
    finally:
        first.close()
        second.close()

    assert first_site.paths == ["/robots.txt", "/a"]
    assert second_site.paths == []
    assert sorted(entry.name for entry in locks.iterdir()) == ["127.0.0.1.lock"]


def test_the_lock_is_free_after_close(serve, tmp_path):
    site = serve(ONE_PAGE, ONE_PAGE)
    locks = tmp_path / "missing" / "locks"
    first, _ = quiet_fetcher(lock_dir=locks)
    first.text(site.url + "/a")

    first.close()
    first.close()
    second, _ = quiet_fetcher(lock_dir=locks)
    try:
        assert second.text(site.url + "/b") == "<p>page</p>"
    finally:
        second.close()

    assert site.paths == ["/robots.txt", "/a", "/robots.txt", "/b"]


def test_two_host_names_do_not_block_each_other(serve, tmp_path):
    site = serve(ONE_PAGE, ONE_PAGE)
    locks = tmp_path / "locks"
    first, _ = quiet_fetcher(lock_dir=locks)
    second, _ = quiet_fetcher(lock_dir=locks)
    try:
        first.text(site.url + "/a")
        second.text(site.url.replace("127.0.0.1", "localhost") + "/b")
    finally:
        first.close()
        second.close()

    assert site.paths == ["/robots.txt", "/a", "/robots.txt", "/b"]
    assert sorted(entry.name for entry in locks.iterdir()) == [
        "127.0.0.1.lock",
        "localhost.lock",
    ]


@pytest.mark.parametrize("number", [errno.ENOLCK, errno.EBADF])
def test_a_lock_error_that_is_not_a_busy_lock_is_a_fetch_error(
    serve, tmp_path, monkeypatch, number
):
    site = serve(ONE_PAGE)
    fetcher, _ = quiet_fetcher(lock_dir=tmp_path / "locks")

    def fail(fd, operation):
        raise OSError(number, os.strerror(number))

    monkeypatch.setattr("lightnovel_get.fetch.fcntl.flock", fail)
    try:
        with pytest.raises(FetchError) as raised:
            fetcher.text(site.url + "/a")
    finally:
        fetcher.close()

    assert type(raised.value) is FetchError
    assert raised.value.reason == (
        f"the lock file {tmp_path / 'locks' / '127.0.0.1.lock'} cannot be locked:"
        f" {os.strerror(number)}"
    )
    assert site.paths == []


def test_two_ports_of_one_host_name_share_one_lock(serve, tmp_path):
    one, two = serve(ONE_PAGE), serve(ONE_PAGE)
    locks = tmp_path / "locks"
    first, _ = quiet_fetcher(lock_dir=locks)
    second, _ = quiet_fetcher(lock_dir=locks)
    try:
        first.text(one.url + "/a")
        with pytest.raises(HostBusyError):
            second.text(two.url + "/b")
    finally:
        first.close()
        second.close()

    assert one.paths == ["/robots.txt", "/a"]
    assert two.paths == []
    assert [entry.name for entry in locks.iterdir()] == ["127.0.0.1.lock"]


def test_a_fetcher_with_no_lock_dir_takes_no_lock(serve, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    site = serve(ONE_PAGE, ONE_PAGE)
    first, _ = quiet_fetcher()
    second, _ = quiet_fetcher()

    first.text(site.url + "/a")
    second.text(site.url + "/b")

    assert site.paths == ["/robots.txt", "/a", "/robots.txt", "/b"]
    assert list(tmp_path.iterdir()) == []


def test_a_redirect_to_a_busy_host_gets_host_busy(serve, tmp_path):
    target = serve(ONE_PAGE)
    other = target.url.replace("127.0.0.1", "localhost")
    site = serve(Reply(status=302, headers={"Location": other + "/b"}))
    locks = tmp_path / "locks"
    holder, _ = quiet_fetcher(lock_dir=locks)
    fetcher, _ = quiet_fetcher(lock_dir=locks)
    try:
        holder.text(other + "/a")
        with pytest.raises(HostBusyError) as raised:
            fetcher.text(site.url + "/start")
    finally:
        holder.close()
        fetcher.close()

    assert raised.value.url == other + "/b"
    assert target.paths == ["/robots.txt", "/a"]
    assert site.paths == ["/robots.txt", "/start"]


def test_a_robots_redirect_to_a_busy_host_gets_host_busy(serve, tmp_path):
    target = serve(ONE_PAGE)
    other = target.url.replace("127.0.0.1", "localhost")
    site = serve(robots=Reply(status=302, headers={"Location": other + "/robots.txt"}))
    locks = tmp_path / "locks"
    holder, _ = quiet_fetcher(lock_dir=locks)
    fetcher, _ = quiet_fetcher(lock_dir=locks)
    try:
        holder.text(other + "/a")
        with pytest.raises(HostBusyError):
            fetcher.text(site.url + "/start")
    finally:
        holder.close()
        fetcher.close()

    assert target.paths == ["/robots.txt", "/a"]
    assert site.paths == ["/robots.txt"]


def test_a_lock_file_that_cannot_be_opened_is_a_fetch_error(serve, tmp_path):
    site = serve(ONE_PAGE)
    locks = tmp_path / "locks"
    locks.write_text("a file, not a folder")
    fetcher, _ = quiet_fetcher(lock_dir=locks)

    with pytest.raises(FetchError) as raised:
        fetcher.text(site.url + "/a")

    assert type(raised.value) is FetchError
    assert raised.value.reason.startswith(f"the lock file {locks}/127.0.0.1.lock ")
    assert site.paths == []
