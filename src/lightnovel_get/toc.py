from __future__ import annotations

from collections.abc import Mapping, Sequence

from lightnovel_get.model import ChapterRef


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
