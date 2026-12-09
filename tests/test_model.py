import pytest

from lightnovel_get.model import (
    Access,
    ChapterRef,
    ChapterSelection,
    Listed,
    Paged,
    SelectionError,
    State,
    format_ranges,
    on_listed,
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


@pytest.mark.parametrize(
    ("before", "access", "after"),
    [
        (None, Access.FREE, State.PENDING),
        (State.PENDING, Access.FREE, State.PENDING),
        (State.LOCKED, Access.FREE, State.PENDING),
        (State.FAILED, Access.FREE, State.FAILED),
        (State.DONE, Access.FREE, State.DONE),
        (None, Access.LOCKED, State.LOCKED),
        (State.PENDING, Access.LOCKED, State.LOCKED),
        (State.FAILED, Access.LOCKED, State.LOCKED),
        (State.LOCKED, Access.LOCKED, State.LOCKED),
        (State.DONE, Access.LOCKED, State.DONE),
    ],
)
def test_on_listed_follows_the_table(before, access, after):
    assert on_listed(before, access) is after


def test_states_have_the_names_of_the_store():
    assert [state.value for state in State] == ["pending", "done", "locked", "failed"]


@pytest.mark.parametrize(
    ("text", "label", "is_open"),
    [
        ("all", "all", True),
        ("1-", "all", True),
        ("1-50, 60, 100-", "1-50, 60, 100-", True),
        ("100-", "100-", True),
        ("5, 100-", "5, 100-", True),
        ("100-, 5", "100-, 5", True),
        ("-20", "1-20", False),
        ("7", "7", False),
        (" 3 - 4 ,9", "3-4, 9", False),
        ("1-1", "1", False),
    ],
)
def test_selection_label_and_is_open(text, label, is_open):
    selection = ChapterSelection.parse(text)

    assert selection.label() == label
    assert selection.is_open is is_open
    assert ChapterSelection.parse(label) == selection


@pytest.mark.parametrize(
    ("text", "is_open"),
    [
        ("100-, 5", True),
        ("5, 100-", True),
        ("all", True),
        ("100-", True),
        ("1-", True),
        ("1-50", False),
        ("-20", False),
        ("7", False),
        ("1-50, 60", False),
    ],
)
def test_a_selection_is_open_when_any_span_has_no_end(text, is_open):
    assert ChapterSelection.parse(text).is_open is is_open
