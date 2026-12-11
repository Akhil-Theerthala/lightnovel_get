from __future__ import annotations

import argparse
import sys
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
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
from lightnovel_get.epub import book_identifier, book_path, read_identity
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
    Context,
    CoverBlocked,
    Event,
    Failed,
    Interrupted,
    LayoutChanged,
    ListPage,
    NovelReady,
    NovelResult,
    Opened,
    StoreFailed,
    Warned,
    download,
    exit_code,
    explain,
    open_novel,
    shown,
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
from lightnovel_get.store import Store, StoreError, default_home

PROG = "lightnovel-get"
DEFAULT_DELAY = 1.0

_JOINERS = "\N{ZERO WIDTH NON-JOINER}\N{ZERO WIDTH JOINER}"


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
    parser = _parser()
    args = parser.parse_intermixed_args(argv)
    interactive = sys.stdin.isatty()

    selection: ChapterSelection | None = None
    if args.chapters is not None:
        try:
            selection = ChapterSelection.parse(args.chapters)
        except SelectionError as error:
            return _usage_error(parser, err, f"--chapters: {error}")

    text = " ".join(args.novel)
    if not full_query(text):
        if not interactive:
            return _usage_error(parser, err, "give a novel name or a novel address")
        while not full_query(text):
            text = Prompt.ask("Novel name or address", console=out).strip()
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return _usage_error(
            parser, err, "the novel name has a character that is not UTF-8"
        )

    folder = home if home is not None else default_home()
    try:
        store = Store.open(folder)
    except StoreError as error:
        _say(err, str(error), style="red")
        return 1
    sink = ConsoleSink(out, err, max(args.delay, MIN_DELAY))
    fetcher = Fetcher(delay=args.delay, lock_dir=folder / "locks", on_wait=sink)
    try:
        chosen = False
        try:
            sources = make_sources(fetcher)
            with sink.status(f'Searching for "{text}"'):
                found = find(text, store, sources, args.source)
            match found:
                case InLibrary(record=record):
                    url = record.novel.url
                    source = source_for(url, sources)
                case AtUrl(source=source, url=url):
                    pass
                case Candidates():
                    engines = searched(sources, args.source)
                    _list_hits(found, text, engines, store, interactive, out)
                    if not interactive:
                        _say(err, "Give the address of the novel.")
                        return 2
                    hit = choose(found.hits, out, err)
                    source = source_named(hit.source, sources)
                    url = hit.url
                    chosen = True
                case NotFound():
                    _say(err, _no_hit(text, searched(sources, args.source)))
                    return 1
        except (FetchError, ParseError) as error:
            _say(err, explain(error), style="red")
            return 1
        except SourceError as error:
            return _usage_error(parser, err, str(error))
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
        return _get(parser, args, opened, selection, interactive, ctx, sink, out, err)
    except StoreError as error:
        _say(err, str(error), style="red")
        return 1
    finally:
        fetcher.close()
        store.close()


def _get(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    opened: Opened,
    selection: ChapterSelection | None,
    interactive: bool,
    ctx: Context,
    sink: ConsoleSink,
    out: Console,
    err: Console,
) -> int:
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
        return _usage_error(parser, err, f"--chapters: {error}")

    output = Path(args.output) if args.output is not None else Path()
    path = book_path(output, record.novel.title, selection).absolute()
    identifier = book_identifier(record.novel.url, selection)
    refused = _examine(path, identifier, interactive, out, err)
    if refused is not None:
        return refused

    try:
        result = download(opened, selection, path, ctx)
    except SelectionError as error:
        return _usage_error(parser, err, f"--chapters: {error}")
    finally:
        sink.finish()
    _report(result, sink, record.novel, path, again, out, err)
    return exit_code([result])


class _YesNo(Confirm):
    prompt_suffix = " "


def _examine(
    path: Path, identifier: str, interactive: bool, out: Console, err: Console
) -> int | None:
    if not path.exists():
        return None
    identity = read_identity(path)
    if identity is not None and identity[0] == identifier:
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
) -> None:
    stop = result.stop
    total = sink.ready.total if sink.ready is not None else None
    hint = False
    for number, _ in result.failed:
        note = " The book has a note in its place." if number in result.noted else ""
        _say(err, f"Chapter {number} has no text on the site.{note}", style="yellow")
    match stop:
        case Interrupted():
            if total is None:
                _say(err, "Stopped.")
            else:
                stored = (
                    f"{result.done} of {total} chapters are stored on this computer."
                )
                _say(err, f"Stopped. {stored}")
            hint = True
        case (
            Failed(error=error, position=position)
            | Blocked(error=error, position=position)
        ):
            subject = (
                "" if position is None else f"Chapter {position} stopped the run. "
            )
            _say(err, subject + explain(error), style="red")
            hint = isinstance(stop, Failed) and type(error) is FetchError
        case LayoutChanged(count=count):
            host = urlsplit(novel.url).hostname
            _say(
                err,
                f"{count} chapters in a row had no text. The page layout of {host}"
                " has probably changed, and this version of the tool cannot read it.",
                style="red",
            )
        case StoreFailed(error=error):
            _say(err, str(error), style="red")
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
    elif stop is not None and not result.done:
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


class ConsoleSink:
    def __init__(self, out: Console, err: Console, seconds: float) -> None:
        self._out = out
        self._err = err
        self._seconds = seconds
        self._display: Progress | Status | None = None
        self._held: list[str] = []
        self.ready: NovelReady | None = None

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
                _say(self._out, explain(event))
            case Warned(text=text):
                # A write to the error console starts on the line of a live display.
                if self._display is None:
                    _say(self._err, text, style="yellow")
                else:
                    self._held.append(text)
            case ListPage(page=page, pages=pages):
                if self._display is None:
                    self._start("List pages", pages, 0, transient=True)
                self._update(page - 1, "")
            case NovelReady():
                self.finish()
                self.ready = event
                self._ready(event)
            case ChapterStored(title=title, done=done):
                self._update(done, title)
            case BookSaved():
                self.finish()

    def finish(self) -> None:
        if self._display is not None:
            self._display.stop()
            self._display = None
        for text in self._held:
            _say(self._err, text, style="yellow")
        self._held.clear()

    def _ready(self, ready: NovelReady) -> None:
        position = 0
        for first, count in _groups(ready.diff.inserted):
            chapters = "1 chapter" if count == 1 else f"{count} chapters"
            them = "it" if count == 1 else "them"
            _say(
                self._out,
                f"The site added {chapters} before chapter {first - position}."
                f" The book has {them} in the correct place.",
            )
            position += count
        if ready.diff.gone:
            gone = ready.diff.gone
            chapters = "1 chapter is" if gone == 1 else f"{gone} chapters are"
            them = "it" if gone == 1 else "them"
            _say(
                self._out,
                f"{chapters} no longer on the site. The book keeps {them}.",
            )
        if not ready.todo:
            return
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
        self._start("Chapters", ready.total, ready.stored)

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


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error(_printable(message))


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog=PROG,
        usage="%(prog)s [NOVEL ...] [-c SPEC] [-o PATH] [--source NAME] [--delay SECONDS] [--version]",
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
        help=f"the chapters to download: {SELECTION_FORMS} (default: all)",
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
        default=DEFAULT_DELAY,
        help=f"the least time between the starts of two requests (default: {DEFAULT_DELAY})",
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


def _usage_error(parser: argparse.ArgumentParser, err: Console, message: str) -> int:
    _say(err, parser.format_usage().rstrip())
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
            line = _cut(line, max(width, 1))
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
