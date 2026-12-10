from __future__ import annotations

import json
import os
import re
import select
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import fixture_site
import pytest
import requests
from bs4 import BeautifulSoup
from novelfull_pages import SLUG, chapter_path, chapter_title
from support import PNG, FixtureServer

from lightnovel_get.fetch import BotCheckError, classify

SITE_SCRIPT = Path(__file__).with_name("fixture_site.py")


@pytest.fixture
def start_site() -> Iterator[Callable[..., FixtureServer]]:
    servers: list[FixtureServer] = []

    def start(*flags: str) -> FixtureServer:
        server = fixture_site.build(["--chapters", "3", *flags]).start()
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.close()


def statuses(server: FixtureServer, path: str, count: int) -> list[int]:
    return [requests.get(server.url + path).status_code for _ in range(count)]


def test_fail_flag_answers_with_the_status_for_the_given_times(start_site):
    server = start_site("--fail", "2:503:2", "--fail", "3:500")

    assert statuses(server, chapter_path(2), 3) == [503, 503, 200]
    assert statuses(server, chapter_path(3), 5) == [500] * 5
    assert statuses(server, chapter_path(1), 1) == [200]


def test_challenge_flag_sends_the_header(start_site):
    server = start_site("--challenge", "2")

    before = requests.get(server.url + chapter_path(1))
    at = requests.get(server.url + chapter_path(2))
    later_paths = [chapter_path(1), f"/{SLUG}.html", fixture_site.COVER_PATH]
    later = [requests.get(server.url + path) for path in later_paths]

    assert before.status_code == 200
    assert "cf-mitigated" not in before.headers
    for reply in (at, *later):
        assert reply.status_code == 403
        assert reply.headers["cf-mitigated"] == "challenge"


def test_chapters_flag_sets_the_number_of_chapters(start_site):
    server = start_site("--chapters", "5")

    assert statuses(server, chapter_path(5), 1) == [200]
    assert statuses(server, chapter_path(6), 1) == [404]


def test_latency_flag_delays_each_answer(start_site, tmp_path):
    log = tmp_path / "requests.jsonl"
    server = start_site("--latency", "0.2", "--log", str(log))

    statuses(server, chapter_path(1), 2)

    first, second = (json.loads(text)["t"] for text in log.read_text().splitlines())
    assert second - first >= 0.2


def test_busy_port_leaves_the_log_alone(tmp_path):
    log = tmp_path / "requests.jsonl"
    log.write_text("kept\n")

    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        with pytest.raises(OSError):
            fixture_site.build(["--port", str(port), "--log", str(log)])

    assert log.read_text() == "kept\n"


def test_retry_after_flag_sends_the_header_one_time(start_site):
    server = start_site("--retry-after", "2:3")

    first = requests.get(server.url + chapter_path(2))
    second = requests.get(server.url + chapter_path(2))

    assert first.status_code == 429
    assert first.headers["Retry-After"] == "3"
    assert second.status_code == 200
    assert "Retry-After" not in second.headers


def test_empty_flag_serves_no_text(start_site):
    server = start_site("--empty", "2", "--empty", "3")

    def content_text(number: int) -> str:
        page = requests.get(server.url + chapter_path(number))
        content = BeautifulSoup(page.text, "lxml").select_one("#chapter-content")
        assert page.status_code == 200 and content is not None
        return content.get_text(strip=True)

    assert content_text(1)
    assert content_text(2) == ""
    assert content_text(3) == ""


def test_no_cover_flag_answers_404_for_the_cover(start_site):
    with_cover = start_site()
    without_cover = start_site("--no-cover")

    assert requests.get(with_cover.url + fixture_site.COVER_PATH).content == PNG
    assert statuses(without_cover, fixture_site.COVER_PATH, 1) == [404]


def test_bad_title_flag_puts_a_control_character_in_the_title(start_site):
    server = start_site("--chapters", "60", "--bad-title", "52")

    def titles(path: str) -> dict[str, str]:
        page = BeautifulSoup(requests.get(server.url + path).text, "lxml")
        return {
            str(link["href"]): str(link["title"])
            for link in page.select("ul.list-chapter a")
        }

    first, second = titles(f"/{SLUG}.html"), titles(f"/{SLUG}.html?page=2")
    assert first[chapter_path(1)] == chapter_title(1)
    assert second[chapter_path(51)] == chapter_title(51)
    assert second[chapter_path(52)] != chapter_title(52)
    assert second[chapter_path(52)].replace("\x01", "") == chapter_title(52)


def test_each_request_is_one_line_in_the_log(tmp_path):
    log = tmp_path / "requests.jsonl"
    site = subprocess.Popen(
        [sys.executable, str(SITE_SCRIPT), "--port", "0", "--chapters", "3"]
        + ["--log", str(log)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert site.stdout is not None
        started, _, _ = select.select([site.stdout], [], [], 10)
        assert started, "the site printed nothing in 10 seconds"
        line = site.stdout.readline()
        assert re.fullmatch(r"listening on http://127\.0\.0\.1:\d+\n", line)
        url = line.split()[-1]
        paths = [f"/{SLUG}.html", chapter_path(1), "/robots.txt", "/missing"]
        for path in paths:
            requests.get(url + path)
    finally:
        site.terminate()
        site.wait()

    lines = [json.loads(text) for text in log.read_text().splitlines()]
    assert [list(line) for line in lines] == [["n", "path", "status", "t"]] * 4
    assert [line["n"] for line in lines] == [1, 2, 3, 4]
    assert [line["path"] for line in lines] == paths
    assert [line["status"] for line in lines] == [200, 200, 404, 404]
    times = [line["t"] for line in lines]
    assert times == sorted(times) and all(isinstance(t, float) for t in times)


def get(server: FixtureServer, path: str, **options) -> requests.Response:
    return requests.get(server.url + path, timeout=10, **options)


def test_challenge_page_flag_sends_the_page_with_no_header(start_site):
    server = start_site("--challenge-page", "2")

    before = get(server, chapter_path(1))
    at = get(server, chapter_path(2))
    later = [get(server, path) for path in (chapter_path(1), f"/{SLUG}.html")]

    assert before.status_code == 200
    for reply in (at, *later):
        assert reply.status_code == 503
        assert "cf-mitigated" not in reply.headers
        decision = classify(503, reply.headers, reply.url, reply.url, reply.text)
        assert isinstance(decision, BotCheckError)


def test_login_wall_flag_redirects_to_the_login_page(start_site):
    server = start_site("--login-wall", "2")

    before = get(server, chapter_path(1), allow_redirects=False)
    at = get(server, chapter_path(2), allow_redirects=False)
    login = get(server, at.headers.get("Location", "/"))

    assert before.status_code == 200
    assert at.status_code == 302
    assert at.headers["Location"] == "/auth/login"
    assert login.status_code == 200


def test_robots_flag_serves_the_file(start_site, tmp_path):
    rules = tmp_path / "robots.txt"
    rules.write_text(f"User-agent: *\nDisallow: /{SLUG}/\n")
    plain = start_site()
    with_rules = start_site("--robots", str(rules))

    assert get(plain, "/robots.txt").status_code == 404
    reply = get(with_rules, "/robots.txt")
    assert reply.status_code == 200
    assert reply.text == rules.read_text()


def test_robots_status_flag_answers_robots_with_the_status(start_site):
    server = start_site("--robots-status", "503")

    assert get(server, "/robots.txt").status_code == 503
    assert get(server, chapter_path(1)).status_code == 200


LAUNCHER = Path(__file__).with_name("live_cli.py")


@pytest.mark.parametrize("home", [None, ""])
def test_the_launcher_stops_with_code_2_before_the_command_when_no_home_is_given(
    tmp_path, home
):
    env = {name: value for name, value in os.environ.items()}
    env.pop("LIGHTNOVEL_GET_HOME", None)
    env["HOME"] = str(tmp_path / "user")
    if home is not None:
        env["LIGHTNOVEL_GET_HOME"] = home

    done = subprocess.run(
        [sys.executable, str(LAUNCHER), "--site", "http://192.0.2.1:9", "--"]
        + ["--version"],
        check=False,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert done.returncode == 2
    assert done.stdout == ""
    assert done.stderr.count("\n") == 1
    assert "LIGHTNOVEL_GET_HOME" in done.stderr
    assert list(tmp_path.iterdir()) == []


def test_a_test_has_a_home_folder_under_its_tmp_path(tmp_path):
    assert Path.home().is_relative_to(tmp_path)
    assert not Path.home().exists()


def test_insert_before_flag_puts_a_new_chapter_at_each_position(start_site):
    server = start_site("--chapters", "60", "--insert-before", "40")
    twice = start_site(
        "--chapters", "60", "--insert-before", "40", "--insert-before", "41"
    )

    def links(site: FixtureServer) -> list[tuple[str, str]]:
        found = []
        for path in (f"/{SLUG}.html", f"/{SLUG}.html?page=2"):
            page = BeautifulSoup(get(site, path).text, "lxml")
            found += [
                (str(link["href"]), str(link["title"]))
                for link in page.select("ul.list-chapter a")
            ]
        return found

    one = links(server)
    assert len(one) == 61
    assert one[38] == (chapter_path(39), chapter_title(39))
    new_path, new_title = one[39]
    assert one[40] == (chapter_path(40), chapter_title(40))
    assert one[60] == (chapter_path(60), chapter_title(60))
    assert new_path not in {chapter_path(n) for n in range(1, 61)}
    assert new_title not in {chapter_title(n) for n in range(1, 61)}
    page = get(server, new_path)
    text = BeautifulSoup(page.text, "lxml").select_one("#chapter-content")
    assert page.status_code == 200 and text is not None
    assert "shelf 40" in text.get_text()

    two = links(twice)
    assert len(two) == 62
    assert two[39][0] == new_path
    assert two[40] == (chapter_path(40), chapter_title(40))
    assert two[41][0] not in {new_path, *(chapter_path(n) for n in range(1, 61))}
    assert two[42] == (chapter_path(41), chapter_title(41))
