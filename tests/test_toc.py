import pytest

from lightnovel_get.model import ChapterRef
from lightnovel_get.toc import page_of, place


def ref(key: str, title: str = "") -> ChapterRef:
    return ChapterRef(key=key, url=f"https://novels.test{key}", title=title or key)


@pytest.mark.parametrize(
    ("position", "page_size", "page"),
    [
        (1, 50, 1),
        (50, 50, 1),
        (51, 50, 2),
        (100, 50, 2),
        (101, 50, 3),
        (1, 1, 1),
        (2, 1, 2),
        (7, 3, 3),
        (9, 3, 3),
        (10, 3, 4),
    ],
)
def test_page_of_first_and_last_position_of_a_page(position, page_size, page):
    assert page_of(position, page_size) == page


def test_place_numbers_from_one_with_no_gap():
    pages = {
        2: [ref("/d"), ref("/e"), ref("/f")],
        1: [ref("/a"), ref("/b")],
        3: [ref("/g")],
    }

    placed = place(pages, 3)

    assert placed == {
        1: ref("/a"),
        2: ref("/b"),
        3: ref("/d"),
        4: ref("/e"),
        5: ref("/f"),
        6: ref("/g"),
    }


def test_place_keeps_the_first_of_a_repeated_key():
    pages = {
        1: [ref("/a", "A"), ref("/b", "B"), ref("/a", "A again")],
        2: [ref("/c", "C"), ref("/b", "B again"), ref("/d", "D")],
    }

    placed = place(pages, 3)

    assert placed == {
        1: ref("/a", "A"),
        2: ref("/b", "B"),
        3: ref("/c", "C"),
        4: ref("/d", "D"),
    }


def test_place_starts_a_page_after_a_page_that_is_not_given_at_its_first_position():
    pages = {
        1: [ref("/a"), ref("/b"), ref("/c")],
        3: [ref("/g"), ref("/a"), ref("/h")],
        4: [ref("/j")],
    }

    placed = place(pages, 3)

    assert placed == {
        1: ref("/a"),
        2: ref("/b"),
        3: ref("/c"),
        7: ref("/g"),
        8: ref("/h"),
        9: ref("/j"),
    }


def test_place_of_no_page_is_empty():
    assert place({}, 50) == {}
