from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Protocol

from lightnovel_get.fetch import Fetcher
from lightnovel_get.model import Chapter, Novel


class SourceError(Exception):
    pass


class ParseError(SourceError):
    """The page layout of the site did not match the parser."""

    def __init__(self, url: str, reason: str) -> None:
        super().__init__(f"{url}: {reason}")
        self.url = url
        self.reason = reason


class Source(Protocol):
    name: str

    def matches(self, url: str) -> bool:
        """Tell if the address belongs to this site."""
        ...

    def url_for(self, name: str) -> str:
        """Give the novel address for a novel name that the user typed."""
        ...

    def novel(self, url: str) -> Novel:
        """Read the novel page. Raises FetchError or ParseError."""
        ...

    def chapters(self, novel: Novel, numbers: Sequence[int]) -> Iterator[Chapter]:
        """Yield the chapters in ascending number order, one fetch at a time.

        The caller saves the chapters that came before a FetchError or a ParseError.
        """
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
