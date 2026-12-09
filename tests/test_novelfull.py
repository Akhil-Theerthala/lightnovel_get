import io

import ebooklib
import novelfull_pages as pages
import pytest
from ebooklib import epub

from lightnovel_get.cli import main
from lightnovel_get.fetch import NotFoundError
from lightnovel_get.sources import (
    ParseError,
    SourceError,
    default_sources,
    source_for,
    source_named,
)
from lightnovel_get.sources.novelfull import (
    NovelfullSource,
    extract_chapter,
    parse_chapter_content,
)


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


UNREADABLE_CHAPTER_ADDRESS = "http://[x/ch1.html"


def with_unreadable_chapter_address(html: str, number: int) -> str:
    link = f'href="{pages.chapter_path(number)}"'
    assert link in html
    return html.replace(link, f'href="{UNREADABLE_CHAPTER_ADDRESS}"')


def test_a_cover_address_that_cannot_be_read_is_kept_as_the_page_gives_it():
    site = {
        pages.NOVEL_URL: pages.novel_page(
            first=1, last=3, cover='<img src="http://[x/c.jpg" alt="cover">'
        )
    }
    source, _ = source_with(site)

    novel = source.novel(pages.NOVEL_URL)

    assert novel.cover_url == "http://[x/c.jpg"


@pytest.mark.parametrize(("page", "number"), [(1, 2), (3, 105)])
def test_a_chapter_address_that_cannot_be_read_on_the_novel_page_or_the_last_page_is_a_parse_error(
    page, number
):
    site = pages.site(107)
    site[pages.list_url(page)] = with_unreadable_chapter_address(
        site[pages.list_url(page)], number
    )
    source, _ = source_with(site)

    with pytest.raises(ParseError) as raised:
        source.novel(pages.NOVEL_URL)

    assert raised.value.url == pages.list_url(page)


def test_a_chapter_address_that_cannot_be_read_on_a_middle_list_page_is_a_parse_error():
    site = pages.site(107)
    site[pages.list_url(2)] = with_unreadable_chapter_address(
        site[pages.list_url(2)], 70
    )
    source, _ = source_with(site)
    novel = source.novel(pages.NOVEL_URL)

    with pytest.raises(ParseError) as raised:
        list(source.chapters(novel, [51]))

    assert raised.value.url == pages.list_url(2)


@pytest.mark.parametrize(
    "href",
    [
        f"/{pages.SLUG}.html?page={'9' * 5000}",
        f"/{pages.SLUG}.html?page=0",
        "http://[x/the-lantern-archivist.html?page=3",
    ],
)
def test_a_last_page_link_that_cannot_be_read_is_a_parse_error(href):
    html = pages.novel_page(first=1, last=50, last_page=3)
    link = f'<li class="last"><a href="/{pages.SLUG}.html?page=3"'
    assert link in html
    site = {pages.NOVEL_URL: html.replace(link, f'<li class="last"><a href="{href}"')}
    source, fetcher = source_with(site)

    with pytest.raises(ParseError) as raised:
        source.novel(pages.NOVEL_URL)

    assert raised.value.url == pages.NOVEL_URL
    assert fetcher.requests == [pages.NOVEL_URL]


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
        ("http://[::1", False),
        ("http://[x/any.html", False),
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


SITE_COVER = (
    '<img src="/uploads/thumbs/lantern-archivist.jpg" alt="The Lantern Archivist">'
)


def run_command(site: dict[str, str], *argv: str) -> tuple[int, FakeFetcher]:
    """Run the command on the fake site. The command gets the cover with a real client, so the pages have no site cover."""
    fetcher = FakeFetcher(
        {url: html.replace(SITE_COVER, "") for url, html in site.items()}
    )
    code = main(
        list(argv),
        make_sources=lambda _: (NovelfullSource(fetcher, base_url=pages.BASE),),
    )
    return code, fetcher


@pytest.fixture
def no_terminal(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))


def test_command_writes_a_book_with_no_cover_for_a_cover_address_that_cannot_be_read(
    tmp_path, capsys, no_terminal
):
    site = pages.site(3)
    site[pages.NOVEL_URL] = pages.novel_page(
        first=1, last=3, cover='<img src="http://[x/c.jpg" alt="cover">'
    )

    code, fetcher = run_command(site, pages.NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert "Warning: the book will have no cover. The request for http://[x/c.jpg " in (
        capsys.readouterr().err
    )
    book = epub.read_epub(str(tmp_path / "The Lantern Archivist.epub"))
    assert list(book.get_items_of_type(ebooklib.ITEM_COVER)) == []
    assert fetcher.requests == [
        pages.NOVEL_URL,
        pages.NOVEL_URL,
        *(pages.chapter_url(n) for n in (1, 2, 3)),
    ]


def test_command_saves_the_chapters_before_a_list_page_with_an_address_that_cannot_be_read(
    tmp_path, capsys, no_terminal
):
    site = pages.site(107)
    site[pages.list_url(2)] = with_unreadable_chapter_address(
        site[pages.list_url(2)], 70
    )

    code, fetcher = run_command(site, pages.NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [
        "The Lantern Archivist (1-50).epub"
    ]
    assert (
        f"Chapter 51 stopped the run. The page {pages.list_url(2)} "
        "does not have the expected layout: " in capsys.readouterr().err
    )
    assert fetcher.requests[-2:] == [pages.chapter_url(50), pages.list_url(2)]


@pytest.mark.parametrize("fault", ["chapter address", "page number"])
def test_command_shows_the_layout_text_for_a_novel_page_value_that_cannot_be_read(
    tmp_path, capsys, no_terminal, fault
):
    site = pages.site(107)
    if fault == "chapter address":
        site[pages.NOVEL_URL] = with_unreadable_chapter_address(
            site[pages.NOVEL_URL], 2
        )
    else:
        link = f'<li class="last"><a href="/{pages.SLUG}.html?page=3"'
        assert link in site[pages.NOVEL_URL]
        site[pages.NOVEL_URL] = site[pages.NOVEL_URL].replace(
            link, f'<li class="last"><a href="/{pages.SLUG}.html?page={"9" * 5000}"'
        )

    code, fetcher = run_command(site, pages.NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert list(tmp_path.iterdir()) == []
    assert (
        f"The page {pages.NOVEL_URL} does not have the expected layout: "
        in capsys.readouterr().err
    )
    assert fetcher.requests == [pages.NOVEL_URL]


CHAPTER_PAGES = [
    *pages.site(3).values(),
    pages.chapter_page(["Rain fell on the <em>glass roof</em>.", "Ink &amp; ash."]),
    pages.chapter_page(
        ["A&nbsp;space, a &lt;tag&gt; and &#27; and caf\u00e9.", "<br>"]
    ),
    pages.chapter_page(["<div><p>Nested</p><div class='ads-x'>ad</div></div>"]),
    pages.chapter_page([]),
    pages.chapter_page(["Lost text."], content_id="something-else"),
]


def outcome(read, html: str) -> str:
    try:
        return read(html)
    except ParseError as error:
        return f"ParseError: {error.reason}"


def test_extract_chapter_and_clean_give_what_parse_chapter_content_gives():
    source, _ = source_with({})
    url = pages.chapter_url(1)

    def split(html: str) -> str:
        return source.clean(extract_chapter(html, url), url)

    outcomes = [outcome(split, html) for html in CHAPTER_PAGES]

    assert outcomes == [
        outcome(lambda html: parse_chapter_content(html, url), html)
        for html in CHAPTER_PAGES
    ]
    assert len(set(outcomes)) == len(CHAPTER_PAGES) - 1
