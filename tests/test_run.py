from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest
from ebooklib import epub
from support import Reply

from lightnovel_get.epub import book_seqs
from lightnovel_get.fetch import (
    BotCheckError,
    Fetcher,
    FetchError,
    HostBusyError,
    LoginWallError,
    NotFoundError,
    RobotsError,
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
    Blocked,
    BookKept,
    BookSaved,
    ChapterFailed,
    ChapterStored,
    Checking,
    Context,
    CoverBlocked,
    Event,
    Failed,
    Gone,
    HostStopped,
    Interrupted,
    LayoutChanged,
    ListPage,
    NoBook,
    NotOwnFile,
    NovelChecked,
    NovelReady,
    NovelResult,
    OpenFailed,
    StoreFailed,
    Unreadable,
    UpdateStarted,
    Warned,
    download,
    exit_code,
    open_novel,
    update_all,
)
from lightnovel_get.sources import ParseError, SourceError
from lightnovel_get.store import Store, StoreError

NOVEL_URL = "https://fake.test/dust-and-brass"
ALL = ChapterSelection.parse("all")
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def key(number: int | str) -> str:
    return f"/dust-and-brass/{number}"


def ref(number: int | str, access: Access = Access.FREE) -> ChapterRef:
    return ChapterRef(key(number), NOVEL_URL + f"/{number}", f"Gear {number}", access)


@dataclass
class FakeSource:
    refs: list[ChapterRef]
    page_size: int | None = None
    failures: dict[str, BaseException] = field(default_factory=dict)
    refused: set[str] = field(default_factory=set)
    requests: list[str] = field(default_factory=list)
    pages: list[int] = field(default_factory=list)
    page_failure: BaseException | None = None
    title: str = "Dust and Brass"
    name: str = "fake"

    @classmethod
    def of(
        cls,
        count: int,
        *,
        page_size: int | None = None,
        failures: dict[str, BaseException] | None = None,
        title: str = "Dust and Brass",
    ) -> FakeSource:
        refs = [ref(n) for n in range(1, count + 1)]
        return cls(refs, page_size, failures or {}, title=title)

    def matches(self, url: str) -> bool:
        return url.startswith("https://fake.test/")

    def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
        novel = Novel(
            title=self.title,
            url=NOVEL_URL,
            authors=("Mira Okonkwo-Vale",),
            genres=("Fantasy",),
            status="Ongoing",
            description="A clockmaker repairs a town that forgot the hour.",
            cover_url=None,
            source=self.name,
        )
        if self.page_size is None:
            return novel, Listed(tuple(self.refs))
        size = self.page_size
        count = max(1, (len(self.refs) - 1) // size + 1)
        return novel, Paged(
            size,
            count,
            tuple(self.refs[:size]),
            tuple(self.refs[(count - 1) * size :]),
            self.read_page,
        )

    def read_page(self, page: int) -> tuple[ChapterRef, ...]:
        if self.page_failure is not None:
            raise self.page_failure
        self.pages.append(page)
        assert self.page_size is not None
        return tuple(self.refs[(page - 1) * self.page_size : page * self.page_size])

    def chapter(self, ref: ChapterRef) -> str:
        self.requests.append(ref.key.rsplit("/", 1)[1])
        if ref.key in self.failures:
            raise self.failures[ref.key]
        return f"<p>The clock struck {ref.title}.</p>"

    def clean(self, raw: str, url: str) -> str:
        if not raw or any(url.endswith(f"/{name}") for name in self.refused):
            raise ParseError(url, "the chapter has no text")
        return raw


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    opened = Store.open(tmp_path / "library")
    yield opened
    opened.close()


@dataclass
class Run:
    store: Store
    out: Path
    events: list[Event] = field(default_factory=list)

    def context(self, source: FakeSource) -> Context:
        return Context(
            store=self.store,
            fetcher=Fetcher(),
            sources=(source,),
            on_event=self.events.append,
            now=lambda: NOW,
        )

    def __call__(
        self,
        source: FakeSource,
        selection: ChapterSelection = ALL,
        path: Path | None = None,
        on_event: Callable[[Event], None] | None = None,
    ) -> NovelResult:
        self.events.clear()
        source.requests.clear()
        source.pages.clear()
        ctx = self.context(source)
        if on_event is not None:
            ctx = Context(ctx.store, ctx.fetcher, ctx.sources, on_event, ctx.now)
        opened = open_novel(source, NOVEL_URL, ctx)
        return download(opened, selection, path or self.book, ctx)

    @property
    def book(self) -> Path:
        return self.out / "Dust and Brass.epub"

    def of(self, kind: type) -> list:
        return [event for event in self.events if isinstance(event, kind)]


@pytest.fixture
def run(store: Store, tmp_path: Path) -> Run:
    return Run(store, tmp_path / "books")


def states(store: Store) -> dict[str, State]:
    (record,) = store.novels()
    return {row.key.rsplit("/", 1)[1]: row.state for row in store.chapters(record.id)}


def chapter_files(path: Path) -> list[str]:
    book = epub.read_epub(str(path))
    names = [book.get_item_with_id(item_id).get_name() for item_id, _ in book.spine]
    return [name for name in names if name.startswith("chapter-")]


def chapter_body(path: Path, seq: int) -> str:
    item = epub.read_epub(str(path)).get_item_with_href(f"chapter-{seq:05d}.xhtml")
    return item.get_body_content().decode()


def numbers(*values: int) -> list[str]:
    return [str(value) for value in values]


def test_a_second_run_fetches_only_the_missing_chapters(run, store):
    source = FakeSource.of(
        6, failures={key(4): FetchError(NOVEL_URL + "/4", "HTTP 503")}
    )
    first = run(source)
    source.failures.clear()

    second = run(source)

    assert isinstance(first.stop, Failed)
    assert source.requests == numbers(4, 5, 6)
    assert second.stop is None and second.done == 6
    assert chapter_files(run.book) == [f"chapter-{n:05d}.xhtml" for n in range(1, 7)]


def test_a_network_failure_stops_and_keeps_the_stored_chapters(run, store):
    error = FetchError(NOVEL_URL + "/4", "HTTP 503 (after 4 attempts)")
    source = FakeSource.of(6, failures={key(4): error})

    result = run(source)

    assert result.stop == Failed(error, 4)
    assert source.requests == numbers(1, 2, 3, 4)
    assert states(store) == {
        "1": State.DONE,
        "2": State.DONE,
        "3": State.DONE,
        "4": State.PENDING,
        "5": State.PENDING,
        "6": State.PENDING,
    }
    assert result.done == 3 and result.failed == ()
    assert result.book is not None
    assert (result.book.chapter_count, result.book.total) == (3, 6)
    assert chapter_files(run.book) == [f"chapter-{n:05d}.xhtml" for n in (1, 2, 3)]
    assert exit_code([result]) == 1


@pytest.mark.parametrize(
    "failure",
    [
        "refused",
        NotFoundError(NOVEL_URL + "/3", "HTTP 404, the page does not exist"),
        ParseError(NOVEL_URL + "/3", "the chapter content was not found"),
    ],
)
def test_a_page_with_no_text_is_failed_and_the_run_continues(run, store, failure):
    source = FakeSource.of(5)
    if failure == "refused":
        source.refused.add("3")
    else:
        source.failures[key(3)] = failure

    result = run(source)

    assert result.stop is None
    assert source.requests == numbers(1, 2, 3, 4, 5)
    assert states(store)["3"] is State.FAILED
    assert [(event.position, event.title) for event in run.of(ChapterFailed)] == [
        (3, "Gear 3")
    ]
    ((position, reason),) = result.failed
    assert position == 3 and reason == run.of(ChapterFailed)[0].reason
    assert "/3" in reason
    assert chapter_files(run.book) == [f"chapter-{n:05d}.xhtml" for n in range(1, 6)]
    assert "not downloaded" in chapter_body(run.book, 3)
    assert exit_code([result]) == 1


def test_five_page_failures_in_a_row_stop_the_run(run, store):
    source = FakeSource.of(12)
    source.refused.update({"2", "3", "4", "5", "7", "8", "9", "10", "11"})

    result = run(source)

    assert result.stop == LayoutChanged(5)
    assert source.requests == numbers(1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)
    assert states(store)["12"] is State.PENDING
    assert exit_code([result]) == 1


def test_failed_chapters_are_tried_after_the_pending_ones_and_do_not_stop_the_run(
    run, store
):
    source = FakeSource.of(14)
    failing = {"2", "4", "6", "8", "10", "12"}
    source.refused.update(failing)
    run(source, ChapterSelection.parse("1-12"))
    assert source.requests == numbers(*range(1, 13))

    result = run(source)

    assert source.requests == numbers(13, 14, 2, 4, 6, 8, 10, 12)
    assert result.stop is None
    assert [position for position, _ in result.failed] == [2, 4, 6, 8, 10, 12]
    source.refused.clear()
    third = run(source)
    assert source.requests == numbers(2, 4, 6, 8, 10, 12)
    assert third.failed == () and exit_code([third]) == 0


def test_a_locked_chapter_is_never_requested(run, store):
    source = FakeSource.of(5)
    source.refs[1] = ref(2, Access.LOCKED)
    source.refs[3] = ref(4, Access.LOCKED)

    result = run(source)

    assert source.requests == numbers(1, 3, 5)
    assert result.locked_positions == (2, 4)
    assert result.stop is None and exit_code([result]) == 0
    (ready,) = run.of(NovelReady)
    assert (ready.total, ready.stored, ready.locked, ready.todo) == (5, 0, 2, 3)
    assert "locked" in chapter_body(run.book, 2)
    source.refs[1] = ref(2)
    again = run(source)
    assert source.requests == numbers(2)
    assert again.locked_positions == (4,)


def test_an_inserted_chapter_gets_its_place_and_old_file_names_stay(run, store):
    source = FakeSource.of(12, page_size=5)
    run(source)
    source.refs.insert(6, ref("new"))

    result = run(source)

    assert source.requests == ["new"]
    assert source.pages == [2]
    (ready,) = run.of(NovelReady)
    assert ready.diff.inserted == (7,)
    assert result.book is not None and result.book.changed
    assert chapter_files(run.book) == [
        f"chapter-{n:05d}.xhtml" for n in (1, 2, 3, 4, 5, 6, 13, 7, 8, 9, 10, 11, 12)
    ]
    (record,) = store.novels()
    assert record.total == 13


def test_new_chapters_at_the_end_cost_two_list_requests(run, store):
    source = FakeSource.of(12, page_size=5)
    run(source)
    assert source.pages == [2]
    source.refs += [ref(13), ref(14)]

    result = run(source)

    assert source.pages == []
    assert source.requests == numbers(13, 14)
    (ready,) = run.of(NovelReady)
    assert ready.diff.added == (13, 14) and ready.diff.inserted == ()
    assert result.done == 14


@pytest.mark.parametrize("kind", [BotCheckError, LoginWallError, RobotsError])
def test_a_blocked_error_stops_at_once(run, store, kind):
    error = kind(NOVEL_URL + "/3", "blocked")
    source = FakeSource.of(6, failures={key(3): error})

    result = run(source)

    assert result.stop == Blocked(error, 3)
    assert source.requests == numbers(1, 2, 3)
    assert states(store)["3"] is State.PENDING
    assert chapter_files(run.book) == ["chapter-00001.xhtml", "chapter-00002.xhtml"]
    assert exit_code([result]) == 1


def test_ctrl_c_keeps_the_stored_chapters_and_returns_interrupted(run, store):
    source = FakeSource.of(6, failures={key(3): KeyboardInterrupt()})

    result = run(source)

    assert result.stop == Interrupted()
    assert source.requests == numbers(1, 2, 3)
    assert states(store)["3"] is State.PENDING
    assert result.book is not None
    assert chapter_files(run.book) == ["chapter-00001.xhtml", "chapter-00002.xhtml"]
    assert exit_code([result]) == 130


def test_ctrl_c_between_two_chapters_keeps_the_chapter_before_it(run, store):
    source = FakeSource.of(6)

    def interrupt(event: Event) -> None:
        run.events.append(event)
        if isinstance(event, ChapterStored) and event.position == 2:
            raise KeyboardInterrupt

    result = run(source, on_event=interrupt)

    assert result.stop == Interrupted()
    assert source.requests == numbers(1, 2)
    assert [states(store)[n] for n in "123"] == [State.DONE, State.DONE, State.PENDING]
    assert chapter_files(run.book) == ["chapter-00001.xhtml", "chapter-00002.xhtml"]


def test_ctrl_c_in_a_write_of_the_store_keeps_no_part_of_that_chapter(
    run, store, monkeypatch
):
    source = FakeSource.of(6)
    save_body = Store.save_body

    def interrupted(self, novel_id, key_, raw, now):
        if key_ == key(3):
            raise KeyboardInterrupt
        save_body(self, novel_id, key_, raw, now)

    monkeypatch.setattr(Store, "save_body", interrupted)

    result = run(source)

    assert result.stop == Interrupted()
    assert [states(store)[n] for n in "123"] == [State.DONE, State.DONE, State.PENDING]
    assert chapter_files(run.book) == ["chapter-00001.xhtml", "chapter-00002.xhtml"]


def test_ctrl_c_in_the_write_of_the_book_keeps_the_old_book(run, store, monkeypatch):
    source = FakeSource.of(3)
    run(source, ChapterSelection.parse("1-2"))
    before = run.book.read_bytes()

    def interrupted(book, path):
        raise KeyboardInterrupt

    monkeypatch.setattr("lightnovel_get.run.write_epub", interrupted)
    result = run(source, ChapterSelection.parse("1-3"))

    assert source.requests == numbers(3)
    assert result.stop == Interrupted() and result.book is None
    assert run.book.read_bytes() == before
    assert exit_code([result]) == 130


def test_ctrl_c_in_a_list_read_stops_before_any_chapter(run, store):
    source = FakeSource.of(12, page_size=5)

    source.page_failure = KeyboardInterrupt()

    result = run(source)

    assert result.stop == Interrupted()
    assert source.requests == []
    assert result.book is None
    assert exit_code([result]) == 130


def test_the_book_is_not_written_again_when_nothing_changed(run, store, monkeypatch):
    source = FakeSource.of(4)
    first = run(source)
    assert first.book is not None and first.book.changed
    stamp = run.book.stat().st_mtime_ns
    writes: list[Path] = []
    monkeypatch.setattr("lightnovel_get.run.write_epub", lambda b, p: writes.append(p))

    second = run(source)

    assert source.requests == []
    assert writes == []
    assert second.book == BookSaved(run.book, 4, 4, run.book.stat().st_size, False)
    assert run.book.stat().st_mtime_ns == stamp


def test_a_deleted_book_file_is_written_again(run, store):
    source = FakeSource.of(4)
    run(source)
    run.book.unlink()

    result = run(source)

    assert source.requests == []
    assert result.book is not None and result.book.changed
    assert chapter_files(run.book) == [f"chapter-{n:05d}.xhtml" for n in range(1, 5)]


def test_a_book_with_a_new_chapter_is_written_again(run, store):
    source = FakeSource.of(4)
    run(source)
    source.refs.append(ref(5))

    result = run(source)

    assert result.book is not None and result.book.changed
    assert len(chapter_files(run.book)) == 5


def test_a_part_is_written_each_time(run, store):
    source = FakeSource.of(4)
    part = ChapterSelection.parse("1-2")
    run(source, part)

    result = run(source, part)

    assert result.book is not None and result.book.changed
    (record,) = store.novels()
    assert record.book_path is None and record.book_fingerprint is None


def test_a_stored_body_that_the_cleaner_refuses_gets_a_note_page(run, store):
    source = FakeSource.of(3)
    run(source)
    source.refused.add("2")
    second = run.out / "second.epub"

    result = run(source, path=second)

    assert source.requests == []
    assert result.stop is None and result.failed == ()
    assert result.book is not None and result.book.chapter_count == 3
    assert chapter_files(second) == [f"chapter-{n:05d}.xhtml" for n in (1, 2, 3)]
    assert "cannot read the stored text" in chapter_body(second, 2)
    assert "The clock struck Gear 1." in chapter_body(second, 1)


def test_a_stored_body_that_the_cleaner_refuses_keeps_a_file_that_has_its_text(
    run, store
):
    source = FakeSource.of(3)
    run(source)
    before = run.book.read_bytes()
    source.refused.add("2")

    result = run(source)

    assert source.requests == []
    assert result.stop is None and result.failed == ()
    assert result.book is None
    assert result.kept == BookKept(run.book, 3, 2)
    assert run.book.read_bytes() == before


class ShortPageSource(FakeSource):
    def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
        novel, _ = super().novel(url)
        return novel, Paged(5, 3, tuple(self.refs[:5]), (ref(9), ref(10)), self.short)

    def short(self, page: int) -> tuple[ChapterRef, ...]:
        self.pages.append(page)
        return (ref(6), ref(7), ref(8))


def test_the_total_of_a_full_read_is_the_size_of_its_result(run, store):
    source = ShortPageSource.of(10)

    result = run(source)

    (record,) = store.novels()
    assert record.total == 10
    (ready,) = run.of(NovelReady)
    assert ready.total == 10
    assert result.book is not None and result.book.total == 10


class MovedShortPageSource(ShortPageSource):
    def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
        novel, _ = super().novel(url)
        first = (ref(11), *self.refs[:4])
        return novel, Paged(5, 3, first, (ref(9), ref(10)), self.moved)

    def moved(self, page: int) -> tuple[ChapterRef, ...]:
        self.pages.append(page)
        return (ref(5), ref(6), ref(7), ref(8))


def test_the_total_of_a_full_read_after_a_moved_first_page_is_its_size(run, store):
    run(ShortPageSource.of(10))
    source = MovedShortPageSource.of(10)

    result = run(source)

    (record,) = store.novels()
    assert record.total == 11
    (ready,) = run.of(NovelReady)
    assert ready.total == 11
    assert source.pages == [2]
    assert source.requests == ["11"]
    assert result.book is not None and result.book.total == 11


def test_a_stored_chapter_at_a_new_place_on_a_read_page_makes_a_full_read(run, store):
    run(FakeSource.of(20, page_size=5), ChapterSelection.parse("6-7"))
    source = FakeSource.of(20, page_size=5)
    source.refs[7], source.refs[11] = source.refs[11], source.refs[7]

    result = run(source, ChapterSelection.parse("11-"))

    assert result.stop is None
    assert source.pages == [3, 2]
    assert source.requests == numbers(11, 8, 13, 14, 15, 16, 17, 18, 19, 20)


def test_chapters_are_fetched_in_list_order_after_an_insert(run, store):
    run(FakeSource.of(4), ChapterSelection.parse("1-2"))
    source = FakeSource.of(4)
    source.refs.insert(1, ref("a"))

    run(source)

    assert source.requests == ["a", "3", "4"]


def test_a_repeated_key_is_fetched_one_time_and_later_numbers_move_down(run, store):
    source = FakeSource.of(4)
    source.refs.insert(2, ref(2))

    result = run(source)

    assert source.requests == numbers(1, 2, 3, 4)
    assert result.done == 4
    (ready,) = run.of(NovelReady)
    assert ready.total == 4


def test_a_selection_past_the_end_of_the_list_is_cut(run, store):
    source = FakeSource.of(4)

    result = run(source, ChapterSelection.parse("3-9"))

    assert source.requests == numbers(3, 4)
    assert result.stop is None and exit_code([result]) == 0


def test_a_selection_with_no_chapter_in_the_list_raises_before_a_request(run, store):
    source = FakeSource.of(4)

    with pytest.raises(SelectionError):
        run(source, ChapterSelection.parse("9-"))

    assert source.requests == []


def test_a_list_page_failure_stops_before_any_chapter_and_keeps_the_stored_book(
    run, store
):
    source = FakeSource.of(12, page_size=5)
    run(source, ChapterSelection.parse("1-3"))
    error = ParseError(
        NOVEL_URL + "?page=2", "the list page has 51 chapters, more than 50"
    )

    source.page_failure = error
    result = run(source)

    assert result.stop == Failed(error)
    assert source.requests == []
    assert result.book is not None and result.book.chapter_count == 3


def test_a_blocked_list_page_stops_the_run(run, store):
    source = FakeSource.of(12, page_size=5)
    error = BotCheckError(NOVEL_URL + "?page=2", "HTTP 403, a bot check")

    source.page_failure = error
    result = run(source)

    assert result.stop == Blocked(error)
    assert source.requests == []


def test_each_list_page_read_is_an_event(run, store):
    source = FakeSource.of(22, page_size=5)

    run(source)

    assert run.of(ListPage) == [ListPage(1, 3), ListPage(2, 3), ListPage(3, 3)]
    assert source.pages == [2, 3, 4]


def test_each_stored_chapter_is_an_event_with_the_count(run, store):
    source = FakeSource.of(3)
    run(source, ChapterSelection.parse("1"))

    run(source)

    assert run.of(ChapterStored) == [
        ChapterStored(2, "Gear 2", 2, 3),
        ChapterStored(3, "Gear 3", 3, 3),
    ]
    (ready,) = run.of(NovelReady)
    assert (ready.title, ready.total, ready.stored, ready.todo) == (
        "Dust and Brass",
        3,
        1,
        2,
    )


def test_a_store_error_in_the_middle_stops_and_writes_the_book(run, store, monkeypatch):
    source = FakeSource.of(5)
    save_body = Store.save_body
    error = StoreError(Path("library.sqlite3"), "The library cannot be used.")

    def failing(self, novel_id, key_, raw, now):
        if key_ == key(3):
            raise error
        save_body(self, novel_id, key_, raw, now)

    monkeypatch.setattr(Store, "save_body", failing)

    result = run(source)

    assert result.stop == StoreFailed(error)
    assert source.requests == numbers(1, 2, 3)
    assert chapter_files(run.book) == ["chapter-00001.xhtml", "chapter-00002.xhtml"]
    assert exit_code([result]) == 1


def test_a_novel_that_a_second_process_forgets_stops_the_run(run, store, tmp_path):
    source = FakeSource.of(5)
    other = Store.open(tmp_path / "library")

    def forget(event: Event) -> None:
        run.events.append(event)
        if isinstance(event, ChapterStored) and event.position == 2:
            (record,) = other.novels()
            other.forget(record.id)

    try:
        result = run(source, on_event=forget)
    finally:
        other.close()

    assert isinstance(result.stop, StoreFailed)
    assert str(result.stop.error).startswith("The library has no ")
    assert result.stop.gone
    assert source.requests == numbers(1, 2, 3)
    assert result.book is None
    assert not run.book.exists()
    assert exit_code([result]) == 1


def test_a_stored_text_that_does_not_agree_with_its_sha256_gives_a_store_error_and_no_book(
    run, store, tmp_path
):
    import sqlite3

    source = FakeSource.of(3)
    run(source, ChapterSelection.parse("1-2"))
    book = run.book
    before = book.read_bytes()
    with sqlite3.connect(tmp_path / "library" / "library.sqlite3") as db:
        db.execute("UPDATE chapter SET sha256 = 'x' WHERE key = ?", (key(1),))
    db.close()

    result = run(source, ChapterSelection.parse("1-2"))

    assert isinstance(result.unwritten, StoreError)
    assert str(result.unwritten).endswith(
        "The text of chapter /dust-and-brass/1 does not agree with its sha256."
    )
    assert result.stop is None and result.book is None
    assert exit_code([result]) == 1
    assert book.read_bytes() == before


def test_a_new_path_of_the_remembered_book_leaves_the_old_file(run, store):
    source = FakeSource.of(2)
    run(source)
    new = run.out / "shelf" / "brass.epub"

    result = run(source, path=new)

    (record,) = store.novels()
    assert record.book_path == new
    assert run.book.exists() and new.exists()
    assert result.book is not None and result.book.changed
    (warned,) = run.of(Warned)
    assert warned.text == f"The book is now at {new}. The old file {run.book} stays."


def test_a_new_path_shows_the_home_folder_as_a_tilde(run, store, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    source = FakeSource.of(2)
    run(source)

    run(source, path=run.out / "brass.epub")

    (warned,) = run.of(Warned)
    assert warned.text == (
        "The book is now at ~/books/brass.epub. "
        "The old file ~/books/Dust and Brass.epub stays."
    )


def test_a_smaller_book_with_the_same_identifier_does_not_replace_a_larger_one(
    run, store, tmp_path
):
    source = FakeSource.of(4)
    run(source)
    before = run.book.read_bytes()
    second = Store.open(tmp_path / "second")
    other = Run(second, run.out)
    small = FakeSource.of(2)
    try:
        result = other(small)
    finally:
        second.close()

    assert result.book is None
    assert result.kept == BookKept(run.book, 4, 2)
    assert run.book.read_bytes() == before
    assert other.of(Warned) == []


def test_a_smaller_book_of_another_selection_replaces_a_larger_file(run, store):
    source = FakeSource.of(4)
    target = run.out / "brass.epub"
    run(source, ChapterSelection.parse("1-4"), path=target)

    result = run(source, ChapterSelection.parse("1-2"), path=target)

    assert result.book is not None and result.book.changed
    assert run.of(Warned) == []
    assert book_seqs(target) == {1, 2}


def test_a_book_with_the_same_number_of_chapters_replaces_the_file(
    run, store, tmp_path
):
    source = FakeSource.of(2)
    run(source)
    second = Store.open(tmp_path / "second")
    other = Run(second, run.out)
    try:
        result = other(FakeSource.of(2, title="Dust and Brass"))
    finally:
        second.close()

    assert result.book is not None and result.book.changed


def test_a_failed_chapter_has_no_note_in_an_equal_book_that_another_library_replaced(
    run, store, tmp_path
):
    failing = FakeSource.of(3)
    failing.refused.add("2")
    assert run(failing).noted == frozenset({2})
    second = Store.open(tmp_path / "second")
    try:
        replaced = Run(second, run.out)(FakeSource.of(3))
    finally:
        second.close()
    assert replaced.book is not None and replaced.book.changed
    before = run.book.read_bytes()

    result = run(failing)

    assert [position for position, _ in result.failed] == [2]
    assert result.noted == frozenset()
    assert result.book == BookSaved(run.book, 2, 3, len(before), changed=False)
    assert run.book.read_bytes() == before


def test_open_novel_saves_the_novel_and_gives_the_list(run, store):
    source = FakeSource.of(1)
    ctx = run.context(source)

    opened = open_novel(source, NOVEL_URL, ctx)

    assert opened.record.novel.title == "Dust and Brass"
    assert opened.toc == Listed(tuple(source.refs))
    assert store.cover(opened.record.id) is None


@pytest.mark.parametrize(
    ("stop", "failed", "code"),
    [
        (None, (), 0),
        (None, ((3, "x"),), 1),
        (Failed(FetchError("u", "r")), (), 1),
        (Blocked(BotCheckError("u", "r")), (), 1),
        (LayoutChanged(5), (), 1),
        (StoreFailed(StoreError(Path("l"), "r")), (), 1),
        (Interrupted(), (), 130),
        (Interrupted(), ((3, "x"),), 130),
    ],
)
def test_exit_code_of_each_result(stop, failed, code):
    result = NovelResult("Dust", 1, (2,), failed, None, stop)

    assert exit_code([result]) == code


@pytest.mark.parametrize(
    ("stop", "unwritten", "code"),
    [
        (None, OSError(28, "No space left on device"), 1),
        (None, StoreError(Path("l"), "r"), 1),
        (Interrupted(), OSError(28, "No space left on device"), 130),
        (Failed(FetchError("u", "r")), StoreError(Path("l"), "r"), 1),
    ],
)
def test_exit_code_of_a_book_that_was_not_written(stop, unwritten, code):
    result = NovelResult("Dust", 1, (), (), None, stop, unwritten=unwritten)

    assert exit_code([result]) == code


def test_exit_code_of_no_result_is_0():
    assert exit_code([]) == 0


def test_a_run_leaves_no_part_file(run, store):
    run(FakeSource.of(3))

    assert sorted(os.listdir(run.out)) == ["Dust and Brass.epub"]


NORTH_A = "https://north.test/amber-gate"
NORTH_B = "https://north.test/brass-tide"
SOUTH_C = "https://south.test/cinder-row"
TITLES = {NORTH_A: "Amber Gate", NORTH_B: "Brass Tide", SOUTH_C: "Cinder Row"}


@dataclass
class ShelfNovel:
    title: str
    count: int
    cover_url: str | None = None
    page_size: int | None = None


class Shelf:
    """A fake site with several novels. It records each address that it gets."""

    name = "fake"

    def __init__(self) -> None:
        self.novels: dict[str, ShelfNovel] = {}
        self.failures: dict[str, BaseException] = {}
        self.on_novel: dict[str, Callable[[], None]] = {}
        self.requests: list[str] = []

    def add(self, url: str, count: int, title: str = "", **options) -> None:
        self.novels[url] = ShelfNovel(title or TITLES[url], count, **options)

    def matches(self, url: str) -> bool:
        return url in self.novels

    def novel(self, url: str) -> tuple[Novel, Listed | Paged]:
        self.requests.append(url)
        if url in self.on_novel:
            self.on_novel[url]()
        if url in self.failures:
            raise self.failures[url]
        book = self.novels[url]
        novel = Novel(
            title=book.title,
            url=url,
            authors=("Mira Okonkwo-Vale",),
            genres=("Fantasy",),
            status="Ongoing",
            description="A clockmaker repairs a town that forgot the hour.",
            cover_url=book.cover_url,
            source=self.name,
        )
        refs = [
            ChapterRef(f"{url}#{n}", f"{url}/{n}", f"Gear {n}")
            for n in range(1, book.count + 1)
        ]
        size = book.page_size
        if size is None:
            return novel, Listed(tuple(refs))
        count = (len(refs) - 1) // size + 1

        def read_page(page: int) -> tuple[ChapterRef, ...]:
            self.requests.append(f"{url}?page={page}")
            if f"{url}?page={page}" in self.failures:
                raise self.failures[f"{url}?page={page}"]
            return tuple(refs[(page - 1) * size : page * size])

        first, last = tuple(refs[:size]), tuple(refs[(count - 1) * size :])
        return novel, Paged(size, count, first, last, read_page)

    def chapter(self, ref: ChapterRef) -> str:
        self.requests.append(ref.url)
        if ref.url in self.failures:
            raise self.failures[ref.url]
        return f"<p>The clock struck {ref.title}.</p>"

    def clean(self, raw: str, url: str) -> str:
        return raw


def shelf_context(
    store: Store, shelf: Shelf, events: list[Event], fetcher: Fetcher | None = None
) -> Context:
    return Context(store, fetcher or Fetcher(), (shelf,), events.append, lambda: NOW)


def keep(
    store: Store,
    shelf: Shelf,
    url: str,
    path: Path,
    selection: ChapterSelection = ALL,
) -> None:
    ctx = shelf_context(store, shelf, [])
    download(open_novel(shelf, url, ctx), selection, path, ctx)


def update(
    store: Store, shelf: Shelf, fetcher: Fetcher | None = None
) -> tuple[list[NovelResult], list[Event]]:
    shelf.requests.clear()
    events: list[Event] = []
    return update_all(shelf_context(store, shelf, events, fetcher)), events


def skipped(title: str, skip) -> NovelResult:
    return NovelResult(title, 0, (), (), None, None, skip=skip)


def checked(events: list[Event]) -> list[Event]:
    return [event for event in events if isinstance(event, UpdateStarted | Checking)]


@pytest.fixture
def library(store: Store, tmp_path: Path) -> tuple[Shelf, Path]:
    shelf = Shelf()
    shelf.add(SOUTH_C, 5)
    shelf.add(NORTH_A, 3)
    shelf.add(NORTH_B, 4)
    books = tmp_path / "books"
    keep(store, shelf, SOUTH_C, books / "c.epub")
    keep(store, shelf, NORTH_A, books / "a.epub")
    keep(store, shelf, NORTH_B, books / "b.epub", ChapterSelection.parse("2-"))
    return shelf, books


def test_update_all_runs_each_novel_with_its_remembered_book(store, library):
    shelf, books = library
    shelf.add(NORTH_A, 5)
    shelf.add(NORTH_B, 6)

    results, events = update(store, shelf)

    assert [result.title for result in results] == [
        "Cinder Row",
        "Amber Gate",
        "Brass Tide",
    ]
    assert shelf.requests == [
        SOUTH_C,
        NORTH_A,
        f"{NORTH_A}/4",
        f"{NORTH_A}/5",
        NORTH_B,
        f"{NORTH_B}/5",
        f"{NORTH_B}/6",
    ]
    assert checked(events) == [
        UpdateStarted(3),
        Checking("Cinder Row"),
        Checking("Amber Gate"),
        Checking("Brass Tide"),
    ]
    ready = [event for event in events if isinstance(event, NovelReady)]
    assert [event.todo_positions for event in ready] == [(), (4, 5), (5, 6)]
    reported = [event for event in events if isinstance(event, NovelChecked)]
    assert [event.result for event in reported] == results
    assert [event.record.novel.url for event in reported] == [SOUTH_C, NORTH_A, NORTH_B]
    assert results[0].book is not None and not results[0].book.changed
    assert len(chapter_files(books / "c.epub")) == 5
    assert len(chapter_files(books / "a.epub")) == 5
    assert chapter_files(books / "b.epub") == [
        f"chapter-{n:05d}.xhtml" for n in range(2, 7)
    ]
    assert exit_code(results) == 0


def test_update_skips_a_novel_with_no_open_selection(store, tmp_path):
    shelf = Shelf()
    shelf.add(NORTH_A, 3)
    shelf.add(NORTH_B, 3)
    shelf.add(SOUTH_C, 3)
    keep(store, shelf, NORTH_A, tmp_path / "a.epub", ChapterSelection.parse("1-2"))
    store.save_novel(shelf.novel(NORTH_B)[0], 3, NOW)
    keep(store, shelf, SOUTH_C, tmp_path / "c.epub")

    results, _ = update(store, shelf)

    assert results[:2] == [
        skipped("Amber Gate", NoBook()),
        skipped("Brass Tide", NoBook()),
    ]
    assert shelf.requests == [SOUTH_C]
    assert exit_code(results) == 0


@pytest.mark.parametrize("content", ["not a book", "a book of another novel"])
def test_update_returns_1_when_one_novel_was_skipped(store, library, content):
    shelf, books = library
    path = books / "a.epub"
    if content == "not a book":
        path.write_bytes(b"not a book")
    else:
        path.write_bytes((books / "c.epub").read_bytes())
    before = path.read_bytes()

    results, _ = update(store, shelf)

    assert results[1] == skipped("Amber Gate", NotOwnFile(path))
    assert shelf.requests == [SOUTH_C, NORTH_B]
    assert path.read_bytes() == before
    assert exit_code(results) == 1


BLOCKED_KINDS = [BotCheckError, LoginWallError, RobotsError, HostBusyError]


@pytest.mark.parametrize("kind", BLOCKED_KINDS)
@pytest.mark.parametrize("place", ["novel page", "list page", "chapter"])
def test_update_sends_no_request_to_a_host_after_its_bot_check(
    store, tmp_path, kind, place
):
    shelf = Shelf()
    shelf.add(NORTH_A, 6, page_size=2)
    shelf.add(NORTH_B, 3)
    shelf.add(SOUTH_C, 3)
    for url in (NORTH_A, NORTH_B, SOUTH_C):
        keep(store, shelf, url, tmp_path / f"{TITLES[url]}.epub")
    shelf.add(NORTH_A, 9, page_size=2)
    shelf.add(SOUTH_C, 4)
    failing = {
        "novel page": NORTH_A,
        "list page": f"{NORTH_A}?page=3",
        "chapter": f"{NORTH_A}/7",
    }[place]
    shelf.failures[failing] = kind(failing, "refused")

    results, _ = update(store, shelf)

    assert shelf.requests[-3:] == [failing, SOUTH_C, f"{SOUTH_C}/4"]
    assert NORTH_B not in shelf.requests
    assert results[1] == skipped("Brass Tide", HostStopped("north.test"))
    assert exit_code(results) == 1


H1_A = "https://h1.test/amber-gate"
H1_B = "https://h1.test/brass-tide"
H9_C = "https://h9.test/cinder-row"


@pytest.mark.parametrize("kind", BLOCKED_KINDS)
@pytest.mark.parametrize("place", ["novel page", "chapter"])
def test_a_stop_on_a_second_host_name_also_stops_the_host_name_of_the_novel(
    store, tmp_path, kind, place
):
    shelf = Shelf()
    for url, title in (
        (H1_A, "Amber Gate"),
        (H1_B, "Brass Tide"),
        (H9_C, "Cinder Row"),
    ):
        shelf.add(url, 3, title)
        keep(store, shelf, url, tmp_path / f"{title}.epub")
    shelf.add(H1_A, 4, "Amber Gate")
    failing = {"novel page": H1_A, "chapter": f"{H1_A}/4"}[place]
    shelf.failures[failing] = kind("https://h9.test/check", "refused")

    results, _ = update(store, shelf)

    assert (
        shelf.requests == {"novel page": [H1_A], "chapter": [H1_A, f"{H1_A}/4"]}[place]
    )
    assert results[1:] == [
        skipped("Brass Tide", HostStopped("h1.test")),
        skipped("Cinder Row", HostStopped("h9.test")),
    ]
    assert exit_code(results) == 1


@pytest.mark.parametrize("place", ["novel page", "chapter"])
def test_update_examines_the_next_novel_of_a_host_after_a_network_failure(
    store, library, place
):
    shelf, _ = library
    shelf.add(NORTH_A, 4)
    failing = {"novel page": NORTH_A, "chapter": f"{NORTH_A}/4"}[place]
    shelf.failures[failing] = FetchError(failing, "HTTP 503 (after 4 attempts)")

    results, _ = update(store, shelf)

    assert shelf.requests[-2:] == [failing, NORTH_B]
    assert results[2].title == "Brass Tide" and results[2].skip is None
    assert exit_code(results) == 1


def test_update_ends_the_loop_after_ctrl_c_in_a_chapter(store, library):
    shelf, _ = library
    shelf.add(NORTH_A, 5)
    shelf.failures[f"{NORTH_A}/5"] = KeyboardInterrupt()

    results, events = update(store, shelf)

    assert [result.title for result in results] == ["Cinder Row", "Amber Gate"]
    assert results[1].stop == Interrupted()
    assert shelf.requests == [SOUTH_C, NORTH_A, f"{NORTH_A}/4", f"{NORTH_A}/5"]
    assert checked(events)[-1] == Checking("Amber Gate")
    assert exit_code(results) == 130


def test_ctrl_c_at_a_novel_page_leaves_update_all(store, library):
    shelf, _ = library
    shelf.failures[NORTH_A] = KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        update(store, shelf)

    assert shelf.requests == [SOUTH_C, NORTH_A]


def titles_in(store: Store) -> list[str]:
    return [record.novel.title for record in store.novels()]


def test_update_sends_no_request_for_a_novel_that_went_away_before_its_turn(
    store, library, tmp_path
):
    shelf, _ = library
    shelf.requests.clear()
    other = Store.open(tmp_path / "library")

    def forget_at_amber(event: Event) -> None:
        if event == Checking("Amber Gate"):
            other.forget(other.novel_at(NORTH_B).id)

    try:
        results = update_all(
            Context(store, Fetcher(), (shelf,), forget_at_amber, lambda: NOW)
        )
    finally:
        other.close()

    assert results[2] == skipped("Brass Tide", Gone())
    assert NORTH_B not in shelf.requests
    assert titles_in(store) == ["Cinder Row", "Amber Gate"]
    assert exit_code(results) == 0


def test_update_makes_no_row_for_a_novel_that_went_away_during_its_page_request(
    store, library, tmp_path
):
    shelf, _ = library
    shelf.add(NORTH_B, 6)

    def forget() -> None:
        other = Store.open(tmp_path / "library")
        try:
            other.forget(other.novel_at(NORTH_B).id)
        finally:
            other.close()

    shelf.on_novel[NORTH_B] = forget

    results, _ = update(store, shelf)

    assert results[2] == skipped("Brass Tide", Gone())
    assert shelf.requests == [SOUTH_C, NORTH_A, NORTH_B]
    assert titles_in(store) == ["Cinder Row", "Amber Gate"]
    assert exit_code(results) == 0


def test_an_error_before_the_download_gives_the_novel_a_skip_with_the_error(
    store, library
):
    shelf, _ = library
    shelf.failures[NORTH_A] = NotFoundError(NORTH_A, "HTTP 404")
    shelf.add(NORTH_B, 1)
    del shelf.novels[SOUTH_C]

    results, _ = update(store, shelf)

    errors = [result.skip.error for result in results]
    assert [type(error) for error in errors] == [
        SourceError,
        NotFoundError,
        SelectionError,
    ]
    assert shelf.requests == [NORTH_A, NORTH_B]
    assert exit_code(results) == 1


def test_a_store_error_of_the_novel_page_gives_the_novel_a_skip_with_the_error(
    store, library
):
    shelf, _ = library
    shelf.name = "other"

    results, _ = update(store, shelf)

    assert [type(result.skip) for result in results] == [OpenFailed] * 3
    assert [type(result.skip.error) for result in results] == [StoreError] * 3
    assert shelf.requests == [SOUTH_C, NORTH_A, NORTH_B]
    assert exit_code(results) == 1


@pytest.mark.parametrize(
    ("skip", "code"),
    [
        (NoBook(), 0),
        (Gone(), 0),
        (NotOwnFile(Path("a.epub")), 1),
        (HostStopped("north.test"), 1),
        (OpenFailed(FetchError("u", "r")), 1),
    ],
)
def test_exit_code_of_each_skip(skip, code):
    assert exit_code([skipped("Amber Gate", skip)]) == code


NOT_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root reads each folder")
UNREADABLE = [
    pytest.param("a folder with mode 000", marks=NOT_ROOT),
    "a long file name",
    "a null character",
]


@contextmanager
def unreadable(folder: Path, kind: str) -> Iterator[tuple[Path, str]]:
    if kind == "a long file name":
        yield folder / f"{'a' * 300}.epub", "File name too long"
    elif kind == "a null character":
        yield folder / "a\x00b.epub", "the path is not valid"
    else:
        locked = folder / "locked"
        locked.mkdir()
        (locked / "a.epub").write_bytes(b"a book")
        locked.chmod(0o000)
        try:
            yield locked / "a.epub", "Permission denied"
        finally:
            locked.chmod(0o755)


def remember(store: Store, url: str, path: Path) -> None:
    store.set_book(store.novel_at(url).id, path, ALL)


@pytest.mark.parametrize("kind", UNREADABLE)
def test_update_skips_a_novel_whose_book_path_cannot_be_read(store, library, kind):
    shelf, books = library
    shelf.add(NORTH_B, 5)

    with unreadable(books, kind) as (path, reason):
        remember(store, NORTH_A, path)
        results, _ = update(store, shelf)

    assert results[1] == skipped("Amber Gate", Unreadable(path, reason))
    assert shelf.requests == [SOUTH_C, NORTH_B, f"{NORTH_B}/5"]
    assert results[2].skip is None and results[2].done == 4
    assert exit_code(results) == 1


def test_a_book_path_that_cannot_be_read_comes_before_a_stopped_host(store, library):
    shelf, books = library
    shelf.failures[NORTH_A] = BotCheckError(NORTH_A, "bot check")
    path = books / f"{'b' * 300}.epub"
    remember(store, NORTH_B, path)

    results, _ = update(store, shelf)

    assert results[2] == skipped("Brass Tide", Unreadable(path, "File name too long"))


def test_update_downloads_a_novel_whose_book_path_is_under_a_file(store, library):
    shelf, books = library
    shelf.add(NORTH_A, 4)
    (books / "plain").write_bytes(b"a file")
    path = books / "plain" / "a.epub"
    remember(store, NORTH_A, path)

    results, _ = update(store, shelf)

    assert results[1].skip is None
    assert shelf.requests[1:3] == [NORTH_A, f"{NORTH_A}/4"]


def test_update_writes_the_book_at_a_path_that_is_a_link_to_itself(store, library):
    shelf, books = library
    shelf.add(NORTH_A, 4)
    path = books / "loop.epub"
    path.symlink_to(path)
    remember(store, NORTH_A, path)

    results, _ = update(store, shelf)

    assert results[1].skip is None and results[1].book is not None
    assert not path.is_symlink()
    assert len(chapter_files(path)) == 4
    assert exit_code(results) == 0


CHALLENGE = Reply(
    status=403,
    body=b"<!DOCTYPE html><title>Just a moment...</title>",
    headers={"cf-mitigated": "challenge"},
)
LOGIN = Reply(status=302, headers={"Location": "/auth/login"})
NO_COVERS = Reply(body=b"User-agent: *\nDisallow: /covers/\n")


def blocking_site(serve, block: str):
    if block == "robots rule":
        return serve(robots=NO_COVERS)
    return serve({"bot check": CHALLENGE, "login page": LOGIN}[block])


@pytest.mark.parametrize("block", ["bot check", "login page", "robots rule"])
def test_a_blocked_cover_on_another_host_stops_the_requests_to_that_host(
    store, tmp_path, serve, block
):
    server = blocking_site(serve, block)
    local = f"{server.url}/dust-and-brass"
    shelf = Shelf()
    shelf.add(NORTH_A, 2)
    shelf.add(SOUTH_C, 2)
    shelf.add(local, 2, title="Dust and Brass")
    for url in (NORTH_A, SOUTH_C, local):
        keep(store, shelf, url, tmp_path / f"{shelf.novels[url].title}.epub")
    shelf.add(NORTH_A, 2, cover_url=f"{server.url}/covers/amber.png")
    shelf.add(SOUTH_C, 2, cover_url=f"{server.url}/covers/cinder.png")

    results, events = update(store, shelf, Fetcher(delay=0))

    requested = [] if block == "robots rule" else ["/covers/amber.png"]
    assert server.paths == ["/robots.txt", *requested]
    warnings = [event.text for event in events if isinstance(event, Warned)]
    assert len(warnings) == 2
    assert warnings[1] == (
        "Warning: the book will have no cover. "
        "The tool sends no more requests to 127.0.0.1 in this run."
    )
    assert results[2] == skipped("Dust and Brass", HostStopped("127.0.0.1"))
    assert shelf.requests == [NORTH_A, SOUTH_C]
    assert [result.skip for result in results[:2]] == [None, None]


@pytest.mark.parametrize("block", ["bot check", "login page", "robots rule"])
def test_a_blocked_cover_on_another_host_does_not_stop_the_host_of_its_novel(
    store, tmp_path, serve, block
):
    server = blocking_site(serve, block)
    shelf = Shelf()
    shelf.add(NORTH_A, 2)
    shelf.add(NORTH_B, 2)
    for url in (NORTH_A, NORTH_B):
        keep(store, shelf, url, tmp_path / f"{TITLES[url]}.epub")
    shelf.add(NORTH_A, 2, cover_url=f"{server.url}/covers/amber.png")

    results, _ = update(store, shelf, Fetcher(delay=0))

    assert [result.skip for result in results] == [None, None]
    assert shelf.requests == [NORTH_A, NORTH_B]
    assert exit_code(results) == 0


def three_on_one_server(store, tmp_path, server) -> tuple[Shelf, list[str]]:
    urls = [
        f"{server.url}/amber-gate",
        f"{server.url}/brass-tide",
        server.url.replace("127.0.0.1", "localhost") + "/cinder-row",
    ]
    shelf = Shelf()
    for url, title in zip(urls, ["Amber Gate", "Brass Tide", "Cinder Row"]):
        shelf.add(url, 2, title=title)
        keep(store, shelf, url, tmp_path / f"{title}.epub")
    shelf.add(urls[0], 2, "Amber Gate", cover_url=f"{server.url}/covers/amber.png")
    return shelf, urls


@pytest.mark.parametrize("block", ["bot check", "login page"])
def test_a_cover_that_stops_its_novel_stops_the_requests_to_that_host(
    store, tmp_path, serve, block
):
    server = blocking_site(serve, block)
    shelf, urls = three_on_one_server(store, tmp_path, server)

    results, _ = update(store, shelf, Fetcher(delay=0))

    assert server.paths == ["/robots.txt", "/covers/amber.png"]
    skip = results[0].skip
    assert isinstance(skip, OpenFailed) and isinstance(skip.error, CoverBlocked)
    assert results[1] == skipped("Brass Tide", HostStopped("127.0.0.1"))
    assert shelf.requests == [urls[0], urls[2]]
    assert exit_code(results) == 1


def test_a_robots_rule_for_a_cover_on_the_host_of_its_novel_does_not_stop_the_host(
    store, tmp_path, serve
):
    server = serve(robots=NO_COVERS)
    shelf, urls = three_on_one_server(store, tmp_path, server)

    results, events = update(store, shelf, Fetcher(delay=0))

    assert server.paths == ["/robots.txt"]
    assert [result.skip for result in results] == [None, None, None]
    assert shelf.requests == urls
    assert len([event for event in events if isinstance(event, Warned)]) == 1
    assert exit_code(results) == 0
