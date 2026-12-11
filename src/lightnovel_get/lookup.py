from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from lightnovel_get.sources import (
    Hit,
    Searchable,
    Source,
    SourceError,
    source_for,
    source_named,
)
from lightnovel_get.store import NovelRecord, Store, norm

MAX_CANDIDATES = 5
_SEPARATORS = re.compile(r"[-_\s]+")


@dataclass(frozen=True)
class InLibrary:
    record: NovelRecord


@dataclass(frozen=True)
class AtUrl:
    source: Source
    url: str


@dataclass(frozen=True)
class Candidates:
    query: str
    hits: tuple[Hit, ...]


@dataclass(frozen=True)
class NotFound:
    query: str
    tried: tuple[str, ...]


Resolution = InLibrary | AtUrl | Candidates | NotFound


def find(
    text: str, store: Store, sources: Sequence[Source], source_name: str | None
) -> Resolution:
    if "://" in text:
        return AtUrl(source_for(text, sources), text)
    address = f"https://{text}"
    for source in sources:
        if source.matches(address):
            return AtUrl(source, address)
    if source_name is not None:
        source_named(source_name, sources)
    record = store.novel_for(text, source_name)
    if record is not None:
        return InLibrary(record)
    engines = searched(sources, source_name)
    full = full_query(text)
    tried: list[str] = []
    for query in [full, *relaxed_queries(full)] if full else []:
        tried.append(query)
        hits = [hit for engine in engines for hit in engine.search(query)]
        if hits:
            return _result(text, query, hits, store, sources)
    return NotFound(full, tuple(tried))


def full_query(text: str) -> str:
    return _SEPARATORS.sub(" ", text).strip()


def searched(sources: Sequence[Source], source_name: str | None) -> list[Searchable]:
    chosen = [source_named(source_name, sources)] if source_name else sources
    engines: list[Searchable] = [
        source for source in chosen if isinstance(source, Searchable)
    ]
    if not engines:
        subject = f"'{source_name}' has no" if source_name else "no source has a"
        raise SourceError(f"{subject} search. Give the address of the novel.")
    return engines


def _result(
    text: str,
    query: str,
    hits: Sequence[Hit],
    store: Store,
    sources: Sequence[Source],
) -> AtUrl | Candidates:
    wanted = norm(text)
    exact = [hit for hit in hits if wanted and norm(hit.title) == wanted]
    if len(exact) == 1:
        return AtUrl(source_named(exact[0].source, sources), exact[0].url)
    ranked = rank(text, hits)
    stored = [hit for hit in ranked if store.novel_at(hit.url) is not None]
    rest = [hit for hit in ranked if hit not in stored]
    return Candidates(query, tuple((stored + rest)[:MAX_CANDIDATES]))


def rank(query: str, hits: Sequence[Hit]) -> list[Hit]:
    wanted = norm(query)
    return sorted(
        hits,
        key=lambda hit: SequenceMatcher(None, wanted, norm(hit.title)).ratio(),
        reverse=True,
    )


def relaxed_queries(query: str) -> list[str]:
    words = list(dict.fromkeys(norm(query).split()))
    if len(words) < 2:
        return []
    return sorted(words, key=len, reverse=True)[:2]
