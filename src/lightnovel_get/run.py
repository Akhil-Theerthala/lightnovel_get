from __future__ import annotations

import errno
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from lightnovel_get.epub import (
    book_identifier,
    book_seqs,
    chapter_file,
    cover_from_bytes,
    fingerprint,
    note_seqs,
    numbers_in,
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
from lightnovel_get.sources import ParseError, Source, SourceError, source_for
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
    todo_positions: tuple[int, ...] = ()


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


@dataclass(frozen=True)
class BookKept:
    path: Path
    on_disk: int
    new: int


@dataclass(frozen=True)
class UpdateStarted:
    count: int


@dataclass(frozen=True)
class Checking:
    title: str


@dataclass(frozen=True)
class NovelChecked:
    record: NovelRecord
    result: NovelResult


Event = (
    NovelReady
    | ListPage
    | ChapterStored
    | ChapterFailed
    | Waiting
    | Warned
    | BookSaved
    | UpdateStarted
    | Checking
    | NovelChecked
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
    gone: bool = False


StopReason = Blocked | Failed | LayoutChanged | Interrupted | StoreFailed


@dataclass(frozen=True)
class NoBook:
    pass


@dataclass(frozen=True)
class NotOwnFile:
    path: Path


@dataclass(frozen=True)
class Unreadable:
    path: Path
    reason: str


@dataclass(frozen=True)
class HostStopped:
    host: str


@dataclass(frozen=True)
class Gone:
    pass


@dataclass(frozen=True)
class OpenFailed:
    error: FetchError | SourceError | StoreError | SelectionError | CoverBlocked


Skip = NoBook | NotOwnFile | Unreadable | HostStopped | Gone | OpenFailed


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
    kept: BookKept | None = None
    skip: Skip | None = None


class CoverBlocked(Exception):
    def __init__(self, error: BlockedError) -> None:
        super().__init__(str(error))
        self.error = error


class NovelGone(Exception):
    pass


def open_novel(
    source: Source,
    url: str,
    ctx: Context,
    *,
    known: bool = False,
    stopped: set[str] | None = None,
) -> Opened:
    novel, toc = source.novel(url)
    if known and ctx.store.novel_at(novel.url) is None:
        raise NovelGone(novel.url)
    record = ctx.store.save_novel(novel, toc_total(toc), ctx.now())
    if novel.cover_url and (
        novel.cover_url != record.novel.cover_url or ctx.store.cover(record.id) is None
    ):
        cover = _cover(novel.cover_url, novel.url, ctx, stopped)
        ctx.store.save_cover(record.id, novel.cover_url, cover)
        record = replace(record, novel=replace(record.novel, cover_url=novel.cover_url))
    return Opened(source, record, toc)


def _cover(
    url: str, novel_url: str, ctx: Context, stopped: set[str] | None
) -> Cover | None:
    host = _host(url)
    if stopped is not None and host in stopped:
        _no_cover(f"The tool sends no more requests to {host} in this run.", ctx)
        return None
    try:
        cover = cover_from_bytes(ctx.fetcher.content(url))
    except (BotCheckError, LoginWallError) as error:
        if _on_origin(error.url, novel_url):
            raise CoverBlocked(error) from error
        _stop_host(stopped, error)
        reason = explain(error)
    except RobotsError as error:
        if not _on_origin(error.url, novel_url):
            _stop_host(stopped, error)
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
    _no_cover(reason, ctx)
    return None


def _no_cover(reason: str, ctx: Context) -> None:
    ctx.on_event(Warned(f"Warning: the book will have no cover. {reason}"))


def _on_origin(url: str, novel_url: str) -> bool:
    try:
        return same_origin(url, novel_url)
    except FetchError:
        return True


def _stop_host(stopped: set[str] | None, error: FetchError) -> None:
    if stopped is not None:
        stopped.add(_host(error.url))


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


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
        stop = StoreFailed(error, _gone(store, opened.record.novel.url))
    except BlockedError as error:
        stop = Blocked(error)
    except (FetchError, ParseError) as error:
        stop = Failed(error)
    rows: list[StoredChapter] = []
    written = None
    unwritten: OSError | StoreError | None = None
    try:
        rows = store.chapters(novel_id)
        written = _write_book(opened, selection, path, rows, ctx)
    except KeyboardInterrupt:
        stop = Interrupted()
    except (OSError, StoreError) as error:
        unwritten = error
    book = written if isinstance(written, BookSaved) else None
    selected = _selected(rows, _numbers(selection, rows))
    failed = [row for row in selected if row.state is State.FAILED]
    notes = note_seqs(path) if failed and book is not None else frozenset()
    return NovelResult(
        title=opened.record.novel.title,
        done=sum(row.state is State.DONE for row in selected),
        locked_positions=_positions(selected, State.LOCKED),
        failed=tuple((row.position or 0, row.last_error or "") for row in failed),
        book=book,
        stop=stop,
        unwritten=unwritten,
        noted=frozenset(row.position or 0 for row in failed if row.seq in notes),
        kept=written if isinstance(written, BookKept) else None,
    )


def _gone(store: Store, url: str) -> bool:
    try:
        return store.novel_at(url) is None
    except StoreError:
        return False


def update_all(ctx: Context) -> list[NovelResult]:
    records = ctx.store.novels()
    ctx.on_event(UpdateStarted(len(records)))
    stopped: set[str] = set()
    results: list[NovelResult] = []
    for record in records:
        ctx.on_event(Checking(record.novel.title))
        current = ctx.store.novel_at(record.novel.url)
        if current is None:
            result = _skipped(record, Gone())
        else:
            record = current
            result = _update(record, stopped, ctx)
        results.append(result)
        ctx.on_event(NovelChecked(record, result))
        if isinstance(result.stop, Interrupted):
            break
    return results


def _update(record: NovelRecord, stopped: set[str], ctx: Context) -> NovelResult:
    url, path, selection = record.novel.url, record.book_path, record.book_selection
    if path is None or selection is None:
        return _skipped(record, NoBook())
    found = stat_book(path)
    if isinstance(found, Unreadable):
        return _skipped(record, found)
    if found is not None and foreign_file(path, book_identifier(url, selection)):
        return _skipped(record, NotOwnFile(path))
    if (host := _host(url)) in stopped:
        return _skipped(record, HostStopped(host))
    try:
        source = source_for(url, ctx.sources)
        opened = open_novel(source, url, ctx, known=True, stopped=stopped)
        result = download(opened, selection, path, ctx)
    except NovelGone:
        return _skipped(record, Gone())
    except CoverBlocked as blocked:
        _stop_novel(stopped, url, blocked.error)
        return _skipped(record, OpenFailed(blocked))
    except (FetchError, SourceError, StoreError, SelectionError) as error:
        _stop_novel(stopped, url, error)
        return _skipped(record, OpenFailed(error))
    if isinstance(result.stop, Blocked | Failed):
        _stop_novel(stopped, url, result.stop.error)
    return result


def _stop_novel(stopped: set[str], url: str, error: Exception) -> None:
    if isinstance(error, BlockedError | HostBusyError):
        stopped.update((_host(url), _host(error.url)))


def _skipped(record: NovelRecord, skip: Skip) -> NovelResult:
    return NovelResult(record.novel.title, 0, (), (), None, None, skip=skip)


def exit_code(results: Sequence[NovelResult]) -> int:
    if any(isinstance(result.stop, Interrupted) for result in results):
        return 130
    if any(
        result.stop is not None
        or result.failed
        or result.unwritten is not None
        or isinstance(result.skip, NotOwnFile | Unreadable | HostStopped | OpenFailed)
        for result in results
    ):
        return 1
    return 0


def stat_book(path: Path) -> os.stat_result | Unreadable | None:
    try:
        return path.stat()
    except ValueError:
        return Unreadable(path, "the path is not valid")
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
            return None
        return Unreadable(path, error.strerror or str(error))


def foreign_file(path: Path, identifier: str) -> bool:
    if not path.exists():
        return False
    identity = read_identity(path)
    return identity is None or identity[0] != identifier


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
        store.snapshot(novel_id), toc, numbers_in(selection, toc_total(toc))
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
        todo_positions=tuple(
            row.position or 0
            for row in selected
            if row.state in (State.PENDING, State.FAILED)
        ),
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
) -> BookSaved | BookKept | None:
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
    by_file = {chapter_file(row.seq): row for row in rows}
    chosen = [by_file[chapter.file_name] for chapter in book.chapters]
    count = sum(row.state is State.DONE for row in chosen)
    wanted = set(_numbers(selection, rows))
    total = len(wanted) + sum(row.position not in wanted for row in chosen)
    print_ = fingerprint(book)
    remembered = record.book_path == path and record.book_selection == selection
    if remembered and own and record.book_fingerprint == print_:
        return BookSaved(path, count, total, path.stat().st_size, changed=False)
    with_text = sum(not chapter.note for chapter in book.chapters)
    if identity is not None and own and identity[1] > with_text:
        return BookKept(path, identity[1], with_text)
    write_epub(book, path)
    if remembered:
        store.mark_written(novel_id, print_)
    return BookSaved(path, count, total, path.stat().st_size, changed=True)


def _numbers(selection: ChapterSelection, rows: Sequence[StoredChapter]) -> list[int]:
    listed = [row.position for row in rows if row.position is not None]
    return numbers_in(selection, max(listed, default=0))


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
