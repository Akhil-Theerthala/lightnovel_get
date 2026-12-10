from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from lightnovel_get.epub import (
    book_identifier,
    book_seqs,
    cover_from_bytes,
    fingerprint,
    plan_book,
    read_identity,
    write_epub,
)
from lightnovel_get.fetch import (
    BlockedError,
    BotCheckError,
    Fetcher,
    FetchError,
    HostBusyError,
    LoginWallError,
    NotFoundError,
    RobotsError,
    Waiting,
    same_origin,
)
from lightnovel_get.model import (
    ChapterRef,
    ChapterSelection,
    Cover,
    Listed,
    Paged,
    SelectionError,
    State,
    Toc,
    toc_total,
)
from lightnovel_get.sources import ParseError, Source, SourceError
from lightnovel_get.store import (
    NovelRecord,
    Shifted,
    Store,
    StoredChapter,
    StoreError,
    TocDiff,
)
from lightnovel_get.toc import ReadPages, place, plan_pages

LAYOUT_LIMIT = 5


@dataclass(frozen=True)
class NovelReady:
    title: str
    total: int
    stored: int
    locked: int
    todo: int
    diff: TocDiff


@dataclass(frozen=True)
class ListPage:
    page: int
    pages: int


@dataclass(frozen=True)
class ChapterStored:
    position: int
    title: str
    done: int
    todo: int


@dataclass(frozen=True)
class ChapterFailed:
    position: int
    title: str
    reason: str


@dataclass(frozen=True)
class Warned:
    text: str


@dataclass(frozen=True)
class BookSaved:
    path: Path
    chapter_count: int
    total: int
    size: int
    changed: bool


Event = (
    NovelReady | ListPage | ChapterStored | ChapterFailed | Waiting | Warned | BookSaved
)


@dataclass(frozen=True)
class Blocked:
    error: BlockedError
    position: int | None = None


@dataclass(frozen=True)
class Failed:
    error: FetchError | ParseError
    position: int | None = None


@dataclass(frozen=True)
class LayoutChanged:
    count: int


@dataclass(frozen=True)
class Interrupted:
    pass


@dataclass(frozen=True)
class StoreFailed:
    error: StoreError


StopReason = Blocked | Failed | LayoutChanged | Interrupted | StoreFailed


@dataclass(frozen=True)
class Context:
    store: Store
    fetcher: Fetcher
    sources: Sequence[Source]
    on_event: Callable[[Event], None]
    now: Callable[[], datetime]


@dataclass(frozen=True)
class Opened:
    source: Source
    record: NovelRecord
    toc: Toc


@dataclass(frozen=True)
class NovelResult:
    title: str
    done: int
    locked_positions: tuple[int, ...]
    failed: tuple[tuple[int, str], ...]
    book: BookSaved | None
    stop: StopReason | None
    unwritten: OSError | StoreError | None = None
    noted: frozenset[int] = frozenset()


class CoverBlocked(Exception):
    def __init__(self, error: BlockedError) -> None:
        super().__init__(str(error))
        self.error = error


def open_novel(source: Source, url: str, ctx: Context) -> Opened:
    novel, toc = source.novel(url)
    record = ctx.store.save_novel(novel, toc_total(toc), ctx.now())
    if novel.cover_url and (
        novel.cover_url != record.novel.cover_url or ctx.store.cover(record.id) is None
    ):
        cover = _cover(novel.cover_url, novel.url, ctx)
        ctx.store.save_cover(record.id, novel.cover_url, cover)
        record = replace(record, novel=replace(record.novel, cover_url=novel.cover_url))
    return Opened(source, record, toc)


def _cover(url: str, novel_url: str, ctx: Context) -> Cover | None:
    try:
        cover = cover_from_bytes(ctx.fetcher.content(url))
    except (BotCheckError, LoginWallError) as error:
        try:
            on_novel_origin = same_origin(error.url, novel_url)
        except FetchError:
            on_novel_origin = True
        if on_novel_origin:
            raise CoverBlocked(error) from error
        reason = explain(error)
    except RobotsError as error:
        reason = (
            f"The cover address is {error.url}. "
            f"The robots.txt file of {urlsplit(error.url).hostname} {error.reason}."
        )
    except FetchError as error:
        reason = explain(error)
    else:
        if cover is not None:
            return cover
        reason = f"The file {url} is not a JPEG, PNG, GIF or WebP image."
    ctx.on_event(Warned(f"Warning: the book will have no cover. {reason}"))
    return None


def download(
    opened: Opened, selection: ChapterSelection, path: Path, ctx: Context
) -> NovelResult:
    store, novel_id = ctx.store, opened.record.id
    stop: StopReason | None = None
    try:
        if selection.is_open:
            _move_book(opened, selection, path, ctx)
        total, diff = _sync(opened, selection, ctx)
        numbers = selection.resolve(total)
        selected = _selected(store.chapters(novel_id), numbers)
        ctx.on_event(_ready(opened, selected, diff))
        stop = _fetch(opened, selected, ctx)
    except KeyboardInterrupt:
        stop = Interrupted()
    except StoreError as error:
        stop = StoreFailed(error)
    except BlockedError as error:
        stop = Blocked(error)
    except (FetchError, ParseError) as error:
        stop = Failed(error)
    rows: list[StoredChapter] = []
    book = None
    unwritten: OSError | StoreError | None = None
    try:
        rows = store.chapters(novel_id)
        book = _write_book(opened, selection, path, rows, ctx)
    except KeyboardInterrupt:
        stop = Interrupted()
    except (OSError, StoreError) as error:
        unwritten = error
    selected = _selected(rows, _numbers(selection, rows))
    failed = [row for row in selected if row.state is State.FAILED]
    in_book = _own_seqs(path, opened.record.novel.url, selection) if failed else ()
    return NovelResult(
        title=opened.record.novel.title,
        done=sum(row.state is State.DONE for row in selected),
        locked_positions=_positions(selected, State.LOCKED),
        failed=tuple((row.position or 0, row.last_error or "") for row in failed),
        book=book,
        stop=stop,
        unwritten=unwritten,
        noted=frozenset(row.position or 0 for row in failed if row.seq in in_book),
    )


def exit_code(results: Sequence[NovelResult]) -> int:
    if any(isinstance(result.stop, Interrupted) for result in results):
        return 130
    if any(
        result.stop is not None or result.failed or result.unwritten is not None
        for result in results
    ):
        return 1
    return 0


def shown(path: Path) -> str:
    try:
        return f"~/{path.relative_to(Path.home())}"
    except (RuntimeError, ValueError):
        return str(path)


def explain(error: FetchError | SourceError | Waiting) -> str:
    if isinstance(error, Waiting):
        seconds = "1 second" if error.seconds == 1 else f"{error.seconds:g} seconds"
        return f"{urlsplit(error.url).hostname} asks for a wait of {seconds}."
    if isinstance(error, BotCheckError):
        return (
            f"{urlsplit(error.url).hostname} returned a bot check. "
            "This tool does not go around bot checks. Try again later."
        )
    if isinstance(error, LoginWallError):
        return (
            f"{urlsplit(error.url).hostname} asks for a login. "
            "This tool does not log in."
        )
    if isinstance(error, RobotsError):
        return (
            f"The robots.txt file of {urlsplit(error.url).hostname} {error.reason}. "
            "The tool stops."
        )
    if isinstance(error, HostBusyError):
        return (
            f"A second lightnovel-get run uses {urlsplit(error.url).hostname} now. "
            "Wait until it ends, then type the same command again."
        )
    if isinstance(error, NotFoundError):
        return f"The page {error.url} does not exist."
    if isinstance(error, FetchError):
        return f"The request for {error.url} failed: {error.reason}."
    if isinstance(error, ParseError):
        return (
            f"The page {error.url} does not have the expected layout: {error.reason}."
        )
    return str(error)


def _move_book(
    opened: Opened, selection: ChapterSelection, path: Path, ctx: Context
) -> None:
    old = opened.record.book_path
    ctx.store.set_book(opened.record.id, path, selection)
    if old is not None and old != path and old.exists():
        ctx.on_event(
            Warned(
                f"The book is now at {shown(path)}. The old file {shown(old)} stays."
            )
        )


def _sync(
    opened: Opened, selection: ChapterSelection, ctx: Context
) -> tuple[int, TocDiff]:
    store, novel_id, toc = ctx.store, opened.record.id, opened.toc
    if isinstance(toc, Listed):
        placed = place({1: toc.refs}, max(len(toc.refs), 1))
        diff = store.sync_toc(novel_id, placed, complete=True)
        return _saved_total(opened, len(placed), ctx), diff
    pages = {1: toc.first_page, toc.page_count: toc.last_page}
    plan = plan_pages(
        store.snapshot(novel_id), toc, _resolve(selection, toc_total(toc))
    )
    if isinstance(plan, ReadPages):
        _read_pages(toc, plan.pages, pages, ctx)
        placed = place(pages, toc.page_size)
        try:
            diff = store.sync_toc(
                novel_id, placed, complete=len(pages) == toc.page_count
            )
        except Shifted:
            pass
        else:
            return _saved_total(opened, max(placed, default=0), ctx), diff
    _read_pages(
        toc, [p for p in range(2, toc.page_count) if p not in pages], pages, ctx
    )
    placed = place(pages, toc.page_size)
    diff = store.sync_toc(novel_id, placed, complete=True)
    return _saved_total(opened, len(placed), ctx), diff


def _read_pages(
    toc: Paged,
    wanted: Sequence[int],
    pages: dict[int, tuple[ChapterRef, ...]],
    ctx: Context,
) -> None:
    for index, page in enumerate(wanted, 1):
        ctx.on_event(ListPage(index, len(wanted)))
        pages[page] = toc.read_page(page)


def _saved_total(opened: Opened, total: int, ctx: Context) -> int:
    ctx.store.save_novel(opened.record.novel, total, ctx.now())
    return total


def _ready(
    opened: Opened, selected: Sequence[StoredChapter], diff: TocDiff
) -> NovelReady:
    def count(*wanted: State) -> int:
        return sum(row.state in wanted for row in selected)

    return NovelReady(
        title=opened.record.novel.title,
        total=len(selected),
        stored=count(State.DONE),
        locked=count(State.LOCKED),
        todo=count(State.PENDING, State.FAILED),
        diff=diff,
    )


def _fetch(
    opened: Opened, selected: Sequence[StoredChapter], ctx: Context
) -> StopReason | None:
    source, novel_id = opened.source, opened.record.id
    done = sum(row.state is State.DONE for row in selected)
    queue = [row for row in selected if row.state is State.PENDING] + [
        row for row in selected if row.state is State.FAILED
    ]
    in_a_row = 0
    for row in queue:
        position = row.position or 0
        try:
            raw = source.chapter(ChapterRef(row.key, row.url, row.title))
            source.clean(raw, row.url)
        except (NotFoundError, ParseError) as error:
            reason = explain(error)
            ctx.store.save_failure(novel_id, row.key, reason)
            ctx.on_event(ChapterFailed(position, row.title, reason))
            if row.state is State.PENDING:
                in_a_row += 1
                if in_a_row == LAYOUT_LIMIT:
                    return LayoutChanged(in_a_row)
            continue
        except BlockedError as error:
            return Blocked(error, position)
        except FetchError as error:
            return Failed(error, position)
        ctx.store.save_body(novel_id, row.key, raw, ctx.now())
        in_a_row = 0
        done += 1
        ctx.on_event(ChapterStored(position, row.title, done, len(selected)))
    return None


def _write_book(
    opened: Opened,
    selection: ChapterSelection,
    path: Path,
    rows: Sequence[StoredChapter],
    ctx: Context,
) -> BookSaved | None:
    store, source, novel_id = ctx.store, opened.source, opened.record.id
    urls = {row.key: row.url for row in rows}
    cleaned: dict[str, str] = {}
    for key, raw in store.bodies(novel_id):
        try:
            cleaned[key] = source.clean(raw, urls[key])
        except ParseError:
            pass
    record = store.novel_at(opened.record.novel.url) or opened.record
    identity = read_identity(path)
    own = identity is not None and identity[0] == book_identifier(
        record.novel.url, selection
    )
    keep = book_seqs(path) if own else frozenset()
    book = plan_book(record, rows, cleaned, selection, store.cover(novel_id), keep)
    if book is None:
        return None
    by_file = {f"chapter-{row.seq:05d}.xhtml": row for row in rows}
    chosen = [by_file[chapter.file_name] for chapter in book.chapters]
    count = sum(row.state is State.DONE for row in chosen)
    wanted = set(_numbers(selection, rows))
    total = len(wanted) + sum(row.position not in wanted for row in chosen)
    print_ = fingerprint(book)
    remembered = record.book_path == path and record.book_selection == selection
    if remembered and own and record.book_fingerprint == print_:
        return BookSaved(path, count, total, path.stat().st_size, changed=False)
    if identity is not None and own and identity[1] > len(book.chapters):
        ctx.on_event(
            Warned(
                f"{shown(path)} has {identity[1]} chapters and the new book has"
                f" {len(book.chapters)}. The file was not replaced."
            )
        )
        return None
    write_epub(book, path)
    if remembered:
        store.mark_written(novel_id, print_)
    return BookSaved(path, count, total, path.stat().st_size, changed=True)


def _resolve(selection: ChapterSelection, total: int) -> list[int]:
    try:
        return selection.resolve(total)
    except SelectionError:
        return []


def _numbers(selection: ChapterSelection, rows: Sequence[StoredChapter]) -> list[int]:
    listed = [row.position for row in rows if row.position is not None]
    return _resolve(selection, max(listed, default=0))


def _own_seqs(path: Path, url: str, selection: ChapterSelection) -> frozenset[int]:
    identity = read_identity(path)
    if identity is None or identity[0] != book_identifier(url, selection):
        return frozenset()
    return book_seqs(path)


def _selected(
    rows: Sequence[StoredChapter], numbers: Sequence[int]
) -> list[StoredChapter]:
    wanted = set(numbers)
    return sorted(
        (row for row in rows if row.position in wanted),
        key=lambda row: row.position or 0,
    )


def _positions(rows: Sequence[StoredChapter], state: State) -> tuple[int, ...]:
    return tuple(row.position or 0 for row in rows if row.state is state)
