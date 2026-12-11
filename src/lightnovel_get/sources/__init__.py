from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from lightnovel_get.fetch import Fetcher
from lightnovel_get.model import ChapterRef, Novel, Toc


class SourceError(Exception):
    pass


class ParseError(SourceError):
    """The page layout of the site did not match the parser."""

    def __init__(self, url: str, reason: str) -> None:
        super().__init__(f"{url}: {reason}")
        self.url = url
        self.reason = reason


@dataclass(frozen=True)
class Hit:
    """One result row of a search.

    The texts are as the site gives them, with each run of white space as one space.
    """

    title: str
    url: str
    source: str
    authors: tuple[str, ...] = ()
    latest: str = ""


class Source(Protocol):
    name: str

    def matches(self, url: str) -> bool:
        """Tell if the address belongs to this site."""
        ...

    def url_for(self, name: str) -> str:
        """Give the novel address for a novel name that the user typed."""
        ...

    def novel(self, url: str) -> tuple[Novel, Toc]:
        """Raises FetchError or ParseError."""
        ...

    def chapter(self, ref: ChapterRef) -> str:
        """Give the content element of the chapter, not cleaned. Raises FetchError or ParseError."""
        ...

    def clean(self, raw: str, url: str) -> str:
        """Make the book text from a content element. Reads no state. Raises ParseError when no text stays."""
        ...


@runtime_checkable
class Searchable(Protocol):
    name: str

    def search(self, query: str) -> Sequence[Hit]:
        """Fetch at most one search page for the query. Raises FetchError."""
        ...


def default_sources(fetcher: Fetcher) -> tuple[Source, ...]:
    # Imported here because each source module imports its error types from this module.
    from lightnovel_get.sources.novelfull import NovelfullSource

    return (NovelfullSource(fetcher),)


def source_for(url: str, sources: Sequence[Source]) -> Source:
    for source in sources:
        if source.matches(url):
            return source
    raise SourceError(f"No source supports {url}. Sources: {_names(sources)}.")


def source_named(name: str, sources: Sequence[Source]) -> Source:
    for source in sources:
        if source.name == name:
            return source
    raise SourceError(f"'{name}' is not a source. Sources: {_names(sources)}.")


def _names(sources: Sequence[Source]) -> str:
    return ", ".join(source.name for source in sources)
