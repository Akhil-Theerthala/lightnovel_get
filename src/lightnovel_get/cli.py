from __future__ import annotations

import argparse
import os
import re
import shlex
import stat
import sys
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlsplit

from rich.cells import cell_len, set_cell_size
from rich.console import Console
from rich.filesize import decimal
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)
from rich.prompt import Confirm, Prompt
from rich.status import Status
from rich.table import Table
from rich.text import Text

from lightnovel_get import __version__
from lightnovel_get.epub import book_identifier, book_path
from lightnovel_get.fetch import (
    MIN_DELAY,
    Fetcher,
    FetchError,
    Waiting,
)
from lightnovel_get.lookup import (
    AtUrl,
    Candidates,
    InLibrary,
    NotFound,
    find,
    full_query,
    searched,
)
from lightnovel_get.model import (
    SELECTION_FORMS,
    ChapterSelection,
    Novel,
    SelectionError,
    State,
    format_ranges,
    toc_total,
)
from lightnovel_get.run import (
    Blocked,
    BookSaved,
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
    Opened,
    OpenFailed,
    Skip,
    StoreFailed,
    Unreadable,
    UpdateStarted,
    Warned,
    download,
    exit_code,
    explain,
    foreign_file,
    open_novel,
    shown,
    stat_book,
    update_all,
)
from lightnovel_get.sources import (
    Hit,
    ParseError,
    Searchable,
    Source,
    SourceError,
    default_sources,
    source_for,
    source_named,
)
from lightnovel_get.store import NovelRecord, Store, StoreError, default_home, norm

PROG = "lightnovel-get"
DEFAULT_DELAY = 1.0
EMPTY = f"Your library is empty. To download a novel, type: {PROG} NAME"

_JOINERS = "\N{ZERO WIDTH NON-JOINER}\N{ZERO WIDTH JOINER}"


@dataclass(frozen=True)
class GetCommand:
    novel: str | None
    chapters: ChapterSelection | None
    output: Path | None
    source: str | None
    delay: float


@dataclass(frozen=True)
class UpdateCommand:
    delay: float


@dataclass(frozen=True)
class LibraryCommand:
    pass


@dataclass(frozen=True)
class ForgetCommand:
    novel: str


Command = GetCommand | UpdateCommand | LibraryCommand | ForgetCommand


class UsageError(Exception):
    pass


_FLAGS = {"update": "--update", "list": "--list", "forget": "--forget"}
_OPTIONS = {"chapters": "-c", "output": "-o", "source": "--source", "delay": "--delay"}
_TAKES = {"--update": {"delay"}, "--list": set(), "--forget": set()}


def parse_command(argv: Sequence[str] | None) -> Command:
    args = _parser().parse_intermixed_args(argv)
    flags = [flag for name, flag in _FLAGS.items() if getattr(args, name)]
    words = " ".join(args.novel)
    delay = DEFAULT_DELAY if args.delay is None else args.delay
    if not flags:
        return GetCommand(
            words if args.novel else None,
            _chapters(args.chapters),
            None if args.output is None else Path(args.output),
            args.source,
            delay,
        )
    (flag, *others) = flags
    if others:
        raise UsageError("give only one of --update, --list and --forget")
    if flag == "--forget" and not args.novel:
        raise UsageError(
            "--forget needs the title of a novel, or its number in the table of --list"
        )
    if flag != "--forget" and args.novel:
        raise UsageError(f"{flag} takes no novel name")
    for name, option in _OPTIONS.items():
        if getattr(args, name) is not None and name not in _TAKES[flag]:
            raise UsageError(f"{flag} does not take {option}")
    if flag == "--update":
        return UpdateCommand(delay)
    if flag == "--list":
        return LibraryCommand()
    return ForgetCommand(words)


def _chapters(text: str | None) -> ChapterSelection | None:
    if text is None:
        return None
    try:
        return ChapterSelection.parse(text)
    except SelectionError as error:
        raise UsageError(f"--chapters: {error}") from None


def main(
    argv: Sequence[str] | None = None,
    *,
    make_sources: Callable[[Fetcher], Sequence[Source]] = default_sources,
    home: Path | None = None,
) -> int:
    out = Console(highlight=False)
    err = Console(stderr=True, highlight=False)
    try:
        return _run(argv, make_sources, home, out, err)
    except KeyboardInterrupt:
        _say(err, "Stopped. Nothing was saved.")
        return 130
    except EOFError:
        _say(err, "The input ended before an answer. Nothing was saved.")
        return 1


def _run(
    argv: Sequence[str] | None,
    make_sources: Callable[[Fetcher], Sequence[Source]],
    home: Path | None,
    out: Console,
    err: Console,
) -> int:
    try:
        command = parse_command(argv)
    except UsageError as error:
        return _usage_error(err, str(error))
    interactive = sys.stdin.isatty()
    text = ""
    if isinstance(command, GetCommand):
        text = command.novel or ""
        if not full_query(text):
            if not interactive:
                return _usage_error(err, "give a novel name or a novel address")
            while not full_query(text):
                text = Prompt.ask("Novel name or address", console=out).strip()
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            return _usage_error(err, "the novel name has a character that is not UTF-8")

    folder = home if home is not None else default_home()
    try:
        store = Store.open(folder)
    except StoreError as error:
        _say(err, str(error), style="red")
        return 1
    try:
        match command:
            case LibraryCommand():
                return _list(store, out)
            case ForgetCommand(novel=novel):
                return _forget(novel, store, interactive, out, err)
            case UpdateCommand(delay=delay):
                return _update(delay, store, folder, make_sources, out, err)
            case GetCommand():
                return _download(
                    command, text, store, folder, make_sources, interactive, out, err
                )
    except StoreError as error:
        _say(err, str(error), style="red")
        return 1
    finally:
        store.close()


def _download(
    command: GetCommand,
    text: str,
    store: Store,
    folder: Path,
    make_sources: Callable[[Fetcher], Sequence[Source]],
    interactive: bool,
    out: Console,
    err: Console,
) -> int:
    sink = ConsoleSink(out, err, max(command.delay, MIN_DELAY))
    fetcher = Fetcher(delay=command.delay, lock_dir=folder / "locks", on_wait=sink)
    try:
        chosen = False
        try:
            sources = make_sources(fetcher)
            with sink.status(f'Searching for "{text}"'):
                found = find(text, store, sources, command.source)
            match found:
                case InLibrary(record=record):
                    url = record.novel.url
                    source = source_for(url, sources)
                case AtUrl(source=source, url=url):
                    pass
                case Candidates():
                    engines = searched(sources, command.source)
                    _list_hits(found, text, engines, store, interactive, out)
                    if not interactive:
                        _say(err, "Give the address of the novel.")
                        return 2
                    hit = choose(found.hits, out, err)
                    source = source_named(hit.source, sources)
                    url = hit.url
                    chosen = True
                case NotFound():
                    _say(err, _no_hit(text, searched(sources, command.source)))
                    return 1
        except (FetchError, ParseError) as error:
            _say(err, explain(error), style="red")
            return 1
        except SourceError as error:
            return _usage_error(err, str(error))
        ctx = Context(store, fetcher, sources, sink, lambda: datetime.now(UTC))
        try:
            with sink.status(f"Loading {url}"):
                opened = open_novel(source, url, ctx)
        except CoverBlocked as blocked:
            _say(
                err, f"The cover stopped the run. {explain(blocked.error)}", style="red"
            )
            _say(err, "Nothing was saved.")
            return 1
        except (FetchError, SourceError) as error:
            _say(err, explain(error), style="red")
            return 1
        if chosen:
            store.remember(opened.record.id, text)
        return _get(command, opened, interactive, ctx, sink, out, err)
    finally:
        fetcher.close()


def _get(
    command: GetCommand,
    opened: Opened,
    interactive: bool,
    ctx: Context,
    sink: ConsoleSink,
    out: Console,
    err: Console,
) -> int:
    selection = command.chapters
    record = opened.record
    total = toc_total(opened.toc)
    out.print(_novel_panel(record.novel, total))

    again = ""
    if selection is None:
        stored = any(row.state is State.DONE for row in ctx.store.chapters(record.id))
        if record.book_selection is not None:
            selection = record.book_selection
        elif interactive and not stored:
            selection = _ask_for_chapters(total, out, err)
            if not selection.is_open:
                again = f" with -c {selection.label().replace(' ', '')}"
        else:
            selection = ChapterSelection.parse("all")
    try:
        selection.resolve(total)
    except SelectionError as error:
        return _usage_error(err, f"--chapters: {error}")

    output = command.output if command.output is not None else Path()
    path = book_path(output, record.novel.title, selection).absolute()
    identifier = book_identifier(record.novel.url, selection)
    refused = _examine(path, identifier, interactive, out, err)
    if refused is not None:
        return refused

    try:
        result = download(opened, selection, path, ctx)
    except SelectionError as error:
        return _usage_error(err, f"--chapters: {error}")
    finally:
        sink.finish()
    _report(result, sink, record.novel, path, again, out, err)
    book = result.book
    if (
        selection.is_open
        and result.stop is None
        and not result.failed
        and book is not None
        and book.changed
        and sink.stored
    ):
        _say(out, f"To get new chapters later, type: {PROG} --update")
    return exit_code([result])


class _YesNo(Confirm):
    prompt_suffix = " "


def _examine(
    path: Path, identifier: str, interactive: bool, out: Console, err: Console
) -> int | None:
    if not foreign_file(path, identifier):
        return None
    text = f"{shown(path)} exists and this tool did not write it for this novel."
    if not interactive:
        _say(err, text, style="red")
        _say(err, "Give a different path with -o.")
        return 2
    question = Text(_printable(f"{text} Replace it? [y/N]"))
    out.print(question, end="", soft_wrap=True)
    if _YesNo.ask(
        "", default=False, show_choices=False, show_default=False, console=out
    ):
        return None
    _say(out, "Nothing was saved.")
    return 1


def _report(
    result: NovelResult,
    sink: ConsoleSink,
    novel: Novel,
    path: Path,
    again: str,
    out: Console,
    err: Console,
    *,
    led: bool = False,
) -> None:
    stop = result.stop
    total = sink.ready.total if sink.ready is not None else None
    for number, _ in result.failed:
        note = " The book has a note in its place." if number in result.noted else ""
        _say(err, f"Chapter {number} has no text on the site.{note}", style="yellow")
    text = _stop_text(result, total, novel)
    if text is not None and not led:
        _say(err, text, style=None if isinstance(stop, Interrupted) else "red")
    hint = isinstance(stop, Interrupted) or (
        isinstance(stop, Failed) and type(stop.error) is FetchError
    )
    book = result.book
    if book is not None and (book.changed or stop is not None):
        chapters = "chapter" if book.total == 1 else "chapters"
        _say(
            out,
            f"Saved {shown(book.path)} ({book.chapter_count} of {book.total}"
            f" {chapters}, {decimal(book.size)})",
            style="green" if stop is None else None,
        )
    elif book is not None:
        if not led:
            _say(out, f"{result.title}: no new chapters. The book did not change.")
    elif result.kept is not None:
        kept = result.kept
        _say(
            err,
            f"{shown(kept.path)} has {kept.on_disk} chapters and the new book has"
            f" {kept.new}. The file was not replaced.",
            style="yellow",
        )
    elif isinstance(result.unwritten, StoreError):
        if not (
            isinstance(stop, StoreFailed) and str(stop.error) == str(result.unwritten)
        ):
            _say(err, str(result.unwritten), style="red")
    elif result.unwritten is not None:
        _say(err, f"The file {path} was not written: {result.unwritten}", style="red")
    elif stop is not None and not result.done and not led:
        _say(err, "Nothing was saved.")
    if result.locked_positions:
        count = len(result.locked_positions)
        chapters = "1 chapter is" if count == 1 else f"{count} chapters are"
        _say(
            out,
            f"{chapters} locked on the site ({format_ranges(result.locked_positions)})."
            " This tool does not get locked chapters."
            " A later run gets them when the site frees them.",
        )
    other = (total or 0) - result.done - len(result.locked_positions)
    if hint and other > 0:
        chapters = "chapter" if other == 1 else "chapters"
        _say(
            err,
            f"To get the other {other} {chapters}, type the same command again{again}.",
        )


def _stop_text(result: NovelResult, total: int | None, novel: Novel) -> str | None:
    match result.stop:
        case Interrupted():
            if total is None:
                return "Stopped."
            return f"Stopped. {result.done} of {total} chapters are stored on this computer."
        case (
            Failed(error=error, position=position)
            | Blocked(error=error, position=position)
        ):
            subject = (
                "" if position is None else f"Chapter {position} stopped the run. "
            )
            return subject + explain(error)
        case LayoutChanged(count=count):
            host = urlsplit(novel.url).hostname
            return (
                f"{count} chapters in a row had no text. The page layout of {host}"
                " has probably changed, and this version of the tool cannot read it."
            )
        case StoreFailed(gone=True):
            return (
                f'"{result.title}" is not in your library now.'
                " A --forget command removed it during this run."
            )
        case StoreFailed(error=error):
            return str(error)
    return None


def _list(store: Store, out: Console) -> int:
    records = store.novels()
    if not records:
        _say(out, EMPTY)
        return 0
    rows = [_HEADINGS]
    for number, record in enumerate(records, 1):
        chapters = store.chapters(record.id)
        done = sum(row.state is State.DONE for row in chapters)
        locked = sum(row.state is State.LOCKED for row in chapters)
        book = "-" if record.book_path is None else shown(record.book_path)
        rows.append(
            (
                str(number),
                record.novel.title,
                record.novel.source,
                f"{done}/{max(len(chapters), record.total)}",
                str(locked),
                book,
            )
        )
    cells = [[_printable(value) for value in row] for row in rows]
    widths = [max(cell_len(row[column]) for row in cells) for column in range(5)]
    for row in cells:
        values = [set_cell_size(value, size) for value, size in zip(row, widths)]
        _say(out, "".join(map("".join, zip(_TABLE_GAPS, [*values, row[-1]]))))
    return 0


_HEADINGS = ("#", "Title", "Source", "Stored", "Locked", "Book")
_TABLE_GAPS = ("  ", "  ", "   ", "   ", "   ", "  ")


def _forget(
    text: str, store: Store, interactive: bool, out: Console, err: Console
) -> int:
    try:
        return _forget_novel(text, store, interactive, out, err)
    except KeyboardInterrupt:
        _say(err, "Stopped. Nothing was removed.")
        return 130
    except EOFError:
        _say(err, "The input ended before an answer. Nothing was removed.")
        return 1


def _forget_novel(
    text: str, store: Store, interactive: bool, out: Console, err: Console
) -> int:
    records = store.novels()
    rows = {str(number): record for number, record in enumerate(records, 1)}
    row = rows.get(text.lstrip("0")) if re.fullmatch("[0-9]+", text) else None
    if row is not None:
        matches = [row]
    else:
        wanted = norm(text)
        matches = [r for r in records if wanted and norm(r.novel.title) == wanted]
    if not matches:
        _say(
            err,
            f'No novel "{text}" is in your library.'
            f" To see the novels of your library, type: {PROG} --list",
        )
        return 2
    if len(matches) > 1:
        _say(
            err,
            f"{len(matches)} novels in your library have this title."
            f" Give the number of the novel from: {PROG} --list",
        )
        return 2
    if not interactive:
        _say(
            err,
            "--forget asks a question before it removes a novel."
            " Type this command in a terminal.",
        )
        return 2
    (record,) = matches
    title = record.novel.title
    stored = sum(row.state is State.DONE for row in store.chapters(record.id))
    if not _sure(title, stored, record.book_path, out):
        _say(out, "Nothing was removed.")
        return 1
    store.forget(record.id)
    _say(out, f'Removed "{title}" from the library.')
    return 0


def _sure(title: str, stored: int, book: Path | None, out: Console) -> bool:
    chapters = f"chapter{'s' * (stored != 1)}"
    count = f" and its {stored} stored {chapters}" if stored else ""
    lines = [f'Remove "{title}"{count} from the library?']
    if book is not None:
        found = stat_book(book)
        if isinstance(found, os.stat_result) and stat.S_ISREG(found.st_mode):
            lines.append(f"The book {shown(book)} stays.")
    while True:
        for line in lines[:-1]:
            _say(out, line)
        out.print(Text(_printable(f"{lines[-1]} [y/N]: ")), end="", soft_wrap=True)
        answer = out.input().strip().lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("", "n", "no"):
            return False


def _update(
    delay: float,
    store: Store,
    folder: Path,
    make_sources: Callable[[Fetcher], Sequence[Source]],
    out: Console,
    err: Console,
) -> int:
    if not store.novels():
        _say(out, EMPTY)
        return 0
    sink = ConsoleSink(out, err, max(delay, MIN_DELAY))
    fetcher = Fetcher(delay=delay, lock_dir=folder / "locks", on_wait=sink)
    try:
        sources = make_sources(fetcher)
        ctx = Context(store, fetcher, sources, sink, lambda: datetime.now(UTC))
        return exit_code(update_all(ctx))
    except KeyboardInterrupt:
        sink.lead(err, "Stopped.")
        return 130
    finally:
        sink.close()
        fetcher.close()


def _open_error(skip: OpenFailed) -> str:
    error = skip.error
    if isinstance(error, CoverBlocked):
        return f"The cover stopped the run. {explain(error.error)}"
    if isinstance(error, StoreError | SelectionError):
        return str(error)
    return explain(error)


class ConsoleSink:
    def __init__(self, out: Console, err: Console, seconds: float) -> None:
        self._out = out
        self._err = err
        self._seconds = seconds
        self._display: Progress | Status | None = None
        self._held: list[tuple[Console, str, str | None]] = []
        self._gated = False
        self.ready: NovelReady | None = None
        self.stored = 0

    @contextmanager
    def status(self, text: str) -> Iterator[None]:
        status = self._out.status(Text(_printable(text)))
        status.start()
        self._display = status
        try:
            yield
        finally:
            self.finish()

    def __call__(self, event: Event) -> None:
        match event:
            case Waiting():
                self._line(self._out, explain(event))
            case Warned(text=text):
                # A write to the error console starts on the line of a live display.
                if self._display is None and not self._gated:
                    _say(self._err, text, style="yellow")
                else:
                    self._held.append((self._err, text, "yellow"))
            case ListPage(page=page, pages=pages):
                if self._display is None:
                    self._start("List pages", pages, 0, transient=True)
                self._update(page - 1, "")
            case NovelReady():
                self.finish()
                self.ready = event
                self._ready(event)
            case ChapterStored(title=title, done=done):
                self.stored += 1
                self._update(done, title)
            case BookSaved():
                self.finish()
            case UpdateStarted(count=count):
                novels = "1 novel" if count == 1 else f"{count} novels"
                _say(self._out, f"Checking {novels} in your library...")
            case Checking(title=title):
                self.close()
                self.ready = None
                self._gated = True
                self._display = self._out.status(Text(_printable(f"Checking {title}")))
                self._display.start()
            case NovelChecked(record=record, result=result):
                self.finish()
                self._checked(record, result)

    def finish(self) -> None:
        if self._display is not None:
            self._display.stop()
            self._display = None
        if self._gated:
            return
        for console, text, style in self._held:
            _say(console, text, style=style)
        self._held.clear()

    def close(self) -> None:
        self._gated = False
        self.finish()

    def lead(self, console: Console, text: str, style: str | None = None) -> None:
        self.finish()
        _say(console, text, style=style)
        self.close()

    def _line(self, console: Console, text: str) -> None:
        if self._gated:
            self._held.append((console, text, None))
        else:
            _say(console, text)

    def _checked(self, record: NovelRecord, result: NovelResult) -> None:
        if result.skip is not None:
            self.lead(*self._skipped(record, result.title, result.skip))
            return
        led = self._gated
        if led:
            self.lead(*self._first(result, record.novel))
        path = record.book_path or Path()
        _report(result, self, record.novel, path, "", self._out, self._err, led=led)

    def _skipped(
        self, record: NovelRecord, title: str, skip: Skip
    ) -> tuple[Console, str, str | None]:
        match skip:
            case NoBook():
                address = shlex.quote(record.novel.url)
                text = f"no book to update. To make one, type: {PROG} {address}"
                return self._out, f"{title}: {text}", None
            case NotOwnFile(path=path):
                text = (
                    f"{shown(path)} exists and this tool did not write it for this"
                    " novel. The book was not updated."
                )
            case Unreadable(path=path, reason=reason):
                text = (
                    f"{shown(path)} cannot be read: {reason}. The book was not updated."
                )
            case HostStopped(host=host):
                text = f"not checked. The tool sends no more requests to {host} in this run."
            case Gone():
                return self._out, f"{title}: not in your library now.", None
            case OpenFailed():
                text = _open_error(skip)
        return self._err, f"{title}: {text}", "red"

    def _first(
        self, result: NovelResult, novel: Novel
    ) -> tuple[Console, str, str | None]:
        total = self.ready.total if self.ready is not None else None
        text = _stop_text(result, total, novel)
        if isinstance(result.stop, Interrupted) and text is not None:
            return self._err, text, None
        if text is not None:
            return self._err, f"{result.title}: {text}", "red"
        if result.book is not None and not result.book.changed:
            return (
                self._out,
                f"{result.title}: no new chapters. The book did not change.",
                None,
            )
        return self._out, f"{result.title}: no new chapters.", None

    def _ready(self, ready: NovelReady) -> None:
        updating = self._gated
        if updating and ready.todo:
            chapters = (
                "1 new chapter" if ready.todo == 1 else f"{ready.todo} new chapters"
            )
            ranges = format_ranges(ready.todo_positions)
            self.lead(self._out, f"{ready.title}: {chapters} ({ranges}).")
        position = 0
        for first, count in _groups(ready.diff.inserted):
            chapters = "1 chapter" if count == 1 else f"{count} chapters"
            them = "it" if count == 1 else "them"
            self._line(
                self._out,
                f"The site added {chapters} before chapter {first - position}."
                f" The book has {them} in the correct place.",
            )
            position += count
        if ready.diff.gone:
            gone = ready.diff.gone
            chapters = "1 chapter is" if gone == 1 else f"{gone} chapters are"
            them = "it" if gone == 1 else "them"
            self._line(
                self._out,
                f"{chapters} no longer on the site. The book keeps {them}.",
            )
        if not ready.todo:
            return
        if not updating:
            self._say_todo(ready)
        self._start("Chapters", ready.total, ready.stored)

    def _say_todo(self, ready: NovelReady) -> None:
        minutes = round(ready.todo * self._seconds / 60)
        about = (
            "" if minutes == 0 else f" (about {minutes} minute{'s' * (minutes != 1)})"
        )
        if ready.stored:
            text = f"{ready.title} (in your library): {ready.todo} of {ready.total}"
            count = ready.total
        else:
            text = f"{ready.title}: {ready.todo}"
            count = ready.todo
        chapters = "chapter" if count == 1 else "chapters"
        _say(self._out, f"{text} {chapters} to download{about}.")

    def _start(
        self, label: str, total: int, done: int, *, transient: bool = False
    ) -> None:
        progress = Progress(
            TextColumn(label),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            TimeRemainingColumn(),
            TextColumn("{task.description}", markup=False),
            console=self._out,
            transient=transient,
        )
        progress.add_task("", total=total, completed=done)
        progress.start()
        self._display = progress

    def _update(self, done: int, title: str) -> None:
        if isinstance(self._display, Progress):
            task = self._display.task_ids[0]
            self._display.update(task, completed=done, description=_printable(title))


def _groups(positions: Sequence[int]) -> list[tuple[int, int]]:
    groups: list[list[int]] = []
    for position in positions:
        if groups and position == groups[-1][0] + groups[-1][1]:
            groups[-1][1] += 1
        else:
            groups.append([position, 1])
    return [(first, count) for first, count in groups]


_USAGE = """%(prog)s [NOVEL ...] [-c SPEC] [-o PATH] [--source NAME] [--delay SECONDS]
       %(prog)s --update [--delay SECONDS]
       %(prog)s --list
       %(prog)s --forget NOVEL ...
       %(prog)s --version"""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error(_printable(message))


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog=PROG,
        usage=_USAGE,
        description="Download a web novel and write it as an EPUB file.",
    )
    parser.add_argument(
        "novel",
        nargs="*",
        metavar="NOVEL",
        help="the novel name, or the novel address",
    )
    parser.add_argument(
        "-c",
        "--chapters",
        metavar="SPEC",
        help=f"the chapters to download: {SELECTION_FORMS} (default: the selection"
        " that the library remembers for the novel, else the answer to a question"
        " when the input is a terminal and no chapter of the novel is stored,"
        " else all)",
    )
    parser.add_argument(
        "-o",
        "--output",
        metavar="PATH",
        help="a directory, or a file path that ends in .epub (default: the current directory)",
    )
    parser.add_argument(
        "--source",
        metavar="NAME",
        help="search only this source for a novel name (default: each source)",
    )
    parser.add_argument(
        "--delay",
        metavar="SECONDS",
        type=_delay,
        help=f"the least time between the starts of two requests (default: {DEFAULT_DELAY})",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="download the new chapters of each novel in the library",
    )
    parser.add_argument(
        "--list", action="store_true", help="show the novels in the library"
    )
    parser.add_argument(
        "--forget",
        action="store_true",
        help="remove a novel from the library, by its title or by its number in the"
        " table of --list",
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    return parser


def _delay(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a number") from None
    if not 0 <= seconds < float("inf"):
        raise argparse.ArgumentTypeError("the delay must be zero or more seconds")
    return seconds


def _usage_error(err: Console, message: str) -> int:
    for line in _parser().format_usage().rstrip().splitlines():
        _say(err, line)
    _say(err, f"{PROG}: error: {message}", style="red")
    return 2


class _Answer(Prompt):
    prompt_suffix = " "


def choose(hits: Sequence[Hit], out: Console, err: Console) -> Hit:
    numbers = [str(number) for number in range(1, len(hits) + 1)]
    while True:
        answer = _Answer.ask(
            "Which novel? Type a number, or press Enter for 1:", console=out
        )
        number = answer or "1"
        if number in numbers:
            return hits[numbers.index(number)]
        _say(err, f'"{answer}" is not a number of the list.', style="red")


def _list_hits(
    found: Candidates,
    text: str,
    engines: Sequence[Searchable],
    store: Store,
    interactive: bool,
    out: Console,
) -> None:
    results = f'Results for "{found.query}":'
    if found.query == full_query(text):
        _say(out, results)
    elif len(engines) == 1:
        _say(out, f'{engines[0].name.capitalize()} has no title "{text}". {results}')
    else:
        _say(out, f'No site has the title "{text}". {results}')
    rows = [
        (
            str(number),
            _printable(hit.title),
            _printable(", ".join(hit.authors)),
            _printable(hit.latest),
        )
        for number, hit in enumerate(found.hits, 1)
    ]
    marks = [_MARK if store.novel_at(hit.url) else "" for hit in found.hits]
    lines = _columns(rows, marks, out.width if interactive else None)
    indent = " " * len(_GAPS[0] + rows[-1][0] + _GAPS[1])
    for line, hit in zip(lines, found.hits, strict=True):
        _say(out, line)
        if not interactive:
            _say(out, indent + hit.url)


_GAPS = ("  ", "  ", "    ", "   ")
_MARK = " (in your library)"


def _columns(
    rows: Sequence[tuple[str, ...]], marks: Sequence[str], width: int | None
) -> list[str]:
    widths = [max(cell_len(row[column]) for row in rows) for column in range(4)]
    widths[1] = max(cell_len(row[1] + mark) for row, mark in zip(rows, marks))
    reserve = max(cell_len(mark) for mark in marks)

    def value(column: int) -> int:
        return widths[column] - (reserve if column == 1 else 0)

    if width is not None:
        room = width - sum(len(gap) for gap in _GAPS) - widths[0]
        while sum(widths[1:]) > room and max(map(value, range(1, 4))) > 1:
            widths[max(range(1, 4), key=value)] -= 1
    lines = []
    for row, mark in zip(rows, marks, strict=True):
        title = _cut(row[1], widths[1] - cell_len(mark)) + mark
        cells = (row[0], title, *row[2:])
        line = "".join(
            gap + set_cell_size(_cut(cell, size), size)
            for gap, cell, size in zip(_GAPS, cells, widths)
        ).rstrip()
        if width is not None and cell_len(line) > width:
            line = _cut(line, width)
        lines.append(line)
    return lines


def _cut(text: str, size: int) -> str:
    if cell_len(text) <= size:
        return text
    return set_cell_size(text, size - 1) + "\N{HORIZONTAL ELLIPSIS}"


def _no_hit(text: str, engines: Sequence[Searchable]) -> str:
    subject = (
        f"{engines[0].name.capitalize()} has no novel"
        if len(engines) == 1
        else "No site has a novel"
    )
    return (
        f'{subject} that matches "{text}". Examine the spelling,'
        " or paste the address of the novel from your browser."
    )


def _novel_panel(novel: Novel, total: int) -> Panel:
    facts = Table.grid(padding=(0, 2))
    facts.add_column(style="bold")
    facts.add_column()
    for label, value in (
        ("Author", ", ".join(novel.authors)),
        ("Status", novel.status or ""),
        ("Genres", ", ".join(novel.genres)),
        ("Chapters", str(total)),
        ("Source", f"{novel.source} ({novel.url})"),
    ):
        facts.add_row(label, Text(_printable(value or "not given")))
    return Panel(
        facts,
        title=Text(_printable(novel.title), style="bold"),
        title_align="left",
        expand=False,
    )


def _ask_for_chapters(total: int, out: Console, err: Console) -> ChapterSelection:
    _say(out, f"Chapters to download: {SELECTION_FORMS}.")
    while True:
        answer = Prompt.ask("Chapters", default="all", console=out)
        try:
            selection = ChapterSelection.parse(answer)
            selection.resolve(total)
        except SelectionError as error:
            _say(err, str(error), style="red")
        else:
            return selection


def _say(console: Console, message: str, style: str | None = None) -> None:
    # Text keeps brackets in titles and paths literal. soft_wrap keeps a path or a command on one line.
    console.print(Text(_printable(message), style=style or ""), soft_wrap=True)


def _printable(text: str) -> str:
    return "".join(
        character if _shown(character) else "\N{REPLACEMENT CHARACTER}"
        for character in text
    )


def _shown(character: str) -> bool:
    return (
        character.isprintable()
        or unicodedata.category(character) == "Zs"
        or character in _JOINERS
    )
