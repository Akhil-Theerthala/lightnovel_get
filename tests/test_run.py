from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest
from ebooklib import epub

from lightnovel_get.epub import book_seqs
from lightnovel_get.fetch import (
    BotCheckError,
    Fetcher,
    FetchError,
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
    Context,
    Event,
    Failed,
    Interrupted,
    LayoutChanged,
    ListPage,
    NovelReady,
    NovelResult,
    StoreFailed,
    Warned,
    download,
    exit_code,
    open_novel,
)
from lightnovel_get.sources import ParseError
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

    def url_for(self, name: str) -> str:
        return NOVEL_URL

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
