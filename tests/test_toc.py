import pytest

from lightnovel_get.model import ChapterRef, Paged
from lightnovel_get.toc import ReadAll, ReadPages, page_of, place, plan_pages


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


def paged(keys: list[str], page_size: int) -> Paged:
    pages = [
        keys[start : start + page_size] for start in range(0, len(keys), page_size)
    ]
    return Paged(
        page_size,
        len(pages),
        tuple(ref(key) for key in pages[0]),
        tuple(ref(key) for key in pages[-1]),
        lambda page: (),
    )


def keys(first: int, last: int) -> list[str]:
    return [f"/c/{n}" for n in range(first, last + 1)]


def stored(first: int, last: int) -> dict[int, str]:
    return {n: f"/c/{n}" for n in range(first, last + 1)}


def test_plan_for_an_empty_snapshot_reads_the_wanted_pages():
    toc = paged(keys(1, 13), 3)

    plan = plan_pages({}, toc, [1, 4, 5, 8, 13])

    assert plan == ReadPages((2, 3))


def test_plan_for_new_chapters_at_the_end_reads_no_old_page():
    toc = paged(keys(1, 12), 3)

    plan = plan_pages(stored(1, 10), toc, list(range(1, 13)))

    assert plan == ReadPages(())


def test_plan_reads_the_missing_wanted_pages_when_the_lists_agree():
    toc = paged(keys(1, 15), 3)

    plan = plan_pages({**stored(1, 3), **stored(13, 15)}, toc, [2, 5, 8, 9, 14])

    assert plan == ReadPages((2, 3))


def test_plan_reads_the_old_last_page_when_the_page_count_grew():
    toc = paged(keys(1, 14), 3)

    plan = plan_pages(stored(1, 12), toc, [13, 14])

    assert plan == ReadPages((4,))


def test_plan_is_read_all_when_the_first_page_disagrees():
    toc = paged(keys(1, 14), 3)

    plan = plan_pages({**stored(1, 14), 2: "/new"}, toc, [14])

    assert plan == ReadAll()


def test_plan_is_read_all_when_the_last_page_disagrees():
    toc = paged(keys(1, 14), 3)

    plan = plan_pages({**stored(1, 14), 13: "/new"}, toc, [1])

    assert plan == ReadAll()


def test_plan_is_read_all_when_a_stored_position_is_above_the_total():
    toc = paged(keys(1, 14), 3)

    plan = plan_pages(stored(1, 15), toc, [14])

    assert plan == ReadAll()


def test_plan_never_names_page_one_or_the_last_page():
    named = []
    for total in range(1, 16):
        toc = paged(keys(1, total), 3)
        for snapshot in ({}, stored(1, 1), stored(1, max(1, total - 4))):
            plan = plan_pages(snapshot, toc, list(range(1, total + 1)))
            assert isinstance(plan, ReadPages)
            assert 1 not in plan.pages
            assert toc.page_count not in plan.pages
            named.extend(plan.pages)

    assert named
