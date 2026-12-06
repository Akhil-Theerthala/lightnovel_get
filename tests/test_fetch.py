import pytest
from support import Reply

from lightnovel_get.fetch import BotCheckError, Fetcher, FetchError, NotFoundError


def quiet_fetcher(**options) -> tuple[Fetcher, list[float]]:
    sleeps: list[float] = []
    return Fetcher(sleep=sleeps.append, **options), sleeps


def test_bot_check_raises_after_exactly_one_request(serve):
    server = serve(
        Reply(status=403, headers={"cf-mitigated": "challenge"}),
        Reply(body=b"must not be requested"),
    )
    fetcher, _ = quiet_fetcher()

    with pytest.raises(BotCheckError) as raised:
        fetcher.text(server.url + "/novel.html")

    assert server.paths == ["/novel.html"]
    assert raised.value.url == server.url + "/novel.html"


def test_bot_check_header_wins_over_a_retryable_status(serve):
    server = serve(
        Reply(status=503, headers={"cf-mitigated": "challenge"}), Reply(body=b"late")
    )
    fetcher, _ = quiet_fetcher()

    with pytest.raises(BotCheckError):
        fetcher.text(server.url + "/")

    assert len(server.paths) == 1


def test_server_error_then_success_returns_the_page(serve):
    server = serve(Reply(status=500), Reply(body=b"<p>ok</p>"))
    fetcher, sleeps = quiet_fetcher()

    assert fetcher.text(server.url + "/page") == "<p>ok</p>"
    assert server.paths == ["/page", "/page"]
    assert len(sleeps) == 1 and sleeps[0] > 0


def test_too_many_requests_is_retried(serve):
    server = serve(Reply(status=429), Reply(status=429), Reply(body=b"ok"))
    fetcher, _ = quiet_fetcher()

    assert fetcher.content(server.url + "/") == b"ok"
    assert len(server.paths) == 3


def test_not_found_raises_without_a_retry(serve):
    server = serve(Reply(status=404), Reply(body=b"late"))
    fetcher, _ = quiet_fetcher()

    with pytest.raises(NotFoundError):
        fetcher.text(server.url + "/missing")

    assert len(server.paths) == 1


def test_plain_forbidden_is_a_fetch_error_and_not_a_bot_check(serve):
    server = serve(Reply(status=403), Reply(body=b"late"))
    fetcher, _ = quiet_fetcher()

    with pytest.raises(FetchError) as raised:
        fetcher.text(server.url + "/")

    assert not isinstance(raised.value, (BotCheckError, NotFoundError))
    assert len(server.paths) == 1


def test_repeated_server_errors_stop_after_the_retry_limit(serve):
    server = serve(*[Reply(status=502)] * 5)
    fetcher, _ = quiet_fetcher(retries=2)

    with pytest.raises(FetchError):
        fetcher.text(server.url + "/")

    assert len(server.paths) == 3


def test_refused_connection_raises_fetch_error(closed_port_url):
    fetcher, sleeps = quiet_fetcher(retries=1, timeout=2.0)

    with pytest.raises(FetchError):
        fetcher.text(closed_port_url + "/")

    assert len(sleeps) == 1


def test_delay_is_slept_between_requests_but_not_before_the_first(serve):
    server = serve(Reply(body=b"a"), Reply(body=b"b"), Reply(body=b"c"))
    fetcher, sleeps = quiet_fetcher(delay=0.25)

    for path in ("/1", "/2", "/3"):
        fetcher.content(server.url + path)

    assert sleeps == [0.25, 0.25]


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
    assert server.paths == ["/robots.txt", "/page"]
