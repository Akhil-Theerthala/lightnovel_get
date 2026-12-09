from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum

SELECTION_FORMS = "all, or a list such as 1-50, 60, 100-, -20"

_SINGLE = re.compile(r"[0-9]+")
_RANGE = re.compile(r"([0-9]*)\s*-\s*([0-9]*)")
_COVER_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
}


class Access(StrEnum):
    FREE = "free"
    LOCKED = "locked"


@dataclass(frozen=True)
class Novel:
    title: str
    url: str
    authors: tuple[str, ...]
    genres: tuple[str, ...]
    status: str | None
    description: str
    cover_url: str | None
    source: str


@dataclass(frozen=True)
class ChapterRef:
    # The path of the chapter address, or the chapter id of the site. Never a position.
    key: str
    url: str
    title: str
    access: Access = Access.FREE


@dataclass(frozen=True)
class Listed:
    refs: tuple[ChapterRef, ...]


@dataclass(frozen=True)
class Paged:
    page_size: int
    page_count: int
    first_page: tuple[ChapterRef, ...]
    last_page: tuple[ChapterRef, ...]
    read_page: Callable[[int], tuple[ChapterRef, ...]] = field(
        compare=False, repr=False
    )


Toc = Listed | Paged


def toc_total(toc: Toc) -> int:
    match toc:
        case Listed(refs=refs):
            return len(refs)
        case Paged(page_size=size, page_count=count, last_page=last):
            return (count - 1) * size + len(last)


class State(StrEnum):
    PENDING = "pending"
    DONE = "done"
    LOCKED = "locked"
    FAILED = "failed"


def on_listed(state: State | None, access: Access) -> State:
    if state is State.DONE:
        return State.DONE
    if access is Access.LOCKED:
        return State.LOCKED
    if state is State.FAILED:
        return State.FAILED
    return State.PENDING


@dataclass(frozen=True)
class Cover:
    data: bytes
    media_type: str

    @property
    def file_name(self) -> str:
        return f"cover.{_COVER_EXTENSIONS[self.media_type]}"


class SelectionError(ValueError):
    pass


@dataclass(frozen=True)
class ChapterSelection:
    # Inclusive spans. An end of None means "to the last chapter".
    spans: tuple[tuple[int, int | None], ...]

    @classmethod
    def parse(cls, text: str) -> ChapterSelection:
        if text.strip().lower() == "all":
            return cls(((1, None),))
        return cls(tuple(_parse_span(item.strip()) for item in text.split(",")))

    def resolve(self, count: int) -> list[int]:
        numbers = sorted(
            {
                number
                for start, end in self.spans
                for number in range(
                    start, (count if end is None else min(end, count)) + 1
                )
            }
        )
        if not numbers:
            raise SelectionError(f"The selection has no chapter in 1-{count}.")
        return numbers

    def label(self) -> str:
        if self.spans == ((1, None),):
            return "all"
        return ", ".join(
            str(start) if start == end else f"{start}-{'' if end is None else end}"
            for start, end in self.spans
        )

    @property
    def is_open(self) -> bool:
        return any(end is None for _, end in self.spans)


def _parse_span(item: str) -> tuple[int, int | None]:
    end: int | None
    if _SINGLE.fullmatch(item):
        start = end = int(item)
    elif (match := _RANGE.fullmatch(item)) and any(match.groups()):
        start = int(match[1]) if match[1] else 1
        end = int(match[2]) if match[2] else None
    else:
        raise SelectionError(
            f"'{item}' is not a chapter number or a range. Use {SELECTION_FORMS}."
        )
    if start < 1 or end == 0:
        raise SelectionError(f"'{item}' is not valid. Chapter numbers start at 1.")
    if end is not None and start > end:
        raise SelectionError(f"'{item}' is not valid. The start is after the end.")
    return start, end


def format_ranges(numbers: Iterable[int]) -> str:
    spans: list[list[int]] = []
    for number in sorted(set(numbers)):
        if spans and number == spans[-1][1] + 1:
            spans[-1][1] = number
        else:
            spans.append([number, number])
    return ", ".join(
        str(start) if start == end else f"{start}-{end}" for start, end in spans
    )
