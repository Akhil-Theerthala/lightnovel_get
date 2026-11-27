import pytest

from lightnovel_get.model import ChapterSelection, SelectionError, format_ranges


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
