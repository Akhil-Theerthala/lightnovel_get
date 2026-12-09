from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from lightnovel_get.model import ChapterRef, Paged, toc_total


def page_of(position: int, page_size: int) -> int:
    return (position - 1) // page_size + 1


def place(
    pages: Mapping[int, Sequence[ChapterRef]], page_size: int
) -> dict[int, ChapterRef]:
    placed: dict[int, ChapterRef] = {}
    seen: set[str] = set()
    position = 0
    for page in sorted(pages):
        follows_a_given_page = page - 1 in pages
        if not follows_a_given_page:
            position = (page - 1) * page_size
        for ref in pages[page]:
            if ref.key not in seen:
                seen.add(ref.key)
                position += 1
                placed[position] = ref
    return placed


@dataclass(frozen=True)
class ReadPages:
    pages: tuple[int, ...]


@dataclass(frozen=True)
class ReadAll:
    pass


PagePlan = ReadPages | ReadAll


def plan_pages(
    snapshot: Mapping[int, str], toc: Paged, wanted: Sequence[int]
) -> PagePlan:
    fresh = place({1: toc.first_page, toc.page_count: toc.last_page}, toc.page_size)
    total = toc_total(toc)
    if any(position > total for position in snapshot) or any(
        snapshot.get(position, ref.key) != ref.key for position, ref in fresh.items()
    ):
        return ReadAll()
    pages = {
        page_of(position, toc.page_size)
        for position in wanted
        if position not in snapshot
    }
    if snapshot:
        pages.add(page_of(max(snapshot), toc.page_size))
    return ReadPages(tuple(sorted(page for page in pages if 1 < page < toc.page_count)))
