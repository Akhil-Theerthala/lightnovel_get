import unicodedata

import pytest

from lightnovel_get import lookup, store
from lightnovel_get.lookup import norm, rank, relaxed_queries
from lightnovel_get.sources import Hit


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


def test_norm_gives_the_text_rule_of_the_library():
    assert lookup.norm is store.norm


UNICODE_FORMS = [
    ("Cafe\u0301 Noir", "caf\u00e9 noir"),
    ("Caf\u00e9 Noir", "caf\u00e9 noir"),
    ("\uff34\uff48\uff45\u3000\uff2c\uff41\uff4d\uff50 \uff11\uff12", "lamp 12"),
    ("Lantern\u2122 Oil", "lantern oil"),
    ("Lamp \u00bd", "lamp 1 2"),
    ("\ufb01re Lamp", "fire lamp"),
    ("Lamp \u2163", "lamp iv"),
    ("\U0001d40b\U0001d41a\U0001d426\U0001d429", "lamp"),
]


@pytest.mark.parametrize(("text", "expected"), UNICODE_FORMS)
def test_norm_gives_one_form_for_the_unicode_forms_of_a_text(text, expected):
    assert norm(text) == expected


KEPT_CHARACTERS = [
    ("Dust \u2764\ufe0f Brass", "dust \ufe0f brass"),
    ("Lan\u00adtern", "lan\u00adtern"),
    ("Lamp\u200bOil", "lamp\u200boil"),
    ("Die Stra\u00dfe", "die stra\u00dfe"),
]


@pytest.mark.parametrize(("text", "expected"), KEPT_CHARACTERS)
def test_norm_keeps_a_variation_selector_a_format_character_and_the_sharp_s(
    text, expected
):
    assert norm(text) == expected


@pytest.mark.parametrize(
    "text",
    [text for text, _ in UNICODE_FORMS + KEPT_CHARACTERS]
    + [
        "Lamp \u2044 2",
        "Dust & Brass\u2122",
        "lantern + archivist\u2122",
        "\uff01Lamp\uff1f",
        "Lamp \u2488",
    ],
)
def test_norm_gives_no_character_of_a_punctuation_or_symbol_category(text):
    assert [
        char for char in norm(text) if unicodedata.category(char).startswith(("P", "S"))
    ] == []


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
