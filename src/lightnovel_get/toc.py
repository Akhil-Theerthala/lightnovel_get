from __future__ import annotations

from collections.abc import Mapping, Sequence

from lightnovel_get.model import ChapterRef


def page_of(position: int, page_size: int) -> int:
    return (position - 1) // page_size + 1


def place(
    pages: Mapping[int, Sequence[ChapterRef]], page_size: int
) -> dict[int, ChapterRef]:
    """Number the references of the pages by position, and keep the first reference of a key.

    The count goes on with no gap through pages that follow each other. A page
    after a page that is not given starts at its first position.
    """
    placed: dict[int, ChapterRef] = {}
    seen: set[str] = set()
    position = 0
    for page in sorted(pages):
        if page - 1 not in pages:
            position = (page - 1) * page_size
        for ref in pages[page]:
            if ref.key not in seen:
                seen.add(ref.key)
                position += 1
                placed[position] = ref
    return placed
