from __future__ import annotations

import argparse
import re
import shlex
import sys
import unicodedata
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlsplit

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
from rich.table import Table
from rich.text import Text

from lightnovel_get import __version__
from lightnovel_get.epub import Book, BookChapter, cover_from_bytes, write_epub
from lightnovel_get.fetch import (
    BlockedError,
    BotCheckError,
    Fetcher,
    FetchError,
    LoginWallError,
    NotFoundError,
    RobotsError,
    Waiting,
    same_origin,
)
from lightnovel_get.model import (
    SELECTION_FORMS,
    ChapterRef,
    ChapterSelection,
    Cover,
    Listed,
    Novel,
    Paged,
    SelectionError,
    Toc,
    format_ranges,
    toc_total,
)
from lightnovel_get.sources import (
    ParseError,
    Source,
    SourceError,
    default_sources,
    source_for,
    source_named,
)
from lightnovel_get.toc import page_of, place

PROG = "lightnovel-get"
DEFAULT_DELAY = 1.0

_ILLEGAL_IN_FILE_NAMES = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_JOINERS = "\N{ZERO WIDTH NON-JOINER}\N{ZERO WIDTH JOINER}"


Stop = FetchError | SourceError | KeyboardInterrupt


def main(
    argv: Sequence[str] | None = None,
    *,
    make_sources: Callable[[Fetcher], Sequence[Source]] = default_sources,
) -> int:
    out = Console(highlight=False)
    err = Console(stderr=True, highlight=False)
    try:
        return _run(argv, make_sources, out, err)
    except KeyboardInterrupt:
        _say(err, "Stopped. Nothing was saved.")
        return 130
    except EOFError:
        _say(err, "The input ended before an answer. Nothing was saved.")
        return 1


def _run(
    argv: Sequence[str] | None,
    make_sources: Callable[[Fetcher], Sequence[Source]],
    out: Console,
    err: Console,
) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    interactive = sys.stdin.isatty()

    selection: ChapterSelection | None = None
    if args.chapters is not None:
        try:
            selection = ChapterSelection.parse(args.chapters)
        except SelectionError as error:
            return _usage_error(parser, err, f"--chapters: {error}")
    elif not interactive:
        selection = ChapterSelection.parse("all")

    name = args.novel
    if name is None:
        if not interactive:
            return _usage_error(parser, err, "give a novel name or a novel address")
        while not name:
            name = Prompt.ask("Novel name or address", console=out).strip()

    fetcher = Fetcher(delay=args.delay, on_wait=lambda wait: _say(out, _explain(wait)))
    try:
        source, url = _locate(name, args.source, make_sources(fetcher))
    except SourceError as error:
        return _usage_error(parser, err, str(error))

    try:
        with out.status(Text(_printable(f"Loading {url}"))):
            novel, toc = source.novel(url)
    except (FetchError, SourceError) as error:
        _say(err, _explain(error), style="red")
        if isinstance(error, NotFoundError):
            _say(
                err,
                "Make sure that the novel name is correct, or give the novel address.",
            )
        return 1
    total = toc_total(toc)
    out.print(_novel_panel(novel, total))

    if selection is None:
        selection = _ask_for_chapters(total, out, err)
    try:
        numbers = selection.resolve(total)
    except SelectionError as error:
        return _usage_error(parser, err, f"--chapters: {error}")

    output = Path(args.output) if args.output is not None else Path()
    target = _target(output, novel, numbers, numbers, total)
    if interactive and target.exists():
        question = Text(_printable(f"{target} exists. Overwrite it?"))
        if not Confirm.ask(question, default=False, console=out):
            _say(out, "Nothing was saved.")
            return 1

    blocked: BlockedError | None = None
    try:
        cover = _download_cover(fetcher, novel, err)
    except (BotCheckError, LoginWallError) as error:
        cover, blocked = None, error
    chapters = _ChapterList(toc)
    if blocked is None:
        done, stop = _download(source, chapters, numbers, out)
    else:
        done, stop = [], blocked
    if stop is None and len(done) < len(numbers):
        total = chapters.end
        try:
            numbers = selection.resolve(total)
        except SelectionError as error:
            return _usage_error(parser, err, f"--chapters: {error}")

    saved = numbers[: len(done)]
    remaining = numbers[len(saved) :]
    if done:
        target = _target(output, novel, saved, numbers, total)
        try:
            write_epub(_book(novel, done, cover, total), target)
        except OSError as error:
            _say(err, f"The file {target} was not written: {error}", style="red")
            return 1
    if stop is None:
        _say(out, _summary(target, len(done)), style="green")
        return 0

    if isinstance(stop, KeyboardInterrupt):
        exit_code = 130
        _say(
            err,
            f"Stopped by Ctrl-C before chapter {remaining[0]} was done.",
            style="red",
        )
    else:
        exit_code = 1
        subject = "The cover" if blocked else f"Chapter {remaining[0]}"
        _say(err, f"{subject} stopped the run. {_explain(stop)}", style="red")
    if done:
        _say(out, _summary(target, len(done)))
    else:
        _say(err, "Nothing was saved.")
    _say(err, "To continue with the remaining chapters, run this command:")
    _say(err, _continue_command(novel, remaining, args.output, args.delay))
    return exit_code


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error(_printable(message))


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog=PROG,
        usage="%(prog)s [NOVEL] [-c SPEC] [-o PATH] [--source NAME] [--delay SECONDS] [--version]",
        description="Download a web novel and write it as an EPUB file.",
    )
    parser.add_argument(
        "novel",
        nargs="?",
        metavar="NOVEL",
        help="the novel address, or the novel name as the source site writes it",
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
        help="the source site for a novel name (default: the first source)",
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


def _locate(
    name: str, source_name: str | None, sources: Sequence[Source]
) -> tuple[Source, str]:
    if "://" in name:
        return source_for(name, sources), name
    address = f"https://{name}"
    for source in sources:
        if source.matches(address):
            return source, address
    source = source_named(source_name, sources) if source_name else sources[0]
    return source, source.url_for(name)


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


def _target(
    output: Path,
    novel: Novel,
    saved: Sequence[int],
    selected: Sequence[int],
    total: int,
) -> Path:
    """The file for the saved chapters. A file name the user gave is kept for a full download."""
    named = _names_a_file(output)
    if named and len(saved) == len(selected):
        return output
    directory = output.parent if named else output
    stem = output.stem if named else _file_stem(novel.title)
    if not named and len(saved) == total:
        return directory / f"{stem}.epub"
    return directory / f"{stem} ({format_ranges(saved)}).epub"


def _names_a_file(output: Path) -> bool:
    return output.suffix.lower() == ".epub" and not output.is_dir()


def _file_stem(title: str) -> str:
    return _ILLEGAL_IN_FILE_NAMES.sub("", title).strip(" .") or "novel"


def _download_cover(fetcher: Fetcher, novel: Novel, err: Console) -> Cover | None:
    url = novel.cover_url
    if not url:
        return None
    try:
        cover = cover_from_bytes(fetcher.content(url))
    except (BotCheckError, LoginWallError) as error:
        try:
            on_novel_origin = same_origin(error.url, novel.url)
        except FetchError:
            on_novel_origin = True
        if on_novel_origin:
            raise
        reason = _explain(error)
    except RobotsError as error:
        reason = (
            f"The cover address is {error.url}. "
            f"The robots.txt file of {urlsplit(error.url).hostname} {error.reason}."
        )
    except FetchError as error:
        reason = _explain(error)
    else:
        if cover is not None:
            return cover
        reason = f"The file {url} is not a JPEG, PNG, GIF or WebP image."
    _say(err, f"Warning: the book will have no cover. {reason}", style="yellow")
    return None


def _book(
    novel: Novel, chapters: Sequence[BookChapter], cover: Cover | None, total: int
) -> Book:
    return Book(
        identifier=novel.url,
        title=novel.title,
        language="en",
        authors=novel.authors,
        genres=novel.genres,
        status=novel.status,
        description=novel.description,
        source_url=novel.url,
        cover=cover,
        chapters=tuple(chapters),
        total=total,
    )


def _download(
    source: Source, chapters: _ChapterList, numbers: Sequence[int], out: Console
) -> tuple[list[BookChapter], Stop | None]:
    done: list[BookChapter] = []
    progress = Progress(
        TextColumn("Chapters"),
        BarColumn(),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        TimeRemainingColumn(),
        TextColumn("{task.description}", markup=False),
        console=out,
    )
    try:
        if chapters.ref(numbers[0]) is None:
            return done, None
        with progress:
            task = progress.add_task("", total=len(numbers))
            for number in numbers:
                ref = chapters.ref(number)
                if ref is None:
                    progress.update(task, total=len(done))
                    break
                body = source.clean(source.chapter(ref), ref.url)
                done.append(BookChapter(f"chapter-{number:05d}.xhtml", ref.title, body))
                progress.update(task, advance=1, description=_printable(ref.title))
    except (FetchError, SourceError, KeyboardInterrupt) as stop:
        return done, stop
    return done, None


class _ChapterList:
    """The chapter list as far as the run has read it. A number past its end has no chapter."""

    def __init__(self, toc: Toc) -> None:
        if isinstance(toc, Listed):
            toc = Paged(len(toc.refs), 1, toc.refs, toc.refs, lambda page: ())
        self._toc = toc
        self._pages = {1: toc.first_page, toc.page_count: toc.last_page}
        self._placed = place(self._pages, toc.page_size)

    @property
    def end(self) -> int:
        return max(self._placed, default=0)

    def ref(self, number: int) -> ChapterRef | None:
        toc = self._toc
        for page in range(page_of(number, toc.page_size), toc.page_count + 1):
            if number in self._placed:
                break
            if page not in self._pages:
                self._pages[page] = toc.read_page(page)
                self._placed = place(self._pages, toc.page_size)
        return self._placed.get(number)


def _summary(path: Path, count: int) -> str:
    chapters = f"{count} chapter" if count == 1 else f"{count} chapters"
    return f"Saved {path} ({chapters}, {decimal(path.stat().st_size)})"


def _continue_command(
    novel: Novel, remaining: Sequence[int], output: str | None, delay: float
) -> str:
    ranges = format_ranges(remaining)
    command = [PROG, novel.url, "--chapters", ranges]
    if output is not None:
        path = Path(output)
        if _names_a_file(path):
            path = path.with_name(f"{path.stem} ({ranges}).epub")
        command += ["--output", str(path)]
    if delay != DEFAULT_DELAY:
        command += ["--delay", f"{delay:g}"]
    return shlex.join(command)


def _explain(error: FetchError | SourceError | Waiting) -> str:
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
    if isinstance(error, NotFoundError):
        return f"The page {error.url} does not exist."
    if isinstance(error, FetchError):
        return f"The request for {error.url} failed: {error.reason}."
    if isinstance(error, ParseError):
        return (
            f"The page {error.url} does not have the expected layout: {error.reason}."
        )
    return str(error)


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
