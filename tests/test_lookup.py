import sqlite3
import unicodedata
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

import pytest

from lightnovel_get import lookup, store
from lightnovel_get.fetch import (
    BotCheckError,
    FetchError,
    HostBusyError,
    LoginWallError,
    NotFoundError,
    RobotsError,
)
from lightnovel_get.lookup import (
    AtUrl,
    Candidates,
    InLibrary,
    NotFound,
    find,
    full_query,
    norm,
    rank,
    relaxed_queries,
    searched,
)
from lightnovel_get.model import ChapterRef, Novel
from lightnovel_get.sources import Hit, SourceError
from lightnovel_get.store import NovelRecord, Store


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


NOW = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)


class PlainSource:
    """A source with no search. A request for a novel or a chapter fails the test."""

    def __init__(self, name: str = "novelfull", log: list[str] | None = None) -> None:
        self.name = name
        self.log = [] if log is None else log

    def matches(self, url: str) -> bool:
        return url.startswith(f"https://{self.name}.test/")

    def novel(self, url: str) -> NoReturn:
        raise AssertionError(f"find requested the novel page {url}")

    def chapter(self, ref: ChapterRef) -> NoReturn:
        raise AssertionError(f"find requested the chapter {ref.url}")

    def clean(self, raw: str, url: str) -> NoReturn:
        raise AssertionError("find cleaned a chapter")


class SearchSource(PlainSource):
    """Gives the hits of its table for a query, and writes each query to the log."""

    def __init__(
        self,
        results: dict[str, list[str]] | None = None,
        name: str = "novelfull",
        log: list[str] | None = None,
        error: Exception | None = None,
    ) -> None:
        super().__init__(name, log)
        self.results = results or {}
        self.error = error

    def search(self, query: str) -> tuple[Hit, ...]:
        self.log.append(f"{self.name}: {query}")
        if self.error is not None:
            raise self.error
        return tuple(hit(title, self.name) for title in self.results.get(query, []))


@pytest.fixture
def library(tmp_path):
    opened = Store.open(tmp_path / "library")
    yield opened
    opened.close()


def stored(library: Store, title: str, source: str = "novelfull") -> NovelRecord:
    slug = "-".join(title.lower().split())
    novel = Novel(
        title=title,
        url=f"https://{source}.test/{slug}.html",
        authors=("Mira Vell",),
        genres=(),
        status=None,
        description="",
        cover_url=None,
        source=source,
    )
    return library.save_novel(novel, 3, NOW)


@pytest.mark.parametrize("source_name", [None, "novelfull", "nowhere"])
def test_an_address_goes_to_its_source_with_no_search(library, source_name):
    log: list[str] = []
    sources = (SearchSource(log=log), SearchSource(name="other", log=log))
    stored(library, "Https Other Test Lamp Html")

    found = find("https://other.test/lamp.html", library, sources, source_name)

    assert found == AtUrl(sources[1], "https://other.test/lamp.html")
    assert log == []


def test_an_address_of_no_source_is_refused_with_no_search(library):
    log: list[str] = []
    sources = (SearchSource(log=log), SearchSource(name="other", log=log))

    with pytest.raises(SourceError) as refused:
        find("https://unknown.test/lamp.html", library, sources, None)

    assert str(refused.value) == (
        "No source supports https://unknown.test/lamp.html. Sources: novelfull, other."
    )
    assert log == []


@pytest.mark.parametrize("source_name", [None, "novelfull", "nowhere"])
def test_a_host_and_path_with_no_scheme_is_an_address(library, source_name):
    log: list[str] = []
    sources = (SearchSource(log=log), SearchSource(name="other", log=log))

    found = find("other.test/lamp.html", library, sources, source_name)

    assert found == AtUrl(sources[1], "https://other.test/lamp.html")
    assert log == []


@pytest.mark.parametrize(
    "text", ["The Lantern Archivist", "lantern archivist", "LANTERN-ARCHIVIST!"]
)
def test_an_exact_library_title_needs_no_request(library, text):
    log: list[str] = []
    record = stored(library, "The Lantern Archivist")
    sources = (SearchSource({text: ["The Lantern Archivist"]}, log=log),)

    assert find(text, library, sources, None) == InLibrary(record)
    assert log == []


def test_a_library_title_is_found_also_when_no_source_has_a_search(library):
    record = stored(library, "The Lantern Archivist")

    assert find("lantern archivist", library, (PlainSource(),), None) == InLibrary(
        record
    )
    assert find(
        "lantern archivist", library, (PlainSource(),), "novelfull"
    ) == InLibrary(record)


def test_a_remembered_text_finds_its_novel(library):
    log: list[str] = []
    stored(library, "Dust and Brass")
    record = stored(library, "The Lantern Archivist")
    library.remember(record.id, "lamp book")
    sources = (SearchSource({"Lamp-Book": ["Lamp Book"]}, log=log),)

    assert find("Lamp-Book", library, sources, None) == InLibrary(record)
    assert log == []


def test_a_source_name_limits_the_library_and_the_search(library):
    log: list[str] = []
    other = stored(library, "The Lantern Archivist", "other")
    sources = (
        SearchSource({"lantern archivist": ["Lantern Archivist"]}, log=log),
        SearchSource(name="other", log=log),
    )

    assert find("lantern archivist", library, sources, "other") == InLibrary(other)
    assert log == []

    found = find("lantern archivist", library, sources, "novelfull")

    assert found == AtUrl(sources[0], "https://novelfull.test/lantern-archivist.html")
    assert log == ["novelfull: lantern archivist"]


class NoLibrary:
    def __getattr__(self, name: str) -> NoReturn:
        raise AssertionError(f"find asked the library for {name}")


@pytest.mark.parametrize("text", ["lantern archivist", "-", ""])
def test_a_source_name_that_is_not_a_source_is_refused_with_no_call_of_the_library(
    text,
):
    log: list[str] = []
    sources = (SearchSource(log=log), SearchSource(name="other", log=log))

    with pytest.raises(SourceError) as refused:
        find(text, NoLibrary(), sources, "nowhere")

    assert str(refused.value) == "'nowhere' is not a source. Sources: novelfull, other."
    assert log == []


def test_a_source_name_that_is_not_a_source_is_refused_before_the_library(library):
    log: list[str] = []
    stored(library, "The Lantern Archivist", "nowhere")
    sources = (SearchSource(log=log), SearchSource(name="other", log=log))

    with pytest.raises(SourceError) as refused:
        find("lantern archivist", library, sources, "nowhere")

    assert str(refused.value) == "'nowhere' is not a source. Sources: novelfull, other."
    assert log == []


@pytest.mark.parametrize(
    ("sources", "source_name", "message"),
    [
        (
            (PlainSource(),),
            None,
            "no source has a search. Give the address of the novel.",
        ),
        (
            (PlainSource(), PlainSource("other")),
            None,
            "no source has a search. Give the address of the novel.",
        ),
        (
            (PlainSource(), SearchSource(name="other")),
            "novelfull",
            "'novelfull' has no search. Give the address of the novel.",
        ),
    ],
)
def test_a_name_with_no_source_that_has_a_search_is_refused_with_no_request(
    library, sources, source_name, message
):
    with pytest.raises(SourceError) as refused:
        find("lantern archivist", library, sources, source_name)

    assert str(refused.value) == message
    assert [source.log for source in sources] == [[] for _ in sources]


def test_only_a_source_with_a_search_gets_a_query(library):
    log: list[str] = []
    sources = (
        PlainSource(log=log),
        SearchSource(name="other", log=log),
        PlainSource("third", log=log),
    )

    find("zzzz", library, sources, None)

    assert log == ["other: zzzz"]


def test_a_near_title_goes_to_the_site_search(library):
    log: list[str] = []
    stored(library, "The Lantern Archivist")
    sources = (
        SearchSource(
            {"lantern archivst": ["Lantern of the Archive", "The Lantern Archivist"]},
            log=log,
        ),
    )

    found = find("lantern archivst", library, sources, None)

    assert found == Candidates(
        "lantern archivst",
        (hit("The Lantern Archivist"), hit("Lantern of the Archive")),
    )
    assert log == ["novelfull: lantern archivst"]


def test_the_candidates_are_in_the_order_of_the_typed_text(library):
    sources = (SearchSource({"lantern": ["Lantern", "The Lantern Archivist"]}),)

    found = find("lantern archivst", library, sources, None)

    assert found == Candidates(
        "lantern", (hit("The Lantern Archivist"), hit("Lantern"))
    )


@pytest.mark.parametrize(
    ("titles", "exact"),
    [
        (["The Lantern Archivist"], "The Lantern Archivist"),
        (["Lantern of the Archive", "Lantern Archivist!"], "Lantern Archivist!"),
        (["Lantern Archivists", "THE LANTERN-ARCHIVIST"], "THE LANTERN-ARCHIVIST"),
    ],
)
def test_one_exact_hit_is_used_with_no_question(library, titles, exact):
    log: list[str] = []
    sources = (SearchSource({"the lantern archivist": titles}, log=log),)

    found = find("the lantern archivist", library, sources, None)

    assert found == AtUrl(sources[0], hit(exact).url)
    assert log == ["novelfull: the lantern archivist"]


def test_one_exact_hit_of_the_second_source_opens_with_that_source(library):
    sources = (
        SearchSource({"lantern archivist": ["Lantern Archive"]}),
        SearchSource({"lantern archivist": ["Lantern Archivist"]}, name="other"),
    )

    found = find("lantern archivist", library, sources, None)

    assert found == AtUrl(sources[1], hit("Lantern Archivist", "other").url)


def test_two_exact_hits_are_candidates(library):
    sources = (
        SearchSource({"lantern archivist": ["Lantern Archivist"]}),
        SearchSource({"lantern archivist": ["The Lantern Archivist"]}, name="other"),
    )

    found = find("lantern archivist", library, sources, None)

    assert found == Candidates(
        "lantern archivist",
        (hit("Lantern Archivist"), hit("The Lantern Archivist", "other")),
    )


def test_one_hit_that_is_not_exact_is_a_candidate(library):
    sources = (SearchSource({"lantern archivst": ["The Lantern Archivist"]}),)

    found = find("lantern archivst", library, sources, None)

    assert found == Candidates("lantern archivst", (hit("The Lantern Archivist"),))


@pytest.mark.parametrize("text", ["The", "the !?", "a"])
def test_a_text_with_no_words_has_no_exact_hit(library, text):
    sources = (SearchSource({text: ["The"]}),)

    assert find(text, library, sources, None) == Candidates(text, (hit("The"),))


def test_a_library_hit_comes_first_among_the_candidates(library):
    titles = ["Lantern Archive", "Lantern Archives", "Lantern Arches", "Lamp Oil"]
    sources = (SearchSource({"lantern archiv": titles}),)
    record = stored(library, "Lamp Oil")

    found = find("lantern archiv", library, sources, None)

    assert found == Candidates(
        "lantern archiv",
        (
            hit("Lamp Oil"),
            hit("Lantern Archive"),
            hit("Lantern Archives"),
            hit("Lantern Arches"),
        ),
    )
    assert record.novel.url == hit("Lamp Oil").url


def test_the_first_five_candidates_stay_after_the_library_hit(library):
    titles = ["Brass"] + [f"Lamp {n}" for n in range(1, 8)]
    sources = (SearchSource({"lamp": titles}),)
    stored(library, "Brass")
    stored(library, "Lamp 6")

    found = find("lamp", library, sources, None)

    assert found == Candidates(
        "lamp",
        (hit("Lamp 6"), hit("Brass"), hit("Lamp 1"), hit("Lamp 2"), hit("Lamp 3")),
    )


def test_no_hit_tries_the_relaxed_queries_then_gives_not_found(library):
    log: list[str] = []
    sources = (SearchSource(log=log), SearchSource(name="other", log=log))

    found = find("zzzz qqqq", library, sources, None)

    assert found == NotFound("zzzz qqqq", ("zzzz qqqq", "zzzz", "qqqq"))
    assert log == [
        "novelfull: zzzz qqqq",
        "other: zzzz qqqq",
        "novelfull: zzzz",
        "other: zzzz",
        "novelfull: qqqq",
        "other: qqqq",
    ]


def test_the_search_stops_after_the_first_query_with_a_hit(library):
    log: list[str] = []
    sources = (
        SearchSource({"lantern": ["Lantern"]}, log=log),
        SearchSource({"archivst": ["Archivist"]}, name="other", log=log),
    )

    found = find("lantern archivst", library, sources, None)

    assert found == Candidates("archivst", (hit("Archivist", "other"),))
    assert log == [
        "novelfull: lantern archivst",
        "other: lantern archivst",
        "novelfull: archivst",
        "other: archivst",
    ]


@pytest.mark.parametrize("first", ["novelfull", "other"])
def test_the_hits_of_one_query_are_in_the_order_of_the_sources(library, first):
    sources = [
        SearchSource({"lamp oyl": ["Lamp Oil"]}),
        SearchSource({"lamp oyl": ["Lamp Oil"]}, name="other"),
    ]
    if first == "other":
        sources.reverse()

    found = find("lamp oyl", library, sources, None)

    assert found == Candidates(
        "lamp oyl", tuple(hit("Lamp Oil", source.name) for source in sources)
    )


@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("the-lantern-archivist", "the lantern archivist"),
        ("lantern_archivist", "lantern archivist"),
        ("  lamp\t--  oil__  ", "lamp oil"),
        ("Lamp's Oil!", "Lamp's Oil!"),
        ("Lamp　Oil", "Lamp Oil"),
    ],
)
def test_dashes_in_a_name_become_spaces(library, text, query):
    log: list[str] = []

    find(text, library, (SearchSource(log=log),), None)

    assert log[0] == f"novelfull: {query}"


@pytest.mark.parametrize("text", ["---", "_ - _", "   "])
def test_a_query_with_no_character_goes_to_no_source(library, text):
    log: list[str] = []

    found = find(text, library, (SearchSource(log=log),), None)

    assert found == NotFound("", ())
    assert log == []


@pytest.mark.parametrize(
    "error",
    [
        FetchError("https://novelfull.test/search", "HTTP 503"),
        NotFoundError("https://novelfull.test/search", "HTTP 404"),
        BotCheckError("https://novelfull.test/search", "bot check"),
        LoginWallError("https://novelfull.test/search", "login"),
        RobotsError("https://novelfull.test/search", "robots.txt"),
        HostBusyError("https://novelfull.test/search", "busy"),
    ],
)
def test_an_error_of_a_search_goes_to_the_caller_and_stops_the_search(library, error):
    log: list[str] = []
    sources = (
        SearchSource(log=log, error=error),
        SearchSource(name="other", log=log),
    )

    with pytest.raises(FetchError) as raised:
        find("zzzz qqqq", library, sources, None)

    assert raised.value is error
    assert log == ["novelfull: zzzz qqqq"]


def test_find_writes_nothing_and_prints_nothing(library, tmp_path, capsys):
    record = stored(library, "The Lantern Archivist")
    library.remember(record.id, "lamp book")
    sources = (SearchSource({"lantern": ["Lantern", "The Lantern Archivist"]}),)
    database = tmp_path / "library" / "library.sqlite3"
    before = dump(database)

    for text in ("lantern", "lamp book", "zzzz", "https://novelfull.test/x.html"):
        find(text, library, sources, None)

    assert dump(database) == before
    assert capsys.readouterr() == ("", "")


def dump(database: Path) -> list[str]:
    with closing(sqlite3.connect(database)) as db:
        return list(db.iterdump())


def test_the_full_query_and_the_searched_sources_of_the_headings():
    sources = (PlainSource(), SearchSource(name="other"), SearchSource(name="third"))

    assert full_query(" the-lamp_ oil ") == "the lamp oil"
    assert [source.name for source in searched(sources, None)] == ["other", "third"]
    assert [source.name for source in searched(sources, "third")] == ["third"]
