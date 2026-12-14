from __future__ import annotations

import fcntl
import functools
import io
import os
import random
import re
import shlex
import sqlite3
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import ebooklib
import fixture_site
import pytest
from ebooklib import epub
from rich.cells import cell_len
from rich.console import Console
from support import JPEG, Reply

from lightnovel_get.cli import (
    ConsoleSink,
    ForgetCommand,
    GetCommand,
    LibraryCommand,
    UpdateCommand,
    UsageError,
    main,
    parse_command,
)
from lightnovel_get.fetch import (
    BotCheckError,
    Fetcher,
    FetchError,
    HostBusyError,
    LoginWallError,
    NotFoundError,
    RobotsError,
    Waiting,
)
from lightnovel_get.model import (
    Access,
    ChapterRef,
    ChapterSelection,
    Listed,
    Novel,
    Paged,
    SelectionError,
    State,
)
from lightnovel_get.run import (
    ChapterStored,
    Checking,
    CoverBlocked,
    ListPage,
    NoBook,
    NovelChecked,
    NovelReady,
    NovelResult,
    OpenFailed,
    Warned,
)
from lightnovel_get.sources import Hit, ParseError
from lightnovel_get.sources.novelfull import NovelfullSource
from lightnovel_get.store import NovelRecord, Store, TocDiff

NOVEL_URL = "https://fake.test/dust-and-brass"


def a_novel(**changes) -> Novel:
    fields = {
        "title": "Dust and Brass",
        "url": NOVEL_URL,
        "authors": ("Mira Okonkwo-Vale",),
        "genres": ("Fantasy", "Mystery"),
        "status": "Ongoing",
        "description": "A clockmaker repairs a town that forgot the hour.",
        "cover_url": None,
        "source": "fake",
    }
    return Novel(**{**fields, **changes})


class FakeSource:
    name = "fake"

    def __init__(
        self,
        novel: Novel | None = None,
        *,
        novel_error: Exception | None = None,
        failures: dict[int, BaseException] | None = None,
        titles: dict[int, str] | None = None,
        count: int = 12,
    ) -> None:
        self._novel = novel or a_novel()
        self._titles = titles or {}
        self._count = count
        self._novel_error = novel_error
        self._failures = failures or {}
        self.novel_requests: list[str] = []
        self.chapter_requests: list[int] = []
        self.cleaned: list[str] = []

    def matches(self, url: str) -> bool:
        return url.startswith("https://fake.test/")

    def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
        self.novel_requests.append(url)
        if self._novel_error is not None:
            raise self._novel_error
        refs = tuple(self.ref(number) for number in range(1, self._count + 1))
        return self._novel, Listed(refs)

    def ref(self, number: int) -> ChapterRef:
        title = self._titles.get(number, f"Chapter {number}: Gear {number}")
        url = f"{self._novel.url}/{number}"
        return ChapterRef(f"/dust-and-brass/{number}", url, title)

    def chapter(self, ref: ChapterRef) -> str:
        number = int(ref.key.rsplit("/", 1)[1])
        self.chapter_requests.append(number)
        if number in self._failures:
            raise self._failures[number]
        return f"<p>The clock struck {number}.</p><p>raw</p>"

    def clean(self, raw: str, url: str) -> str:
        self.cleaned.append(url)
        return raw.removesuffix("<p>raw</p>")


class OtherSource(FakeSource):
    name = "other"

    def matches(self, url: str) -> bool:
        return url.startswith("https://other.test/")


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def stdin_is_not_a_terminal(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))


@pytest.fixture
def type_answers(monkeypatch):
    def start(*lines: str) -> None:
        monkeypatch.setattr(
            "sys.stdin", Terminal("".join(line + "\n" for line in lines))
        )

    return start


def run(source: FakeSource, *argv: str, others: tuple[FakeSource, ...] = ()) -> int:
    return main(list(argv), make_sources=lambda fetcher: (source, *others))


def chapter_documents(path: Path) -> list[str]:
    book = epub.read_epub(str(path))
    names = [book.get_item_with_id(item_id).get_name() for item_id, _ in book.spine]
    return [name for name in names if name.startswith("chapter-")]


def epub_files(directory: Path) -> list[str]:
    return sorted(entry.name for entry in directory.iterdir())


def panel(chapters: int) -> str:
    return (
        "╭─ Dust and Brass " + "─" * 34 + "╮\n"
        "│ Author    Mira Okonkwo-Vale                       │\n"
        "│ Status    Ongoing                                 │\n"
        "│ Genres    Fantasy, Mystery                        │\n"
        f"│ Chapters  {chapters:<39} │\n"
        "│ Source    fake (https://fake.test/dust-and-brass) │\n"
        "╰" + "─" * 51 + "╯\n"
    )


def masked(text: str) -> str:
    text = re.sub(r"[━╸╺]+ *", "BAR ", text)
    text = re.sub(r"(?:\d+|-):(?:\d\d|--):(?:\d\d|--)", "T", text)
    return re.sub(r", [0-9.]+ (?:bytes|kB|MB)\)", ", SIZE)", text)


def test_selected_chapters_are_written_and_the_run_succeeds(tmp_path, capsys):
    source = FakeSource()

    code = run(source, NOVEL_URL, "--chapters", "2-4, 9", "--output", str(tmp_path))

    target = tmp_path / "Dust and Brass (2-4, 9).epub"
    assert code == 0
    assert epub_files(tmp_path) == [target.name]
    assert chapter_documents(target) == [f"chapter-{n:05d}.xhtml" for n in (2, 3, 4, 9)]
    output = capsys.readouterr()
    assert str(target) in output.out
    assert "4 chapters" in output.out
    assert output.err == ""


def test_whole_novel_is_the_default_and_gets_the_plain_title_as_file_name(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    source = FakeSource(a_novel(title='Dust: "Brass" / Hours?'), count=3)

    code = run(source, NOVEL_URL)

    assert code == 0
    assert epub_files(tmp_path) == ["Dust Brass  Hours.epub"]
    assert source.chapter_requests == [1, 2, 3]


def test_novel_facts_are_shown(tmp_path, capsys):
    source = FakeSource(a_novel(title="[bold]Dust[/bold] and Brass"))

    run(source, NOVEL_URL, "-c", "1", "-o", str(tmp_path))

    shown = capsys.readouterr().out
    for fact in (
        "[bold]Dust[/bold] and Brass",
        "Mira Okonkwo-Vale",
        "Ongoing",
        "Fantasy, Mystery",
        "12",
        "fake",
    ):
        assert fact in shown


def test_output_can_name_the_file(tmp_path):
    target = tmp_path / "shelf" / "brass.epub"

    code = run(FakeSource(), NOVEL_URL, "-c", "1-2", "-o", str(target))

    assert code == 0
    assert chapter_documents(target) == ["chapter-00001.xhtml", "chapter-00002.xhtml"]


def test_a_file_that_the_tool_did_not_write_stops_a_run_with_no_terminal(
    tmp_path, capsys
):
    target = tmp_path / "brass.epub"
    target.write_bytes(b"old")
    source = FakeSource()

    code = run(source, NOVEL_URL, "-c", "1", "-o", str(target))

    assert code == 2
    assert target.read_bytes() == b"old"
    assert source.chapter_requests == []
    assert capsys.readouterr().err == (
        f"{target} exists and this tool did not write it for this novel.\n"
        "Give a different path with -o.\n"
    )


def test_an_epub_of_a_different_novel_stops_a_run_with_no_terminal(tmp_path):
    target = tmp_path / "brass.epub"
    other = FakeSource(a_novel(url="https://fake.test/other"))
    run(other, "https://fake.test/other", "-c", "1", "-o", str(target))
    before = target.read_bytes()
    source = FakeSource()

    code = run(source, NOVEL_URL, "-c", "1", "-o", str(target))

    assert code == 2
    assert target.read_bytes() == before
    assert source.chapter_requests == []


def test_an_epub_of_the_same_novel_is_replaced_with_no_question(
    tmp_path, type_answers, capsys
):
    run(FakeSource(count=3), NOVEL_URL, "-o", str(tmp_path))
    book = tmp_path / "Dust and Brass.epub"
    type_answers()

    code = main(
        [NOVEL_URL, "-c", "all", "-o", str(tmp_path)],
        make_sources=lambda fetcher: (FakeSource(count=4),),
        home=tmp_path / "other-library",
    )

    assert code == 0
    assert len(chapter_documents(book)) == 4
    assert "Replace it?" not in capsys.readouterr().out


def test_a_smaller_book_does_not_replace_a_larger_one(tmp_path, capsys):
    run(FakeSource(count=4), NOVEL_URL, "-o", str(tmp_path))
    book = tmp_path / "Dust and Brass.epub"
    before = book.read_bytes()
    capsys.readouterr()

    code = main(
        [NOVEL_URL, "-o", str(tmp_path)],
        make_sources=lambda fetcher: (FakeSource(count=2),),
        home=tmp_path / "other-library",
    )

    assert code == 0
    assert book.read_bytes() == before
    shown = capsys.readouterr()
    assert (
        f"{book} has 4 chapters and the new book has 2. The file was not replaced."
        in shown.err
    )
    assert "Saved" not in shown.out


OTHER_URL = "https://other.test/dust_and_brass"


def test_a_novel_name_goes_to_the_search_of_each_source_by_default(tmp_path):
    first = SearchingSource()
    second = OtherSearchingSource(
        results={"Dust And Brass": (a_hit("Dust and Brass", OTHER_URL, "other"),)}
    )

    code = run(
        first, "Dust And Brass", "-c", "1", "-o", str(tmp_path), others=(second,)
    )

    assert code == 0
    assert first.queries == ["Dust And Brass"]
    assert second.queries == ["Dust And Brass"]
    assert first.novel_requests == []
    assert second.novel_requests == [OTHER_URL]


def test_a_novel_name_goes_only_to_the_search_of_the_named_source(tmp_path):
    first = SearchingSource(results={"Dust And Brass": (a_hit("Dust and Brass"),)})
    second = OtherSearchingSource(
        results={"Dust And Brass": (a_hit("Dust and Brass", OTHER_URL, "other"),)}
    )

    code = run(
        first,
        "Dust And Brass",
        "--source",
        "other",
        "-c",
        "1",
        "-o",
        str(tmp_path),
        others=(second,),
    )

    assert code == 0
    assert first.queries == []
    assert second.queries == ["Dust And Brass"]
    assert first.novel_requests == []
    assert second.novel_requests == [OTHER_URL]


def test_novel_address_selects_the_source_that_matches(tmp_path):
    first, second = FakeSource(), OtherSource()

    run(first, "https://other.test/x", "-c", "1", "-o", str(tmp_path), others=(second,))

    assert second.novel_requests == ["https://other.test/x"]


def test_novel_address_without_a_scheme_is_an_address(tmp_path):
    source = FakeSource()

    run(source, "fake.test/dust-and-brass", "-c", "1", "-o", str(tmp_path))

    assert source.novel_requests == ["https://fake.test/dust-and-brass"]


@pytest.mark.parametrize(
    "argv",
    [
        [NOVEL_URL, "--chapters", "5-2"],
        [NOVEL_URL, "--chapters", "one"],
        ["Dust And Brass", "--source", "nowhere"],
        ["https://unknown.test/novel"],
        [],
    ],
)
def test_usage_errors_return_2_and_make_no_request(argv, tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = FakeSource()

    code = run(source, *argv)

    assert code == 2
    assert source.novel_requests == [] and source.chapter_requests == []
    assert epub_files(tmp_path) == []
    output = capsys.readouterr()
    assert "usage:" in output.err and "error:" in output.err
    assert output.out == ""


def test_an_address_that_the_tool_cannot_read_gets_the_text_for_an_unknown_site(
    tmp_path, capsys, monkeypatch, closed_port_url
):
    monkeypatch.chdir(tmp_path)

    code = main(
        ["http://[::1"],
        make_sources=lambda fetcher: (
            NovelfullSource(fetcher, base_url=closed_port_url),
        ),
    )

    assert code == 2
    assert epub_files(tmp_path) == []
    output = capsys.readouterr()
    assert "error: No source supports http://[::1. Sources: novelfull." in output.err
    assert "Traceback" not in output.err
    assert output.out == ""


def test_selection_past_the_last_chapter_returns_2_and_downloads_nothing(
    tmp_path, capsys
):
    source = FakeSource()

    code = run(source, NOVEL_URL, "-c", "13-", "-o", str(tmp_path))

    assert code == 2
    assert source.chapter_requests == []
    assert epub_files(tmp_path) == []


def test_failure_on_a_middle_chapter_saves_the_done_chapters_and_prints_the_rest(
    tmp_path, capsys
):
    failed_url = f"{NOVEL_URL}/4"
    error = FetchError(failed_url, "HTTP 503 (after 4 attempts)")
    source = FakeSource(failures={4: error})

    code = run(source, NOVEL_URL, "-c", "1-5, 8, 10-", "-o", str(tmp_path))

    book = tmp_path / "Dust and Brass (1-5, 8, 10-).epub"
    assert code == 1
    assert epub_files(tmp_path) == [book.name]
    assert chapter_documents(book) == [f"chapter-{n:05d}.xhtml" for n in (1, 2, 3)]
    assert source.chapter_requests == [1, 2, 3, 4]
    output = capsys.readouterr()
    assert output.err.endswith(
        f"Chapter 4 stopped the run. The request for {failed_url} failed: "
        "HTTP 503 (after 4 attempts).\n"
        "To get the other 6 chapters, type the same command again.\n"
    )
    assert output.out.splitlines()[-1].startswith(f"Saved {book} (3 of 9 chapters, ")
    assert "--chapters" not in output.out + output.err


def test_a_busy_host_at_a_chapter_gives_its_own_text_and_no_hint(tmp_path, capsys):
    error = HostBusyError(f"{NOVEL_URL}/2", "busy")
    source = FakeSource(failures={2: error}, count=3)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert capsys.readouterr().err.endswith(
        "Chapter 2 stopped the run. A second lightnovel-get run uses fake.test now."
        " Wait until it ends, then type the same command again.\n"
    )


def test_the_same_command_after_a_stop_requests_no_chapter_a_second_time(tmp_path):
    error = FetchError(f"{NOVEL_URL}/4", "HTTP 503 (after 4 attempts)")
    first = FakeSource(failures={4: error})
    run(first, NOVEL_URL, "-o", str(tmp_path))
    second = FakeSource()

    code = run(second, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert second.chapter_requests == list(range(4, 13))
    assert epub_files(tmp_path) == ["Dust and Brass.epub"]
    assert len(chapter_documents(tmp_path / "Dust and Brass.epub")) == 12


def test_a_stop_with_a_named_file_writes_that_file_and_prints_no_command(
    tmp_path, capsys
):
    source = FakeSource(failures={3: FetchError(f"{NOVEL_URL}/3", "HTTP 500")})
    target = str(tmp_path / "brass.epub")

    code = run(source, NOVEL_URL, "-c", "1-4", "-o", target, "--delay", "0")

    assert code == 1
    assert epub_files(tmp_path) == ["brass.epub"]
    assert len(chapter_documents(tmp_path / "brass.epub")) == 2
    output = capsys.readouterr()
    assert "lightnovel-get " not in output.out + output.err
    assert output.err.splitlines()[-1] == (
        "To get the other 2 chapters, type the same command again."
    )


def test_failure_on_the_first_chapter_saves_nothing(tmp_path, capsys):
    source = FakeSource(failures={2: FetchError(f"{NOVEL_URL}/2", "HTTP 500")})

    code = run(source, NOVEL_URL, "-c", "2-3", "-o", str(tmp_path))

    assert code == 1
    assert epub_files(tmp_path) == []
    output = capsys.readouterr()
    assert output.err.endswith(
        f"Chapter 2 stopped the run. The request for {NOVEL_URL}/2 failed: HTTP 500.\n"
        "Nothing was saved.\n"
        "To get the other 2 chapters, type the same command again.\n"
    )
    assert "Saved" not in output.out


def test_bot_check_on_the_novel_page_returns_1_with_the_message(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    source = FakeSource(novel_error=BotCheckError(NOVEL_URL, "bot check"))

    code = run(source, NOVEL_URL)

    assert code == 1
    assert epub_files(tmp_path) == []
    message = capsys.readouterr().err
    assert "fake.test returned a bot check" in message
    assert "does not go around bot checks" in message
    assert "Try again later" in message


def test_bot_check_during_the_download_saves_the_done_chapters(tmp_path, capsys):
    source = FakeSource(failures={3: BotCheckError(f"{NOVEL_URL}/3", "bot check")})

    code = run(source, NOVEL_URL, "-c", "1-5", "-o", str(tmp_path))

    assert code == 1
    assert source.chapter_requests == [1, 2, 3]
    book = tmp_path / "Dust and Brass (1-5).epub"
    assert epub_files(tmp_path) == [book.name]
    assert len(chapter_documents(book)) == 2
    output = capsys.readouterr()
    assert output.err.endswith(
        "Chapter 3 stopped the run. fake.test returned a bot check. "
        "This tool does not go around bot checks. Try again later.\n"
    )
    assert output.out.splitlines()[-1].startswith(f"Saved {book} (2 of 5 chapters, ")
    assert "type the same command again" not in output.err


def test_login_page_stops_the_run_with_the_message(tmp_path, capsys):
    source = FakeSource(failures={5: LoginWallError(f"{NOVEL_URL}/5", "login")})

    code = run(source, NOVEL_URL, "-c", "1-12", "-o", str(tmp_path))

    assert code == 1
    assert source.chapter_requests == [1, 2, 3, 4, 5]
    message = capsys.readouterr().err
    assert (
        "Chapter 5 stopped the run. fake.test asks for a login. "
        "This tool does not log in." in message
    )
    assert "type the same command again" not in message


def test_robots_rule_stops_the_run_with_the_message(tmp_path, capsys):
    error = RobotsError(f"{NOVEL_URL}/1", "does not permit this address")
    source = FakeSource(failures={1: error})

    code = run(source, NOVEL_URL, "-c", "1-6", "-o", str(tmp_path))

    assert code == 1
    assert epub_files(tmp_path) == []
    message = capsys.readouterr().err
    assert (
        "The robots.txt file of fake.test does not permit this address. "
        "The tool stops." in message
    )
    assert "type the same command again" not in message


def test_a_wait_that_the_site_asks_for_is_shown(tmp_path, serve, capsys, monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(
        "lightnovel_get.cli.Fetcher", functools.partial(Fetcher, sleep=sleeps.append)
    )
    server = serve(
        Reply(status=429, headers={"Retry-After": "1"}),
        Reply(body=JPEG, headers={"Content-Type": "image/jpeg"}),
    )
    source = FakeSource(a_novel(cover_url=server.url + "/covers/brass.png"))

    code = run(source, NOVEL_URL, "-c", "1", "-o", str(tmp_path), "--delay", "0")

    assert code == 0
    assert server.paths == ["/robots.txt", "/covers/brass.png", "/covers/brass.png"]
    assert sleeps == [1.0]
    assert "127.0.0.1 asks for a wait of 1 second." in capsys.readouterr().out


def test_the_wait_text_says_seconds_for_a_wait_of_30_seconds(
    tmp_path, serve, capsys, monkeypatch
):
    sleeps: list[float] = []
    monkeypatch.setattr(
        "lightnovel_get.cli.Fetcher", functools.partial(Fetcher, sleep=sleeps.append)
    )
    server = serve(
        Reply(status=503, headers={"Retry-After": "30"}),
        Reply(body=JPEG, headers={"Content-Type": "image/jpeg"}),
    )
    source = FakeSource(a_novel(cover_url=server.url + "/covers/brass.png"))

    code = run(source, NOVEL_URL, "-c", "1", "-o", str(tmp_path), "--delay", "0")

    assert code == 0
    assert sleeps == [30.0]
    assert "127.0.0.1 asks for a wait of 30 seconds." in capsys.readouterr().out


def test_novel_that_does_not_exist_returns_1(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = FakeSource(novel_error=NotFoundError(NOVEL_URL, "HTTP 404"))

    code = run(source, NOVEL_URL)

    assert code == 1
    assert capsys.readouterr().err == f"The page {NOVEL_URL} does not exist.\n"


def test_ctrl_c_after_a_chapter_saves_the_done_chapters_and_returns_130(
    tmp_path, capsys
):
    source = FakeSource(failures={3: KeyboardInterrupt()})

    code = run(source, NOVEL_URL, "-c", "1-4", "-o", str(tmp_path))

    assert code == 130
    book = tmp_path / "Dust and Brass (1-4).epub"
    assert epub_files(tmp_path) == [book.name]
    assert chapter_documents(book) == ["chapter-00001.xhtml", "chapter-00002.xhtml"]
    output = capsys.readouterr()
    assert output.err.endswith(
        "Stopped. 2 of 4 chapters are stored on this computer.\n"
        "To get the other 2 chapters, type the same command again.\n"
    )
    assert output.out.splitlines()[-1].startswith(f"Saved {book} (2 of 4 chapters, ")


def test_ctrl_c_before_a_chapter_is_done_saves_nothing_and_returns_130(tmp_path):
    source = FakeSource(failures={1: KeyboardInterrupt()})

    code = run(source, NOVEL_URL, "-c", "1-4", "-o", str(tmp_path))

    assert code == 130
    assert epub_files(tmp_path) == []


def test_cover_is_downloaded_into_the_book(tmp_path, serve, capsys):
    server = serve(Reply(body=JPEG, headers={"Content-Type": "image/png"}))
    source = FakeSource(a_novel(cover_url=server.url + "/covers/brass.png"))

    code = run(
        source, NOVEL_URL, "-c", "1", "-o", str(tmp_path / "brass.epub"), "--delay", "0"
    )

    assert code == 0
    assert server.paths == ["/robots.txt", "/covers/brass.png"]
    (cover,) = epub.read_epub(str(tmp_path / "brass.epub")).get_items_of_type(
        ebooklib.ITEM_COVER
    )
    assert (cover.get_name(), cover.media_type) == ("cover.jpg", "image/jpeg")
    assert cover.get_content() == JPEG


def test_failed_cover_download_gives_a_warning_and_a_book_without_cover(
    tmp_path, serve, capsys
):
    server = serve(Reply(status=404))
    source = FakeSource(a_novel(cover_url=server.url + "/covers/brass.png"))

    code = run(
        source,
        NOVEL_URL,
        "-c",
        "1-2",
        "-o",
        str(tmp_path / "brass.epub"),
        "--delay",
        "0",
    )

    assert code == 0
    assert "Warning: the book will have no cover" in capsys.readouterr().err
    book = epub.read_epub(str(tmp_path / "brass.epub"))
    assert list(book.get_items_of_type(ebooklib.ITEM_COVER)) == []
    assert chapter_documents(tmp_path / "brass.epub") == [
        "chapter-00001.xhtml",
        "chapter-00002.xhtml",
    ]


def test_a_cover_that_is_not_an_image_gives_a_warning_and_a_book_without_cover(
    tmp_path, serve, capsys
):
    page = b"<!DOCTYPE html><title>Not found</title>"
    server = serve(Reply(body=page, headers={"Content-Type": "image/png"}))
    source = FakeSource(a_novel(cover_url=server.url + "/covers/brass.png"))

    code = run(
        source, NOVEL_URL, "-c", "1", "-o", str(tmp_path / "brass.epub"), "--delay", "0"
    )

    assert code == 0
    assert "Warning: the book will have no cover" in capsys.readouterr().err
    book = epub.read_epub(str(tmp_path / "brass.epub"))
    assert list(book.get_items_of_type(ebooklib.ITEM_COVER)) == []


CHALLENGE = Reply(
    status=403,
    body=b"<!DOCTYPE html><title>Just a moment...</title>",
    headers={"cf-mitigated": "challenge"},
)


def test_a_bot_check_for_the_cover_stops_the_run(tmp_path, serve, capsys):
    server = serve(CHALLENGE)
    novel = a_novel(
        url=server.url + "/dust-and-brass", cover_url=server.url + "/covers/brass.png"
    )
    source = FakeSource(novel)

    code = run(source, NOVEL_URL, "-c", "1-3", "-o", str(tmp_path), "--delay", "0")

    assert code == 1
    assert server.paths == ["/robots.txt", "/covers/brass.png"]
    assert source.chapter_requests == []
    assert epub_files(tmp_path) == []
    message = capsys.readouterr().err
    assert (
        "The cover stopped the run. 127.0.0.1 returned a bot check. "
        "This tool does not go around bot checks." in message
    )
    assert "Nothing was saved." in message
    assert "type the same command again" not in message


def test_a_login_page_for_the_cover_stops_the_run(tmp_path, serve, capsys):
    server = serve(Reply(status=302, headers={"Location": "/auth/login"}))
    novel = a_novel(
        url=server.url + "/dust-and-brass", cover_url=server.url + "/covers/brass.png"
    )
    source = FakeSource(novel)

    code = run(source, NOVEL_URL, "-c", "1-3", "-o", str(tmp_path), "--delay", "0")

    assert code == 1
    assert server.paths == ["/robots.txt", "/covers/brass.png"]
    assert source.chapter_requests == []
    assert epub_files(tmp_path) == []
    message = capsys.readouterr().err
    assert (
        "The cover stopped the run. 127.0.0.1 asks for a login. "
        "This tool does not log in." in message
    )
    assert "Nothing was saved." in message


def test_a_robots_rule_for_the_cover_gives_a_book_with_no_cover(
    tmp_path, serve, capsys
):
    server = serve(robots=Reply(body=b"User-agent: *\nDisallow: /covers/\n"))
    novel = a_novel(
        url=server.url + "/dust-and-brass", cover_url=server.url + "/covers/brass.png"
    )
    source = FakeSource(novel)

    code = run(
        source,
        NOVEL_URL,
        "-c",
        "1-3",
        "-o",
        str(tmp_path / "brass.epub"),
        "--delay",
        "0",
    )

    assert code == 0
    assert server.paths == ["/robots.txt"]
    message = capsys.readouterr().err
    assert (
        "Warning: the book will have no cover. "
        f"The cover address is {server.url}/covers/brass.png. "
        "The robots.txt file of 127.0.0.1 does not permit this address." in message
    )
    assert "stop" not in message
    book = epub.read_epub(str(tmp_path / "brass.epub"))
    assert list(book.get_items_of_type(ebooklib.ITEM_COVER)) == []
    assert len(chapter_documents(tmp_path / "brass.epub")) == 3


@pytest.mark.parametrize("second_host", ["other port", "other scheme", "redirect"])
def test_a_bot_check_for_a_cover_on_a_second_host_gives_a_book_with_no_cover(
    tmp_path, serve, closed_port_url, capsys, second_host
):
    server = serve(CHALLENGE)
    novel_url = {
        "other port": closed_port_url,
        "other scheme": server.url.replace("http://", "https://"),
        "redirect": "",
    }[second_host]
    cover_url = server.url + "/covers/brass.png"
    if second_host == "redirect":
        novel_host = serve(Reply(status=302, headers={"Location": cover_url}))
        novel_url, cover_url = novel_host.url, novel_host.url + "/brass.png"
    novel = a_novel(url=novel_url + "/dust-and-brass", cover_url=cover_url)
    source = FakeSource(novel)

    code = run(
        source,
        NOVEL_URL,
        "-c",
        "1-3",
        "-o",
        str(tmp_path / "brass.epub"),
        "--delay",
        "0",
    )

    assert code == 0
    assert server.paths == ["/robots.txt", "/covers/brass.png"]
    message = capsys.readouterr().err
    assert (
        "Warning: the book will have no cover. 127.0.0.1 returned a bot check."
        in message
    )
    assert "stop" not in message
    book = epub.read_epub(str(tmp_path / "brass.epub"))
    assert list(book.get_items_of_type(ebooklib.ITEM_COVER)) == []
    assert len(chapter_documents(tmp_path / "brass.epub")) == 3


def test_a_login_page_for_a_cover_on_a_second_host_gives_a_book_with_no_cover(
    tmp_path, serve, closed_port_url, capsys
):
    server = serve(Reply(status=302, headers={"Location": "/auth/login"}))
    novel = a_novel(
        url=closed_port_url + "/dust-and-brass",
        cover_url=server.url + "/covers/brass.png",
    )
    source = FakeSource(novel)

    code = run(
        source,
        NOVEL_URL,
        "-c",
        "1-3",
        "-o",
        str(tmp_path / "brass.epub"),
        "--delay",
        "0",
    )

    assert code == 0
    assert server.paths == ["/robots.txt", "/covers/brass.png"]
    message = capsys.readouterr().err
    assert (
        "Warning: the book will have no cover. 127.0.0.1 asks for a login. "
        "This tool does not log in." in message
    )
    assert "stop" not in message
    book = epub.read_epub(str(tmp_path / "brass.epub"))
    assert list(book.get_items_of_type(ebooklib.ITEM_COVER)) == []
    assert len(chapter_documents(tmp_path / "brass.epub")) == 3


def test_a_bot_check_for_a_cover_stops_the_run_when_the_novel_address_cannot_be_read(
    tmp_path, serve, capsys
):
    server = serve(CHALLENGE)
    novel = a_novel(url="http://[::1/dust-and-brass", cover_url=server.url + "/c.png")
    source = FakeSource(novel)

    code = run(source, NOVEL_URL, "-c", "1-3", "-o", str(tmp_path), "--delay", "0")

    assert code == 1
    assert server.paths == ["/robots.txt", "/c.png"]
    assert source.chapter_requests == []
    assert "The cover stopped the run. 127.0.0.1 returned a bot check." in (
        capsys.readouterr().err
    )


def test_a_login_page_for_a_cover_stops_the_run_when_the_novel_address_cannot_be_read(
    tmp_path, serve, capsys
):
    server = serve(Reply(status=302, headers={"Location": "/auth/login"}))
    novel = a_novel(url="http://[::1/dust-and-brass", cover_url=server.url + "/c.png")
    source = FakeSource(novel)

    code = run(source, NOVEL_URL, "-c", "1-3", "-o", str(tmp_path), "--delay", "0")

    assert code == 1
    assert server.paths == ["/robots.txt", "/c.png"]
    assert source.chapter_requests == []
    assert epub_files(tmp_path) == []
    assert "The cover stopped the run. 127.0.0.1 asks for a login." in (
        capsys.readouterr().err
    )


def test_a_bot_check_for_a_cover_on_the_default_port_of_the_novel_host_stops_the_run(
    tmp_path, capsys, monkeypatch
):
    cover_url = "https://fake.test:443/covers/brass.jpg"

    class BlockedCover:
        def __init__(self, **options: object) -> None:
            pass

        def content(self, url: str) -> bytes:
            raise BotCheckError(url, "HTTP 403, a bot check")

        def close(self) -> None:
            pass

    monkeypatch.setattr("lightnovel_get.cli.Fetcher", BlockedCover)
    source = FakeSource(a_novel(cover_url=cover_url))

    code = run(source, NOVEL_URL, "-c", "1-3", "-o", str(tmp_path))

    assert code == 1
    assert source.chapter_requests == []
    assert epub_files(tmp_path) == []
    assert (
        "The cover stopped the run. fake.test returned a bot check."
        in capsys.readouterr().err
    )


class FetchingSource(FakeSource):
    def __init__(self, novel: Novel, fetcher: Fetcher) -> None:
        super().__init__(novel)
        self._fetcher = fetcher

    def chapter(self, ref: ChapterRef) -> str:
        super().chapter(ref)
        return self._fetcher.text(ref.url)


def test_a_redirect_to_a_file_address_stops_with_a_text_that_names_the_redirect(
    tmp_path, serve, capsys
):
    server = serve(
        Reply(body=b"<p>One.</p>"),
        Reply(status=302, headers={"Location": "file:///etc/passwd"}),
        Reply(body=b"late"),
    )
    novel = a_novel(url=server.url + "/dust-and-brass")
    argv = [NOVEL_URL, "-c", "1-3", "-o", str(tmp_path), "--delay", "0"]

    code = main(argv, make_sources=lambda fetcher: (FetchingSource(novel, fetcher),))

    assert code == 1
    assert server.paths == ["/robots.txt", "/dust-and-brass/1", "/dust-and-brass/2"]
    output = capsys.readouterr()
    screen = output.out + output.err
    assert (
        f"Chapter 2 stopped the run. The request for {server.url}/dust-and-brass/2 "
        "failed: the site sent a redirect to file:///etc/passwd" in screen
    )
    assert "None" not in screen
    assert "robots.txt" not in screen
    assert "connection failed" not in screen


class NovelPageSource(FetchingSource):
    def novel(self, url: str) -> Novel:
        self._fetcher.text(self._novel.url)
        return super().novel(url)


def test_a_redirect_target_with_a_control_character_does_not_reach_the_screen(
    tmp_path, serve, capsys
):
    target = "ftp://a.test/" + chr(27) + "]0;pwned" + chr(7) + chr(27) + "[2J"
    server = serve(Reply(status=302, headers={"Location": target}), Reply(body=b"x"))
    novel = a_novel(url=server.url + "/dust-and-brass")
    argv = [NOVEL_URL, "-c", "1-3", "-o", str(tmp_path), "--delay", "0"]

    code = main(argv, make_sources=lambda fetcher: (NovelPageSource(novel, fetcher),))

    assert code == 1
    assert server.paths == ["/robots.txt", "/dust-and-brass"]
    output = capsys.readouterr()
    screen = output.out + output.err
    assert "the site sent a redirect to ftp://a.test/" in screen
    assert chr(27) not in screen
    assert chr(7) not in screen


def test_the_book_holds_the_novel_facts_and_the_chapter_text(tmp_path):
    target = tmp_path / "brass.epub"

    source = FakeSource()

    code = run(source, NOVEL_URL, "-c", "2-3", "-o", str(target))

    assert code == 0
    book = epub.read_epub(str(target))
    novel = a_novel()
    assert [
        [value for value, _ in book.get_metadata("DC", name)]
        for name in ("identifier", "title", "creator", "subject", "description")
    ] == [
        [f"{novel.url}#chapters=2-3"],
        [novel.title],
        list(novel.authors),
        list(novel.genres),
        [novel.description],
    ]
    title_page = book.get_item_with_href("title.xhtml").get_body_content().decode()
    assert "Status: Ongoing" in title_page
    third = book.get_item_with_href("chapter-00003.xhtml").get_body_content().decode()
    assert "<h1>Chapter 3: Gear 3</h1>" in third
    assert "<p>The clock struck 3.</p>" in third
    assert "raw" not in third
    assert source.cleaned == [
        f"{NOVEL_URL}/2",
        f"{NOVEL_URL}/3",
        f"{NOVEL_URL}/2",
        f"{NOVEL_URL}/3",
    ]


def test_terminal_prompts_for_the_novel_and_the_chapters(
    tmp_path, capsys, monkeypatch, type_answers
):
    monkeypatch.chdir(tmp_path)
    source = SearchingSource(results={"Dust And Brass": (a_hit("Dust and Brass"),)})
    type_answers("", "Dust And Brass", "9-3", "2-3")

    code = run(source)

    assert code == 0
    assert source.queries == ["Dust And Brass"]
    assert source.novel_requests == [NOVEL_URL]
    assert epub_files(tmp_path) == ["Dust and Brass (2-3).epub"]
    output = capsys.readouterr()
    assert "1-50, 60, 100-, -20" in output.out
    assert "'9-3' is not valid" in output.err


@pytest.mark.parametrize(
    "argv",
    [[""], ["   "], ["--", "---"], ["--", "-_ -"], ["-", "_"]],
)
def test_a_text_with_no_character_for_a_query_is_no_novel_with_no_terminal(
    capsys, monkeypatch, home, argv
):
    monkeypatch.setenv("COLUMNS", "200")
    source = SearchingSource(results={"": (a_hit("Dust and Brass"),)})

    code = run(source, *argv)

    assert code == 2
    assert source.queries == []
    assert source.novel_requests == []
    assert not home.exists()
    assert capsys.readouterr() == (
        "",
        f"{USAGE_LINE}lightnovel-get: error: give a novel name or a novel address\n",
    )


@pytest.mark.parametrize(
    ("answer", "query"),
    [("--update", "update"), ("--list", "list"), ("--forget", "forget")],
)
def test_an_answer_with_the_text_of_a_flag_is_a_novel_name(
    home, capsys, type_answers, answer, query
):
    shelve(home, "Amber Gate", AMBER, "fake", (DONE,))
    source = SearchingSource()
    type_answers(answer)

    code = main([], make_sources=lambda fetcher: (source,), home=home)

    assert code == 1
    assert source.queries == [query]
    assert capsys.readouterr() == (
        "Novel name or address: ",
        (
            f'Fake has no novel that matches "{answer}". Examine the spelling,'
            " or paste the address of the novel from your browser.\n"
        ),
    )
    assert library_of(home) == ["Amber Gate"]


@pytest.mark.parametrize("text", ["!!!", "the"])
def test_a_text_with_a_character_for_a_query_goes_to_the_search(
    capsys, type_answers, text
):
    source = SearchingSource()

    assert run(source, text) == 1
    assert source.queries == [text]

    type_answers("---", text)

    assert run(source) == 1
    assert source.queries == [text, text]


def test_a_text_with_no_character_for_a_query_asks_for_the_novel_again(
    capsys, home, type_answers
):
    source = SearchingSource()
    type_answers("---", "", "_ _", "lantern")

    code = run(source, "--", "---")

    assert code == 1
    assert source.queries == ["lantern"]
    output = capsys.readouterr()
    assert output.out.count("Novel name or address: ") == 4
    assert output.err == (
        'Fake has no novel that matches "lantern". Examine the spelling,'
        " or paste the address of the novel from your browser.\n"
    )


def test_terminal_asks_again_for_a_selection_past_the_last_chapter(
    tmp_path, capsys, monkeypatch, type_answers
):
    monkeypatch.chdir(tmp_path)
    source = FakeSource()
    type_answers("13", "12")

    code = run(source, NOVEL_URL)

    assert code == 0
    assert epub_files(tmp_path) == ["Dust and Brass (12).epub"]
    assert "The selection has no chapter in 1-12." in capsys.readouterr().err


def test_terminal_chapter_prompt_defaults_to_all(tmp_path, monkeypatch, type_answers):
    monkeypatch.chdir(tmp_path)
    source = FakeSource(count=2)
    type_answers("")

    code = run(source, NOVEL_URL)

    assert code == 0
    assert epub_files(tmp_path) == ["Dust and Brass.epub"]


def test_terminal_asks_before_an_overwrite(tmp_path, type_answers, capsys):
    target = tmp_path / "brass.epub"
    target.write_bytes(b"old")
    source = FakeSource()
    type_answers("n")

    code = run(source, NOVEL_URL, "-c", "1", "-o", str(target))

    assert code == 1
    assert target.read_bytes() == b"old"
    assert source.chapter_requests == []
    assert (
        f"{target} exists and this tool did not write it for this novel. "
        "Replace it? [y/N] Nothing was saved.\n"
    ) in capsys.readouterr().out


def test_terminal_overwrites_after_a_yes(tmp_path, type_answers):
    target = tmp_path / "brass.epub"
    target.write_bytes(b"old")
    type_answers("y")

    code = run(FakeSource(), NOVEL_URL, "-c", "1", "-o", str(target))

    assert code == 0
    assert chapter_documents(target) == ["chapter-00001.xhtml"]


class PagedSource(FakeSource):
    def __init__(
        self,
        *,
        page_failure: BaseException | None = None,
        page_size: int = 5,
        failures: dict[int, BaseException] | None = None,
        count: int = 12,
    ) -> None:
        super().__init__(failures=failures, count=count)
        self._page_failure = page_failure
        self._page_size = page_size
        self.events: list[str] = []

    def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
        novel, listed = super().novel(url)
        assert isinstance(listed, Listed)
        refs = listed.refs
        size = self._page_size
        count = (len(refs) - 1) // size + 1
        last = refs[(count - 1) * size :]
        return novel, Paged(size, count, refs[:size], last, self.read_page)

    def read_page(self, page: int) -> tuple[ChapterRef, ...]:
        self.events.append(f"page {page}")
        if self._page_failure is not None:
            raise self._page_failure
        first = (page - 1) * self._page_size + 1
        return tuple(self.ref(n) for n in range(first, first + self._page_size))

    def chapter(self, ref: ChapterRef) -> str:
        raw = super().chapter(ref)
        self.events.append(f"chapter {self.chapter_requests[-1]}")
        return raw


@pytest.mark.parametrize(
    ("chapters", "pages"),
    [("all", ["page 2"]), ("1-5", []), ("11-12", []), ("5, 11", []), ("6", ["page 2"])],
)
def test_a_paged_list_reads_only_the_middle_pages_that_hold_a_selected_chapter(
    tmp_path, chapters, pages
):
    source = PagedSource()

    code = run(source, NOVEL_URL, "-c", chapters, "-o", str(tmp_path))

    assert code == 0
    assert [event for event in source.events if event.startswith("page")] == pages


def test_a_paged_list_gives_each_chapter_its_position(tmp_path):
    source = PagedSource()

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    book = epub.read_epub(str(tmp_path / "Dust and Brass.epub"))
    assert [item.title for item in book.toc][1:] == [
        f"Chapter {n}: Gear {n}" for n in range(1, 13)
    ]
    assert chapter_documents(tmp_path / "Dust and Brass.epub") == [
        f"chapter-{n:05d}.xhtml" for n in range(1, 13)
    ]
    assert source.events == ["page 2", *(f"chapter {n}" for n in range(1, 13))]


def test_a_failed_middle_list_page_stops_before_any_chapter(tmp_path, capsys):
    error = FetchError(f"{NOVEL_URL}?page=2", "HTTP 503 (after 4 attempts)")
    source = PagedSource(page_failure=error)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert epub_files(tmp_path) == []
    assert source.events == ["page 2"]
    assert capsys.readouterr().err.endswith(
        f"The request for {NOVEL_URL}?page=2 failed: HTTP 503 (after 4 attempts).\n"
        "Nothing was saved.\n"
    )


def test_a_repeated_chapter_key_is_downloaded_one_time(tmp_path, capsys):
    source = FakeSource(count=3)
    novel, listed = source.novel(NOVEL_URL)
    assert isinstance(listed, Listed)
    repeated = Listed((*listed.refs, listed.refs[1]))

    class RepeatedSource(FakeSource):
        def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
            return novel, repeated

    other = RepeatedSource()

    code = run(other, NOVEL_URL, "-c", "all", "-o", str(tmp_path))

    assert code == 0
    assert other.chapter_requests == [1, 2, 3]
    assert epub_files(tmp_path) == ["Dust and Brass.epub"]
    assert chapter_documents(tmp_path / "Dust and Brass.epub") == [
        f"chapter-{n:05d}.xhtml" for n in (1, 2, 3)
    ]
    shown = capsys.readouterr()
    assert shown.err == ""
    assert "│ Chapters  4 " in shown.out
    assert shown.out.splitlines()[-2].startswith(
        f"Saved {tmp_path / 'Dust and Brass.epub'} (3 of 3 chapters, "
    )
    assert shown.out.splitlines()[-1] == LATER


ESC, BEL = chr(27), chr(7)
NOT_PRINTABLE = (
    ESC,
    BEL,
    chr(0x01),
    chr(0x9B),
    chr(0x202E),
    chr(0x2028),
    chr(0x2029),
    chr(0x200B),
    chr(0xFEFF),
    chr(0xAD),
)
REPLACEMENT = chr(0xFFFD)
RICH_CONTROLS = re.compile(r"(?:^|(?<=[\r\n]))(?:\x1b\[(?:\?25[lh]|2K|1A)|\r)+")


def each_escape_is_from_rich(shown: str) -> bool:
    """An ESC counts as one of rich only in a control at the start of a line or after a carriage return."""
    return ESC not in RICH_CONTROLS.sub("", shown)


def one_terminal(monkeypatch, width: int) -> io.StringIO:
    terminal = io.StringIO()

    def console(**options: object) -> Console:
        options.pop("stderr", None)
        return Console(
            file=terminal,
            force_terminal=True,
            color_system=None,
            width=width,
            **options,
        )

    monkeypatch.setattr("lightnovel_get.cli.Console", console)
    return terminal


TERMINAL_CODES = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])|\r|\n|[^\x1b\r\n]+|\x1b")


def final_screen(stream: str) -> str:
    rows = [""]
    row = column = 0
    for match in TERMINAL_CODES.finditer(stream):
        token, argument, code = match.group(), match.group(1), match.group(2)
        if token == "\n":
            row, column = row + 1, 0
            rows += [""] * (row + 1 - len(rows))
        elif token == "\r":
            column = 0
        elif code == "A":
            row = max(0, row - int(argument or 1))
        elif code == "K":
            rows[row] = "" if argument == "2" else rows[row][:column]
        elif code is None:
            line = rows[row].ljust(column)
            rows[row] = line[:column] + token + line[column + len(token) :]
            column += len(token)
    return "".join(line.rstrip() + "\n" for line in rows).rstrip("\n") + "\n"


def wait_until_shown(terminal: io.StringIO, text: str) -> None:
    end = time.monotonic() + 10
    while text not in terminal.getvalue():
        assert time.monotonic() < end, f"{text!r} did not reach the terminal in 10 s"
        time.sleep(0.01)


def capture_screen(monkeypatch, width: int):
    terminal = one_terminal(monkeypatch, width)

    def read() -> str:
        text = terminal.getvalue()
        assert text, "the command wrote nothing to the terminal"
        return text

    return read


@pytest.fixture
def screen(monkeypatch):
    return capture_screen(monkeypatch, 200)


def test_a_character_that_is_not_printable_reaches_the_screen_as_a_replacement(
    tmp_path, screen
):
    marks = "".join(NOT_PRINTABLE)
    novel = a_novel(
        title="Dust" + ESC + "]0;Brass" + BEL + ESC + "[7;31m" + marks,
        authors=("Mira" + marks,),
        genres=("Fantasy" + marks + "\t\n",),
        status="Ongoing" + marks,
        url=NOVEL_URL + marks,
    )
    failed_url = f"{NOVEL_URL}/3" + ESC + "]0;x" + BEL + ESC + "[2J"
    source = FakeSource(
        novel,
        titles={2: "Gear 2" + ESC + "[7;31m" + marks},
        failures={3: FetchError(failed_url, "HTTP 500")},
    )

    code = run(source, f"{NOVEL_URL}/typed{marks}", "-c", "1-3", "-o", str(tmp_path))

    shown = screen()
    assert code == 1
    assert each_escape_is_from_rich(shown)
    assert ESC + "[7;31m" not in shown and ESC + "[2J" not in shown
    for character in NOT_PRINTABLE[1:]:
        assert character not in shown
    replaced = REPLACEMENT * len(NOT_PRINTABLE)
    for text in (
        f"Loading {NOVEL_URL}/typed{replaced}",
        "Dust"
        + REPLACEMENT
        + "]0;Brass"
        + REPLACEMENT
        + REPLACEMENT
        + "[7;31m"
        + replaced,
        "Mira" + replaced,
        "Fantasy" + replaced + REPLACEMENT * 2,
        "Ongoing" + replaced,
        NOVEL_URL + replaced,
        "Gear 2" + REPLACEMENT + "[7;31m" + replaced,
        f"Chapter 3 stopped the run. The request for {NOVEL_URL}/3"
        + REPLACEMENT
        + "]0;x"
        + REPLACEMENT
        + REPLACEMENT
        + "[2J failed: HTTP 500.",
    ):
        assert text in shown


CONTROL_TAILS = ("[0m", "[2K", "[?25l", "[?25h", "[1A")
TAILS = "".join(ESC + tail for tail in CONTROL_TAILS)
REPLACED_TAILS = "".join(REPLACEMENT + tail for tail in CONTROL_TAILS)


def test_an_escape_before_a_sequence_that_rich_writes_is_a_replacement(
    tmp_path, screen
):
    novel = a_novel(
        title="Dust" + TAILS + "Brass",
        authors=("Mira" + TAILS + "Vale",),
        genres=("Fantasy" + TAILS + "Lore",),
        status="Ongoing" + TAILS + "Now",
        url=NOVEL_URL + TAILS + "/x",
    )
    failed_url = f"{NOVEL_URL}/3" + TAILS + "/y"
    source = FakeSource(
        novel,
        titles={2: "Gear" + TAILS + "Two"},
        failures={3: FetchError(failed_url, "HTTP 500")},
    )

    code = run(
        source, f"{NOVEL_URL}/typed" + TAILS + "/z", "-c", "1-3", "-o", str(tmp_path)
    )

    shown = screen()
    assert code == 1
    for text in (
        f"Loading {NOVEL_URL}/typed" + REPLACED_TAILS + "/z",
        "Dust" + REPLACED_TAILS + "Brass",
        "Mira" + REPLACED_TAILS + "Vale",
        "Fantasy" + REPLACED_TAILS + "Lore",
        "Ongoing" + REPLACED_TAILS + "Now",
        NOVEL_URL + REPLACED_TAILS + "/x",
        "Gear" + REPLACED_TAILS + "Two",
        f"Chapter 3 stopped the run. The request for {NOVEL_URL}/3"
        + REPLACED_TAILS
        + "/y failed: HTTP 500.",
    ):
        assert text in shown
    assert each_escape_is_from_rich(shown)


def test_a_character_that_is_not_printable_in_the_overwrite_question_is_a_replacement(
    tmp_path, screen, type_answers
):
    marks = chr(0x9B) + chr(0x202E)
    target = tmp_path / f"Dust{marks}.epub"
    target.write_bytes(b"old")
    type_answers("n")

    code = run(FakeSource(), NOVEL_URL, "-c", "1", "-o", str(target))

    shown = screen()
    assert code == 1
    assert marks[0] not in shown and marks[1] not in shown
    assert (
        f"Dust{REPLACEMENT * 2}.epub exists and this tool did not write it for this"
        " novel. Replace it? [y/N]" in shown
    )


def test_a_character_that_is_not_printable_in_a_chapters_answer_is_a_replacement(
    tmp_path, screen, type_answers
):
    marks = "".join(NOT_PRINTABLE)
    type_answers("9" + marks + "9", "1")

    code = run(FakeSource(), NOVEL_URL, "-o", str(tmp_path))

    shown = screen()
    assert code == 0
    assert epub_files(tmp_path) == ["Dust and Brass (1).epub"]
    for character in NOT_PRINTABLE[1:]:
        assert character not in shown
    lines = [line for line in shown.split("\n") if "is not a chapter number" in line]
    assert len(lines) == 1
    assert ESC not in lines[0]
    assert lines[0].endswith(
        f"'9{REPLACEMENT * len(NOT_PRINTABLE)}9' is not a chapter number or a range. "
        "Use all, or a list such as 1-50, 60, 100-, -20."
    )


def test_a_typed_address_with_a_character_that_is_not_printable_shows_a_replacement(
    tmp_path, screen
):
    code = run(FakeSource(), "https://unknown.test/" + ESC + "]0;x" + BEL)

    shown = screen()
    assert code == 2
    assert each_escape_is_from_rich(shown) and BEL not in shown
    assert (
        "No source supports https://unknown.test/" + REPLACEMENT + "]0;x" + REPLACEMENT
        in shown
    )


LATER = "To get new chapters later, type: lightnovel-get --update"
USAGE_LINE = (
    "usage: lightnovel-get [NOVEL ...] [-c SPEC] [-o PATH] [--source NAME]"
    " [--delay SECONDS]\n"
    "       lightnovel-get --update [--delay SECONDS]\n"
    "       lightnovel-get --list\n"
    "       lightnovel-get --forget NOVEL ...\n"
    "       lightnovel-get --version\n"
)


def argument_error(capsysbinary, monkeypatch, *argv: str) -> bytes:
    monkeypatch.setenv("COLUMNS", "200")
    source = FakeSource()
    with pytest.raises(SystemExit) as exit:
        run(source, *argv)
    assert exit.value.code == 2
    assert source.novel_requests == []
    output = capsysbinary.readouterr()
    assert output.out == b""
    return output.err


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (
            ["x", "--delay", ESC + "ZA" + BEL + "ZB"],
            f"argument --delay: '{REPLACEMENT}ZA{REPLACEMENT}ZB' is not a number",
        ),
        (["x", "--bad" + ESC + "ZC"], f"unrecognized arguments: --bad{REPLACEMENT}ZC"),
        (["x", "--bad\nZD"], f"unrecognized arguments: --bad{REPLACEMENT}ZD"),
        (
            ["x", "--delay", "ZE" + "".join(NOT_PRINTABLE) + "ZF"],
            f"argument --delay: 'ZE{REPLACEMENT * len(NOT_PRINTABLE)}ZF' is not a number",
        ),
        (
            ["x", "--bad" + "".join(NOT_PRINTABLE) + "ZG"],
            f"unrecognized arguments: --bad{REPLACEMENT * len(NOT_PRINTABLE)}ZG",
        ),
    ],
)
def test_an_argument_error_shows_a_replacement_for_a_character_that_is_not_printable(
    capsysbinary, monkeypatch, argv, message
):
    err = argument_error(capsysbinary, monkeypatch, *argv)

    assert err == f"{USAGE_LINE}lightnovel-get: error: {message}\n".encode()


def test_an_argument_error_with_printable_text_has_the_usage_line_and_the_message(
    capsysbinary, monkeypatch
):
    err = argument_error(capsysbinary, monkeypatch, "x", "--delay", "abc")

    assert err == (
        b"usage: lightnovel-get [NOVEL ...] [-c SPEC] [-o PATH] [--source NAME]"
        b" [--delay SECONDS]\n"
        b"       lightnovel-get --update [--delay SECONDS]\n"
        b"       lightnovel-get --list\n"
        b"       lightnovel-get --forget NOVEL ...\n"
        b"       lightnovel-get --version\n"
        b"lightnovel-get: error: argument --delay: 'abc' is not a number\n"
    )


SPACES_AND_JOINERS = "\u00a0\u3000\u2009\u200c" + "\U0001f469\u200d\U0001f4bb"


def test_a_space_or_a_joiner_reaches_the_screen_as_it_is(tmp_path, screen):
    novel = a_novel(
        title="Dust" + SPACES_AND_JOINERS + "Brass",
        authors=("Mira" + SPACES_AND_JOINERS + "Vale",),
    )
    source = FakeSource(novel, titles={1: "Gear" + SPACES_AND_JOINERS + "1"})

    code = run(source, NOVEL_URL, "-c", "1", "-o", str(tmp_path))

    shown = screen()
    assert code == 0
    assert REPLACEMENT not in shown
    for text in (
        "Dust" + SPACES_AND_JOINERS + "Brass",
        "Mira" + SPACES_AND_JOINERS + "Vale",
        "Gear" + SPACES_AND_JOINERS + "1",
    ):
        assert text in shown


def test_printable_text_reaches_the_screen_unchanged(tmp_path, screen):
    novel = a_novel(title="Café [Brass] 夜灯", authors=("Mira Okonkwo-Vale", "夜灯"))
    source = FakeSource(novel, titles={1: "Gear «1» — 夜"})

    code = run(source, NOVEL_URL, "-c", "1", "-o", str(tmp_path))

    shown = screen()
    assert code == 0
    assert REPLACEMENT not in shown
    for text in (
        "╭─ Café [Brass] 夜灯 ─",
        "│ Author    Mira Okonkwo-Vale, 夜灯",
        "│ Genres    Fantasy, Mystery",
        "│ Chapters  12",
        f"│ Source    fake ({NOVEL_URL})",
        "Gear «1» — 夜",
        f"Saved {tmp_path / 'Café [Brass] 夜灯 (1).epub'} (1 of 1 chapter, ",
    ):
        assert text in shown


class ListSource(FakeSource):
    def __init__(self, names: list[int | str], **options) -> None:
        super().__init__(**options)
        self.names = names
        self.locked: set[int | str] = set()

    def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
        self.novel_requests.append(url)
        return self._novel, Listed(tuple(self.named(name) for name in self.names))

    def named(self, name: int | str) -> ChapterRef:
        access = Access.LOCKED if name in self.locked else Access.FREE
        return ChapterRef(
            f"/dust-and-brass/{name}",
            f"{self._novel.url}/{name}",
            f"Gear {name}",
            access,
        )

    def chapter(self, ref: ChapterRef) -> str:
        name = ref.key.rsplit("/", 1)[1]
        self.chapter_requests.append(int(name) if name.isdigit() else name)
        failure = self._failures.get(int(name) if name.isdigit() else -1)
        if failure is not None:
            raise failure
        return f"<p>The clock struck {name}.</p><p>raw</p>"


def test_a_run_with_nothing_new_says_that_the_book_did_not_change(tmp_path, capsys):
    run(FakeSource(count=3), NOVEL_URL, "-o", str(tmp_path))
    book = tmp_path / "Dust and Brass.epub"
    stamp, data = book.stat().st_mtime_ns, book.read_bytes()
    capsys.readouterr()
    source = FakeSource(count=3)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert source.chapter_requests == []
    assert book.stat().st_mtime_ns == stamp and book.read_bytes() == data
    output = capsys.readouterr()
    assert output.out.splitlines()[-1] == (
        "Dust and Brass: no new chapters. The book did not change."
    )
    assert output.err == ""


def test_the_first_line_of_a_run_gives_the_count_and_the_time(tmp_path, capsys):
    run(FakeSource(count=200), NOVEL_URL, "-c", "1-60", "-o", str(tmp_path))
    first = capsys.readouterr().out
    run(FakeSource(count=200), NOVEL_URL, "-c", "all", "-o", str(tmp_path))
    second = capsys.readouterr().out
    main(
        [NOVEL_URL, "-c", "1", "-o", str(tmp_path / "one")],
        make_sources=lambda fetcher: (FakeSource(count=200),),
        home=tmp_path / "other-library",
    )
    third = capsys.readouterr().out

    assert "Dust and Brass: 60 chapters to download (about 1 minute).\n" in first
    assert (
        "Dust and Brass (in your library): 140 of 200 chapters to download"
        " (about 2 minutes).\n" in second
    )
    assert "Dust and Brass: 1 chapter to download.\n" in third


def test_a_saved_line_shows_the_home_folder_as_a_tilde(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    run(FakeSource(count=2), NOVEL_URL, "-o", str(tmp_path / "books"))

    lines = capsys.readouterr().out.splitlines()
    assert lines[-2].startswith("Saved ~/books/Dust and Brass.epub (2 of 2 chapters, ")
    assert lines[-1] == LATER


def test_locked_chapters_are_named_with_their_range(tmp_path, capsys):
    source = ListSource(list(range(1, 8)))
    source.locked.update({3, 4, 5, 7})

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert source.chapter_requests == [1, 2, 6]
    assert capsys.readouterr().out.splitlines()[-2:] == [
        (
            "4 chapters are locked on the site (3-5, 7). This tool does not get locked"
            " chapters. A later run gets them when the site frees them."
        ),
        LATER,
    ]


def chapter_texts(path: Path) -> list[str]:
    book = epub.read_epub(str(path))
    items = [book.get_item_with_id(item_id) for item_id, _ in book.spine]
    found = [
        re.search(r"The clock struck (\w+)", item.get_content().decode())
        for item in items
        if item.get_name().startswith("chapter-")
    ]
    return [match.group(1) if match else "note" for match in found]


def test_inserted_chapters_are_named_and_go_in_their_place(tmp_path, capsys):
    run(ListSource(list(range(1, 9))), NOVEL_URL, "-o", str(tmp_path))
    capsys.readouterr()
    source = ListSource([1, 2, 3, "a", "b", 4, 5, 6, "c", 7, 8])

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert source.chapter_requests == ["a", "b", "c"]
    out = capsys.readouterr().out
    assert (
        "The site added 2 chapters before chapter 4. The book has them in the correct"
        " place.\n" in out
    )
    assert (
        "The site added 1 chapter before chapter 7. The book has it in the correct"
        " place.\n" in out
    )
    assert "no longer on the site" not in out
    book = tmp_path / "Dust and Brass.epub"
    assert out.splitlines()[-2].startswith(f"Saved {book} (11 of 11 chapters, ")
    assert out.splitlines()[-1] == LATER
    assert chapter_texts(book) == [
        "1",
        "2",
        "3",
        "a",
        "b",
        "4",
        "5",
        "6",
        "c",
        "7",
        "8",
    ]


def test_removed_chapters_are_named_and_keep_their_place(tmp_path, capsys):
    run(ListSource(list(range(1, 6))), NOVEL_URL, "-o", str(tmp_path))
    capsys.readouterr()

    code = run(ListSource([1, 2, 5, 6]), NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    out = capsys.readouterr().out
    assert "2 chapters are no longer on the site. The book keeps them.\n" in out
    book = tmp_path / "Dust and Brass.epub"
    assert chapter_texts(book) == ["1", "2", "3", "4", "5", "6"]
    assert out.splitlines()[-2].startswith(f"Saved {book} (6 of 6 chapters, ")
    assert out.splitlines()[-1] == LATER


def test_one_removed_chapter_is_named(tmp_path, capsys):
    run(ListSource(list(range(1, 4))), NOVEL_URL, "-o", str(tmp_path))
    capsys.readouterr()

    run(ListSource([1, 3]), NOVEL_URL, "-o", str(tmp_path))

    assert "1 chapter is no longer on the site. The book keeps it.\n" in (
        capsys.readouterr().out
    )


def test_a_chapter_with_no_text_is_named_and_the_run_continues(tmp_path, capsys):
    error = ParseError(f"{NOVEL_URL}/3", "the chapter content was not found")
    source = FakeSource(count=4, failures={3: error})

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert source.chapter_requests == [1, 2, 3, 4]
    output = capsys.readouterr()
    assert output.err == (
        "Chapter 3 has no text on the site. The book has a note in its place.\n"
    )
    assert output.out.splitlines()[-1].startswith(
        f"Saved {tmp_path / 'Dust and Brass.epub'} (3 of 4 chapters, "
    )


def test_five_chapters_with_no_text_stop_with_the_layout_text(tmp_path, capsys):
    failures = {n: ParseError(f"{NOVEL_URL}/{n}", "no text") for n in range(2, 7)}
    source = FakeSource(count=8, failures=failures)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert source.chapter_requests == [1, 2, 3, 4, 5, 6]
    assert capsys.readouterr().err == (
        "Chapter 2 has no text on the site.\n"
        "Chapter 3 has no text on the site.\n"
        "Chapter 4 has no text on the site.\n"
        "Chapter 5 has no text on the site.\n"
        "Chapter 6 has no text on the site.\n"
        "5 chapters in a row had no text. The page layout of fake.test has probably"
        " changed, and this version of the tool cannot read it.\n"
    )


def a_503(number: int) -> FetchError:
    return FetchError(f"{NOVEL_URL}/{number}", "HTTP 503 (after 4 attempts)")


@pytest.mark.parametrize(
    ("answer", "stop", "hint", "rerun"),
    [
        (
            "1-5",
            3,
            "the other 3 chapters, type the same command again with -c 1-5.",
            [3, 4, 5],
        ),
        (
            "-4",
            3,
            "the other 2 chapters, type the same command again with -c 1-4.",
            [3, 4],
        ),
        (
            "2, 4-5",
            4,
            "the other 2 chapters, type the same command again with -c 2,4-5.",
            [4, 5],
        ),
    ],
)
def test_a_closed_answer_to_the_question_gives_a_hint_with_the_selection(
    tmp_path, capsys, type_answers, answer, stop, hint, rerun
):
    type_answers(answer)
    source = FakeSource(count=8, failures={stop: a_503(stop)})

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    last = capsys.readouterr().err.splitlines()[-1]
    assert last == f"To get {hint}"
    words = shlex.split(last.removeprefix("To get ").split(" again with ")[1][:-1])
    files = epub_files(tmp_path)
    type_answers()
    source = FakeSource(count=8)

    code = run(source, NOVEL_URL, *words, "-o", str(tmp_path))

    assert code == 0
    assert source.chapter_requests == rerun
    assert epub_files(tmp_path) == files


def test_an_open_answer_to_the_question_keeps_the_plain_hint(
    tmp_path, capsys, type_answers
):
    type_answers("3-")
    source = FakeSource(count=8, failures={5: a_503(5)})

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert capsys.readouterr().err.splitlines()[-1] == (
        "To get the other 4 chapters, type the same command again."
    )


def test_a_rerun_in_a_terminal_asks_no_chapters_question(
    tmp_path, capsys, type_answers
):
    run(FakeSource(), NOVEL_URL, "-c", "1-3", "-o", str(tmp_path))
    type_answers()
    capsys.readouterr()
    source = FakeSource()

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert source.chapter_requests == list(range(4, 13))
    assert "Chapters to download:" not in capsys.readouterr().out


def test_a_rerun_takes_the_remembered_selection(tmp_path, type_answers):
    run(FakeSource(count=6), NOVEL_URL, "-c", "4-", "-o", str(tmp_path))
    type_answers()
    source = FakeSource(count=8)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert source.chapter_requests == [7, 8]
    assert epub_files(tmp_path) == ["Dust and Brass (4-).epub"]


def test_the_library_is_in_the_home_folder_of_the_command(tmp_path, home):
    run(FakeSource(count=1), NOVEL_URL, "-o", str(tmp_path))

    assert (home / "library.sqlite3").exists()
    assert {entry.name for entry in home.iterdir()} <= {"library.sqlite3", "locks"}


def test_a_library_that_cannot_be_opened_stops_before_any_request(
    tmp_path, capsys, home
):
    home.parent.mkdir(parents=True, exist_ok=True)
    home.write_text("a file, not a folder")
    source = FakeSource()

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert source.novel_requests == []
    err = capsys.readouterr().err
    assert err.startswith(f"The library {home / 'library.sqlite3'} cannot be opened: ")
    assert err.count("\n") == 1


def test_a_store_error_in_the_middle_stops_and_writes_the_book(
    tmp_path, capsys, monkeypatch
):
    from lightnovel_get.store import Store, StoreError

    save_body = Store.save_body
    error = StoreError(tmp_path / "l", f"The library {tmp_path / 'l'} cannot be used.")

    def failing(self, novel_id, key, raw, now):
        if key.endswith("/3"):
            raise error
        save_body(self, novel_id, key, raw, now)

    monkeypatch.setattr(Store, "save_body", failing)
    source = FakeSource(count=5)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert source.chapter_requests == [1, 2, 3]
    output = capsys.readouterr()
    assert output.err == f"The library {tmp_path / 'l'} cannot be used.\n"
    assert output.out.splitlines()[-1].startswith(
        f"Saved {tmp_path / 'Dust and Brass.epub'} (2 of 5 chapters, "
    )


def test_a_stored_text_that_does_not_agree_with_its_sha256_keeps_the_book(
    tmp_path, capsys, home
):
    import sqlite3

    run(FakeSource(count=2), NOVEL_URL, "-c", "1-2", "-o", str(tmp_path))
    book = tmp_path / "Dust and Brass (1-2).epub"
    before = book.read_bytes()
    with sqlite3.connect(home / "library.sqlite3") as db:
        db.execute("UPDATE chapter SET sha256 = 'x' WHERE key LIKE '%/1'")
    db.close()
    capsys.readouterr()

    code = run(FakeSource(count=2), NOVEL_URL, "-c", "1-2", "-o", str(tmp_path))

    assert code == 1
    assert book.read_bytes() == before
    assert capsys.readouterr().err == (
        f"The library {home / 'library.sqlite3'} cannot be used. The text of chapter"
        " /dust-and-brass/1 does not agree with its sha256.\n"
    )


def no_space(book, path):
    raise OSError(28, "No space left on device")


def test_ctrl_c_and_a_book_that_cannot_be_written_give_both_lines_and_130(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.setattr("lightnovel_get.run.write_epub", no_space)
    source = FakeSource(count=4, failures={3: KeyboardInterrupt()})

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 130
    assert epub_files(tmp_path) == []
    output = capsys.readouterr()
    assert masked(output.out) == panel(4) + (
        "Dust and Brass: 4 chapters to download.\n"
        "Chapters BAR 2/4 T T Chapter 2: Gear 2\n"
    )
    assert output.err == (
        "Stopped. 2 of 4 chapters are stored on this computer.\n"
        f"The file {tmp_path / 'Dust and Brass.epub'} was not written:"
        " [Errno 28] No space left on device\n"
        "To get the other 2 chapters, type the same command again.\n"
    )


def test_a_network_stop_and_a_store_error_in_the_write_give_both_lines(
    tmp_path, capsys, monkeypatch
):
    from lightnovel_get.store import Store, StoreError

    def broken(self, novel_id):
        raise StoreError(
            tmp_path / "l", f"The library {tmp_path / 'l'} cannot be used."
        )

    monkeypatch.setattr(Store, "bodies", broken)
    failure = FetchError(f"{NOVEL_URL}/3", "HTTP 503 (after 4 attempts)")
    source = FakeSource(count=4, failures={3: failure})

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert epub_files(tmp_path) == []
    output = capsys.readouterr()
    assert masked(output.out) == panel(4) + (
        "Dust and Brass: 4 chapters to download.\n"
        "Chapters BAR 2/4 T T Chapter 2: Gear 2\n"
    )
    assert output.err == (
        "Chapter 3 stopped the run. The request for"
        " https://fake.test/dust-and-brass/3 failed: HTTP 503 (after 4 attempts).\n"
        f"The library {tmp_path / 'l'} cannot be used.\n"
        "To get the other 2 chapters, type the same command again.\n"
    )


def test_a_book_that_cannot_be_written_after_a_full_run_returns_1(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.setattr("lightnovel_get.run.write_epub", no_space)

    code = run(FakeSource(count=4), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert epub_files(tmp_path) == []
    output = capsys.readouterr()
    assert masked(output.out) == panel(4) + (
        "Dust and Brass: 4 chapters to download.\n"
        "Chapters BAR 4/4 T T Chapter 4: Gear 4\n"
    )
    assert output.err == (
        f"The file {tmp_path / 'Dust and Brass.epub'} was not written:"
        " [Errno 28] No space left on device\n"
    )


def test_the_same_store_error_in_the_run_and_in_the_write_is_shown_one_time(
    tmp_path, capsys, monkeypatch
):
    from lightnovel_get.store import Store, StoreError

    save_body = Store.save_body

    def full(self, *args):
        raise StoreError(tmp_path / "l", f"The library {tmp_path / 'l'} is full.")

    def failing(self, novel_id, key, raw, now):
        if key.endswith("/3"):
            full(self)
        save_body(self, novel_id, key, raw, now)

    monkeypatch.setattr(Store, "save_body", failing)
    monkeypatch.setattr(Store, "mark_written", full)

    code = run(FakeSource(count=4), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert capsys.readouterr().err == f"The library {tmp_path / 'l'} is full.\n"


def test_a_second_store_error_in_the_write_is_shown_after_the_first(
    tmp_path, capsys, monkeypatch
):
    from lightnovel_get.store import Store, StoreError

    save_body = Store.save_body

    def failing(self, novel_id, key, raw, now):
        if key.endswith("/3"):
            raise StoreError(tmp_path / "l", f"The library {tmp_path / 'l'} is full.")
        save_body(self, novel_id, key, raw, now)

    def broken(self, novel_id):
        raise StoreError(tmp_path / "l", f"The library {tmp_path / 'l'} is locked.")

    monkeypatch.setattr(Store, "save_body", failing)
    monkeypatch.setattr(Store, "bodies", broken)

    code = run(FakeSource(count=4), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert capsys.readouterr().err == (
        f"The library {tmp_path / 'l'} is full.\n"
        f"The library {tmp_path / 'l'} is locked.\n"
    )


def test_a_failed_chapter_has_no_note_in_a_file_of_a_different_novel(
    tmp_path, capsys, monkeypatch, type_answers
):
    book = tmp_path / "book.epub"
    other = FakeSource(a_novel(url="https://fake.test/brass-and-dust"), count=3)
    run(other, "https://fake.test/brass-and-dust", "-o", str(book))
    capsys.readouterr()
    type_answers("y")
    monkeypatch.setattr("lightnovel_get.run.write_epub", no_space)
    error = ParseError(f"{NOVEL_URL}/2", "no text")

    code = run(
        FakeSource(count=3, failures={2: error}),
        NOVEL_URL,
        "-c",
        "all",
        "-o",
        str(book),
    )

    assert code == 1
    assert chapter_documents(book) == [f"chapter-0000{n}.xhtml" for n in (1, 2, 3)]
    assert capsys.readouterr().err == (
        "Chapter 2 has no text on the site.\n"
        f"The file {book} was not written: [Errno 28] No space left on device\n"
    )


@pytest.mark.parametrize(
    ("count", "failures", "out", "err", "rerun"),
    [
        pytest.param(
            4,
            {},
            "Dust and Brass (in your library): 1 of 4 chapters to download.\n"
            "Chapters BAR 4/4 T T Chapter 4: Gear 4\n",
            "Stopped. 4 of 4 chapters are stored on this computer.\n",
            [],
            id="complete",
        ),
        pytest.param(
            5,
            {5: FetchError(f"{NOVEL_URL}/5", "HTTP 503 (after 4 attempts)")},
            "Dust and Brass (in your library): 2 of 5 chapters to download.\n"
            "Chapters BAR 4/5 T T Chapter 4: Gear 4\n",
            "Stopped. 4 of 5 chapters are stored on this computer.\n"
            "To get the other 1 chapter, type the same command again.\n",
            [5],
            id="after-a-stop",
        ),
    ],
)
def test_ctrl_c_in_the_write_of_the_book_keeps_the_old_file_and_returns_130(
    tmp_path, capsys, monkeypatch, count, failures, out, err, rerun
):
    from lightnovel_get.epub import _DeflatedWriter

    run(FakeSource(count=3), NOVEL_URL, "-o", str(tmp_path))
    book = tmp_path / "Dust and Brass.epub"
    before = book.read_bytes()
    capsys.readouterr()
    write = _DeflatedWriter.write
    calls: list[int] = []

    def interrupted(self):
        calls.append(1)
        if len(calls) == 1:
            raise KeyboardInterrupt
        write(self)

    monkeypatch.setattr(_DeflatedWriter, "write", interrupted)

    code = run(
        FakeSource(count=count, failures=failures), NOVEL_URL, "-o", str(tmp_path)
    )

    assert code == 130
    assert epub_files(tmp_path) == [book.name]
    assert book.read_bytes() == before
    output = capsys.readouterr()
    assert output.err == err
    assert masked(output.out) == panel(count) + out
    source = FakeSource(count=count)

    assert run(source, NOVEL_URL, "-o", str(tmp_path)) == 0
    assert source.chapter_requests == rerun
    assert len(chapter_documents(book)) == count


def test_a_store_error_after_the_book_is_written_shows_the_error_and_no_saved_line(
    tmp_path, capsys, monkeypatch
):
    from lightnovel_get.store import Store, StoreError

    mark_written = Store.mark_written
    calls: list[int] = []

    def broken(self, novel_id, print_):
        calls.append(1)
        if len(calls) == 1:
            raise StoreError(tmp_path / "l", f"The library {tmp_path / 'l'} is full.")
        mark_written(self, novel_id, print_)

    monkeypatch.setattr(Store, "mark_written", broken)
    book = tmp_path / "Dust and Brass.epub"

    code = run(FakeSource(count=4), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert epub_files(tmp_path) == [book.name]
    assert len(chapter_documents(book)) == 4
    output = capsys.readouterr()
    assert masked(output.out) == panel(4) + (
        "Dust and Brass: 4 chapters to download.\n"
        "Chapters BAR 4/4 T T Chapter 4: Gear 4\n"
    )
    assert output.err == f"The library {tmp_path / 'l'} is full.\n"
    source = FakeSource(count=4)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert source.chapter_requests == []
    assert masked(capsys.readouterr().out) == panel(4) + (
        f"Saved {book} (4 of 4 chapters, SIZE)\n"
    )


def test_a_failed_chapter_after_the_last_stored_one_has_no_note(tmp_path, capsys):
    error = ParseError(f"{NOVEL_URL}/4", "the chapter content was not found")

    code = run(FakeSource(count=4, failures={4: error}), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert chapter_documents(tmp_path / "Dust and Brass.epub") == [
        f"chapter-0000{n}.xhtml" for n in (1, 2, 3)
    ]
    output = capsys.readouterr()
    assert output.err == "Chapter 4 has no text on the site.\n"
    assert output.out.splitlines()[-1].startswith(
        f"Saved {tmp_path / 'Dust and Brass.epub'} (3 of 4 chapters, "
    )


def test_failed_chapters_are_named_in_position_order_at_the_end(tmp_path, capsys):
    def no_text(*numbers: int) -> dict[int, BaseException]:
        return {n: ParseError(f"{NOVEL_URL}/{n}", "no text") for n in numbers}

    run(FakeSource(count=3, failures=no_text(2)), NOVEL_URL, "-o", str(tmp_path))
    capsys.readouterr()
    source = FakeSource(count=6, failures=no_text(2, 4))

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert source.chapter_requests == [4, 5, 6, 2]
    assert capsys.readouterr().err == (
        "Chapter 2 has no text on the site. The book has a note in its place.\n"
        "Chapter 4 has no text on the site. The book has a note in its place.\n"
    )


def test_a_failed_chapter_comes_before_the_stop_text(tmp_path, capsys):
    failures: dict[int, BaseException] = {
        2: ParseError(f"{NOVEL_URL}/2", "no text"),
        4: FetchError(f"{NOVEL_URL}/4", "HTTP 503 (after 4 attempts)"),
    }

    code = run(FakeSource(count=5, failures=failures), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    output = capsys.readouterr()
    assert masked(output.out) == panel(5) + (
        "Dust and Brass: 5 chapters to download.\n"
        "Chapters BAR 2/5 T T Chapter 3: Gear 3\n"
        f"Saved {tmp_path / 'Dust and Brass.epub'} (2 of 5 chapters, SIZE)\n"
    )
    assert output.err == (
        "Chapter 2 has no text on the site. The book has a note in its place.\n"
        "Chapter 4 stopped the run. The request for"
        " https://fake.test/dust-and-brass/4 failed: HTTP 503 (after 4 attempts).\n"
        "To get the other 3 chapters, type the same command again.\n"
    )


def test_a_failed_chapter_with_a_book_that_was_not_written_has_no_note(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.setattr("lightnovel_get.run.write_epub", no_space)
    error = ParseError(f"{NOVEL_URL}/2", "no text")

    code = run(FakeSource(count=3, failures={2: error}), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert capsys.readouterr().err == (
        "Chapter 2 has no text on the site.\n"
        f"The file {tmp_path / 'Dust and Brass.epub'} was not written:"
        " [Errno 28] No space left on device\n"
    )


def test_a_failed_chapter_has_no_note_when_a_file_with_its_note_was_not_replaced(
    tmp_path, capsys, monkeypatch
):
    error = ParseError(f"{NOVEL_URL}/2", "no text")
    run(FakeSource(count=3, failures={2: error}), NOVEL_URL, "-o", str(tmp_path))
    book = tmp_path / "Dust and Brass.epub"
    assert chapter_texts(book) == ["1", "note", "3"]
    before = book.read_bytes()
    capsys.readouterr()
    monkeypatch.setattr("lightnovel_get.run.write_epub", no_space)

    code = run(FakeSource(count=4, failures={2: error}), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert book.read_bytes() == before
    assert capsys.readouterr().err == (
        "Chapter 2 has no text on the site.\n"
        f"The file {book} was not written: [Errno 28] No space left on device\n"
    )


def test_a_failed_chapter_has_no_note_when_the_tool_keeps_a_file_with_its_note(
    tmp_path, capsys
):
    error = ParseError(f"{NOVEL_URL}/2", "no text")
    book = kept_book(tmp_path, tmp_path, FakeSource(count=5, failures={2: error}))
    assert chapter_texts(book) == ["1", "note", "3", "4", "5"]
    before = book.read_bytes()
    capsys.readouterr()

    code = run(FakeSource(count=3, failures={2: error}), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert book.read_bytes() == before
    assert capsys.readouterr().err == (
        "Chapter 2 has no text on the site.\n"
        f"{book} has 4 chapters and the new book has 2. The file was not replaced.\n"
    )


def test_a_failed_chapter_in_a_book_that_did_not_change_keeps_its_note_text(
    tmp_path, capsys
):
    error = ParseError(f"{NOVEL_URL}/2", "no text")
    run(FakeSource(count=3, failures={2: error}), NOVEL_URL, "-o", str(tmp_path))
    capsys.readouterr()

    code = run(FakeSource(count=3, failures={2: error}), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    output = capsys.readouterr()
    assert output.err == (
        "Chapter 2 has no text on the site. The book has a note in its place.\n"
    )
    assert output.out.splitlines()[-1] == (
        "Dust and Brass: no new chapters. The book did not change."
    )


def test_a_failed_chapter_has_no_note_in_an_equal_book_that_another_library_replaced(
    tmp_path, capsys
):
    out = tmp_path / "books"
    book = out / "Dust and Brass.epub"
    error = ParseError(f"{NOVEL_URL}/2", "no text")

    def run_in(library: str, source: FakeSource) -> int:
        return main(
            [NOVEL_URL, "-o", str(out)],
            make_sources=lambda fetcher: (source,),
            home=tmp_path / library,
        )

    assert run_in("library-a", FakeSource(count=3, failures={2: error})) == 1
    assert chapter_texts(book) == ["1", "note", "3"]
    assert run_in("library-b", FakeSource(count=3)) == 0
    assert chapter_texts(book) == ["1", "2", "3"]
    before = book.read_bytes()
    capsys.readouterr()

    code = run_in("library-a", FakeSource(count=3, failures={2: error}))

    assert code == 1
    assert book.read_bytes() == before
    output = capsys.readouterr()
    assert output.err == "Chapter 2 has no text on the site.\n"
    assert masked(output.out) == panel(3) + (
        "Dust and Brass (in your library): 1 of 3 chapters to download.\n"
        "Chapters BAR 2/3 T T  \n"
        "Dust and Brass: no new chapters. The book did not change.\n"
    )


def test_a_new_title_on_the_site_writes_the_book_at_the_new_path(tmp_path, capsys):
    run(FakeSource(count=2), NOVEL_URL, "-o", str(tmp_path))
    capsys.readouterr()
    source = FakeSource(a_novel(title="Dust and Brass Hours"), count=2)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert epub_files(tmp_path) == ["Dust and Brass Hours.epub", "Dust and Brass.epub"]
    old, new = tmp_path / "Dust and Brass.epub", tmp_path / "Dust and Brass Hours.epub"
    assert capsys.readouterr().err == (
        f"The book is now at {new}. The old file {old} stays.\n"
    )


def test_a_run_from_a_different_folder_writes_the_book_there_and_the_old_file_stays(
    tmp_path, capsys, monkeypatch
):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    monkeypatch.chdir(first)
    run(FakeSource(count=2), NOVEL_URL)
    before = (first / "Dust and Brass.epub").read_bytes()
    capsys.readouterr()
    monkeypatch.chdir(second)
    source = FakeSource(count=3)

    code = run(source, NOVEL_URL)

    assert code == 0
    assert source.chapter_requests == [3]
    assert epub_files(first) == ["Dust and Brass.epub"]
    assert (first / "Dust and Brass.epub").read_bytes() == before
    assert epub_files(second) == ["Dust and Brass.epub"]
    assert len(chapter_documents(second / "Dust and Brass.epub")) == 3
    old, new = first / "Dust and Brass.epub", second / "Dust and Brass.epub"
    assert capsys.readouterr().err == (
        f"The book is now at {new}. The old file {old} stays.\n"
    )


def test_a_novel_that_a_second_process_forgets_stops_with_the_text(
    tmp_path, capsys, home
):
    from lightnovel_get.store import Store

    class ForgettingSource(FakeSource):
        def chapter(self, ref: ChapterRef) -> str:
            if ref.key.endswith("/3"):
                other = Store.open(home)
                try:
                    (record,) = other.novels()
                    other.forget(record.id)
                finally:
                    other.close()
            return super().chapter(ref)

    source = ForgettingSource(count=5)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert source.chapter_requests == [1, 2, 3]
    assert epub_files(tmp_path) == []
    assert capsys.readouterr().err == (
        '"Dust and Brass" is not in your library now.'
        " A --forget command removed it during this run.\n"
        "Nothing was saved.\n"
    )


def test_a_bot_check_after_stored_chapters_gives_the_stop_text_and_then_the_saved_line(
    tmp_path, screen
):
    source = FakeSource(failures={3: BotCheckError(f"{NOVEL_URL}/3", "bot check")})

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    lines = re.sub(r"\x1b\[\?25[hl]", "", screen()).splitlines()
    assert code == 1
    assert lines[-2] == (
        "Chapter 3 stopped the run. fake.test returned a bot check. "
        "This tool does not go around bot checks. Try again later."
    )
    assert lines[-1].startswith(f"Saved {tmp_path / 'Dust and Brass.epub'} (2 of 12 ")


def test_a_second_run_on_the_same_host_stops_with_exit_code_1(
    tmp_path, serve, capsys, home
):
    server = serve(Reply(body=b"<p>One.</p>"))
    holder = Fetcher(delay=0, lock_dir=home / "locks")
    holder.text(server.url + "/held")
    novel = a_novel(url=server.url + "/dust-and-brass")
    argv = [NOVEL_URL, "-o", str(tmp_path), "--delay", "0"]
    try:
        code = main(argv, make_sources=lambda f: (NovelPageSource(novel, f),))
    finally:
        holder.close()

    assert code == 1
    assert server.paths == ["/robots.txt", "/held"]
    assert capsys.readouterr().err == (
        "A second lightnovel-get run uses 127.0.0.1 now. "
        "Wait until it ends, then type the same command again.\n"
    )


@pytest.mark.parametrize(
    ("end", "failure"),
    [
        ("done", None),
        ("stop", FetchError(f"{NOVEL_URL}/2", "HTTP 500")),
        ("ctrl-c", KeyboardInterrupt()),
        ("load", None),
    ],
)
def test_the_host_lock_is_free_after_each_end_of_the_command(
    tmp_path, serve, home, end, failure
):
    first = Reply(status=404) if end == "load" else Reply(body=b"<p>One.</p>")
    server = serve(first, *[Reply(body=b"<p>One.</p>")] * 3)
    novel = a_novel(url=server.url + "/dust-and-brass")

    def sources(fetcher: Fetcher) -> tuple[FakeSource, ...]:
        source = NovelPageSource(novel, fetcher)
        source._failures = {} if failure is None else {2: failure}
        return (source,)

    argv = [NOVEL_URL, "-c", "1-3", "-o", str(tmp_path), "--delay", "0"]
    main(argv, make_sources=sources)

    lock = home / "locks" / "127.0.0.1.lock"
    assert lock.exists()
    with lock.open("ab") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


@pytest.mark.parametrize("title", ["L" * 300, "灯" * 100])
def test_a_long_title_in_a_terminal_gives_a_book_and_no_traceback(
    tmp_path, capsys, type_answers, title
):
    type_answers("all")

    code = run(
        FakeSource(a_novel(title=title), count=2), NOVEL_URL, "-o", str(tmp_path)
    )

    assert code == 0
    (name,) = epub_files(tmp_path)
    assert name.endswith(".epub") and title.startswith(name.removesuffix(".epub"))
    assert len(f".{name}.part".encode()) <= 255
    output = capsys.readouterr()
    assert "Traceback" not in output.out + output.err
    assert output.err == ""


MARK = ESC + "[2K" + chr(0x9B) + chr(0x202E)
REPLACED = REPLACEMENT + "[2K" + REPLACEMENT * 2


def no_raw_mark(shown: str) -> bool:
    return (
        each_escape_is_from_rich(shown)
        and chr(0x9B) not in shown
        and chr(0x202E) not in shown
    )


def test_a_title_with_a_control_reaches_each_title_text_as_a_replacement(
    tmp_path, screen
):
    novel = a_novel(title="Dust" + MARK + "Brass")
    for count in (2, 3, 3):
        run(FakeSource(novel, count=count), NOVEL_URL, "-o", str(tmp_path))

    shown = screen()
    title = "Dust" + REPLACED + "Brass"
    assert no_raw_mark(shown)
    for text in (
        f"{title}: 2 chapters to download.\n",
        f"{title} (in your library): 1 of 3 chapters to download.\n",
        f"{title}: no new chapters. The book did not change.\n",
        f"Saved {tmp_path}/Dust[2K{REPLACEMENT * 2}Brass.epub (2 of 2 chapters, ",
    ):
        assert text in shown


def test_a_path_with_a_control_reaches_each_path_text_as_a_replacement(
    tmp_path, screen
):
    folder = tmp_path / ("out" + MARK)
    shown_folder = f"{tmp_path}/out{REPLACED}"
    hours = a_novel(title="Dust and Brass Hours")
    run(FakeSource(count=4), NOVEL_URL, "-o", str(folder))
    run(FakeSource(hours, count=4), NOVEL_URL, "-o", str(folder))
    main(
        [NOVEL_URL, "-o", str(folder)],
        make_sources=lambda fetcher: (FakeSource(hours, count=2),),
        home=tmp_path / "other-library",
    )
    (folder / "notes.epub").write_bytes(b"old")
    code = run(FakeSource(), NOVEL_URL, "-o", str(folder / "notes.epub"))

    shown = screen()
    assert code == 2
    assert no_raw_mark(shown)
    for text in (
        f"Saved {shown_folder}/Dust and Brass.epub (4 of 4 chapters, ",
        (
            f"The book is now at {shown_folder}/Dust and Brass Hours.epub. "
            f"The old file {shown_folder}/Dust and Brass.epub stays.\n"
        ),
        (
            f"{shown_folder}/Dust and Brass Hours.epub has 4 chapters and the new"
            " book has 2. The file was not replaced.\n"
        ),
        (
            f"{shown_folder}/notes.epub exists and this tool did not write it for"
            " this novel.\nGive a different path with -o.\n"
        ),
    ):
        assert text in shown


def test_a_library_path_with_a_control_reaches_the_library_text_as_a_replacement(
    tmp_path, screen
):
    home = tmp_path / ("library" + MARK)
    home.write_text("a file, not a folder")

    code = main([NOVEL_URL], make_sources=lambda fetcher: (FakeSource(),), home=home)

    shown = screen()
    assert code == 1
    assert no_raw_mark(shown)
    assert f"The library {tmp_path}/library{REPLACED}/library.sqlite3 cannot be" in (
        shown
    )


HOST_URL = "https://fa" + ESC + "c" + chr(0x9B) + chr(0x202E) + "ke.test/dust-and-brass"
SHOWN_HOST = "fa" + REPLACEMENT + "c" + REPLACEMENT * 2 + "ke.test"


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (
            BotCheckError(HOST_URL, "bot check"),
            f"Chapter 2 stopped the run. {SHOWN_HOST} returned a bot check.",
        ),
        (
            LoginWallError(HOST_URL, "login"),
            f"Chapter 2 stopped the run. {SHOWN_HOST} asks for a login.",
        ),
        (
            HostBusyError(HOST_URL, "busy"),
            (
                "Chapter 2 stopped the run. A second lightnovel-get run uses"
                f" {SHOWN_HOST} now."
            ),
        ),
        (
            RobotsError(HOST_URL, "does not permit this address"),
            (
                f"Chapter 2 stopped the run. The robots.txt file of {SHOWN_HOST}"
                " does not permit this address."
            ),
        ),
    ],
)
def test_a_host_with_a_control_reaches_each_stop_text_as_a_replacement(
    tmp_path, screen, error, text
):
    source = FakeSource(failures={2: error}, count=3)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    shown = screen()
    assert code == 1
    assert no_raw_mark(shown)
    assert text in shown


def test_a_host_with_a_control_reaches_the_layout_text_as_a_replacement(
    tmp_path, screen
):
    failures = {n: ParseError(f"{NOVEL_URL}/{n}", "no text") for n in range(1, 6)}
    source = FakeSource(a_novel(url=HOST_URL), failures=failures, count=6)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    shown = screen()
    assert code == 1
    assert no_raw_mark(shown)
    assert f"The page layout of {SHOWN_HOST} has probably changed" in shown


def test_a_host_with_a_control_reaches_the_wait_text_as_a_replacement():
    terminal = io.StringIO()
    console = Console(file=terminal, force_terminal=True, color_system=None, width=80)
    sink = ConsoleSink(console, console, 1.0)

    sink(Waiting(HOST_URL, 30, "HTTP 429"))

    shown = terminal.getvalue()
    assert no_raw_mark(shown)
    assert shown == f"{SHOWN_HOST} asks for a wait of 30 seconds.\n"


def test_a_cover_address_with_a_control_reaches_the_warning_percent_encoded(
    tmp_path, serve, screen
):
    server = serve(Reply(status=404))
    cover = server.url + "/covers/" + MARK + ".png"
    source = FakeSource(a_novel(cover_url=cover), count=1)

    code = run(source, NOVEL_URL, "-o", str(tmp_path), "--delay", "0")

    shown = screen()
    assert code == 0
    assert no_raw_mark(shown)
    assert (
        f"Warning: the book will have no cover. The page {server.url}/covers/"
        "%1B%5B2K%C2%9B%E2%80%AE.png does not exist." in shown
    )


def test_a_value_that_starts_with_u001b_and_2k_shows_a_replacement(tmp_path, screen):
    source = FakeSource(a_novel(title=ESC + "[2KDust"), count=1)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    shown = screen()
    assert code == 0
    assert ESC + "[2KDust" not in shown
    assert f"\n{REPLACEMENT}[2KDust: 1 chapter to download.\n" in shown


def test_a_value_with_a_space_before_u001b_and_2k_shows_a_replacement(tmp_path, screen):
    source = FakeSource(a_novel(title=" " + ESC + "[2KDust"), count=1)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    shown = screen()
    assert code == 0
    assert ESC + "[2KDust" not in shown
    assert f"\n {REPLACEMENT}[2KDust: 1 chapter to download.\n" in shown


def test_a_long_value_at_the_start_of_a_screen_line_is_a_replacement_at_34_columns(
    tmp_path, monkeypatch
):
    read = capture_screen(monkeypatch, 34)
    title = "D" * 33 + ESC + "[2KBrass" + ESC + "[2K"
    source = FakeSource(a_novel(title=title), count=1)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    shown = read()
    assert code == 0
    assert ESC + "[2KBrass" not in shown
    assert each_escape_is_from_rich(shown)
    assert f"{'D' * 33}{REPLACEMENT}[2KBrass{REPLACEMENT}[2K: 1 chapter" in shown


def test_a_repeated_key_and_a_selection_past_the_end_give_exit_code_0(tmp_path, capsys):
    source = ListSource([1, 2, 2, 3])

    code = run(source, NOVEL_URL, "-c", "2-4", "-o", str(tmp_path))

    assert code == 0
    assert source.chapter_requests == [2, 3]
    book = tmp_path / "Dust and Brass (2-4).epub"
    assert chapter_texts(book) == ["2", "3"]
    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.splitlines()[-1].startswith(f"Saved {book} (2 of 2 chapters, ")


def test_a_part_keeps_its_last_chapter_after_the_site_inserts_one_before_it(
    tmp_path, capsys
):
    run(ListSource(list(range(1, 9))), NOVEL_URL, "-c", "1-5", "-o", str(tmp_path))
    source = ListSource([1, 2, "a", 3, 4, 5, 6, 7, 8])

    code = run(source, NOVEL_URL, "-c", "1-5", "-o", str(tmp_path))

    assert code == 0
    assert source.chapter_requests == ["a"]
    book = tmp_path / "Dust and Brass (1-5).epub"
    assert chapter_texts(book) == ["1", "2", "a", "3", "4", "5"]


def test_a_part_keeps_its_last_chapter_after_the_site_removes_it(tmp_path, capsys):
    run(ListSource(list(range(1, 6))), NOVEL_URL, "-c", "1-5", "-o", str(tmp_path))
    capsys.readouterr()

    code = run(ListSource([1, 2, 3, 4]), NOVEL_URL, "-c", "1-5", "-o", str(tmp_path))

    assert code == 0
    book = tmp_path / "Dust and Brass (1-5).epub"
    assert chapter_texts(book) == ["1", "2", "3", "4", "5"]
    assert "was not replaced" not in capsys.readouterr().err


def test_an_open_part_keeps_its_first_chapter_after_the_site_removes_an_earlier_one(
    tmp_path, capsys
):
    run(ListSource(list(range(1, 7))), NOVEL_URL, "-c", "3-", "-o", str(tmp_path))
    capsys.readouterr()

    code = run(ListSource([2, 3, 4, 5, 6, 7]), NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    book = tmp_path / "Dust and Brass (3-).epub"
    assert chapter_texts(book) == ["3", "4", "5", "6", "7"]
    assert capsys.readouterr().err == ""


def test_a_removed_chapter_that_has_no_text_gets_no_note_in_a_new_book(tmp_path):
    error = ParseError(f"{NOVEL_URL}/2", "no text")
    run(ListSource([1, 2, 3], failures={2: error}), NOVEL_URL, "-o", str(tmp_path))
    assert chapter_texts(tmp_path / "Dust and Brass.epub") == ["1", "note", "3"]

    code = run(ListSource([1, 3]), NOVEL_URL, "-o", str(tmp_path / "new"))

    assert code == 0
    assert chapter_texts(tmp_path / "new" / "Dust and Brass.epub") == ["1", "3"]


def test_a_foreign_file_that_the_owner_lets_the_tool_replace_is_replaced(
    tmp_path, capsys, type_answers
):
    run(FakeSource(count=2), NOVEL_URL, "-o", str(tmp_path))
    book = tmp_path / "Dust and Brass.epub"
    book.write_bytes(b"a file of the owner")
    type_answers("y")

    code = run(FakeSource(count=2), NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert chapter_texts(book) == ["1", "2"]
    out = capsys.readouterr().out
    assert "Replace it? [y/N]" in out
    assert f"Saved {book} (2 of 2 chapters, " in out
    assert "no new chapters" not in out


def test_a_locked_chapter_at_the_end_does_not_write_the_book_again(tmp_path, capsys):
    run(ListSource([1, 2, 3]), NOVEL_URL, "-o", str(tmp_path))
    book = tmp_path / "Dust and Brass.epub"
    stamp = book.stat().st_mtime_ns
    capsys.readouterr()
    source = ListSource([1, 2, 3, 4])
    source.locked.add(4)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert book.stat().st_mtime_ns == stamp
    assert capsys.readouterr().out.splitlines()[-2] == (
        "Dust and Brass: no new chapters. The book did not change."
    )


def test_a_cover_that_failed_is_tried_again_on_the_next_run(tmp_path, serve, capsys):
    server = serve(Reply(status=404), Reply(body=JPEG))
    novel = a_novel(cover_url=server.url + "/covers/brass.jpg")
    run(FakeSource(novel, count=1), NOVEL_URL, "-o", str(tmp_path), "--delay", "0")
    assert "Warning: the book will have no cover" in capsys.readouterr().err

    code = run(
        FakeSource(novel, count=2), NOVEL_URL, "-o", str(tmp_path), "--delay", "0"
    )

    assert code == 0
    assert server.paths == ["/robots.txt", "/covers/brass.jpg"] * 2
    book = epub.read_epub(str(tmp_path / "Dust and Brass.epub"))
    assert len(list(book.get_items_of_type(ebooklib.ITEM_COVER))) == 1


def test_a_new_cover_address_is_asked_for_when_a_cover_is_stored(
    tmp_path, serve, capsys
):
    server = serve(Reply(body=JPEG), Reply(body=JPEG))
    first = a_novel(cover_url=server.url + "/covers/brass.jpg")
    run(FakeSource(first, count=1), NOVEL_URL, "-o", str(tmp_path), "--delay", "0")
    second = a_novel(cover_url=server.url + "/covers/brass-2.jpg")

    code = run(
        FakeSource(second, count=1), NOVEL_URL, "-o", str(tmp_path), "--delay", "0"
    )

    assert code == 0
    assert server.paths == [
        "/robots.txt",
        "/covers/brass.jpg",
        "/robots.txt",
        "/covers/brass-2.jpg",
    ]


def test_a_stored_cover_at_the_same_address_is_not_asked_for_again(
    tmp_path, serve, capsys
):
    server = serve(Reply(body=JPEG))
    novel = a_novel(cover_url=server.url + "/covers/brass.jpg")
    run(FakeSource(novel, count=1), NOVEL_URL, "-o", str(tmp_path), "--delay", "0")

    code = run(
        FakeSource(novel, count=2), NOVEL_URL, "-o", str(tmp_path), "--delay", "0"
    )

    assert code == 0
    assert server.paths == ["/robots.txt", "/covers/brass.jpg"]
    book = epub.read_epub(str(tmp_path / "Dust and Brass.epub"))
    assert len(list(book.get_items_of_type(ebooklib.ITEM_COVER))) == 1


def test_a_store_error_before_the_download_shows_its_text_and_returns_1(
    tmp_path, capsys, monkeypatch
):
    from lightnovel_get.store import Store, StoreError

    def broken(self, novel, total, now):
        raise StoreError(tmp_path / "l", f"The library {tmp_path / 'l'} is locked.")

    monkeypatch.setattr(Store, "save_novel", broken)
    source = FakeSource(count=2)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert source.chapter_requests == []
    assert epub_files(tmp_path) == []
    assert capsys.readouterr().err == f"The library {tmp_path / 'l'} is locked.\n"


def test_a_list_page_read_shows_a_bar_with_the_page_count():
    screen = io.StringIO()
    sink = ConsoleSink(
        Console(file=screen, force_terminal=True, width=80),
        Console(file=io.StringIO()),
        1.0,
    )

    sink(ListPage(1, 3))
    sink(ListPage(2, 3))
    sink.finish()

    assert "List pages" in screen.getvalue()
    assert "1/3" in screen.getvalue()


def test_a_rerun_with_each_chapter_stored_asks_no_chapters_question(
    tmp_path, capsys, type_answers
):
    run(FakeSource(count=3), NOVEL_URL, "-c", "1-3", "-o", str(tmp_path))
    capsys.readouterr()
    type_answers()
    source = FakeSource(count=3)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert source.chapter_requests == []
    assert "Chapters to download:" not in capsys.readouterr().out


def test_chapters_with_no_text_and_no_stop_give_only_their_lines(tmp_path, capsys):
    failures: dict[int, BaseException] = {
        n: ParseError(f"{NOVEL_URL}/{n}", "no text") for n in (1, 2)
    }

    code = run(FakeSource(count=2, failures=failures), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert epub_files(tmp_path) == []
    assert capsys.readouterr().err == (
        "Chapter 1 has no text on the site.\nChapter 2 has no text on the site.\n"
    )


def test_a_source_error_of_the_novel_page_shows_its_text(tmp_path, capsys):
    from lightnovel_get.sources import SourceError

    error = SourceError("The site gave no novel for this name.")

    code = run(FakeSource(novel_error=error), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert capsys.readouterr().err == "The site gave no novel for this name.\n"


def test_a_middle_list_page_that_does_not_exist_gives_no_hint(tmp_path, capsys):
    error = NotFoundError(f"{NOVEL_URL}?page=2", "HTTP 404")
    source = PagedSource(page_failure=error)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert capsys.readouterr().err == (
        f"The page {NOVEL_URL}?page=2 does not exist.\nNothing was saved.\n"
    )


def test_a_new_output_with_no_old_file_says_nothing_of_a_move(tmp_path, capsys):
    run(FakeSource(count=2), NOVEL_URL, "-o", str(tmp_path / "a"))
    (tmp_path / "a" / "Dust and Brass.epub").unlink()
    capsys.readouterr()

    code = run(FakeSource(count=2), NOVEL_URL, "-o", str(tmp_path / "b"))

    assert code == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.splitlines()[-1].startswith(
        f"Saved {tmp_path / 'b' / 'Dust and Brass.epub'} (2 of 2 chapters, "
    )


def test_a_novel_that_a_second_process_forgets_keeps_the_book_of_an_earlier_run(
    tmp_path, capsys, home
):
    from lightnovel_get.store import Store

    class ForgettingSource(FakeSource):
        def chapter(self, ref: ChapterRef) -> str:
            if ref.key.endswith("/5"):
                other = Store.open(home)
                try:
                    (record,) = other.novels()
                    other.forget(record.id)
                finally:
                    other.close()
            return super().chapter(ref)

    run(FakeSource(count=4), NOVEL_URL, "-o", str(tmp_path))
    book = tmp_path / "Dust and Brass.epub"
    before = book.read_bytes()
    capsys.readouterr()

    code = run(ForgettingSource(count=5), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert epub_files(tmp_path) == [book.name]
    assert book.read_bytes() == before
    assert capsys.readouterr().err == (
        '"Dust and Brass" is not in your library now.'
        " A --forget command removed it during this run.\n"
        "Nothing was saved.\n"
    )


def test_the_hint_after_ctrl_c_does_not_count_a_locked_chapter(tmp_path, capsys):
    source = ListSource(list(range(1, 7)), failures={4: KeyboardInterrupt()})
    source.locked.add(6)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 130
    assert capsys.readouterr().err == (
        "Stopped. 3 of 6 chapters are stored on this computer.\n"
        "To get the other 2 chapters, type the same command again.\n"
    )


def test_a_chapter_with_no_text_in_an_open_part_on_the_last_list_page_is_named(
    tmp_path, capsys
):
    error = ParseError(f"{NOVEL_URL}/110", "no text")
    source = PagedSource(page_size=50, count=120, failures={110: error})

    code = run(source, NOVEL_URL, "-c", "101-", "-o", str(tmp_path))

    assert code == 1
    assert [event for event in source.events if event.startswith("page")] == []
    assert capsys.readouterr().err == (
        "Chapter 110 has no text on the site. The book has a note in its place.\n"
    )


def test_a_locked_chapter_is_named_by_its_position_after_an_insert(tmp_path, capsys):
    run(ListSource(list(range(1, 7))), NOVEL_URL, "-c", "1-3", "-o", str(tmp_path))
    capsys.readouterr()
    source = ListSource(["new", 1, 2, 3, 4, 5, 6])
    source.locked.add(5)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert masked(capsys.readouterr().out) == panel(7) + (
        "The site added 1 chapter before chapter 1. The book has it in the correct"
        " place.\n"
        "Dust and Brass (in your library): 3 of 7 chapters to download.\n"
        "Chapters BAR 6/7 T T Gear 6\n"
        f"Saved {tmp_path / 'Dust and Brass.epub'} (6 of 7 chapters, SIZE)\n"
        "1 chapter is locked on the site (6). This tool does not get locked chapters."
        " A later run gets them when the site frees them.\n"
        f"{LATER}\n"
    )


@pytest.mark.parametrize(
    ("delay", "count", "line"),
    [
        ("0", 120, "Dust and Brass: 120 chapters to download (about 1 minute).\n"),
        ("3", 60, "Dust and Brass: 60 chapters to download (about 3 minutes).\n"),
    ],
)
def test_the_time_of_the_first_line_follows_the_delay(
    tmp_path, capsys, delay, count, line
):
    code = run(
        FakeSource(count=count), NOVEL_URL, "--delay", delay, "-o", str(tmp_path)
    )

    assert code == 0
    assert masked(capsys.readouterr().out) == panel(count) + line + (
        f"Chapters BAR {count}/{count} T T Chapter {count}: Gear {count}\n"
        f"Saved {tmp_path / 'Dust and Brass.epub'} ({count} of {count} chapters, SIZE)\n"
        f"{LATER}\n"
    )


@pytest.mark.parametrize(
    ("argv", "sleeps"), [([], [1.0, 1.0]), (["--delay", "2.5"], [2.5, 2.5])]
)
def test_the_command_waits_the_delay_between_two_requests_to_a_host(
    tmp_path, serve, monkeypatch, argv, sleeps
):
    waits: list[float] = []

    def paced(**options) -> Fetcher:
        return Fetcher(**options, sleep=waits.append, clock=lambda: 100.0)

    monkeypatch.setattr("lightnovel_get.cli.Fetcher", paced)
    server = serve(Reply(body=b"<p>One.</p>"), Reply(body=b"<p>Two.</p>"))
    novel = a_novel(url=server.url + "/dust-and-brass")

    code = main(
        [NOVEL_URL, "-c", "1-2", "-o", str(tmp_path), *argv],
        make_sources=lambda fetcher: (FetchingSource(novel, fetcher),),
    )

    assert code == 0
    assert server.paths == ["/robots.txt", "/dust-and-brass/1", "/dust-and-brass/2"]
    assert waits == sleeps


def test_a_path_in_the_text_for_a_book_that_was_not_written_shows_a_replacement(
    tmp_path, screen, monkeypatch
):
    monkeypatch.setattr("lightnovel_get.run.write_epub", no_space)
    folder = tmp_path / ("out" + MARK)

    code = run(FakeSource(count=2), NOVEL_URL, "-o", str(folder))

    shown = screen()
    assert code == 1
    assert no_raw_mark(shown)
    assert (
        f"The file {tmp_path}/out{REPLACED}/Dust and Brass.epub was not written:"
        " [Errno 28] No space left on device\n" in shown
    )


def test_a_chapter_key_in_the_text_of_the_library_shows_a_replacement(
    tmp_path, screen, home
):
    class RemovingSource(ListSource):
        def chapter(self, ref: ChapterRef) -> str:
            if ref.key.endswith(MARK):
                with sqlite3.connect(home / "library.sqlite3") as db:
                    db.execute("DELETE FROM chapter WHERE key = ?", (ref.key,))
                db.close()
            return super().chapter(ref)

    code = run(RemovingSource([1, "3" + MARK]), NOVEL_URL, "-o", str(tmp_path))

    shown = screen()
    assert code == 1
    assert no_raw_mark(shown)
    assert (
        f"The library has no chapter /dust-and-brass/3{REPLACED} of novel 1.\n" in shown
    )


def test_a_cover_address_in_the_warning_for_a_file_that_is_no_image_shows_a_replacement(
    tmp_path, serve, screen
):
    server = serve(Reply(body=b"not an image"))
    cover = server.url + "/covers/" + MARK + ".png"
    source = FakeSource(a_novel(cover_url=cover), count=1)

    code = run(source, NOVEL_URL, "-o", str(tmp_path), "--delay", "0")

    shown = screen()
    assert code == 0
    assert no_raw_mark(shown)
    assert (
        f"Warning: the book will have no cover. The file {server.url}/covers/"
        f"{REPLACED}.png is not a JPEG, PNG, GIF or WebP image.\n" in shown
    )


def kept_book(tmp_path: Path, folder: Path, source: FakeSource) -> Path:
    main(
        [NOVEL_URL, "-o", str(folder)],
        make_sources=lambda fetcher: (source,),
        home=tmp_path / "first-library",
    )
    return folder / "Dust and Brass.epub"


def test_the_kept_file_line_after_a_stop_comes_after_the_stop_text(tmp_path, capsys):
    book = kept_book(tmp_path, tmp_path, FakeSource(count=4))
    before = book.read_bytes()
    capsys.readouterr()

    code = run(
        FakeSource(count=4, failures={3: a_503(3)}), NOVEL_URL, "-o", str(tmp_path)
    )

    assert code == 1
    assert book.read_bytes() == before
    output = capsys.readouterr()
    assert masked(output.out) == panel(4) + (
        "Dust and Brass: 4 chapters to download.\n"
        "Chapters BAR 2/4 T T Chapter 2: Gear 2\n"
    )
    assert output.err == (
        "Chapter 3 stopped the run. The request for"
        " https://fake.test/dust-and-brass/3 failed: HTTP 503 (after 4 attempts).\n"
        f"{book} has 4 chapters and the new book has 2. The file was not replaced.\n"
        "To get the other 2 chapters, type the same command again.\n"
    )


def test_the_kept_file_line_after_a_stop_is_on_a_line_of_its_own(
    tmp_path, capsys, monkeypatch
):
    folder = tmp_path / ("out" + MARK)
    book = kept_book(tmp_path, folder, FakeSource(count=4))
    before = book.read_bytes()
    terminal = one_terminal(monkeypatch, 200)

    code = run(
        FakeSource(count=4, failures={3: a_503(3)}), NOVEL_URL, "-o", str(folder)
    )

    assert code == 1
    assert book.read_bytes() == before
    assert no_raw_mark(terminal.getvalue())
    assert masked(final_screen(terminal.getvalue())) == panel(4) + (
        "Dust and Brass: 4 chapters to download.\n"
        "Chapters BAR 2/4 T T Chapter 2: Gear 2\n"
        "Chapter 3 stopped the run. The request for"
        " https://fake.test/dust-and-brass/3 failed: HTTP 503 (after 4 attempts).\n"
        f"{tmp_path}/out{REPLACED}/Dust and Brass.epub has 4 chapters and the new book"
        " has 2. The file was not replaced.\n"
        "To get the other 2 chapters, type the same command again.\n"
    )


def test_the_kept_file_line_after_a_full_run_is_the_last_line_on_a_line_of_its_own(
    tmp_path, capsys, monkeypatch
):
    folder = tmp_path / ("out" + MARK)
    book = kept_book(tmp_path, folder, FakeSource(count=4))
    before = book.read_bytes()
    terminal = one_terminal(monkeypatch, 200)

    code = run(FakeSource(count=3), NOVEL_URL, "-o", str(folder))

    assert code == 0
    assert book.read_bytes() == before
    assert no_raw_mark(terminal.getvalue())
    assert masked(final_screen(terminal.getvalue())) == panel(3) + (
        "Dust and Brass: 3 chapters to download.\n"
        "Chapters BAR 3/3 T T Chapter 3: Gear 3\n"
        f"{tmp_path}/out{REPLACED}/Dust and Brass.epub has 4 chapters and the new book"
        " has 3. The file was not replaced.\n"
    )


def test_the_locked_chapters_line_after_a_full_run_comes_after_the_kept_file_line(
    tmp_path, capsys, monkeypatch
):
    book = kept_book(tmp_path, tmp_path, FakeSource(count=5))
    before = book.read_bytes()
    terminal = one_terminal(monkeypatch, 200)
    source = ListSource(list(range(1, 6)))
    source.locked.add(5)

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert book.read_bytes() == before
    assert masked(final_screen(terminal.getvalue())) == panel(5) + (
        "Dust and Brass: 4 chapters to download.\n"
        "Chapters BAR 4/5 T T Gear 4\n"
        f"{book} has 5 chapters and the new book has 4. The file was not replaced.\n"
        "1 chapter is locked on the site (5). This tool does not get locked"
        " chapters. A later run gets them when the site frees them.\n"
    )


def test_the_kept_file_line_after_a_stop_in_the_list_pages_is_on_a_line_of_its_own(
    tmp_path, capsys, monkeypatch
):
    book = kept_book(tmp_path, tmp_path, FakeSource(count=12))
    run(FakeSource(count=4), NOVEL_URL, "-o", str(tmp_path))
    before = book.read_bytes()
    terminal = one_terminal(monkeypatch, 200)
    error = FetchError(f"{NOVEL_URL}?page=2", "HTTP 503 (after 4 attempts)")

    code = run(PagedSource(page_failure=error), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert book.read_bytes() == before
    assert masked(final_screen(terminal.getvalue())) == panel(12) + (
        f"The request for {NOVEL_URL}?page=2 failed: HTTP 503 (after 4 attempts).\n"
        f"{book} has 12 chapters and the new book has 4. The file was not replaced.\n"
    )


def test_a_cover_warning_is_on_a_line_of_its_own_and_no_loading_text_stays(
    tmp_path, serve, monkeypatch
):
    terminal = one_terminal(monkeypatch, 200)
    server = serve(Reply(body=b"not an image"))
    cover = server.url + "/covers/" + MARK + ".png"

    class DrawnSource(FakeSource):
        def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
            wait_until_shown(terminal, "Loading")
            return super().novel(url)

    source = DrawnSource(a_novel(cover_url=cover), count=1)

    code = run(source, NOVEL_URL, "-o", str(tmp_path), "--delay", "0")

    assert code == 0
    assert no_raw_mark(terminal.getvalue())
    assert masked(final_screen(terminal.getvalue())) == (
        f"Warning: the book will have no cover. The file {server.url}/covers/"
        f"{REPLACED}.png is not a JPEG, PNG, GIF or WebP image.\n"
        + panel(1)
        + "Dust and Brass: 1 chapter to download.\n"
        "Chapters BAR 1/1 T T Chapter 1: Gear 1\n"
        f"Saved {tmp_path / 'Dust and Brass.epub'} (1 of 1 chapter, SIZE)\n"
        f"{LATER}\n"
    )


def a_ready(total: int) -> NovelReady:
    return NovelReady("Dust and Brass", total, 0, 0, total, TocDiff((), (), (), 0))


@pytest.mark.parametrize(
    ("events", "shown"),
    [
        pytest.param(
            [ListPage(1, 2), Warned("Warning: one.")],
            "Warning: one.\n",
            id="list-pages",
        ),
        pytest.param(
            [a_ready(3), ChapterStored(1, "Gear 1", 1, 3), Warned("Warning: one.")],
            "Dust and Brass: 3 chapters to download (about 1 minute).\n"
            "Chapters BAR 1/3 T T Gear 1\n"
            "Warning: one.\n",
            id="chapters",
        ),
    ],
)
def test_a_warning_during_a_bar_comes_on_its_own_line_when_the_bar_ends(events, shown):
    terminal = io.StringIO()
    out, err = (
        Console(file=terminal, force_terminal=True, color_system=None, width=80)
        for _ in range(2)
    )
    sink = ConsoleSink(out, err, 20.0)

    for event in events:
        sink(event)
    sink.finish()

    assert masked(final_screen(terminal.getvalue())) == shown


def test_a_kept_file_is_not_replaced_with_fewer_chapters_with_text(tmp_path, capsys):
    book = kept_book(tmp_path, tmp_path, FakeSource(count=4))
    before = book.read_bytes()
    capsys.readouterr()
    error = ParseError(f"{NOVEL_URL}/2", "no text")

    code = run(FakeSource(count=4, failures={2: error}), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert book.read_bytes() == before
    output = capsys.readouterr()
    assert masked(output.out) == panel(4) + (
        "Dust and Brass: 4 chapters to download.\n"
        "Chapters BAR 3/4 T T Chapter 4: Gear 4\n"
    )
    assert output.err == (
        "Chapter 2 has no text on the site.\n"
        f"{book} has 4 chapters and the new book has 3. The file was not replaced.\n"
    )


def test_a_kept_file_with_fewer_listed_chapters_gets_the_short_line_for_no_text(
    tmp_path, capsys
):
    book = kept_book(tmp_path, tmp_path, FakeSource(count=6))
    before = book.read_bytes()
    capsys.readouterr()
    error = ParseError(f"{NOVEL_URL}/2", "no text")

    code = run(FakeSource(count=5, failures={2: error}), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert book.read_bytes() == before
    output = capsys.readouterr()
    assert masked(output.out) == panel(5) + (
        "Dust and Brass: 5 chapters to download.\n"
        "Chapters BAR 4/5 T T Chapter 5: Gear 5\n"
    )
    assert output.err == (
        "Chapter 2 has no text on the site.\n"
        f"{book} has 6 chapters and the new book has 4. The file was not replaced.\n"
    )


def test_a_book_that_was_not_written_over_a_book_of_the_tool_gets_the_short_line(
    tmp_path, capsys, monkeypatch
):
    book = kept_book(tmp_path, tmp_path, FakeSource(count=2))
    before = book.read_bytes()
    capsys.readouterr()
    monkeypatch.setattr("lightnovel_get.run.write_epub", no_space)
    error = ParseError(f"{NOVEL_URL}/2", "no text")

    code = run(FakeSource(count=3, failures={2: error}), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert book.read_bytes() == before
    assert capsys.readouterr().err == (
        "Chapter 2 has no text on the site.\n"
        f"The file {book} was not written: [Errno 28] No space left on device\n"
    )


def test_a_book_with_a_note_page_is_replaced_when_a_chapter_title_changes(
    tmp_path, capsys
):
    error = ParseError(f"{NOVEL_URL}/2", "no text")
    run(FakeSource(count=3, failures={2: error}), NOVEL_URL, "-o", str(tmp_path))
    book = tmp_path / "Dust and Brass.epub"
    assert chapter_texts(book) == ["1", "note", "3"]
    capsys.readouterr()
    source = FakeSource(count=3, failures={2: error}, titles={3: "Chapter 3: Gears"})

    code = run(source, NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert chapter_texts(book) == ["1", "note", "3"]
    titles = [item.title for item in epub.read_epub(str(book)).toc]
    assert titles == [
        "Dust and Brass",
        "Chapter 1: Gear 1",
        "Chapter 2: Gear 2",
        "Chapter 3: Gears",
    ]
    output = capsys.readouterr()
    assert output.err == (
        "Chapter 2 has no text on the site. The book has a note in its place.\n"
    )
    assert masked(output.out) == panel(3) + (
        "Dust and Brass (in your library): 1 of 3 chapters to download.\n"
        "Chapters BAR 2/3 T T  \n"
        f"Saved {book} (2 of 3 chapters, SIZE)\n"
    )


def test_a_book_with_a_note_page_is_replaced_when_a_failed_cover_comes(
    tmp_path, serve, capsys
):
    server = serve(Reply(status=404), Reply(body=JPEG))
    novel = a_novel(cover_url=server.url + "/covers/brass.jpg")
    error = ParseError(f"{NOVEL_URL}/2", "no text")
    argv = [NOVEL_URL, "-o", str(tmp_path), "--delay", "0"]
    run(FakeSource(novel, count=3, failures={2: error}), *argv)
    book = tmp_path / "Dust and Brass.epub"
    capsys.readouterr()

    code = run(FakeSource(novel, count=3, failures={2: error}), *argv)

    assert code == 1
    assert chapter_texts(book) == ["1", "note", "3"]
    covers = list(epub.read_epub(str(book)).get_items_of_type(ebooklib.ITEM_COVER))
    assert len(covers) == 1
    output = capsys.readouterr()
    assert output.err == (
        "Chapter 2 has no text on the site. The book has a note in its place.\n"
    )
    assert masked(output.out).endswith(f"Saved {book} (2 of 3 chapters, SIZE)\n")


def test_a_kept_file_with_a_note_page_is_replaced_by_a_book_with_each_text(
    tmp_path, capsys
):
    error = ParseError(f"{NOVEL_URL}/2", "no text")
    book = kept_book(tmp_path, tmp_path, FakeSource(count=4, failures={2: error}))
    assert chapter_texts(book) == ["1", "note", "3", "4"]
    capsys.readouterr()

    code = run(FakeSource(count=4), NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert chapter_texts(book) == ["1", "2", "3", "4"]
    output = capsys.readouterr()
    assert output.err == ""
    assert masked(output.out).endswith(
        f"Saved {book} (4 of 4 chapters, SIZE)\n{LATER}\n"
    )


def test_a_kept_file_is_replaced_by_a_book_with_as_many_chapters_with_text(
    tmp_path, capsys
):
    book = kept_book(tmp_path, tmp_path, FakeSource(count=4))
    capsys.readouterr()
    error = ParseError(f"{NOVEL_URL}/2", "no text")

    code = run(FakeSource(count=5, failures={2: error}), NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert chapter_texts(book) == ["1", "note", "3", "4", "5"]
    output = capsys.readouterr()
    assert output.err == (
        "Chapter 2 has no text on the site. The book has a note in its place.\n"
    )
    assert masked(output.out).endswith(f"Saved {book} (4 of 5 chapters, SIZE)\n")


NOW = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)


class SearchingSource(FakeSource):
    def __init__(
        self,
        novel: Novel | None = None,
        *,
        results: dict[str, tuple[Hit, ...]] | None = None,
        search_error: Exception | None = None,
        **options,
    ) -> None:
        super().__init__(novel, **options)
        self._results = results or {}
        self._search_error = search_error
        self.queries: list[str] = []

    def search(self, query: str) -> tuple[Hit, ...]:
        self.queries.append(query)
        if self._search_error is not None:
            raise self._search_error
        return self._results.get(query, ())


class OtherSearchingSource(SearchingSource, OtherSource):
    pass


ARCHIVIST_URL = "https://fake.test/the-lantern-archivist"
ARCHIVE_URL = "https://fake.test/lantern-of-the-archive"


def a_hit(
    title: str,
    url: str = NOVEL_URL,
    source: str = "fake",
    authors: tuple[str, ...] = ("Mira Okonkwo-Vale",),
    latest: str = "Chapter 12",
) -> Hit:
    return Hit(title, url, source, authors, latest)


ARCHIVIST = a_hit("The Lantern Archivist", ARCHIVIST_URL, latest="Chapter 412")
ARCHIVE = a_hit(
    "Lantern of the Archive", ARCHIVE_URL, authors=("Tomas Reyes",), latest="Chapter 95"
)
LANTERN = {"lantern": (ARCHIVE, ARCHIVIST)}


def stored_novel(home: Path, novel: Novel | None = None) -> None:
    store = Store.open(home)
    try:
        store.save_novel(novel or a_novel(), 12, NOW)
    finally:
        store.close()


def library_titles(home: Path) -> list[str]:
    store = Store.open(home)
    try:
        return [record.novel.title for record in store.novels()]
    finally:
        store.close()


@pytest.mark.parametrize(
    "argv",
    [
        ["dust", "and", "brass", "-c", "1-3"],
        ["-c", "1-3", "dust", "and", "brass"],
        ["dust", "-c", "1-3", "and", "brass"],
        ["dust and", "-c", "1-3", "brass"],
    ],
)
def test_words_with_no_quotes_are_one_name(tmp_path, monkeypatch, argv):
    monkeypatch.chdir(tmp_path)
    source = SearchingSource(results={"dust and brass": (a_hit("Dust and Brass"),)})

    code = run(source, *argv)

    assert code == 0
    assert source.queries == ["dust and brass"]
    assert source.novel_requests == [NOVEL_URL]
    assert epub_files(tmp_path) == ["Dust and Brass (1-3).epub"]


@pytest.mark.parametrize(
    ("argv", "queries", "text"),
    [
        (["--", "-x-"], ["x"], "-x-"),
        (["-c", "-20", "zzzz"], ["zzzz"], "zzzz"),
        (["zzzz", "--", "-c", "1"], ["zzzz c 1", "zzzz", "c"], "zzzz -c 1"),
        (["zzzz  qqqq"], ["zzzz qqqq", "zzzz", "qqqq"], "zzzz  qqqq"),
    ],
)
def test_the_text_is_the_words_with_one_space_between_them(capsys, argv, queries, text):
    source = SearchingSource()

    code = run(source, *argv)

    assert code == 1
    assert source.queries == queries
    assert capsys.readouterr().err == (
        f'Fake has no novel that matches "{text}". Examine the spelling,'
        " or paste the address of the novel from your browser.\n"
    )


def test_the_help_gives_the_words_and_the_search_of_each_source(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")

    with pytest.raises(SystemExit) as stopped:
        main(["--help"], make_sources=lambda fetcher: (SearchingSource(),))

    assert stopped.value.code == 0
    lines = [" ".join(line.split()) for line in capsys.readouterr().out.splitlines()]
    assert lines[0] == (
        "usage: lightnovel-get [NOVEL ...] [-c SPEC] [-o PATH] [--source NAME]"
        " [--delay SECONDS]"
    )
    assert "NOVEL the novel name, or the novel address" in lines
    assert (
        "--source NAME search only this source for a novel name (default: each source)"
    ) in lines


def test_the_question_for_the_novel_takes_a_name_with_spaces(
    tmp_path, monkeypatch, type_answers
):
    monkeypatch.chdir(tmp_path)
    source = SearchingSource(results={"dust and brass": (a_hit("Dust and Brass"),)})
    type_answers("  ", "  dust and brass  ", "1")

    code = run(source)

    assert code == 0
    assert source.queries == ["dust and brass"]
    assert epub_files(tmp_path) == ["Dust and Brass (1).epub"]


NOT_UTF_8 = "lightnovel-get: error: the novel name has a character that is not UTF-8"


@pytest.mark.parametrize(
    "argv",
    [
        ["lan\udcfftern"],
        ["dust", "\udcff"],
        [NOVEL_URL + "\udcff"],
        ["fake.test/dust-and-brass\udcff"],
        ["\ud800", "--source", "nowhere"],
    ],
)
def test_a_text_that_utf_8_cannot_encode_is_a_usage_error_before_the_library(
    capsys, home, argv
):
    source = SearchingSource()

    code = run(source, *argv)

    assert code == 2
    assert source.queries == [] and source.novel_requests == []
    assert not home.exists()
    assert capsys.readouterr().err.splitlines()[-1] == NOT_UTF_8


def test_an_answer_that_utf_8_cannot_encode_is_a_usage_error(
    capsys, home, type_answers
):
    source = SearchingSource()
    type_answers("lan\udcfftern")

    code = run(source)

    assert code == 2
    assert source.queries == [] and source.novel_requests == []
    assert not home.exists()
    assert capsys.readouterr().err.splitlines()[-1] == NOT_UTF_8


def test_a_source_name_that_is_not_a_source_is_refused_before_the_library(capsys, home):
    stored_novel(home, a_novel(source="nowhere"))
    source, other = SearchingSource(), OtherSearchingSource()

    code = run(source, "dust", "and", "brass", "--source", "nowhere", others=(other,))

    assert code == 2
    assert source.queries == [] and other.queries == []
    assert source.novel_requests == [] and other.novel_requests == []
    assert capsys.readouterr().err.splitlines()[-1] == (
        "lightnovel-get: error: 'nowhere' is not a source. Sources: fake, other."
    )


@pytest.mark.parametrize("argv", [[], ["--source", "fake"]])
def test_a_library_title_opens_the_stored_address_with_no_search(tmp_path, home, argv):
    stored_novel(home)
    other, source = OtherSearchingSource(), SearchingSource()

    code = run(
        other, "Dust-and-Brass", "-c", "1", "-o", str(tmp_path), *argv, others=(source,)
    )

    assert code == 0
    assert source.queries == [] and other.queries == []
    assert source.novel_requests == [NOVEL_URL]
    assert other.novel_requests == []


def test_a_library_title_of_another_source_is_not_used_with_a_source_name(
    tmp_path, home
):
    stored_novel(home)
    source, other = SearchingSource(), OtherSearchingSource()

    code = run(
        source,
        "dust and brass",
        "--source",
        "other",
        "-o",
        str(tmp_path),
        others=(other,),
    )

    assert code == 1
    assert source.queries == []
    assert other.queries == ["dust and brass", "brass", "dust"]
    assert source.novel_requests == [] and other.novel_requests == []


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        ([], "no source has a search. Give the address of the novel."),
        (["--source", "fake"], "'fake' has no search. Give the address of the novel."),
    ],
)
def test_a_name_with_no_source_that_has_a_search_is_a_usage_error(
    capsys, argv, message
):
    source = FakeSource()

    code = run(source, "dust", "and", "brass", *argv)

    assert code == 2
    assert source.novel_requests == []
    assert capsys.readouterr().err.splitlines()[-1] == (
        f"lightnovel-get: error: {message}"
    )


SEARCH = "https://fake.test/search"


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (
            FetchError(SEARCH, "HTTP 503 (after 4 attempts)"),
            f"The request for {SEARCH} failed: HTTP 503 (after 4 attempts).",
        ),
        (NotFoundError(SEARCH, "HTTP 404"), f"The page {SEARCH} does not exist."),
        (
            BotCheckError(SEARCH, "bot check"),
            (
                "fake.test returned a bot check. This tool does not go around bot"
                " checks. Try again later."
            ),
        ),
        (
            LoginWallError(SEARCH, "login"),
            "fake.test asks for a login. This tool does not log in.",
        ),
        (
            RobotsError(SEARCH, "does not permit this address"),
            (
                "The robots.txt file of fake.test does not permit this address."
                " The tool stops."
            ),
        ),
        (
            HostBusyError(SEARCH, "busy"),
            (
                "A second lightnovel-get run uses fake.test now. Wait until it ends,"
                " then type the same command again."
            ),
        ),
    ],
)
def test_an_error_of_a_search_stops_the_run_with_its_text_and_exit_code_1(
    capsys, error, text
):
    source = SearchingSource(search_error=error)

    code = run(source, "zzzz", "qqqq")

    assert code == 1
    assert source.queries == ["zzzz qqqq"]
    assert source.novel_requests == []
    assert capsys.readouterr().err == text + "\n"


class LayoutChangedSource(SearchingSource):
    def __init__(self, broken: str) -> None:
        super().__init__()
        self._broken = broken

    def search(self, query: str) -> tuple[Hit, ...]:
        hits = super().search(query)
        if query == self._broken:
            address = f"{SEARCH}?keyword={query.replace(' ', '+')}"
            raise ParseError(address, "the list of results was not found")
        return hits


@pytest.mark.parametrize(
    ("broken", "queries", "text"),
    [
        (
            "zzzz qqqq",
            ["zzzz qqqq"],
            (
                f"The page {SEARCH}?keyword=zzzz+qqqq does not have the expected"
                " layout: the list of results was not found."
            ),
        ),
        (
            "qqqq",
            ["zzzz qqqq", "zzzz", "qqqq"],
            (
                f"The page {SEARCH}?keyword=qqqq does not have the expected layout:"
                " the list of results was not found."
            ),
        ),
    ],
)
def test_a_search_page_with_a_different_layout_stops_the_run_with_exit_code_1(
    capsys, broken, queries, text
):
    source = LayoutChangedSource(broken)

    code = run(source, "zzzz", "qqqq")

    assert code == 1
    assert source.queries == queries
    assert source.novel_requests == []
    err = capsys.readouterr().err
    assert err == text + "\n"
    assert not any(line.startswith("usage:") for line in err.splitlines())


def test_one_exact_hit_starts_the_download_with_no_question(
    tmp_path, home, type_answers
):
    source = SearchingSource(results={"brass dust": (a_hit("Brass Dust"),)})
    type_answers()

    first = run(source, "brass", "dust", "-c", "1", "-o", str(tmp_path))
    second = run(source, "brass", "dust", "-c", "2", "-o", str(tmp_path))

    assert (first, second) == (0, 0)
    assert source.queries == ["brass dust", "brass dust"]
    assert source.novel_requests == [NOVEL_URL, NOVEL_URL]
    assert library_titles(home) == ["Dust and Brass"]


def test_one_hit_that_is_not_exact_asks_the_question(tmp_path, capsys, type_answers):
    source = SearchingSource(results={"lantern archivst": (ARCHIVIST,)})
    type_answers("")

    code = run(source, "lantern", "archivst", "-c", "1", "-o", str(tmp_path))

    assert code == 0
    assert source.novel_requests == [ARCHIVIST_URL]
    assert capsys.readouterr().out.splitlines()[:3] == [
        'Results for "lantern archivst":',
        "  1  The Lantern Archivist    Mira Okonkwo-Vale   Chapter 412",
        "Which novel? Type a number, or press Enter for 1: " + panel_top(),
    ]


def panel_top() -> str:
    return "╭─ Dust and Brass " + "─" * 34 + "╮"


def test_two_hits_ask_a_numbered_question(tmp_path, screen, type_answers):
    source = SearchingSource(results=LANTERN)
    type_answers("2")

    code = run(source, "lantern", "archivst", "-c", "1", "-o", str(tmp_path))

    assert code == 0
    assert source.queries == ["lantern archivst", "archivst", "lantern"]
    assert source.novel_requests == [ARCHIVE_URL]
    shown = screen()
    assert final_screen(shown).splitlines()[:3] == [
        'Fake has no title "lantern archivst". Results for "lantern":',
        "  1  The Lantern Archivist     Mira Okonkwo-Vale   Chapter 412",
        "  2  Lantern of the Archive    Tomas Reyes         Chapter 95",
    ]
    assert "\nWhich novel? Type a number, or press Enter for 1: " in shown


@pytest.mark.parametrize(
    ("answers", "url", "refused"),
    [
        ([""], ARCHIVIST_URL, []),
        (["   "], ARCHIVIST_URL, []),
        (["1"], ARCHIVIST_URL, []),
        (["2"], ARCHIVE_URL, []),
        ([" 2 "], ARCHIVE_URL, []),
        (["0", "2"], ARCHIVE_URL, ["0"]),
        (["3", "x", ""], ARCHIVIST_URL, ["3", "x"]),
        (["02", "+1", "1.0", "１", "1"], ARCHIVIST_URL, ["02", "+1", "1.0", "１"]),
        (["-1", "9" * 5000, "2"], ARCHIVE_URL, ["-1", "9" * 5000]),
    ],
)
def test_each_answer_to_the_novel_question(
    tmp_path, capsys, type_answers, answers, url, refused
):
    source = SearchingSource(results=LANTERN)
    type_answers(*answers)

    code = run(source, "lantern", "-c", "1", "-o", str(tmp_path))

    assert code == 0
    assert source.novel_requests == [url]
    assert capsys.readouterr().err.splitlines() == [
        f'"{answer}" is not a number of the list.' for answer in refused
    ]


class EndedTerminal(Terminal):
    def __init__(self, *lines: str, end: BaseException) -> None:
        super().__init__("".join(line + "\n" for line in lines))
        self._end = end

    def readline(self, *args) -> str:
        line = super().readline(*args)
        if not line:
            raise self._end
        return line


@pytest.mark.parametrize(
    ("lines", "end", "code", "text"),
    [
        ([], EOFError(), 1, "The input ended before an answer. Nothing was saved."),
        (["7"], EOFError(), 1, "The input ended before an answer. Nothing was saved."),
        ([], KeyboardInterrupt(), 130, "Stopped. Nothing was saved."),
        (["x"], KeyboardInterrupt(), 130, "Stopped. Nothing was saved."),
    ],
)
def test_the_end_of_the_input_at_the_novel_question_saves_nothing(
    capsys, home, monkeypatch, lines, end, code, text
):
    monkeypatch.setattr("sys.stdin", EndedTerminal(*lines, end=end))
    source = SearchingSource(results=LANTERN)

    assert run(source, "lantern") == code

    assert source.novel_requests == []
    assert capsys.readouterr().err.splitlines()[-1] == text
    assert library_titles(home) == []


def test_a_selected_hit_opens_with_the_source_of_the_hit(tmp_path, type_answers):
    source = SearchingSource(results={"lantern": (ARCHIVIST,)})
    other = OtherSearchingSource(
        results={"lantern": (a_hit("Lantern of the Archive", OTHER_URL, "other"),)}
    )
    type_answers("2")

    code = run(source, "lantern", "-c", "1", "-o", str(tmp_path), others=(other,))

    assert code == 0
    assert source.novel_requests == []
    assert other.novel_requests == [OTHER_URL]


def test_the_typed_text_finds_the_selected_novel_in_the_next_run(
    tmp_path, capsys, type_answers
):
    source = SearchingSource(results=LANTERN)
    type_answers("2")

    first = run(source, "lantern", "-c", "1", "-o", str(tmp_path))
    second = run(source, "Lantern!", "-c", "2", "-o", str(tmp_path))

    assert (first, second) == (0, 0)
    assert source.queries == ["lantern"]
    assert source.novel_requests == [ARCHIVE_URL, NOVEL_URL]


def test_the_library_remembers_the_typed_text_and_not_the_query_of_the_hits(
    tmp_path, type_answers
):
    source = SearchingSource(results=LANTERN)
    type_answers("2")

    first = run(source, "lantern", "archivst", "-c", "1", "-o", str(tmp_path))
    second = run(source, "lantern", "archivst", "-c", "2", "-o", str(tmp_path))

    assert (first, second) == (0, 0)
    assert source.queries == ["lantern archivst", "archivst", "lantern"]

    type_answers("1")

    assert run(source, "lantern", "-c", "3", "-o", str(tmp_path)) == 0
    assert source.queries == ["lantern archivst", "archivst", "lantern", "lantern"]


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (
            NotFoundError(ARCHIVIST_URL, "HTTP 404"),
            f"The page {ARCHIVIST_URL} does not exist.",
        ),
        (
            FetchError(ARCHIVIST_URL, "HTTP 503 (after 4 attempts)"),
            f"The request for {ARCHIVIST_URL} failed: HTTP 503 (after 4 attempts).",
        ),
    ],
)
def test_a_selected_hit_whose_page_fails_is_not_remembered(
    tmp_path, capsys, monkeypatch, home, type_answers, error, text
):
    archivist = a_novel(title="The Lantern Archivist", url=ARCHIVIST_URL)
    assert (
        run(FakeSource(archivist), ARCHIVIST_URL, "-c", "1", "-o", str(tmp_path)) == 0
    )
    capsys.readouterr()

    failing = SearchingSource(archivist, results=LANTERN, novel_error=error)
    type_answers("1")

    assert run(failing, "lantern", "-c", "1", "-o", str(tmp_path)) == 1
    assert failing.novel_requests == [ARCHIVIST_URL]
    assert capsys.readouterr().err == text + "\n"
    db = sqlite3.connect(home / "library.sqlite3")
    try:
        assert db.execute("SELECT * FROM alias").fetchall() == []
    finally:
        db.close()

    again = SearchingSource(archivist, results=LANTERN)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))

    assert run(again, "lantern") == 2
    assert again.queries == ["lantern"]


@pytest.mark.parametrize(
    ("argv", "others", "heading"),
    [
        (["lantern"], False, 'Results for "lantern":'),
        (["lantern"], True, 'Results for "lantern":'),
        (["lantern_"], False, 'Results for "lantern":'),
        (
            ["lantern", "archivst"],
            False,
            'Fake has no title "lantern archivst". Results for "lantern":',
        ),
        (
            ["lantern", "archivst"],
            True,
            'No site has the title "lantern archivst". Results for "lantern":',
        ),
        (
            ["lantern", "archivst", "--source", "fake"],
            True,
            'Fake has no title "lantern archivst". Results for "lantern":',
        ),
        (
            ["the-lantern", "archivst"],
            False,
            'Fake has no title "the-lantern archivst". Results for "lantern":',
        ),
    ],
)
def test_the_heading_of_the_list(capsys, argv, others, heading):
    source = SearchingSource(results=LANTERN)
    extra = (OtherSearchingSource(),) if others else ()

    assert run(source, *argv, others=extra) == 2

    assert capsys.readouterr().out.splitlines()[0] == heading


def test_two_hits_with_no_terminal_return_2_and_list_them(capsys):
    source = SearchingSource(results=LANTERN)

    code = run(source, "lantern", "archivst")

    assert code == 2
    assert source.novel_requests == [] and source.chapter_requests == []
    assert capsys.readouterr() == (
        (
            'Fake has no title "lantern archivst". Results for "lantern":\n'
            "  1  The Lantern Archivist     Mira Okonkwo-Vale   Chapter 412\n"
            f"     {ARCHIVIST_URL}\n"
            "  2  Lantern of the Archive    Tomas Reyes         Chapter 95\n"
            f"     {ARCHIVE_URL}\n"
        ),
        "Give the address of the novel.\n",
    )


def test_a_list_with_no_terminal_cuts_and_wraps_nothing(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "30")
    title = "The Lantern Archivist of the Long Night " * 3
    source = SearchingSource(
        results={"lantern": (a_hit(title.strip(), ARCHIVIST_URL + "/" + "x" * 60),)}
    )

    assert run(source, "lantern") == 2

    assert capsys.readouterr().out.splitlines()[1:] == [
        f"  1  {title.strip()}    Mira Okonkwo-Vale   Chapter 12",
        f"     {ARCHIVIST_URL}/{'x' * 60}",
    ]


def test_a_library_novel_comes_first_with_a_mark(capsys, home):
    stored_novel(home)
    gears = a_hit("Old Gears", NOVEL_URL, authors=(), latest="")
    source = SearchingSource(
        results={"dust": (a_hit("Dust", "https://fake.test/dust"), gears)}
    )

    assert run(source, "dust", "brass") == 2

    assert capsys.readouterr().out.splitlines() == [
        'Fake has no title "dust brass". Results for "dust":',
        "  1  Old Gears (in your library)",
        f"     {NOVEL_URL}",
        f"  2  {'Dust':<27}    Mira Okonkwo-Vale   Chapter 12",
        "     https://fake.test/dust",
    ]


def test_the_rows_are_cut_to_the_width_of_the_terminal(
    tmp_path, capsys, monkeypatch, type_answers
):
    monkeypatch.setenv("COLUMNS", "41")
    source = SearchingSource(results=LANTERN)
    type_answers("1")

    assert run(source, "lantern", "-c", "1", "-o", str(tmp_path)) == 0

    assert capsys.readouterr().out.splitlines()[1:3] == [
        "  1  The Lant\u2026    Mira Okon\u2026   Chapter 4\u2026",
        "  2  Lantern \u2026    Tomas Rey\u2026   Chapter 95",
    ]


def test_a_wide_character_is_cut_by_its_cell_width(
    tmp_path, capsys, monkeypatch, type_answers
):
    monkeypatch.setenv("COLUMNS", "31")
    wide = a_hit("\u591c\u706f" * 10, ARCHIVIST_URL, authors=(), latest="")
    source = SearchingSource(results={"lantern": (wide, ARCHIVE)})
    type_answers("1")

    assert run(source, "lantern", "-c", "1", "-o", str(tmp_path)) == 0

    lines = capsys.readouterr().out.splitlines()[1:3]
    assert lines == [
        "  1  Lante\u2026    Tomas\u2026   Chapte\u2026",
        "  2  \u591c\u706f \u2026",
    ]


@pytest.mark.parametrize(
    ("columns", "hit", "row"),
    [
        (
            "29",
            a_hit("Lamp", authors=("Mira",), latest="Chapter\x07\x1b\u202e"),
            "  1  Lamp    Mira   Chapter\ufffd\u2026",
        ),
        ("15", ARCHIVIST, "  1  \u2026    \u2026   \u2026"),
        (
            "18",
            a_hit("\u591c\u706f\u591c\u706f", authors=(), latest=""),
            "  1  \u591c\u706f \u2026",
        ),
    ],
)
def test_a_row_is_cut_by_the_cell_width_of_its_printable_text(
    tmp_path, capsys, monkeypatch, type_answers, columns, hit, row
):
    monkeypatch.setenv("COLUMNS", columns)
    source = SearchingSource(results={"zzzz": (hit,)})
    type_answers("1")

    assert run(source, "zzzz", "-c", "1", "-o", str(tmp_path)) == 0

    assert capsys.readouterr().out.splitlines()[1] == row


SHELF = (
    a_hit(
        "The Lantern Archivist",
        ARCHIVIST_URL,
        latest="Chapter 120: Shelf 120 of the Archive",
    ),
    a_hit(
        "Lantern of the Archive",
        ARCHIVE_URL,
        authors=("Tomas Reyes",),
        latest="Chapter 95: The Sealed Stacks",
    ),
    a_hit(
        "Dust and Brass",
        "https://fake.test/dust",
        authors=("Wendell Ashgrove",),
        latest="Chapter 12: Brass",
    ),
)
BRASS_FIRST = (
    a_hit(
        "Brass",
        "https://fake.test/brass",
        authors=("Wendell Ashgrove",),
        latest="Chapter 12: Brass",
    ),
    a_hit(
        "A Very Long Title Of A Lantern That Has No End At All",
        ARCHIVE_URL,
        authors=("Tomas Reyes",),
        latest="Chapter 95",
    ),
)


def store_hits(home: Path, hits: tuple[Hit, ...], stored: set[str]) -> None:
    for hit in hits:
        if hit.url in stored:
            stored_novel(home, a_novel(title=hit.title, url=hit.url))


def rows_on_a_terminal(capsys, monkeypatch, hits, columns) -> list[str]:
    monkeypatch.setenv("COLUMNS", str(columns))
    monkeypatch.setattr("sys.stdin", EndedTerminal(end=EOFError()))
    source = SearchingSource(results={"lantern": hits})

    assert run(source, "lantern") == 1

    return capsys.readouterr().out.splitlines()[1 : 1 + len(hits)]


@pytest.mark.parametrize(
    ("columns", "rows"),
    [
        (
            100,
            [
                (
                    "  1  The Lantern Archivist (in your library)    Mira Okonkwo-Vale"
                    "   Chapter 120: Shelf 120 of the A…"
                ),
                (
                    "  2  Lantern of the Archive                     Tomas Reyes"
                    "         Chapter 95: The Sealed Stacks"
                ),
                (
                    "  3  Dust and Brass                             Wendell Ashgrove"
                    "    Chapter 12: Brass"
                ),
            ],
        ),
        (
            80,
            [
                (
                    "  1  The Lantern Arc… (in your library)    Mira Okonkwo-Vale"
                    "   Chapter 120: She…"
                ),
                (
                    "  2  Lantern of the Archive                Tomas Reyes"
                    "         Chapter 95: The …"
                ),
                (
                    "  3  Dust and Brass                        Wendell Ashgrove"
                    "    Chapter 12: Brass"
                ),
            ],
        ),
        (
            60,
            [
                "  1  The Lante… (in your library)    Mira Okon…   Chapter 1…",
                "  2  Lantern of the Archive          Tomas Rey…   Chapter 9…",
                "  3  Dust and Brass                  Wendell A…   Chapter 1…",
            ],
        ),
        (
            33,
            [
                "  1  … (in your library)    …   …",
                "  2  Lantern of the Arc…    …   …",
                "  3  Dust and Brass         …   …",
            ],
        ),
        (
            32,
            [
                "  1  … (in your library)    …  …",
                "  2  Lantern of the Arc…    …  …",
                "  3  Dust and Brass         …  …",
            ],
        ),
        (
            25,
            [
                "  1  … (in your library)…",
                "  2  Lantern of the Arc……",
                "  3  Dust and Brass     …",
            ],
        ),
    ],
)
def test_a_library_hit_keeps_its_whole_mark_when_its_row_is_cut(
    capsys, monkeypatch, home, columns, rows
):
    store_hits(home, SHELF, {ARCHIVIST_URL})

    assert rows_on_a_terminal(capsys, monkeypatch, SHELF, columns) == rows


@pytest.mark.parametrize(
    ("columns", "rows"),
    [
        (
            24,
            [
                "  1  … (in your library…",
                "  2  Lantern of the Arc…",
                "  3  Dust and Brass    …",
            ],
        ),
    ],
)
def test_a_row_that_does_not_fit_with_one_cell_for_each_value_loses_its_end(
    capsys, monkeypatch, home, columns, rows
):
    store_hits(home, SHELF, {ARCHIVIST_URL})

    assert rows_on_a_terminal(capsys, monkeypatch, SHELF, columns) == rows


@pytest.mark.parametrize(
    ("columns", "rows"),
    [
        (
            100,
            [
                (
                    "  1  Brass (in your library)                                  "
                    "Wendell Ashgrove   Chapter 12: Brass"
                ),
                (
                    "  2  A Very Long Title Of A Lantern That Has No End At All    "
                    "Tomas Reyes        Chapter 95"
                ),
            ],
        ),
        (
            80,
            [
                (
                    "  1  Brass (in your library)                Wendell Ashgrove"
                    "   Chapter 12: Brass"
                ),
                (
                    "  2  A Very Long Title Of A Lantern Tha…    Tomas Reyes"
                    "        Chapter 95"
                ),
            ],
        ),
        (
            60,
            [
                "  1  Brass (in your library)         Wendell A…   Chapter 1…",
                "  2  A Very Long Title Of A Lant…    Tomas Rey…   Chapter 95",
            ],
        ),
    ],
)
def test_a_hit_that_is_not_in_the_library_uses_the_cells_under_the_mark(
    capsys, monkeypatch, home, columns, rows
):
    store_hits(home, BRASS_FIRST, {"https://fake.test/brass"})

    assert rows_on_a_terminal(capsys, monkeypatch, BRASS_FIRST, columns) == rows


@pytest.mark.parametrize(
    ("columns", "rows"),
    [
        (
            100,
            [
                (
                    "  1  The Lantern Archivist (in your library)     Mira Okonkwo-Vale"
                    "   Chapter 120: Shelf 120 of the …"
                ),
                (
                    "  2  Lantern of the Archive (in your library)    Tomas Reyes"
                    "         Chapter 95: The Sealed Stacks"
                ),
                (
                    "  3  Dust and Brass (in your library)            Wendell Ashgrove"
                    "    Chapter 12: Brass"
                ),
            ],
        ),
        (
            80,
            [
                (
                    "  1  The Lantern Arc… (in your library)    Mira Okonkwo-Vale"
                    "   Chapter 120: She…"
                ),
                (
                    "  2  Lantern of the … (in your library)    Tomas Reyes"
                    "         Chapter 95: The …"
                ),
                (
                    "  3  Dust and Brass (in your library)      Wendell Ashgrove"
                    "    Chapter 12: Brass"
                ),
            ],
        ),
        (
            60,
            [
                "  1  The Lante… (in your library)    Mira Okon…   Chapter 1…",
                "  2  Lantern o… (in your library)    Tomas Rey…   Chapter 9…",
                "  3  Dust and … (in your library)    Wendell A…   Chapter 1…",
            ],
        ),
    ],
)
def test_each_hit_of_the_library_keeps_its_whole_mark(
    capsys, monkeypatch, home, columns, rows
):
    store_hits(home, SHELF, {hit.url for hit in SHELF})

    assert rows_on_a_terminal(capsys, monkeypatch, SHELF, columns) == rows


WIDE_OTHER = (
    a_hit("Oil", "https://fake.test/oil", authors=("Mira",), latest="Chapter 1"),
    a_hit("夜灯" * 12, ARCHIVE_URL, authors=("Tomas",), latest="Chapter 2"),
)


@pytest.mark.parametrize(
    ("hits", "stored"),
    [
        (SHELF, {ARCHIVIST_URL}),
        (BRASS_FIRST, {"https://fake.test/brass"}),
        (WIDE_OTHER, {"https://fake.test/oil"}),
    ],
)
def test_no_row_is_wider_than_the_terminal(capsys, monkeypatch, home, hits, stored):
    store_hits(home, hits, stored)
    too_wide = []
    for columns in range(1, 201):
        shown = rows_on_a_terminal(capsys, monkeypatch, hits, columns)
        too_wide += [(columns, row) for row in shown if cell_len(row) > columns]

    assert too_wide == []


def test_a_wide_library_title_is_cut_inside_and_keeps_its_whole_mark(
    capsys, monkeypatch, home
):
    hits = (
        a_hit("夜灯" * 5, ARCHIVIST_URL, authors=("Mira",), latest="Chapter 4"),
        a_hit("Oil", ARCHIVE_URL, authors=("Tomas",), latest="Chapter 9"),
    )

    store_hits(home, hits, {ARCHIVIST_URL})

    assert rows_on_a_terminal(capsys, monkeypatch, hits, 51) == [
        "  1  夜灯夜 … (in your library)    Mira    Chapter…",
        f"  2  {'Oil':<26}    Tomas   Chapter…",
    ]


def test_a_wide_value_in_each_column_is_measured_by_its_cells(capsys, monkeypatch):
    hits = (
        a_hit("夜灯", ARCHIVE_URL, authors=("Mira",), latest="Chapter 1"),
        a_hit(
            "Oil",
            ARCHIVIST_URL,
            authors=("夜灯夜灯",),
            latest="第一章" * 2,
        ),
    )

    assert rows_on_a_terminal(capsys, monkeypatch, hits, 200) == [
        "  1  Oil     夜灯夜灯   第一章第一章",
        "  2  夜灯    Mira       Chapter 1",
    ]


def test_a_control_in_a_hit_the_text_or_the_query_reaches_the_screen_as_a_replacement(
    capsys,
):
    controls = "\x07\x1b\u202e"
    shown = "\ufffd" * 3
    hit = a_hit(
        "Lamp" + controls,
        ARCHIVIST_URL + controls,
        authors=("Mira" + controls, "Vale" + controls),
        latest="Chapter" + controls,
    )
    other = a_hit("Oil", ARCHIVE_URL)
    source = SearchingSource(results={"lamp" + controls: (hit, other)})

    assert run(source, "zz" + controls, "lamp" + controls) == 2

    assert capsys.readouterr().out.splitlines() == [
        f'Fake has no title "zz{shown} lamp{shown}". Results for "lamp{shown}":',
        f"  1  Lamp{shown}    Mira{shown}, Vale{shown}    Chapter{shown}",
        f"     {ARCHIVIST_URL}{shown}",
        "  2  Oil        Mira Okonkwo-Vale   Chapter 12",
        f"     {ARCHIVE_URL}",
    ]


@pytest.mark.parametrize(
    ("others", "argv", "subject"),
    [
        (False, [], "Fake has no novel"),
        (True, [], "No site has a novel"),
        (True, ["--source", "fake"], "Fake has no novel"),
    ],
)
def test_no_hit_returns_1_with_the_text_to_examine_the_spelling(
    capsys, others, argv, subject
):
    source = SearchingSource()
    extra = (OtherSearchingSource(),) if others else ()

    code = run(source, "zzzz", "qqqq", *argv, others=extra)

    assert code == 1
    assert source.queries == ["zzzz qqqq", "zzzz", "qqqq"]
    assert capsys.readouterr() == (
        "",
        (
            f'{subject} that matches "zzzz qqqq". Examine the spelling,'
            " or paste the address of the novel from your browser.\n"
        ),
    )


def test_a_library_novel_whose_page_does_not_exist_gives_its_text_only(capsys, home):
    stored_novel(home)
    source = SearchingSource(novel_error=NotFoundError(NOVEL_URL, "HTTP 404"))

    assert run(source, "dust", "and", "brass") == 1

    assert source.queries == []
    assert capsys.readouterr().err == f"The page {NOVEL_URL} does not exist.\n"


def test_an_exact_hit_whose_page_does_not_exist_gives_its_text_only(capsys):
    source = SearchingSource(
        results={"brass dust": (a_hit("Brass Dust"),)},
        novel_error=NotFoundError(NOVEL_URL, "HTTP 404"),
    )

    assert run(source, "brass", "dust") == 1

    assert capsys.readouterr().err == f"The page {NOVEL_URL} does not exist.\n"


def test_the_search_shows_a_status_line_that_does_not_stay(tmp_path, monkeypatch):
    terminal = one_terminal(monkeypatch, 200)

    class DrawnSource(SearchingSource):
        def search(self, query: str) -> tuple[Hit, ...]:
            wait_until_shown(terminal, 'Searching for "brass dust"')
            return super().search(query)

    source = DrawnSource(results={"brass dust": (a_hit("Brass Dust"),)}, count=1)

    code = run(source, "brass", "dust", "-o", str(tmp_path), "--delay", "0")

    assert code == 0
    assert "Searching" not in final_screen(terminal.getvalue())


class FetchedSearchSource(SearchingSource):
    def __init__(self, fetcher: Fetcher, address: str) -> None:
        super().__init__()
        self._fetcher = fetcher
        self._address = address

    def search(self, query: str) -> tuple[Hit, ...]:
        self._fetcher.text(self._address)
        return super().search(query)


def test_a_wait_that_the_site_asks_for_during_the_search_is_shown(
    serve, capsys, monkeypatch
):
    sleeps: list[float] = []
    monkeypatch.setattr(
        "lightnovel_get.cli.Fetcher", functools.partial(Fetcher, sleep=sleeps.append)
    )
    server = serve(
        Reply(status=429, headers={"Retry-After": "1"}),
        Reply(body=b"<p>No result.</p>"),
    )

    code = main(
        ["zzzz", "--delay", "0"],
        make_sources=lambda fetcher: (
            FetchedSearchSource(fetcher, server.url + "/search"),
        ),
    )

    assert code == 1
    assert server.paths == ["/robots.txt", "/search", "/search"]
    assert sleeps == [1.0]
    assert capsys.readouterr().out == "127.0.0.1 asks for a wait of 1 second.\n"


def test_a_misspelled_name_on_the_local_site_sends_three_queries_and_returns_2(
    capsys,
):
    server = fixture_site.build(["--chapters", "3"]).start()
    try:
        assert server.url.startswith("http://127.0.0.1:")
        code = main(
            ["lantern", "archivst", "--delay", "0"],
            make_sources=lambda fetcher: (
                NovelfullSource(fetcher, base_url=server.url),
            ),
        )
    finally:
        server.close()

    assert code == 2
    assert server.paths == [
        "/robots.txt",
        "/search?keyword=lantern+archivst",
        "/search?keyword=archivst",
        "/search?keyword=lantern",
    ]
    assert capsys.readouterr().err == "Give the address of the novel.\n"


ONE_FLAG = "give only one of --update, --list and --forget"
FORGET_WORDS = (
    "--forget needs the title of a novel, or its number in the table of --list"
)


def get(novel: str | None, **fields) -> GetCommand:
    return GetCommand(
        novel,
        fields.get("chapters"),
        fields.get("output"),
        fields.get("source"),
        fields.get("delay", 1.0),
    )


@pytest.fixture
def nothing_outside(monkeypatch):
    def refuse(*args, **options):
        raise AssertionError("the command made a fetch client or read a terminal")

    monkeypatch.setattr("lightnovel_get.cli.Fetcher", refuse)
    monkeypatch.setattr("lightnovel_get.cli.Store.open", refuse)
    monkeypatch.setattr("sys.stdin.isatty", refuse)


@pytest.mark.parametrize(
    ("argv", "command"),
    [
        (["--update"], UpdateCommand(1.0)),
        (["--update", "--delay", "0"], UpdateCommand(0.0)),
        (["--delay", "2.5", "--update"], UpdateCommand(2.5)),
        (["update"], get("update")),
        (["update", "of", "the", "heavens"], get("update of the heavens")),
        (["--list"], LibraryCommand()),
        (["library"], get("library")),
        (["library", "of", "dust"], get("library of dust")),
        (["list"], get("list")),
        (["get"], get("get")),
        (["get", "update"], get("get update")),
        (["forget", "dust", "and", "brass"], get("forget dust and brass")),
        (["--forget", "dust", "and", "brass"], ForgetCommand("dust and brass")),
        (["dust", "and", "brass", "--forget"], ForgetCommand("dust and brass")),
        (["dust", "--forget", "and", "brass"], ForgetCommand("dust and brass")),
        (["--forget", "dust  and", "brass"], ForgetCommand("dust  and brass")),
        (["--forget", "2"], ForgetCommand("2")),
        (["--forget", " dust "], ForgetCommand(" dust ")),
        (["--forg", "dust"], ForgetCommand("dust")),
        (["--", "--update"], get("--update")),
        (["--forget", "--", "--list"], ForgetCommand("--list")),
        ([], get(None)),
        (
            ["dust", "-c", "1-3", "-o", "out", "--source", "fake", "--delay", "2"],
            get(
                "dust",
                chapters=ChapterSelection.parse("1-3"),
                output=Path("out"),
                source="fake",
                delay=2.0,
            ),
        ),
    ],
)
def test_parse_command(nothing_outside, argv, command):
    assert parse_command(argv) == command


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--update", "--list"], ONE_FLAG),
        (["--update", "--forget", "dust"], ONE_FLAG),
        (["--list", "--forget", "dust"], ONE_FLAG),
        (["--forget", "dust", "--update", "--list"], ONE_FLAG),
        (["--update", "dust"], "--update takes no novel name"),
        (["dust", "--update"], "--update takes no novel name"),
        (["dust", "--update", "brass"], "--update takes no novel name"),
        (["--list", "dust"], "--list takes no novel name"),
        (["dust", "--list"], "--list takes no novel name"),
        (["dust", "--list", "brass"], "--list takes no novel name"),
        (["--forget"], FORGET_WORDS),
        (["--forget", "--delay", "0"], FORGET_WORDS),
        (["--update", "-c", "1-3"], "--update does not take -c"),
        (["--update", "--chapters", "1-3"], "--update does not take -c"),
        (["--update", "-c", "nonsense"], "--update does not take -c"),
        (["--update", "-o", "out"], "--update does not take -o"),
        (["--update", "--output", "out"], "--update does not take -o"),
        (["--update", "--source", "fake"], "--update does not take --source"),
        (["--list", "-c", "1"], "--list does not take -c"),
        (["--list", "--chapters", "1"], "--list does not take -c"),
        (["--list", "-o", "out"], "--list does not take -o"),
        (["--list", "--output", "out"], "--list does not take -o"),
        (["--list", "--source", "fake"], "--list does not take --source"),
        (["--list", "--delay", "0"], "--list does not take --delay"),
        (["--list", "--delay", "1.0"], "--list does not take --delay"),
        (["--forget", "dust", "-c", "1"], "--forget does not take -c"),
        (["--forget", "dust", "--chapters", "1"], "--forget does not take -c"),
        (["--forget", "dust", "-o", "out"], "--forget does not take -o"),
        (["--forget", "dust", "--output", "out"], "--forget does not take -o"),
        (["--forget", "dust", "--source", "fake"], "--forget does not take --source"),
        (["--forget", "dust", "--delay", "1"], "--forget does not take --delay"),
        (["--update", "--list", "dust", "-c", "1"], ONE_FLAG),
        (["--update", "dust", "-c", "1"], "--update takes no novel name"),
        (["--list", "--delay", "1", "-c", "1"], "--list does not take -c"),
        (["--list", "-o", "out", "-c", "1"], "--list does not take -c"),
        (["--update", "--source", "fake", "-o", "out"], "--update does not take -o"),
        (
            ["--forget", "x", "--delay", "1", "--source", "y"],
            "--forget does not take --source",
        ),
        (
            ["dust", "-c", "5-2"],
            "--chapters: '5-2' is not valid. The start is after the end.",
        ),
    ],
)
def test_parse_command_refuses_a_line_that_a_flag_does_not_take(
    nothing_outside, argv, message
):
    with pytest.raises(UsageError) as refused:
        parse_command(argv)

    assert str(refused.value) == message


def no_sources(fetcher):
    raise AssertionError("the command called make_sources")


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--update", "--list"], ONE_FLAG),
        (["--update", "dust"], "--update takes no novel name"),
        (["--forget"], FORGET_WORDS),
        (["--list", "--output", "out"], "--list does not take -o"),
        (["--update", "-c", "1-3"], "--update does not take -c"),
    ],
)
def test_a_line_that_a_flag_does_not_take_is_a_usage_error_before_the_library(
    tmp_path, capsys, argv, message
):
    home = tmp_path / "library"

    code = main(argv, make_sources=no_sources, home=home)

    assert code == 2
    assert not home.exists()
    assert capsys.readouterr() == (
        "",
        f"{USAGE_LINE}lightnovel-get: error: {message}\n",
    )


def test_an_error_of_the_parser_comes_before_an_error_of_a_flag(tmp_path, capsys):
    home = tmp_path / "library"

    with pytest.raises(SystemExit) as stopped:
        main(["--update", "--list", "--delay", "x"], make_sources=no_sources, home=home)

    assert stopped.value.code == 2
    assert not home.exists()
    assert capsys.readouterr() == (
        "",
        f"{USAGE_LINE}lightnovel-get: error: argument --delay: 'x' is not a number\n",
    )


def test_the_help_gives_each_flag_and_the_default_of_the_chapters(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "300")

    with pytest.raises(SystemExit) as stopped:
        main(["--help"], make_sources=no_sources, home=Path("unused"))

    assert stopped.value.code == 0
    lines = [" ".join(line.split()) for line in capsys.readouterr().out.splitlines()]
    assert "--update download the new chapters of each novel in the library" in lines
    assert "--list show the novels in the library" in lines
    assert (
        "--forget remove a novel from the library, by its title or by its number in"
        " the table of --list"
    ) in lines
    assert (
        "-c, --chapters SPEC the chapters to download: all, or a list such as 1-50,"
        " 60, 100-, -20 (default: the selection that the library remembers for the"
        " novel, else the answer to a question when the input is a terminal and no"
        " chapter of the novel is stored, else all)"
    ) in lines


AMBER = "https://north.test/amber-gate"
BRASS = "https://north.test/brass-tide"
CINDER = "https://south.test/cinder-row"
SHELF_TITLES = {AMBER: "Amber Gate", BRASS: "Brass Tide", CINDER: "Cinder Row"}


class Shelf:
    """The novels of one invented site. It records each address that it gets."""

    name = "fake"

    def __init__(self) -> None:
        self.counts = {AMBER: 3, BRASS: 2, CINDER: 4}
        self.covers: dict[str, str] = {}
        self.paged: set[str] = set()
        self.failures: dict[str, BaseException] = {}
        self.on_novel: dict[str, Callable[[], None]] = {}
        self.requests: list[str] = []

    def matches(self, url: str) -> bool:
        return url in self.counts

    def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
        self.requests.append(url)
        if url in self.on_novel:
            self.on_novel[url]()
        if url in self.failures:
            raise self.failures[url]
        novel = a_novel(
            title=SHELF_TITLES[url], url=url, cover_url=self.covers.get(url)
        )
        refs = [
            ChapterRef(f"{url}#{n}", f"{url}/{n}", f"Gear {n}")
            for n in range(1, self.counts[url] + 1)
        ]
        if url not in self.paged:
            return novel, Listed(tuple(refs))
        count = (len(refs) - 1) // 2 + 1

        def read_page(page: int) -> tuple[ChapterRef, ...]:
            address = f"{url}?page={page}"
            self.requests.append(address)
            if address in self.failures:
                raise self.failures[address]
            return tuple(refs[(page - 1) * 2 : page * 2])

        return novel, Paged(
            2, count, tuple(refs[:2]), tuple(refs[(count - 1) * 2 :]), read_page
        )

    def chapter(self, ref: ChapterRef) -> str:
        self.requests.append(ref.url)
        if ref.url in self.failures:
            raise self.failures[ref.url]
        return f"<p>The clock struck {ref.title}.</p>"

    def clean(self, raw: str, url: str) -> str:
        return raw


def on_shelf(home: Path, shelf: Shelf, *argv: str) -> int:
    return main(list(argv), make_sources=lambda fetcher: (shelf,), home=home)


@pytest.fixture
def books(tmp_path) -> Path:
    return tmp_path / "user" / "Books"


@pytest.fixture
def shelf(home, books, capsys) -> Shelf:
    shelf = Shelf()
    for url in (AMBER, BRASS, CINDER):
        assert on_shelf(home, shelf, url, "-o", str(books)) == 0
    shelf.requests.clear()
    capsys.readouterr()
    return shelf


def update_lines(capsys) -> tuple[list[str], list[str]]:
    output = capsys.readouterr()
    return masked(output.out).splitlines(), output.err.splitlines()


CHECKING = "Checking 3 novels in your library..."
AMBER_SAME = "Amber Gate: no new chapters. The book did not change."
BRASS_SAME = "Brass Tide: no new chapters. The book did not change."
CINDER_SAME = "Cinder Row: no new chapters. The book did not change."


def test_update_prints_the_first_line_of_each_novel_before_its_other_lines(
    home, shelf, capsys
):
    shelf.counts[AMBER] = 5
    shelf.counts[CINDER] = 5

    code = on_shelf(home, shelf, "--update")

    assert code == 0
    assert update_lines(capsys) == (
        [
            CHECKING,
            "Amber Gate: 2 new chapters (4-5).",
            "Chapters BAR 5/5 T T Gear 5",
            "Saved ~/Books/Amber Gate.epub (5 of 5 chapters, SIZE)",
            BRASS_SAME,
            "Cinder Row: 1 new chapter (5).",
            "Chapters BAR 5/5 T T Gear 5",
            "Saved ~/Books/Cinder Row.epub (5 of 5 chapters, SIZE)",
        ],
        [],
    )
    assert shelf.requests == [
        AMBER,
        f"{AMBER}/4",
        f"{AMBER}/5",
        BRASS,
        CINDER,
        f"{CINDER}/5",
    ]


def test_update_counts_one_novel_with_the_word_novel(home, books, capsys):
    shelf = Shelf()
    on_shelf(home, shelf, AMBER, "-o", str(books))
    capsys.readouterr()

    assert on_shelf(home, shelf, "--update") == 0

    assert update_lines(capsys) == (
        ["Checking 1 novel in your library...", AMBER_SAME],
        [],
    )


def forget_brass(home: Path) -> None:
    store = Store.open(home)
    try:
        store.forget(store.novel_at(BRASS).id)
    finally:
        store.close()


@pytest.mark.parametrize(
    ("case", "out", "err", "code"),
    [
        (
            "no book",
            (
                "Brass Tide: no book to update. To make one, type:"
                " lightnovel-get https://north.test/brass-tide"
            ),
            None,
            0,
        ),
        (
            "a file that the tool did not write",
            None,
            (
                "Brass Tide: ~/Books/Brass Tide.epub exists and this tool did not write it"
                " for this novel. The book was not updated."
            ),
            1,
        ),
        (
            "an error of its page",
            None,
            (
                "Brass Tide: The request for https://north.test/brass-tide failed:"
                " HTTP 500 (after 4 attempts)."
            ),
            1,
        ),
        (
            "no source",
            None,
            (
                "Brass Tide: No source supports https://north.test/brass-tide."
                " Sources: fake."
            ),
            1,
        ),
        ("gone before its turn", "Brass Tide: not in your library now.", None, 0),
        ("gone during its page", "Brass Tide: not in your library now.", None, 0),
    ],
)
def test_update_gives_one_line_for_a_novel_that_it_does_not_download(
    home, books, shelf, capsys, case, out, err, code
):
    if case == "no book":
        forget_brass(home)
        on_shelf(home, shelf, BRASS, "-c", "1-2", "-o", str(books / "part"))
        capsys.readouterr()
        shelf.requests.clear()
    elif case == "a file that the tool did not write":
        (books / "Brass Tide.epub").write_bytes(b"a file of the owner")
    elif case == "an error of its page":
        shelf.failures[BRASS] = FetchError(BRASS, "HTTP 500 (after 4 attempts)")
    elif case == "no source":
        del shelf.counts[BRASS]
    elif case == "gone before its turn":
        shelf.on_novel[AMBER] = lambda: forget_brass(home)
    else:
        shelf.on_novel[BRASS] = lambda: forget_brass(home)

    assert on_shelf(home, shelf, "--update") == code

    assert f"{BRASS}/1" not in shelf.requests
    assert shelf.requests[0] == AMBER
    lines = [line for line in (AMBER_SAME, out, CINDER_SAME) if line]
    if case == "no book":
        lines = [AMBER_SAME, CINDER_SAME, out]
    assert update_lines(capsys) == ([CHECKING, *lines], [err] if err else [])


def test_update_sends_no_request_to_a_host_after_its_bot_check_and_names_it(
    home, shelf, capsys
):
    shelf.failures[AMBER] = BotCheckError(AMBER, "bot check")

    assert on_shelf(home, shelf, "--update") == 1

    assert shelf.requests == [AMBER, CINDER]
    assert update_lines(capsys) == (
        [CHECKING, CINDER_SAME],
        [
            (
                "Amber Gate: north.test returned a bot check."
                " This tool does not go around bot checks. Try again later."
            ),
            (
                "Brass Tide: not checked."
                " The tool sends no more requests to north.test in this run."
            ),
        ],
    )


NOT_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root reads each folder")
UNREADABLE = [
    pytest.param("a folder with mode 000", marks=NOT_ROOT),
    "a long file name",
    "a null character",
]


@contextmanager
def unreadable_book(books: Path, kind: str) -> Iterator[tuple[Path, str]]:
    books.mkdir(parents=True, exist_ok=True)
    if kind == "a long file name":
        name = f"{'a' * 300}.epub"
        yield books / name, f"~/Books/{name} cannot be read: File name too long."
    elif kind == "a null character":
        yield (
            books / "Amber\x00Gate.epub",
            f"~/Books/Amber{chr(0xFFFD)}Gate.epub cannot be read: the path is not valid.",
        )
    else:
        locked = books / "locked"
        locked.mkdir()
        (locked / "Amber Gate.epub").write_bytes(b"a book")
        locked.chmod(0o000)
        try:
            yield (
                locked / "Amber Gate.epub",
                "~/Books/locked/Amber Gate.epub cannot be read: Permission denied.",
            )
        finally:
            locked.chmod(0o755)


def remember_book(home: Path, url: str, path: Path) -> None:
    store = Store.open(home)
    try:
        store.set_book(store.novel_at(url).id, path, ChapterSelection.parse("all"))
    finally:
        store.close()


@pytest.mark.parametrize("kind", UNREADABLE)
def test_update_names_a_book_path_that_cannot_be_read_and_continues(
    home, books, capsys, kind
):
    shelf = Shelf()
    for url in (AMBER, BRASS):
        on_shelf(home, shelf, url, "-o", str(books))
    shelf.requests.clear()
    capsys.readouterr()

    with unreadable_book(books, kind) as (path, text):
        remember_book(home, AMBER, path)
        code = on_shelf(home, shelf, "--update")

    assert code == 1
    assert shelf.requests == [BRASS]
    assert update_lines(capsys) == (
        ["Checking 2 novels in your library...", BRASS_SAME],
        [f"Amber Gate: {text} The book was not updated."],
    )


@NOT_ROOT
def test_update_names_a_link_to_a_book_path_that_cannot_be_read_and_continues(
    home, books, capsys
):
    shelf = Shelf()
    for url in (AMBER, BRASS):
        on_shelf(home, shelf, url, "-o", str(books))
    shelf.requests.clear()
    capsys.readouterr()

    with unreadable_book(books, "a folder with mode 000") as (target, _):
        link = books / "Amber Gate link.epub"
        link.symlink_to(target)
        remember_book(home, AMBER, link)
        code = on_shelf(home, shelf, "--update")

    assert code == 1
    assert shelf.requests == [BRASS]
    assert update_lines(capsys) == (
        ["Checking 2 novels in your library...", BRASS_SAME],
        [
            (
                "Amber Gate: ~/Books/Amber Gate link.epub cannot be read:"
                " Permission denied. The book was not updated."
            )
        ],
    )


def test_update_stops_the_host_name_of_a_novel_whose_request_went_to_a_second_one(
    home, shelf, capsys
):
    shelf.failures[AMBER] = BotCheckError("https://south.test/check", "bot check")

    assert on_shelf(home, shelf, "--update") == 1

    assert shelf.requests == [AMBER]
    assert update_lines(capsys) == (
        [CHECKING],
        [
            (
                "Amber Gate: south.test returned a bot check."
                " This tool does not go around bot checks. Try again later."
            ),
            (
                "Brass Tide: not checked."
                " The tool sends no more requests to north.test in this run."
            ),
            (
                "Cinder Row: not checked."
                " The tool sends no more requests to south.test in this run."
            ),
        ],
    )


def test_a_stop_before_the_first_line_of_a_novel_is_its_first_line(home, books, capsys):
    shelf = Shelf()
    shelf.paged.add(AMBER)
    for url in (AMBER, BRASS):
        on_shelf(home, shelf, url, "-o", str(books))
    shelf.counts[AMBER] = 7
    shelf.failures[f"{AMBER}?page=2"] = FetchError(f"{AMBER}?page=2", "HTTP 503")
    capsys.readouterr()

    assert on_shelf(home, shelf, "--update") == 1

    assert update_lines(capsys) == (
        [
            "Checking 2 novels in your library...",
            "Saved ~/Books/Amber Gate.epub (3 of 3 chapters, SIZE)",
            BRASS_SAME,
        ],
        [
            (
                "Amber Gate: The request for https://north.test/amber-gate?page=2"
                " failed: HTTP 503."
            )
        ],
    )


def test_a_stop_after_the_first_line_gives_the_lines_of_a_run_with_a_name(
    home, shelf, capsys
):
    shelf.counts[AMBER] = 5
    shelf.failures[f"{AMBER}/5"] = FetchError(
        f"{AMBER}/5", "HTTP 503 (after 4 attempts)"
    )

    assert on_shelf(home, shelf, "--update") == 1

    assert shelf.requests[-2:] == [BRASS, CINDER]
    assert update_lines(capsys) == (
        [
            CHECKING,
            "Amber Gate: 2 new chapters (4-5).",
            "Chapters BAR 4/5 T T Gear 4",
            "Saved ~/Books/Amber Gate.epub (4 of 5 chapters, SIZE)",
            BRASS_SAME,
            CINDER_SAME,
        ],
        [
            (
                "Chapter 5 stopped the run. The request for https://north.test/amber-gate/5"
                " failed: HTTP 503 (after 4 attempts)."
            ),
            "To get the other 1 chapter, type the same command again.",
        ],
    )


def test_ctrl_c_in_a_chapter_ends_the_update_with_130(home, shelf, capsys):
    shelf.counts[AMBER] = 5
    shelf.failures[f"{AMBER}/5"] = KeyboardInterrupt()

    assert on_shelf(home, shelf, "--update") == 130

    assert shelf.requests == [AMBER, f"{AMBER}/4", f"{AMBER}/5"]
    assert update_lines(capsys) == (
        [
            CHECKING,
            "Amber Gate: 2 new chapters (4-5).",
            "Chapters BAR 4/5 T T Gear 4",
            "Saved ~/Books/Amber Gate.epub (4 of 5 chapters, SIZE)",
        ],
        [
            "Stopped. 4 of 5 chapters are stored on this computer.",
            "To get the other 1 chapter, type the same command again.",
        ],
    )


def test_ctrl_c_before_the_first_line_of_a_novel_gives_stopped_and_130(
    home, shelf, capsys
):
    shelf.failures[BRASS] = KeyboardInterrupt()

    assert on_shelf(home, shelf, "--update") == 130

    assert shelf.requests == [AMBER, BRASS]
    assert update_lines(capsys) == ([CHECKING, AMBER_SAME], ["Stopped."])


def test_update_says_no_new_chapters_before_the_saved_line_of_a_book_it_wrote(
    home, books, shelf, capsys
):
    (books / "Amber Gate.epub").unlink()

    assert on_shelf(home, shelf, "--update") == 0

    assert update_lines(capsys) == (
        [
            CHECKING,
            "Amber Gate: no new chapters.",
            "Saved ~/Books/Amber Gate.epub (3 of 3 chapters, SIZE)",
            BRASS_SAME,
            CINDER_SAME,
        ],
        [],
    )


def test_update_asks_no_question_in_a_terminal(
    home, books, shelf, capsys, type_answers
):
    (books / "Brass Tide.epub").write_bytes(b"a file of the owner")
    type_answers("y")

    assert on_shelf(home, shelf, "--update") == 1

    assert sys.stdin.read() == "y\n"
    assert (books / "Brass Tide.epub").read_bytes() == b"a file of the owner"
    assert "[y/N]" not in capsys.readouterr().out


def test_a_warning_before_the_first_line_of_a_novel_comes_after_it(
    home, shelf, serve, monkeypatch
):
    terminal = one_terminal(monkeypatch, 200)
    server = serve(Reply(status=404))
    shelf.covers[AMBER] = f"{server.url}/covers/amber.png"

    assert on_shelf(home, shelf, "--update", "--delay", "0") == 0

    assert final_screen(terminal.getvalue()).splitlines() == [
        CHECKING,
        AMBER_SAME,
        (
            "Warning: the book will have no cover. The page"
            f" {server.url}/covers/amber.png does not exist."
        ),
        BRASS_SAME,
        CINDER_SAME,
    ]


def test_update_shows_a_status_line_for_the_novel_that_it_examines(
    home, shelf, monkeypatch
):
    terminal = one_terminal(monkeypatch, 200)
    shelf.on_novel[BRASS] = lambda: wait_until_shown(terminal, "Checking Brass Tide")

    assert on_shelf(home, shelf, "--update") == 0

    assert "Checking Brass Tide" not in final_screen(terminal.getvalue())


def test_update_with_an_empty_library_returns_0(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("lightnovel_get.cli.Fetcher", no_sources)

    code = main(["--update"], make_sources=no_sources, home=tmp_path / "library")

    assert code == 0
    assert capsys.readouterr() == (
        "Your library is empty. To download a novel, type: lightnovel-get NAME\n",
        "",
    )


def test_update_on_the_local_site_gets_the_new_chapters_of_two_novels(tmp_path, capsys):
    home, books = tmp_path / "library", tmp_path / "user" / "Books"
    first = fixture_site.build(["--chapters", "3"]).start()
    port = first.url.rsplit(":", 1)[1]
    try:
        for slug in ("the-lantern-archivist", "dust-and-brass"):
            assert (
                main(
                    [f"{first.url}/{slug}.html", "-o", str(books), "--delay", "0"],
                    make_sources=lambda fetcher: (
                        NovelfullSource(fetcher, base_url=first.url),
                    ),
                    home=home,
                )
                == 0
            )
    finally:
        first.close()
    capsys.readouterr()
    server = fixture_site.build(["--chapters", "5", "--port", port]).start()
    try:
        code = main(
            ["--update", "--delay", "0"],
            make_sources=lambda fetcher: (
                NovelfullSource(fetcher, base_url=server.url),
            ),
            home=home,
        )
    finally:
        server.close()

    assert code == 0
    output = capsys.readouterr()
    assert masked(output.out).splitlines() == [
        "Checking 2 novels in your library...",
        "The Lantern Archivist: 2 new chapters (4-5).",
        "Chapters BAR 5/5 T T Chapter 5: Shelf 5 of the Archive",
        "Saved ~/Books/The Lantern Archivist.epub (5 of 5 chapters, SIZE)",
        "Dust and Brass: no new chapters. The book did not change.",
    ]
    assert output.err == ""
    assert server.paths == [
        "/robots.txt",
        "/the-lantern-archivist.html",
        "/the-lantern-archivist/chapter-4.html",
        "/the-lantern-archivist/chapter-5.html",
        "/dust-and-brass.html",
    ]


def shelve(
    home: Path,
    title: str,
    url: str,
    source: str,
    states: tuple[State, ...] = (),
    book: Path | None = None,
    total: int | None = None,
) -> None:
    store = Store.open(home)
    try:
        record = store.save_novel(
            a_novel(title=title, url=url, source=source), total or len(states), NOW
        )
        refs = {
            n: ChapterRef(
                f"{url}#{n}",
                f"{url}/{n}",
                f"Gear {n}",
                Access.LOCKED if state is State.LOCKED else Access.FREE,
            )
            for n, state in enumerate(states, 1)
        }
        store.sync_toc(record.id, refs, complete=True)
        for n, state in enumerate(states, 1):
            if state is State.DONE:
                store.save_body(record.id, refs[n].key, "<p>x</p>", NOW)
            elif state is State.FAILED:
                store.save_failure(record.id, refs[n].key, "no text")
        if book is not None:
            store.set_book(record.id, book, ChapterSelection.parse("all"))
    finally:
        store.close()


DONE, FAILED, LOCKED, PENDING = State.DONE, State.FAILED, State.LOCKED, State.PENDING


@pytest.fixture
def shelved(home, books, tmp_path) -> Path:
    shelve(home, "Amber Gate", AMBER, "fake", (DONE,) * 3, books / "Amber Gate.epub")
    shelve(
        home,
        "The Lantern Archivist",
        CINDER,
        "other",
        (DONE, DONE, FAILED, LOCKED, LOCKED, PENDING),
    )
    shelve(
        home,
        "Cinder Row",
        "https://south.test/cinder-row-2",
        "fake",
        total=40,
        book=tmp_path / "elsewhere" / "Cinder Row.epub",
    )
    return tmp_path / "elsewhere" / "Cinder Row.epub"


def test_library_prints_the_table_and_sends_no_request(
    home, shelved, capsys, monkeypatch
):
    monkeypatch.setattr("lightnovel_get.cli.Fetcher", no_sources)

    code = main(["--list"], make_sources=no_sources, home=home)

    assert code == 0
    assert capsys.readouterr() == (
        (
            "  #  Title                   Source   Stored   Locked  Book\n"
            "  1  Amber Gate              fake     3/3      0       ~/Books/Amber Gate.epub\n"
            "  2  The Lantern Archivist   other    2/6      2       -\n"
            f"  3  Cinder Row              fake     0/40     0       {shelved}\n"
        ),
        "",
    )


def test_the_table_cuts_nothing_in_a_narrow_terminal(home, monkeypatch):
    terminal = one_terminal(monkeypatch, 30)
    title = "The Archivist of the Long Lantern Hall at the End of the Road"
    shelve(home, title, AMBER, "fake", (DONE,))

    assert main(["--list"], make_sources=no_sources, home=home) == 0

    assert terminal.getvalue() == (
        "  #  Title" + " " * (len(title) - 2) + "Source   Stored   Locked  Book\n"
        f"  1  {title}   fake     1/1      0       -\n"
    )


def test_each_value_of_the_table_is_printable_and_measured_by_its_cells(home, capsys):
    shelve(home, "Amber" + ESC + "[2KGate", AMBER, "fake" + BEL, (DONE,))
    shelve(home, "灯の書の長い物語", BRASS, "fake", (DONE,) * 10)

    assert main(["--list"], make_sources=no_sources, home=home) == 0

    assert capsys.readouterr().out == (
        "  #  Title              Source   Stored   Locked  Book\n"
        f"  1  Amber{REPLACEMENT}[2KGate      fake{REPLACEMENT}    1/1      0       -\n"
        "  2  灯の書の長い物語   fake     10/10    0       -\n"
    )


def test_list_with_an_empty_library_returns_0(tmp_path, capsys):
    code = main(["--list"], make_sources=no_sources, home=tmp_path / "library")

    assert code == 0
    assert capsys.readouterr() == (
        "Your library is empty. To download a novel, type: lightnovel-get NAME\n",
        "",
    )


@pytest.mark.parametrize(
    ("states", "total", "table"),
    [
        (
            (DONE,) * 10 + (PENDING,) * 60,
            120,
            (
                "  #  Title        Source   Stored   Locked  Book\n"
                "  1  Amber Gate   fake     10/120   0       -\n"
            ),
        ),
        (
            (DONE,) * 120,
            118,
            (
                "  #  Title        Source   Stored    Locked  Book\n"
                "  1  Amber Gate   fake     120/120   0       -\n"
            ),
        ),
    ],
    ids=["fewer chapter rows than the count", "more chapter rows than the count"],
)
def test_the_second_number_of_stored_is_the_larger_chapter_count(
    home, capsys, states, total, table
):
    shelve(home, "Amber Gate", AMBER, "fake", states, total=total)

    assert main(["--list"], make_sources=no_sources, home=home) == 0

    assert capsys.readouterr() == (table, "")


def test_the_second_number_of_stored_counts_the_chapter_rows_that_are_not_stored(
    home, capsys
):
    shelve(home, "Amber Gate", AMBER, "fake", (DONE,) * 10 + (PENDING,) * 110, total=70)

    assert main(["--list"], make_sources=no_sources, home=home) == 0

    assert capsys.readouterr() == (
        (
            "  #  Title        Source   Stored   Locked  Book\n"
            "  1  Amber Gate   fake     10/120   0       -\n"
        ),
        "",
    )


def forget_in_a_terminal(home: Path, monkeypatch, *argv: str, answers=("y",)) -> int:
    monkeypatch.setattr("lightnovel_get.cli.Fetcher", no_sources)
    monkeypatch.setattr("sys.stdin", Terminal("".join(a + "\n" for a in answers)))
    return main(["--forget", *argv], make_sources=no_sources, home=home)


def library_of(home: Path) -> list[str]:
    store = Store.open(home)
    try:
        return [record.novel.title for record in store.novels()]
    finally:
        store.close()


def test_forget_asks_in_a_terminal_and_keeps_the_book_file(
    home, books, shelved, capsys, monkeypatch
):
    books.mkdir(parents=True)
    book = books / "Amber Gate.epub"
    book.write_bytes(b"the book of the owner")

    code = forget_in_a_terminal(home, monkeypatch, "the", "amber", "gate!")

    assert code == 0
    assert capsys.readouterr() == (
        (
            'Remove "Amber Gate" and its 3 stored chapters from the library?\n'
            "The book ~/Books/Amber Gate.epub stays. [y/N]: "
            'Removed "Amber Gate" from the library.\n'
        ),
        "",
    )
    assert book.read_bytes() == b"the book of the owner"
    assert library_of(home) == ["The Lantern Archivist", "Cinder Row"]


def test_forget_with_no_match_prints_the_list_hint_and_returns_2(
    home, shelved, capsys, monkeypatch
):
    code = forget_in_a_terminal(home, monkeypatch, "me", "not")

    assert code == 2
    assert capsys.readouterr() == (
        "",
        (
            'No novel "me not" is in your library. To see the novels of your library,'
            " type: lightnovel-get --list\n"
        ),
    )
    assert library_of(home) == ["Amber Gate", "The Lantern Archivist", "Cinder Row"]


def test_forget_by_the_number_of_the_library_table(home, shelved, capsys, monkeypatch):
    code = forget_in_a_terminal(home, monkeypatch, "2")

    assert code == 0
    assert capsys.readouterr().out == (
        'Remove "The Lantern Archivist" and its 2 stored chapters from the library?'
        ' [y/N]: Removed "The Lantern Archivist" from the library.\n'
    )
    assert library_of(home) == ["Amber Gate", "Cinder Row"]


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("1", ["1", "Amber Gate", "0", "9"]),
        ("2", ["2", "Amber Gate", "0", "9"]),
        ("0", ["2", "1", "Amber Gate", "9"]),
        ("9", ["2", "1", "Amber Gate", "0"]),
    ],
)
def test_a_number_in_the_table_is_a_row_and_each_other_text_is_a_title(
    home, capsys, monkeypatch, text, left
):
    for n, title in enumerate(["2", "1", "Amber Gate", "0", "9"]):
        shelve(home, title, f"https://north.test/{n}", "fake")

    code = forget_in_a_terminal(home, monkeypatch, text)

    assert code == 0
    assert library_of(home) == left


@pytest.mark.parametrize("text", ["brassy", "!!!", "the", "amber"])
def test_a_remembered_text_or_a_part_of_a_title_matches_no_novel(
    home, shelved, capsys, monkeypatch, text
):
    store = Store.open(home)
    store.remember(store.novels()[0].id, "brassy")
    store.close()
    shelve(home, "?!", BRASS, "fake")

    assert forget_in_a_terminal(home, monkeypatch, text) == 2

    assert capsys.readouterr().err == (
        f'No novel "{text}" is in your library. To see the novels of your library,'
        " type: lightnovel-get --list\n"
    )
    assert len(library_of(home)) == 4


def test_two_novels_with_the_title_need_the_number(home, capsys, monkeypatch):
    shelve(home, "Amber Gate", AMBER, "fake")
    shelve(home, "Amber Gate", CINDER, "other")

    assert forget_in_a_terminal(home, monkeypatch, "amber", "gate") == 2

    assert capsys.readouterr() == (
        "",
        (
            "2 novels in your library have this title."
            " Give the number of the novel from: lightnovel-get --list\n"
        ),
    )
    assert library_of(home) == ["Amber Gate", "Amber Gate"]


def two_shelved(home: Path) -> None:
    shelve(home, "Amber Gate", AMBER, "fake", (DONE,))
    shelve(home, "Brass Tide", BRASS, "fake")


@pytest.mark.parametrize(
    "text", ["01", "0" * 5000 + "1"], ids=["01", "5000 zeros and 1"]
)
def test_zeros_before_a_number_of_the_table_do_not_change_its_row(
    home, capsys, monkeypatch, text
):
    two_shelved(home)

    assert forget_in_a_terminal(home, monkeypatch, text, answers=("n",)) == 1

    assert capsys.readouterr() == (
        (
            'Remove "Amber Gate" and its 1 stored chapter from the library? [y/N]: '
            "Nothing was removed.\n"
        ),
        "",
    )


@pytest.mark.parametrize(
    "text",
    ["9" * 5000, "２", "+1", "1.0", "0", "00"],
    ids=["5000 nines", "full-width 2", "+1", "1.0", "0", "00"],
)
def test_a_text_that_is_not_a_number_of_the_table_is_a_title(
    home, capsys, monkeypatch, text
):
    two_shelved(home)

    assert forget_in_a_terminal(home, monkeypatch, text) == 2

    assert capsys.readouterr() == (
        "",
        (
            f'No novel "{text}" is in your library. To see the novels of your library,'
            " type: lightnovel-get --list\n"
        ),
    )
    assert library_of(home) == ["Amber Gate", "Brass Tide"]


@pytest.mark.parametrize(
    ("text", "line"),
    [
        (
            " 1",
            (
                'No novel " 1" is in your library. To see the novels of your library,'
                " type: lightnovel-get --list\n"
            ),
        ),
        (
            "1 ",
            (
                'No novel "1 " is in your library. To see the novels of your library,'
                " type: lightnovel-get --list\n"
            ),
        ),
    ],
    ids=["a space before 1", "a space after 1"],
)
def test_a_space_before_or_after_a_number_of_the_table_makes_the_text_a_title(
    home, capsys, monkeypatch, text, line
):
    two_shelved(home)

    assert forget_in_a_terminal(home, monkeypatch, text) == 2

    assert capsys.readouterr() == ("", line)
    assert library_of(home) == ["Amber Gate", "Brass Tide"]


@pytest.mark.parametrize(
    ("states", "book", "question"),
    [
        (
            (DONE,),
            "a file",
            (
                'Remove "Amber Gate" and its 1 stored chapter from the library?\n'
                "The book ~/Books/Amber Gate.epub stays. [y/N]: "
            ),
        ),
        (
            (PENDING, LOCKED),
            "a file",
            (
                'Remove "Amber Gate" from the library?\n'
                "The book ~/Books/Amber Gate.epub stays. [y/N]: "
            ),
        ),
        (
            (DONE, DONE),
            "no file",
            'Remove "Amber Gate" and its 2 stored chapters from the library? [y/N]: ',
        ),
        (
            (DONE, DONE),
            "no book",
            'Remove "Amber Gate" and its 2 stored chapters from the library? [y/N]: ',
        ),
    ],
)
def test_the_question_of_forget(
    home, books, capsys, monkeypatch, states, book, question
):
    path = books / "Amber Gate.epub"
    shelve(
        home, "Amber Gate", AMBER, "fake", states, None if book == "no book" else path
    )
    if book == "a file":
        books.mkdir(parents=True)
        path.write_bytes(b"x")

    assert forget_in_a_terminal(home, monkeypatch, "1", answers=("n",)) == 1

    assert capsys.readouterr() == (f"{question}Nothing was removed.\n", "")
    assert library_of(home) == ["Amber Gate"]


@pytest.mark.parametrize("kind", UNREADABLE)
def test_the_question_of_forget_has_no_book_line_for_a_path_that_cannot_be_read(
    home, books, capsys, monkeypatch, kind
):
    with unreadable_book(books, kind) as (path, _):
        shelve(home, "Amber Gate", AMBER, "fake", (DONE,), path)
        code = forget_in_a_terminal(home, monkeypatch, "1")

    assert code == 0
    assert capsys.readouterr() == (
        (
            'Remove "Amber Gate" and its 1 stored chapter from the library? [y/N]: '
            'Removed "Amber Gate" from the library.\n'
        ),
        "",
    )
    assert library_of(home) == []


def test_the_question_of_forget_names_the_book_at_a_link_to_a_file(
    home, books, capsys, monkeypatch
):
    books.mkdir(parents=True)
    (books / "Amber Gate.epub").write_bytes(b"x")
    link = books / "Amber Gate link.epub"
    link.symlink_to(books / "Amber Gate.epub")
    shelve(home, "Amber Gate", AMBER, "fake", (DONE,), link)

    assert forget_in_a_terminal(home, monkeypatch, "1", answers=("n",)) == 1

    assert capsys.readouterr() == (
        (
            'Remove "Amber Gate" and its 1 stored chapter from the library?\n'
            "The book ~/Books/Amber Gate link.epub stays. [y/N]: "
            "Nothing was removed.\n"
        ),
        "",
    )
    assert library_of(home) == ["Amber Gate"]


def test_the_question_of_forget_has_no_book_line_for_a_folder_at_the_book_path(
    home, books, capsys, monkeypatch
):
    path = books / "Amber Gate.epub"
    path.mkdir(parents=True)
    shelve(home, "Amber Gate", AMBER, "fake", (DONE,), path)

    assert forget_in_a_terminal(home, monkeypatch, "1", answers=("n",)) == 1

    assert capsys.readouterr() == (
        (
            'Remove "Amber Gate" and its 1 stored chapter from the library? [y/N]: '
            "Nothing was removed.\n"
        ),
        "",
    )


@pytest.mark.parametrize(
    ("answers", "code", "left"),
    [
        (["y"], 0, []),
        (["yes"], 0, []),
        (["Y"], 0, []),
        ([" YES "], 0, []),
        (["n"], 1, ["Amber Gate"]),
        (["no"], 1, ["Amber Gate"]),
        ([""], 1, ["Amber Gate"]),
        (["maybe", "y"], 0, []),
        (["yy", "nope", ""], 1, ["Amber Gate"]),
    ],
)
def test_each_answer_to_the_question_of_forget(
    home, capsys, monkeypatch, answers, code, left
):
    shelve(home, "Amber Gate", AMBER, "fake", (DONE,))

    assert forget_in_a_terminal(home, monkeypatch, "1", answers=answers) == code

    question = 'Remove "Amber Gate" and its 1 stored chapter from the library? [y/N]: '
    end = (
        'Removed "Amber Gate" from the library.\n'
        if code == 0
        else "Nothing was removed.\n"
    )
    assert capsys.readouterr().out == question * len(answers) + end
    assert library_of(home) == left


@pytest.mark.parametrize(
    ("end", "code", "text"),
    [
        (EOFError(), 1, "The input ended before an answer. Nothing was removed."),
        (KeyboardInterrupt(), 130, "Stopped. Nothing was removed."),
    ],
)
def test_the_end_of_the_input_at_the_question_of_forget_removes_nothing(
    home, capsys, monkeypatch, end, code, text
):
    shelve(home, "Amber Gate", AMBER, "fake", (DONE,))
    monkeypatch.setattr("sys.stdin", EndedTerminal(end=end))

    assert main(["--forget", "1"], make_sources=no_sources, home=home) == code

    assert capsys.readouterr().err == f"{text}\n"
    assert library_of(home) == ["Amber Gate"]


def test_forget_with_no_terminal_removes_nothing(home, shelved, capsys, monkeypatch):
    monkeypatch.setattr("lightnovel_get.cli.Fetcher", no_sources)

    code = main(["--forget", "amber", "gate"], make_sources=no_sources, home=home)

    assert code == 2
    assert capsys.readouterr() == (
        "",
        (
            "--forget asks a question before it removes a novel."
            " Type this command in a terminal.\n"
        ),
    )
    assert library_of(home) == ["Amber Gate", "The Lantern Archivist", "Cinder Row"]


@pytest.mark.parametrize(
    ("text", "line"),
    [
        (
            "me not",
            (
                'No novel "me not" is in your library. To see the novels of your library,'
                " type: lightnovel-get --list"
            ),
        ),
        (
            "amber gate",
            (
                "2 novels in your library have this title."
                " Give the number of the novel from: lightnovel-get --list"
            ),
        ),
    ],
    ids=["no match", "two matches"],
)
def test_forget_with_no_terminal_finds_the_novel_before_it_examines_the_input(
    home, capsys, text, line
):
    shelve(home, "Amber Gate", AMBER, "fake")
    shelve(home, "Amber Gate", CINDER, "other")

    code = main(["--forget", *text.split()], make_sources=no_sources, home=home)

    assert code == 2
    assert capsys.readouterr() == ("", f"{line}\n")
    assert library_of(home) == ["Amber Gate", "Amber Gate"]


def test_forget_does_not_make_the_library_file_smaller(home, capsys, monkeypatch):
    shelve(home, "Amber Gate", AMBER, "fake", (PENDING,) * 50)
    store = Store.open(home)
    try:
        novel_id = store.novel_at(AMBER).id
        for n in range(1, 51):
            text = random.Random(n).randbytes(4000).hex()
            store.save_body(novel_id, f"{AMBER}#{n}", text, NOW)
    finally:
        store.close()
    library = home / "library.sqlite3"
    before = library.stat().st_size

    assert forget_in_a_terminal(home, monkeypatch, "1") == 0

    assert library_of(home) == []
    assert library.stat().st_size >= before > 100_000


class Forgetting(Shelf):
    """A shelf that forgets Brass Tide when it gets one address."""

    def __init__(self, home: Path, address: str) -> None:
        super().__init__()
        self.home, self.address = home, address

    def chapter(self, ref: ChapterRef) -> str:
        if ref.url == self.address:
            forget_brass(self.home)
        return super().chapter(ref)

    def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
        novel, toc = super().novel(url)
        if not isinstance(toc, Paged) or url != BRASS:
            return novel, toc
        read_page = toc.read_page

        def forgetting(page: int) -> tuple[ChapterRef, ...]:
            refs = read_page(page)
            if f"{url}?page={page}" == self.address:
                forget_brass(self.home)
            return refs

        return novel, Paged(
            toc.page_size, toc.page_count, toc.first_page, toc.last_page, forgetting
        )


def test_update_names_a_novel_that_a_forget_command_removed_during_its_chapters(
    home, books, capsys
):
    shelf = Forgetting(home, f"{BRASS}/4")
    for url in (AMBER, BRASS):
        on_shelf(home, shelf, url, "-o", str(books))
    shelf.counts[BRASS] = 5
    capsys.readouterr()

    assert on_shelf(home, shelf, "--update") == 1

    assert update_lines(capsys) == (
        [
            "Checking 2 novels in your library...",
            AMBER_SAME,
            "Brass Tide: 3 new chapters (3-5).",
            "Chapters BAR 3/5 T T Gear 3",
        ],
        [
            (
                '"Brass Tide" is not in your library now.'
                " A --forget command removed it during this run."
            ),
            "Nothing was saved.",
        ],
    )
    assert library_of(home) == ["Amber Gate"]


def test_update_names_a_novel_that_a_forget_command_removed_before_its_first_line(
    home, books, capsys
):
    shelf = Forgetting(home, f"{BRASS}?page=2")
    shelf.paged.add(BRASS)
    for url in (BRASS, AMBER):
        on_shelf(home, shelf, url, "-o", str(books))
    shelf.counts[BRASS] = 5
    capsys.readouterr()

    assert on_shelf(home, shelf, "--update") == 1

    assert update_lines(capsys) == (
        ["Checking 2 novels in your library...", AMBER_SAME],
        [
            (
                'Brass Tide: "Brass Tide" is not in your library now.'
                " A --forget command removed it during this run."
            ),
        ],
    )
    assert library_of(home) == ["Amber Gate"]


def run_at(home: Path, source: FakeSource, *argv: str) -> int:
    return main(list(argv), make_sources=lambda fetcher: (source,), home=home)


def test_a_run_that_stores_chapters_of_an_open_selection_names_update_last(
    tmp_path, capsys, home
):
    code = run_at(home, FakeSource(count=3), NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    output = capsys.readouterr()
    assert masked(output.out).splitlines()[-2:] == [
        f"Saved {tmp_path}/Dust and Brass.epub (3 of 3 chapters, SIZE)",
        LATER,
    ]
    assert output.err == ""


@pytest.mark.parametrize(
    ("case", "argv", "source"),
    [
        ("a closed selection", ["-c", "1-2"], FakeSource(count=3)),
        (
            "a stop",
            [],
            FakeSource(
                count=3,
                failures={3: FetchError(f"{NOVEL_URL}/3", "HTTP 503")},
            ),
        ),
        (
            "a chapter with no text",
            [],
            FakeSource(
                count=3,
                failures={3: ParseError(f"{NOVEL_URL}/3", "no text")},
            ),
        ),
        ("no new chapter", ["again"], FakeSource(count=3)),
        ("a book written with no new chapter", ["moved"], FakeSource(count=3)),
    ],
)
def test_a_run_names_update_only_after_new_chapters_of_an_open_selection(
    tmp_path, capsys, home, case, argv, source
):
    if argv in (["again"], ["moved"]):
        run_at(home, FakeSource(count=3), NOVEL_URL, "-o", str(tmp_path))
        if argv == ["moved"]:
            (tmp_path / "Dust and Brass.epub").unlink()
        argv = []
    capsys.readouterr()

    run_at(home, source, NOVEL_URL, "-o", str(tmp_path), *argv)

    output = capsys.readouterr()
    assert "--update" not in output.out + output.err


def test_update_counts_a_chapter_that_had_no_text_as_a_new_chapter(home, books, capsys):
    shelf = Shelf()
    shelf.failures[f"{AMBER}/2"] = ParseError(f"{AMBER}/2", "no text")
    on_shelf(home, shelf, AMBER, "-o", str(books))
    del shelf.failures[f"{AMBER}/2"]
    shelf.counts[AMBER] = 4
    shelf.requests.clear()
    capsys.readouterr()

    assert on_shelf(home, shelf, "--update") == 0

    assert shelf.requests == [AMBER, f"{AMBER}/4", f"{AMBER}/2"]
    assert update_lines(capsys) == (
        [
            "Checking 1 novel in your library...",
            "Amber Gate: 2 new chapters (2, 4).",
            "Chapters BAR 4/4 T T Gear 2",
            "Saved ~/Books/Amber Gate.epub (4 of 4 chapters, SIZE)",
        ],
        [],
    )


def test_update_uses_the_book_that_the_library_has_when_the_turn_of_a_novel_comes(
    home, books, shelf, capsys
):
    moved = books / "moved" / "Brass Tide.epub"

    def move_brass() -> None:
        store = Store.open(home)
        try:
            store.set_book(
                store.novel_at(BRASS).id, moved, ChapterSelection.parse("all")
            )
        finally:
            store.close()

    shelf.on_novel[AMBER] = move_brass

    assert on_shelf(home, shelf, "--update") == 0

    assert update_lines(capsys) == (
        [
            CHECKING,
            AMBER_SAME,
            "Brass Tide: no new chapters.",
            "Saved ~/Books/moved/Brass Tide.epub (2 of 2 chapters, SIZE)",
            CINDER_SAME,
        ],
        [],
    )


def test_a_line_of_the_chapter_list_of_a_novel_comes_after_its_first_line(
    home, shelf, capsys
):
    shelf.counts[BRASS] = 1

    assert on_shelf(home, shelf, "--update") == 0

    assert update_lines(capsys) == (
        [
            CHECKING,
            AMBER_SAME,
            BRASS_SAME,
            "1 chapter is no longer on the site. The book keeps it.",
            CINDER_SAME,
        ],
        [],
    )


class LockedInsert(Shelf):
    """A shelf whose novel Amber Gate gets a locked chapter before its chapter 2."""

    def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
        novel, toc = super().novel(url)
        if url != AMBER or not isinstance(toc, Listed):
            return novel, toc
        locked = ChapterRef(f"{url}#new", f"{url}/new", "A Locked Gear", Access.LOCKED)
        return novel, Listed((toc.refs[0], locked, *toc.refs[1:]))


def test_the_line_of_an_added_chapter_comes_after_the_first_line_of_its_novel(
    home, books, capsys
):
    on_shelf(home, Shelf(), AMBER, "-o", str(books))
    capsys.readouterr()

    on_shelf(home, LockedInsert(), "--update")

    lines, _ = update_lines(capsys)
    first = [n for n, line in enumerate(lines) if line.startswith("Amber Gate: ")]
    added = [
        n
        for n, line in enumerate(lines)
        if line.startswith("The site added 1 chapter before chapter ")
    ]
    assert len(first) == 1 and len(added) == 1
    assert first[0] < added[0]


def test_ctrl_c_at_a_list_page_after_a_download_gives_stopped_and_130(
    home, shelf, capsys
):
    shelf.counts[AMBER] = 5
    shelf.paged.add(BRASS)
    shelf.counts[BRASS] = 5
    shelf.failures[f"{BRASS}?page=2"] = KeyboardInterrupt()

    assert on_shelf(home, shelf, "--update") == 130

    assert update_lines(capsys) == (
        [
            CHECKING,
            "Amber Gate: 2 new chapters (4-5).",
            "Chapters BAR 5/5 T T Gear 5",
            "Saved ~/Books/Amber Gate.epub (5 of 5 chapters, SIZE)",
            "Saved ~/Books/Brass Tide.epub (2 of 2 chapters, SIZE)",
        ],
        ["Stopped."],
    )


def checked(skip=None, stop=None) -> list[object]:
    record = NovelRecord(
        1,
        a_novel(title="Amber Gate", url="https://north.test/amber gate's"),
        3,
        None,
        None,
        None,
        None,
    )
    result = NovelResult("Amber Gate", 0, (), (), None, stop, skip=skip)
    return [Checking("Amber Gate"), NovelChecked(record, result)]


@pytest.mark.parametrize(
    ("events", "out", "err"),
    [
        (
            checked(NoBook()),
            (
                "Amber Gate: no book to update. To make one, type: lightnovel-get"
                " 'https://north.test/amber gate'\"'\"'s'\n"
            ),
            "",
        ),
        (
            checked(OpenFailed(CoverBlocked(BotCheckError(AMBER, "bot check")))),
            "",
            (
                "Amber Gate: The cover stopped the run. north.test returned a bot check."
                " This tool does not go around bot checks. Try again later.\n"
            ),
        ),
        (
            checked(OpenFailed(SelectionError("The start is after the end."))),
            "",
            "Amber Gate: The start is after the end.\n",
        ),
        (
            [
                *checked()[:1],
                Waiting(AMBER, 30, "Retry-After"),
                Warned("Warning: one."),
                *checked()[1:],
            ],
            "Amber Gate: no new chapters.\nnorth.test asks for a wait of 30 seconds.\n",
            "Warning: one.\n",
        ),
    ],
    ids=["no book", "cover", "selection", "held lines"],
)
def test_each_first_line_of_a_novel_in_update(events, out, err):
    consoles = [io.StringIO(), io.StringIO()]
    sink = ConsoleSink(
        *(Console(file=f, color_system=None, width=200) for f in consoles), 1.0
    )

    for event in events:
        sink(event)
    sink.close()

    assert [f.getvalue() for f in consoles] == [out, err]


@pytest.mark.parametrize(("argv", "delay"), [([], 1.0), (["--delay", "2.5"], 2.5)])
def test_update_gives_its_delay_to_the_fetch_client(
    home, shelf, monkeypatch, argv, delay
):
    delays = []

    def fetcher(**options):
        delays.append(options["delay"])
        return Fetcher(**{**options, "delay": 0})

    monkeypatch.setattr("lightnovel_get.cli.Fetcher", fetcher)

    assert on_shelf(home, shelf, "--update", *argv) == 0

    assert delays == [delay]
