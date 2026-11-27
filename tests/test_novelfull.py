import novelfull_pages as pages
import pytest

from lightnovel_get.fetch import NotFoundError
from lightnovel_get.sources import (
    ParseError,
    SourceError,
    default_sources,
    source_for,
    source_named,
)
from lightnovel_get.sources.novelfull import NovelfullSource


class FakeFetcher:
    def __init__(self, site: dict[str, str]) -> None:
        self.site = site
        self.requests: list[str] = []

    def text(self, url: str) -> str:
        self.requests.append(url)
        if url not in self.site:
            raise NotFoundError(url, "not in the fake site")
        return self.site[url]


def source_with(site: dict[str, str]) -> tuple[NovelfullSource, FakeFetcher]:
    fetcher = FakeFetcher(site)
    return NovelfullSource(fetcher, base_url=pages.BASE), fetcher


def test_metadata_is_read_by_label():
    source, _ = source_with(pages.site(12))

    novel = source.novel(pages.NOVEL_URL)

    assert novel.title == "The Lantern Archivist"
    assert novel.url == pages.NOVEL_URL
    assert novel.authors == ("Mira Okonkwo-Vale", "夜灯")
    assert novel.genres == ("Fantasy", "Mystery", "Slice of Life")
    assert novel.status == "Ongoing"
    assert novel.description == (
        "Odalys keeps the lamps of a library that has no doors.\n\n"
        "Each lamp holds one book. One night a lamp goes dark."
    )
    assert novel.cover_url == pages.BASE + "/uploads/thumbs/lantern-archivist.jpg"
    assert novel.source == "novelfull"


def test_missing_optional_metadata_gives_empty_values():
    site = {
        pages.NOVEL_URL: pages.novel_page(
            first=1,
            last=3,
            info_rows="<div><h3>Source:</h3>Paper Moth Press</div>",
            cover="",
            description="",
        )
    }
    source, _ = source_with(site)

    novel = source.novel(pages.NOVEL_URL)

    assert (novel.authors, novel.genres, novel.status) == ((), (), None)
    assert novel.cover_url is None
    assert novel.description == ""


def test_chapter_count_of_a_multi_page_novel_uses_the_first_and_last_list_pages():
    source, fetcher = source_with(pages.site(107))

    novel = source.novel(pages.NOVEL_URL)

    assert novel.chapter_count == 107
    assert fetcher.requests == [pages.list_url(1), pages.list_url(3)]


def test_chapter_count_of_a_one_page_novel_needs_one_request():
    source, fetcher = source_with(pages.site(12))

    novel = source.novel(pages.NOVEL_URL)

    assert novel.chapter_count == 12
    assert fetcher.requests == [pages.NOVEL_URL]


def test_chapter_count_when_the_last_page_is_full():
    source, _ = source_with(pages.site(100))

    assert source.novel(pages.NOVEL_URL).chapter_count == 100


def test_novel_address_with_a_query_is_normalized():
    source, fetcher = source_with(pages.site(60))

    novel = source.novel(pages.NOVEL_URL + "?page=2#list-chapter")

    assert novel.url == pages.NOVEL_URL
    assert fetcher.requests[0] == pages.NOVEL_URL


def test_short_first_page_of_a_multi_page_novel_is_a_parse_error():
    site = {pages.NOVEL_URL: pages.novel_page(first=1, last=49, last_page=3)}
    source, _ = source_with(site)

    with pytest.raises(ParseError):
        source.novel(pages.NOVEL_URL)


def test_page_without_a_title_is_a_parse_error():
    source, _ = source_with(
        {pages.NOVEL_URL: "<html><body><p>Maintenance</p></body></html>"}
    )

    with pytest.raises(ParseError):
        source.novel(pages.NOVEL_URL)


def test_chapters_requests_only_the_needed_list_pages_and_yields_in_order():
    source, fetcher = source_with(pages.site(107))
    novel = source.novel(pages.NOVEL_URL)
    fetcher.requests.clear()

    chapters = list(source.chapters(novel, [52, 1, 51]))

    assert [chapter.ref.number for chapter in chapters] == [1, 51, 52]
    assert [chapter.ref.title for chapter in chapters] == [
        pages.chapter_title(n) for n in (1, 51, 52)
    ]
    assert [chapter.ref.url for chapter in chapters] == [
        pages.chapter_url(n) for n in (1, 51, 52)
    ]
    assert fetcher.requests == [
        pages.list_url(1),
        pages.chapter_url(1),
        pages.list_url(2),
        pages.chapter_url(51),
        pages.chapter_url(52),
    ]


def test_chapters_are_fetched_lazily():
    source, fetcher = source_with(pages.site(107))
    novel = source.novel(pages.NOVEL_URL)
    fetcher.requests.clear()

    stream = source.chapters(novel, [1, 51])
    assert fetcher.requests == []
    next(stream)

    assert fetcher.requests == [pages.list_url(1), pages.chapter_url(1)]


def test_chapter_content_has_no_ads_scripts_or_attributes():
    site = pages.site(3)
    site[pages.chapter_url(2)] = pages.chapter_page(
        [
            "Rain fell on the <em>glass roof</em>.",
            "Ink &amp; ash.",
            "She closed the ledger.",
        ]
    )
    source, _ = source_with(site)
    novel = source.novel(pages.NOVEL_URL)

    (chapter,) = source.chapters(novel, [2])

    assert " ".join(chapter.html.split()) == (
        "<p>Rain fell on the <em>glass roof</em>.</p> "
        "<p>Ink &amp; ash.</p> "
        "<p>She closed the ledger.</p>"
    )


def test_missing_chapter_content_is_a_parse_error():
    site = pages.site(3)
    site[pages.chapter_url(2)] = pages.chapter_page(
        ["Lost text."], content_id="something-else"
    )
    source, _ = source_with(site)
    novel = source.novel(pages.NOVEL_URL)

    stream = source.chapters(novel, [1, 2, 3])

    assert next(stream).ref.number == 1
    with pytest.raises(ParseError) as raised:
        next(stream)
    assert raised.value.url == pages.chapter_url(2)


def test_chapter_with_only_ads_is_a_parse_error():
    site = pages.site(1)
    site[pages.chapter_url(1)] = pages.chapter_page([])
    source, _ = source_with(site)
    novel = source.novel(pages.NOVEL_URL)

    with pytest.raises(ParseError):
        list(source.chapters(novel, [1]))


def test_chapter_number_past_the_list_page_is_a_parse_error():
    source, fetcher = source_with(pages.site(107))
    novel = source.novel(pages.NOVEL_URL)
    fetcher.site[pages.list_url(3)] = pages.novel_page(
        first=101, last=103, page=3, last_page=3
    )

    with pytest.raises(ParseError):
        list(source.chapters(novel, [107]))


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://novels.test/any.html", True),
        ("http://www.novels.test/any.html", True),
        ("https://WWW.NOVELS.TEST/any.html", True),
        ("https://other.test/any.html", False),
        ("https://novels.test.evil.example/any.html", False),
        ("The Lantern Archivist", False),
    ],
)
def test_matches_compares_the_host(url, expected):
    source, _ = source_with({})

    assert source.matches(url) is expected


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("The Lantern Archivist", "the-lantern-archivist"),
        ("  the   LANTERN archivist ", "the-lantern-archivist"),
        ("Odalys's Lamp: A Tale", "odalyss-lamp-a-tale"),
    ],
)
def test_url_for_builds_the_novel_address_from_a_name(name, slug):
    source, _ = source_with({})

    assert source.url_for(name) == f"{pages.BASE}/{slug}.html"


def test_registry_finds_a_source_by_address_and_by_name():
    sources = default_sources(FakeFetcher({}))

    assert sources[0].url_for("Some Novel") == "https://novelfull.com/some-novel.html"
    assert (
        source_for("https://www.novelfull.com/some-novel.html", sources) is sources[0]
    )
    assert source_named("novelfull", sources) is sources[0]
    with pytest.raises(SourceError):
        source_for("https://other.test/some-novel.html", sources)
    with pytest.raises(SourceError):
        source_named("nowhere", sources)
