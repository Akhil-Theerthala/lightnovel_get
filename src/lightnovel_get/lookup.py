from __future__ import annotations

from collections.abc import Sequence
from difflib import SequenceMatcher

from lightnovel_get.sources import Hit
from lightnovel_get.store import norm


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
