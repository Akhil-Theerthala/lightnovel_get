import io

import ebooklib
import novelfull_pages as pages
import pytest
from ebooklib import epub

from lightnovel_get.cli import main
from lightnovel_get.fetch import NotFoundError
from lightnovel_get.model import Access, ChapterRef, Paged, toc_total
from lightnovel_get.sources import (
    ParseError,
    SourceError,
    default_sources,
    source_for,
    source_named,
)
from lightnovel_get.sources.novelfull import NovelfullSource, extract_chapter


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

    novel, _ = source.novel(pages.NOVEL_URL)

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

    novel, _ = source.novel(pages.NOVEL_URL)

    assert (novel.authors, novel.genres, novel.status) == ((), (), None)
    assert novel.cover_url is None
    assert novel.description == ""


def chapter_ref(number: int) -> ChapterRef:
    return ChapterRef(
        key=pages.chapter_path(number),
        url=pages.chapter_url(number),
        title=pages.chapter_title(number),
    )


def chapter_refs(first: int, last: int) -> tuple[ChapterRef, ...]:
    return tuple(chapter_ref(number) for number in range(first, last + 1))


def test_toc_total_of_a_multi_page_novel_uses_the_first_and_last_list_pages():
    source, fetcher = source_with(pages.site(107))

    _, toc = source.novel(pages.NOVEL_URL)

    assert toc_total(toc) == 107
    assert fetcher.requests == [pages.list_url(1), pages.list_url(3)]


def test_toc_total_of_a_one_page_novel_needs_one_request():
    source, fetcher = source_with(pages.site(12))

    _, toc = source.novel(pages.NOVEL_URL)

    assert toc_total(toc) == 12
    assert fetcher.requests == [pages.NOVEL_URL]


def test_toc_total_when_the_last_page_is_full():
    source, _ = source_with(pages.site(100))

    _, toc = source.novel(pages.NOVEL_URL)

    assert toc_total(toc) == 100


def test_toc_has_the_first_and_the_last_list_page():
    source, _ = source_with(pages.site(107))

    _, toc = source.novel(pages.NOVEL_URL)

    assert toc == Paged(
        page_size=50,
        page_count=3,
        first_page=chapter_refs(1, 50),
        last_page=chapter_refs(101, 107),
        read_page=lambda number: (),
    )


def test_toc_of_a_one_page_novel_has_the_one_page_as_first_and_last_page():
    source, _ = source_with(pages.site(12))

    _, toc = source.novel(pages.NOVEL_URL)

    assert toc == Paged(50, 1, chapter_refs(1, 12), chapter_refs(1, 12), print)


def test_chapter_key_is_the_address_path():
    site = pages.site(3)
    site[pages.NOVEL_URL] = site[pages.NOVEL_URL].replace(
        f'href="{pages.chapter_path(2)}"',
        'href="https://novels.test/the-lantern-archivist/chapter-2.html?x=1#top"',
    )
    source, _ = source_with(site)

    _, toc = source.novel(pages.NOVEL_URL)

    assert isinstance(toc, Paged)
    assert [ref.key for ref in toc.first_page] == [
        "/the-lantern-archivist/chapter-1.html",
        "/the-lantern-archivist/chapter-2.html",
        "/the-lantern-archivist/chapter-3.html",
    ]
    assert toc.first_page[1].url == (
        "https://novels.test/the-lantern-archivist/chapter-2.html?x=1#top"
    )
    assert {ref.access for ref in toc.first_page} == {Access.FREE}


@pytest.mark.parametrize(
    "typed",
    [
        pages.NOVEL_URL,
        pages.NOVEL_URL + "?page=2#list-chapter",
        "http://novels.test/the-lantern-archivist.html",
        "https://www.novels.test/the-lantern-archivist.html",
        "http://WWW.Novels.Test/the-lantern-archivist.html#top",
    ],
)
def test_novel_url_is_canonical(typed):
    source, fetcher = source_with(pages.site(60))

    novel, _ = source.novel(typed)

    assert novel.url == "https://novels.test/the-lantern-archivist.html"
    assert fetcher.requests == [
        "https://novels.test/the-lantern-archivist.html",
        "https://novels.test/the-lantern-archivist.html?page=2",
    ]


def test_novel_address_with_a_query_is_normalized():
    source, fetcher = source_with(pages.site(60))

    novel, _ = source.novel(pages.NOVEL_URL + "?page=2#list-chapter")

    assert novel.url == pages.NOVEL_URL
    assert fetcher.requests[0] == pages.NOVEL_URL


def test_novel_url_takes_the_scheme_and_host_of_the_source_address():
    fetcher = FakeFetcher(
        {"http://127.0.0.1:8123/x.html": pages.novel_page(first=1, last=2)}
    )
    source = NovelfullSource(fetcher, base_url="http://127.0.0.1:8123/")

    novel, _ = source.novel("http://127.0.0.1:8123/x.html?page=1")

    assert novel.url == "http://127.0.0.1:8123/x.html"
    assert fetcher.requests == ["http://127.0.0.1:8123/x.html"]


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

    novel, _ = source.novel(pages.NOVEL_URL)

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
    source, fetcher = source_with(site)
    _, toc = source.novel(pages.NOVEL_URL)
    assert isinstance(toc, Paged)

    with pytest.raises(ParseError) as raised:
        toc.read_page(2)

    assert raised.value.url == pages.list_url(2)
    assert fetcher.requests[-1] == pages.list_url(2)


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


def test_read_page_requests_one_list_page():
    source, fetcher = source_with(pages.site(107))
    _, toc = source.novel(pages.NOVEL_URL)
    assert isinstance(toc, Paged)
    fetcher.requests.clear()

    refs = toc.read_page(2)

    assert refs == chapter_refs(51, 100)
    assert fetcher.requests == [pages.list_url(2)]


def test_novel_requests_no_middle_list_page_and_no_chapter():
    source, fetcher = source_with(pages.site(170))

    source.novel(pages.NOVEL_URL)

    assert fetcher.requests == [pages.list_url(1), pages.list_url(4)]


def test_chapter_requests_only_the_chapter_page():
    source, fetcher = source_with(pages.site(107))

    raw = source.chapter(chapter_ref(52))

    assert fetcher.requests == [pages.chapter_url(52)]
    assert source.clean(raw, pages.chapter_url(52)) == (
        "<p>The lamp on shelf 52 burned low.</p>\n\n\n<p>Odalys counted 52 moths.</p>"
    )


def test_chapter_gives_the_content_element_as_the_site_sent_it():
    site = pages.site(3)
    site[pages.chapter_url(2)] = pages.chapter_page(["Ink &amp; ash."])
    source, _ = source_with(site)

    raw = source.chapter(chapter_ref(2))

    assert raw.startswith(
        '<div class="chapter-c" id="chapter-content" style="font-size: 18px; line-height: 160%;">'
    )
    assert '<p class="line" data-n="0" style="margin: 0">Ink &amp; ash.</p>' in raw
    assert '<script async="" src="https://ads.example/loader.js"></script>' not in raw
    assert "<!-- ad slot middle -->" not in raw
    assert '<noscript><img src="https://ads.example/pixel.gif"/></noscript>' in raw
    assert raw.endswith("</div>")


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

    html = source.clean(source.chapter(chapter_ref(2)), pages.chapter_url(2))

    assert " ".join(html.split()) == (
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

    with pytest.raises(ParseError) as raised:
        source.chapter(chapter_ref(2))

    assert raised.value.url == pages.chapter_url(2)
    assert raised.value.reason == "the chapter content was not found"


def test_chapter_with_only_ads_is_a_parse_error():
    site = pages.site(1)
    site[pages.chapter_url(1)] = pages.chapter_page([])
    source, _ = source_with(site)
    raw = source.chapter(chapter_ref(1))

    with pytest.raises(ParseError) as raised:
        source.clean(raw, pages.chapter_url(1))

    assert raised.value.url == pages.chapter_url(1)
    assert raised.value.reason == "the chapter has no text"


def test_clean_of_text_with_no_content_element_is_a_parse_error():
    source, _ = source_with({})

    with pytest.raises(ParseError) as raised:
        source.clean("<p>Text with no content element.</p>", pages.chapter_url(4))

    assert raised.value.url == pages.chapter_url(4)
    assert raised.value.reason == "the chapter content was not found"


def test_clean_gives_the_same_text_two_times():
    site = pages.site(2)
    source, _ = source_with(site)
    first = source.chapter(chapter_ref(1))
    second = source.chapter(chapter_ref(2))

    cleaned = [
        source.clean(raw, url)
        for raw, url in [
            (first, pages.chapter_url(1)),
            (second, pages.chapter_url(2)),
            (first, pages.chapter_url(1)),
            (second, pages.chapter_url(2)),
        ]
    ]

    assert cleaned == [
        "<p>The lamp on shelf 1 burned low.</p>\n\n\n<p>Odalys counted 1 moths.</p>",
        "<p>The lamp on shelf 2 burned low.</p>\n\n\n<p>Odalys counted 2 moths.</p>",
        "<p>The lamp on shelf 1 burned low.</p>\n\n\n<p>Odalys counted 1 moths.</p>",
        "<p>The lamp on shelf 2 burned low.</p>\n\n\n<p>Odalys counted 2 moths.</p>",
    ]


def test_chapter_number_past_the_list_page_is_a_parse_error(
    tmp_path, capsys, no_terminal
):
    site = pages.site(107)
    site[pages.list_url(2)] = pages.novel_page(first=51, last=99, page=2, last_page=3)

    code, fetcher = run_command(
        site, pages.NOVEL_URL, "-c", "100-", "-o", str(tmp_path)
    )

    assert code == 1
    book = tmp_path / "The Lantern Archivist (100-106).epub"
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [book.name]
    assert (
        "Chapter 107 stopped the run. "
        f"The page {pages.NOVEL_URL} does not have the expected layout: "
        "chapter 107 is not in the chapter list." in capsys.readouterr().err
    )
    assert fetcher.requests == [
        pages.list_url(1),
        pages.list_url(3),
        pages.list_url(2),
        *(pages.chapter_url(n) for n in range(101, 108)),
    ]
    nav = [item.title for item in epub.read_epub(str(book)).toc]
    assert nav[1:] == [pages.chapter_title(n) for n in range(101, 108)]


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


def without_the_site_cover(site: dict[str, str]) -> dict[str, str]:
    pages = {url: html.replace(SITE_COVER, "") for url, html in site.items()}
    assert not any("/uploads/thumbs/" in html for html in pages.values())
    return pages


def run_command(site: dict[str, str], *argv: str) -> tuple[int, FakeFetcher]:
    fetcher = FakeFetcher(without_the_site_cover(site))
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
    (
        pages.chapter_page(
            ["The lamp on shelf 2 burned low.", "Odalys counted 2 moths."]
        ),
        "<p>The lamp on shelf 2 burned low.</p>\n\n\n<p>Odalys counted 2 moths.</p>",
    ),
    (
        pages.chapter_page(["Rain fell on the <em>glass roof</em>.", "Ink &amp; ash."]),
        "<p>Rain fell on the <em>glass roof</em>.</p>\n\n\n<p>Ink &amp; ash.</p>",
    ),
    (
        pages.chapter_page(
            ["A&nbsp;space, a &lt;tag&gt; and &#27; and caf\u00e9.", "<br>"]
        ),
        "<p>A\xa0space, a &lt;tag&gt; and \x1b and caf\u00e9.</p>",
    ),
    (
        pages.chapter_page(["<div><p>Nested</p><div class='ads-x'>ad</div></div>"]),
        "<div><p>Nested</p></div>",
    ),
    (pages.chapter_page([]), "ParseError: the chapter has no text"),
    (
        pages.chapter_page(["Lost text."], content_id="something-else"),
        "ParseError: the chapter content was not found",
    ),
]


def outcome(read, html: str) -> str:
    try:
        return read(html)
    except ParseError as error:
        return f"ParseError: {error.reason}"


def test_extract_chapter_and_clean_give_the_text_that_the_book_had_before_the_split():
    source, _ = source_with({})
    url = pages.chapter_url(1)

    def split(html: str) -> str:
        return source.clean(extract_chapter(html, url), url)

    assert [outcome(split, html) for html, _ in CHAPTER_PAGES] == [
        expected for _, expected in CHAPTER_PAGES
    ]
