import pytest

from lightnovel_get.model import (
    Access,
    ChapterRef,
    ChapterSelection,
    Listed,
    Paged,
    SelectionError,
    format_ranges,
    toc_total,
)


@pytest.mark.parametrize(
    ("text", "count", "expected"),
    [
        ("all", 4, [1, 2, 3, 4]),
        (" ALL ", 2, [1, 2]),
        ("3", 10, [3]),
        ("2-4", 10, [2, 3, 4]),
        ("8-", 10, [8, 9, 10]),
        ("-3", 10, [1, 2, 3]),
        (" 1 - 2 , 5,9 - ", 10, [1, 2, 5, 9, 10]),
        ("5, 1-2, 2, 5", 10, [1, 2, 5]),
    ],
)
def test_selection_resolves_to_sorted_unique_numbers(text, count, expected):
    assert ChapterSelection.parse(text).resolve(count) == expected


def test_resolve_clamps_upper_bounds_to_the_chapter_count():
    assert ChapterSelection.parse("3-500, 9000").resolve(5) == [3, 4, 5]


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "x",
        "1,,2",
        "1,",
        "-",
        "0",
        "0-3",
        "-0",
        "5-2",
        "1-2-3",
        "1 2",
        "1.5",
        "+3",
        "every",
    ],
)
def test_parse_rejects_bad_text(text):
    with pytest.raises(SelectionError):
        ChapterSelection.parse(text)


def test_selection_error_is_a_value_error():
    assert issubclass(SelectionError, ValueError)


@pytest.mark.parametrize("text", ["11", "11-", "20-30"])
def test_resolve_rejects_a_selection_past_the_last_chapter(text):
    with pytest.raises(SelectionError):
        ChapterSelection.parse(text).resolve(10)


@pytest.mark.parametrize(
    ("numbers", "expected"),
    [
        ([1, 2, 3, 7, 9, 10], "1-3, 7, 9-10"),
        ([4], "4"),
        ([10, 9, 3, 3], "3, 9-10"),
        ([], ""),
    ],
)
def test_format_ranges(numbers, expected):
    assert format_ranges(numbers) == expected


def test_format_ranges_output_parses_back_to_the_same_numbers():
    numbers = [1, 2, 3, 7, 9, 10]
    assert ChapterSelection.parse(format_ranges(numbers)).resolve(10) == numbers


def chapter_refs(count: int) -> tuple[ChapterRef, ...]:
    return tuple(
        ChapterRef(f"/c/{n}", f"https://novels.test/c/{n}", f"Chapter {n}")
        for n in range(1, count + 1)
    )


@pytest.mark.parametrize(("count", "total"), [(0, 0), (1, 1), (7, 7)])
def test_toc_total_of_a_listed_toc_is_the_count_of_its_references(count, total):
    assert toc_total(Listed(chapter_refs(count))) == total


@pytest.mark.parametrize(
    ("page_count", "last", "total"), [(1, 3, 3), (3, 1, 101), (3, 50, 150), (4, 7, 157)]
)
def test_toc_total_of_a_paged_toc_counts_the_full_pages_and_the_last_page(
    page_count, last, total
):
    toc = Paged(50, page_count, chapter_refs(50), chapter_refs(last), lambda page: ())

    assert toc_total(toc) == total


def test_a_chapter_reference_is_free_when_no_access_is_given():
    ref = ChapterRef("/c/1", "https://novels.test/c/1", "Chapter 1")

    assert ref.access is Access.FREE
    assert [access.value for access in Access] == ["free", "locked"]


def test_paged_tocs_with_other_page_readers_are_equal():
    refs = chapter_refs(2)

    assert Paged(50, 1, refs, refs, lambda page: ()) == Paged(50, 1, refs, refs, print)
    assert "read_page" not in repr(Paged(50, 1, refs, refs, print))
