import pytest

from lightnovel_get.lookup import norm, rank, relaxed_queries
from lightnovel_get.sources import Hit
from lightnovel_get.store import _plain


def hit(title: str, source: str = "novelfull") -> Hit:
    slug = "-".join(title.lower().split())
    return Hit(title, f"https://{source}.test/{slug}.html", source)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The Lantern Archivist", "lantern archivist"),
        ("  A  Lamp's   OIL!! ", "lamp s oil"),
        ("An Archive: Vol. 2", "archive vol 2"),
        ("the the lamp", "the lamp"),
        ("THE", ""),
        ("", ""),
        ("Dust & Brass™", "dust brass"),
        ("\U0001f525 Fire", "fire"),
        ("Café—NOIR", "café noir"),
        ("ÉCOLE", "école"),
        ("the-lantern", "lantern"),
        ("Lamp\tand\nOil", "lamp and oil"),
        ("theory of lamps", "theory of lamps"),
        ("lamp the", "lamp the"),
        ("Die Straße", "die straße"),
    ],
)
def test_norm_drops_case_punctuation_and_a_leading_article(text, expected):
    assert norm(text) == expected


NORM_TEXTS = [
    "",
    "the",
    "An",
    "the a lamp",
    "A an the",
    "!!! ... ???",
    "MiXeD CaSe Title",
    "École du Café",
    "夜灯",
    "Lamp™ \U0001f525",
    "lamp\ttab\nline",
    "the-lantern",
    "an-archive of lamps",
    "Chapter 12 of 300",
    "Odalys's Lamp",
    "Odalys’s Lamp",
    " the　lamp ",
    "İstanbul",
    "Straße der ǅame",
]


@pytest.mark.parametrize("text", NORM_TEXTS)
def test_norm_gives_the_text_rule_of_the_library(text):
    assert norm(text) == _plain(text)


def test_rank_puts_the_closest_title_first():
    hits = [hit("Lantern of the Archive"), hit("The Lantern Archivist")]

    assert rank("lantern archivst", hits) == [
        hit("The Lantern Archivist"),
        hit("Lantern of the Archive"),
    ]


def test_rank_compares_the_query_after_norm():
    hits = [hit("Theme Park"), hit("Lamp")]

    assert rank("THE LAMP", hits) == [hit("Lamp"), hit("Theme Park")]


def test_rank_compares_the_title_after_norm():
    hits = [hit("Lantern Archive Keeper"), hit("THE LANTERN ARCHIVST!")]

    assert rank("lantern archivst", hits) == [
        hit("THE LANTERN ARCHIVST!"),
        hit("Lantern Archive Keeper"),
    ]


def test_rank_compares_the_query_with_each_title_in_this_order():
    hits = [hit("Oil Lamp"), hit("Lantern")]

    assert rank("archive ash", hits) == [hit("Lantern"), hit("Oil Lamp")]


def test_rank_uses_the_ratio_of_the_matching_blocks():
    hits = [hit("Oil Lamp"), hit("Lamp Oils")]

    assert rank("lamp oil", hits) == [hit("Lamp Oils"), hit("Oil Lamp")]


def test_rank_keeps_the_order_of_hits_with_an_equal_score():
    one, two = hit("Same Title", "one"), hit("Same Title", "two")
    best = hit("Lamp Oil", "two")

    assert rank("lamp oil", [one, two, best]) == [best, one, two]
    assert rank("lamp oil", [two, best, one]) == [best, two, one]


def test_rank_gives_a_new_list_with_each_hit_and_leaves_its_argument_alone():
    titles = ["Ash", "Lamp Oil", "Brass", "Lamp", "Dust", "Lamps", "Oil"]
    hits = [hit(title) for title in titles]
    before = list(hits)

    ranked = rank("lamp oil", hits)

    assert hits == before
    assert ranked is not hits
    assert [found.title for found in ranked] == [
        "Lamp Oil",
        "Lamp",
        "Lamps",
        "Oil",
        "Ash",
        "Brass",
        "Dust",
    ]
    assert rank("lamp oil", tuple(hits)) == ranked


def test_rank_keeps_a_hit_whose_title_has_no_word():
    assert rank("lamp", [hit("!!!"), hit("Lamp")]) == [hit("Lamp"), hit("!!!")]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("lantern archivst", ["archivst", "lantern"]),
        ("lantern of the archive", ["lantern", "archive"]),
        ("lamp lamp oil", ["lamp", "oil"]),
        ("lamp dust", ["lamp", "dust"]),
        ("Brass, gears & DUST!!", ["brass", "gears"]),
        ("an ox archivist lamp", ["archivist", "lamp"]),
        ("the-oil lamp", ["lamp", "oil"]),
    ],
)
def test_relaxed_queries_gives_at_most_two_words_longest_first(query, expected):
    assert relaxed_queries(query) == expected


@pytest.mark.parametrize(
    "query",
    ["", "   ", "lantern", "the lantern", "lamp lamp", "LAMP lamp!", "THE", "!!!"],
)
def test_relaxed_queries_of_one_word_is_empty(query):
    assert relaxed_queries(query) == []
