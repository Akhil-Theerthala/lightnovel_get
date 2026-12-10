from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher

from lightnovel_get.sources import Hit

_ARTICLES = ("the", "a", "an")


def norm(text: str) -> str:
    """The text rule of the library: lower case, punctuation and symbols as spaces, no leading article."""
    words = "".join(
        " " if unicodedata.category(char).startswith(("P", "S")) else char
        for char in text.lower()
    ).split()
    if words and words[0] in _ARTICLES:
        words = words[1:]
    return " ".join(words)


def rank(query: str, hits: Sequence[Hit]) -> list[Hit]:
    wanted = norm(query)
    # sorted is stable, also with reverse, so hits with an equal score keep their order.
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
