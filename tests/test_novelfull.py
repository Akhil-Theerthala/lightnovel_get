import dataclasses
import io
import re
import warnings
from pathlib import Path

import ebooklib
import fixture_site
import novelfull_pages as pages
import pytest
from bs4 import MarkupResemblesLocatorWarning, XMLParsedAsHTMLWarning
from ebooklib import epub

from lightnovel_get.cli import main
from lightnovel_get.fetch import (
    BotCheckError,
    Fetcher,
    FetchError,
    HostBusyError,
    LoginWallError,
    NotFoundError,
    RobotsError,
)
from lightnovel_get.model import Access, ChapterRef, Paged, toc_total
from lightnovel_get.sources import (
    Hit,
    ParseError,
    Searchable,
    Source,
    SourceError,
    default_sources,
    source_for,
    source_named,
)
from lightnovel_get.sources.novelfull import (
    NovelfullSource,
    extract_chapter,
    parse_chapter_links,
    parse_novel_page,
    parse_search,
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


def test_chapter_title_is_the_title_attribute_of_the_link_or_else_its_text():
    site = pages.site(4)
    html = site[pages.NOVEL_URL]
    for number, attribute in ((2, 'title="Shelf Two"'), (3, ""), (4, 'title=""')):
        old = f'title="{pages.chapter_title(number)}"'
        assert html.count(old) == 1
        html = html.replace(old, attribute)
    site[pages.NOVEL_URL] = html
    source, _ = source_with(site)

    _, toc = source.novel(pages.NOVEL_URL)

    assert isinstance(toc, Paged)
    assert [ref.title for ref in toc.first_page] == [
        "Chapter 1: Shelf 1 of the Archive",
        "Shelf Two",
        "Chapter 3: Shelf 3 of the Archive",
        "Chapter 4: Shelf 4 of the Archive",
    ]


@pytest.mark.parametrize(
    "typed",
    [
        pages.NOVEL_URL,
        pages.NOVEL_URL + "?page=2#list-chapter",
        "http://novels.test/the-lantern-archivist.html",
        "https://www.novels.test/the-lantern-archivist.html",
        "http://WWW.Novels.Test/the-lantern-archivist.html#top",
        "https://novels.test:8443/the-lantern-archivist.html",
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


class RecordingSession:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def get(self, url: str, timeout: float, allow_redirects: bool) -> object:
        self.urls.append(url)
        raise AssertionError(f"the command requested {url}")

    def close(self) -> None:
        pass


LOCAL_SITE = "http://127.0.0.1:8123"
TYPED_PATH = "/the-lantern-archivist.html"
UNREADABLE = "the tool cannot read the address"


@pytest.mark.parametrize(
    ("base", "typed", "reason"),
    [
        (LOCAL_SITE, f"http://127.0.0.1:abc{TYPED_PATH}", UNREADABLE),
        (LOCAL_SITE, f"http://127.0.0.1:99999{TYPED_PATH}", UNREADABLE),
        (LOCAL_SITE, f"http://127.0.0.1:{'7' * 5000}{TYPED_PATH}", UNREADABLE),
        (
            LOCAL_SITE,
            f"http://user:pw@127.0.0.1:8123{TYPED_PATH}",
            "the address has a user name or a password",
        ),
        (
            LOCAL_SITE,
            f"ftp://127.0.0.1:8123{TYPED_PATH}",
            "the address does not start with http:// or https://",
        ),
        (None, "https://novelfull.com:abc/x.html", UNREADABLE),
        (
            LOCAL_SITE,
            f"http://127.0.0.1:abc{TYPED_PATH}?page=2#top",
            UNREADABLE,
        ),
    ],
)
def test_a_typed_address_that_the_fetch_client_refuses_is_refused_with_no_request(
    tmp_path, capsys, no_terminal, base, typed, reason
):
    session = RecordingSession()

    def make_sources(fetcher):
        fetcher._session = session
        if base is None:
            return (NovelfullSource(fetcher),)
        return (NovelfullSource(fetcher, base_url=base),)

    code = main([typed, "-o", str(tmp_path)], make_sources=make_sources)

    assert code == 1
    address = typed.split("?")[0]
    assert capsys.readouterr().err == f"The request for {address} failed: {reason}.\n"
    assert session.urls == []
    assert list(tmp_path.iterdir()) == []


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
        f"/{pages.SLUG}.html?page=\u00b2",
        f"/{pages.SLUG}.html?page=\u0663",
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


def with_last_page_number(number: str) -> dict[str, str]:
    html = pages.novel_page(first=1, last=50, last_page=3)
    link = f'<li class="last"><a href="/{pages.SLUG}.html?page=3"'
    assert link in html
    last = f'<li class="last"><a href="/{pages.SLUG}.html?page={number}"'
    return {pages.NOVEL_URL: html.replace(link, last)}


@pytest.mark.parametrize("number", ["10001", "99999999", "9" * 30])
def test_a_last_page_number_above_the_limit_is_a_parse_error(number):
    source, fetcher = source_with(with_last_page_number(number))

    with pytest.raises(ParseError) as raised:
        source.novel(pages.NOVEL_URL)

    assert raised.value.url == pages.NOVEL_URL
    assert raised.value.reason == (
        "the link to the last list page has a page number above 10000"
    )
    assert fetcher.requests == [pages.NOVEL_URL]


def test_a_last_page_number_of_10000_is_read():
    site = with_last_page_number("10000")
    last_url = f"{pages.NOVEL_URL}?page=10000"
    site[last_url] = pages.novel_page(first=499951, last=499953, page=3, last_page=3)
    source, fetcher = source_with(site)

    _, toc = source.novel(pages.NOVEL_URL)

    assert isinstance(toc, Paged)
    assert toc.page_count == 10000
    assert fetcher.requests == [pages.NOVEL_URL, last_url]


@pytest.mark.parametrize("number", ["000003", "0" * 30 + "3"])
def test_a_last_page_number_with_zeros_before_it_is_read(number):
    site = pages.site(107)
    link = f'<li class="last"><a href="/{pages.SLUG}.html?page=3"'
    assert link in site[pages.NOVEL_URL]
    site[pages.NOVEL_URL] = site[pages.NOVEL_URL].replace(
        link, f'<li class="last"><a href="/{pages.SLUG}.html?page={number}"'
    )
    source, fetcher = source_with(site)

    _, toc = source.novel(pages.NOVEL_URL)

    assert isinstance(toc, Paged)
    assert toc.page_count == 3
    assert toc.last_page == chapter_refs(101, 107)
    assert fetcher.requests == [pages.NOVEL_URL, pages.list_url(3)]


def test_read_page_requests_one_list_page():
    source, fetcher = source_with(pages.site(107))
    _, toc = source.novel(pages.NOVEL_URL)
    assert isinstance(toc, Paged)
    fetcher.requests.clear()

    refs = toc.read_page(2)

    assert refs == chapter_refs(51, 100)
    assert fetcher.requests == [pages.list_url(2)]


def with_added_links(site: dict[str, str], page: int, paths: list[str]) -> None:
    html = site[pages.list_url(page)]
    end = html.index("</ul>", html.index('<ul class="list-chapter">'))
    items = "".join(
        f'<li><a href="{path}" title="Added">Added</a></li>' for path in paths
    )
    site[pages.list_url(page)] = html[:end] + items + html[end:]


def added_chapters(count: int) -> list[str]:
    return [f"/{pages.SLUG}/added-{n}.html" for n in range(1, count + 1)]


@pytest.mark.parametrize(
    ("added", "links"),
    [
        (added_chapters(1), 51),
        (added_chapters(10), 60),
        (added_chapters(60), 110),
        ([pages.chapter_path(60)], 51),
    ],
)
def test_a_middle_list_page_with_more_links_than_the_page_size_is_a_parse_error(
    added, links
):
    site = pages.site(120)
    with_added_links(site, 2, added)
    source, fetcher = source_with(site)
    _, toc = source.novel(pages.NOVEL_URL)
    assert isinstance(toc, Paged)

    with pytest.raises(ParseError) as raised:
        toc.read_page(2)

    assert raised.value.url == pages.list_url(2)
    assert raised.value.reason == f"the list page has {links} chapters, more than 50"
    assert fetcher.requests == [pages.list_url(1), pages.list_url(3), pages.list_url(2)]


def test_a_last_list_page_with_more_links_than_the_page_size_is_a_parse_error():
    site = pages.site(120)
    with_added_links(site, 3, added_chapters(31))
    source, fetcher = source_with(site)

    with pytest.raises(ParseError) as raised:
        source.novel(pages.NOVEL_URL)

    assert raised.value.url == pages.list_url(3)
    assert raised.value.reason == "the list page has 51 chapters, more than 50"
    assert fetcher.requests == [pages.list_url(1), pages.list_url(3)]


@pytest.mark.parametrize("links", [49, 51])
def test_a_first_list_page_with_a_link_count_other_than_the_page_size_is_a_parse_error(
    links,
):
    site = {pages.NOVEL_URL: pages.novel_page(first=1, last=links, last_page=3)}
    source, fetcher = source_with(site)

    with pytest.raises(ParseError) as raised:
        source.novel(pages.NOVEL_URL)

    assert raised.value.url == pages.NOVEL_URL
    assert raised.value.reason == f"the first list page has {links} chapters, not 50"
    assert fetcher.requests == [pages.NOVEL_URL]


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


def test_a_short_list_page_ends_the_list_before_the_count_of_the_novel_page(
    tmp_path, capsys, no_terminal
):
    site = pages.site(107)
    site[pages.list_url(2)] = pages.novel_page(first=51, last=99, page=2, last_page=3)

    code, fetcher = run_command(
        site, pages.NOVEL_URL, "-c", "100-", "-o", str(tmp_path)
    )

    assert code == 0
    book = tmp_path / "The Lantern Archivist (100-).epub"
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [book.name]
    assert shelves(book) == list(range(101, 108))
    shown = capsys.readouterr()
    assert shown.err == ""
    assert shown.out.splitlines()[-2].startswith(f"Saved {book} (7 of 7 chapters, ")
    assert (
        shown.out.splitlines()[-1]
        == "To get new chapters later, type: lightnovel-get --update"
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


def test_a_source_makes_no_address_from_a_novel_name():
    assert not hasattr(Source, "url_for")
    assert not hasattr(NovelfullSource, "url_for")


def test_registry_finds_a_source_by_an_address_and_by_the_source_name():
    sources = default_sources(FakeFetcher({}))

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


def test_a_list_page_with_an_address_that_cannot_be_read_stops_before_any_chapter(
    tmp_path, capsys, no_terminal
):
    site = pages.site(107)
    site[pages.list_url(2)] = with_unreadable_chapter_address(
        site[pages.list_url(2)], 70
    )

    code, fetcher = run_command(site, pages.NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert list(tmp_path.iterdir()) == []
    err = capsys.readouterr().err
    assert err.startswith(
        f"The page {pages.list_url(2)} does not have the expected layout: "
    )
    assert err.endswith("\nNothing was saved.\n")
    assert err.count("\n") == 2
    assert fetcher.requests == [pages.list_url(1), pages.list_url(3), pages.list_url(2)]


@pytest.mark.parametrize("full_read", [False, True])
def test_a_list_page_with_an_address_that_cannot_be_read_keeps_the_stored_book(
    tmp_path, capsys, no_terminal, full_read
):
    site = pages.site(107)
    run_command(site, pages.NOVEL_URL, "-o", str(tmp_path))
    book = tmp_path / "The Lantern Archivist.epub"
    before = book.read_bytes()
    capsys.readouterr()
    site[pages.list_url(2)] = with_unreadable_chapter_address(
        site[pages.list_url(2)], 70
    )
    if full_read:
        without_the_link(site, 103)

    code, fetcher = run_command(site, pages.NOVEL_URL, "-o", str(tmp_path))

    shown = capsys.readouterr()
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [book.name]
    assert book.read_bytes() == before
    assert shelves(book) == list(range(1, 108))
    assert not any("/chapter-" in url for url in fetcher.requests)
    if not full_read:
        assert code == 0
        assert fetcher.requests == [pages.NOVEL_URL, pages.list_url(3)]
        assert shown.err == ""
        assert shown.out.splitlines()[-1] == (
            "The Lantern Archivist: no new chapters. The book did not change."
        )
        return
    assert code == 1
    assert fetcher.requests == [pages.NOVEL_URL, pages.list_url(3), pages.list_url(2)]
    assert shown.err == (
        f"The page {pages.list_url(2)} does not have the expected layout: "
        "a chapter link has an address that the tool cannot read.\n"
    )
    assert shown.out.splitlines()[-1].startswith(f"Saved {book} (107 of 107 chapters, ")


@pytest.mark.parametrize("fault", ["chapter address", "9" * 5000, "99999999"])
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
            link, f'<li class="last"><a href="/{pages.SLUG}.html?page={fault}"'
        )

    code, fetcher = run_command(site, pages.NOVEL_URL, "-o", str(tmp_path))

    assert code == 1
    assert list(tmp_path.iterdir()) == []
    assert (
        f"The page {pages.NOVEL_URL} does not have the expected layout: "
        in capsys.readouterr().err
    )
    assert fetcher.requests == [pages.NOVEL_URL]


def list_page_of(number: int) -> str:
    return pages.list_url((number - 1) // pages.PAGE_SIZE + 1)


def link_to_the_chapter_before(site: dict[str, str], number: int) -> None:
    link = f'href="{pages.chapter_path(number)}"'
    assert site[list_page_of(number)].count(link) == 1
    site[list_page_of(number)] = site[list_page_of(number)].replace(
        link, f'href="{pages.chapter_path(number - 1)}"'
    )


def without_the_link(site: dict[str, str], number: int) -> None:
    item = re.compile(
        r"<li><span[^>]*></span><a href=\""
        + re.escape(pages.chapter_path(number))
        + r"\"[^>]*>.*?</a></li>"
    )
    site[list_page_of(number)], removed = item.subn("", site[list_page_of(number)])
    assert removed == 1


def chapter_documents(path: Path) -> list[str]:
    book = epub.read_epub(str(path))
    names = [book.get_item_with_id(item_id).get_name() for item_id, _ in book.spine]
    return [name for name in names if name.startswith("chapter-")]


def list_requests(fetcher: FakeFetcher) -> list[str]:
    return [url for url in fetcher.requests if url.startswith(pages.NOVEL_URL)]


def shelves(path: Path) -> list[int | None]:
    book = epub.read_epub(str(path))
    items = [book.get_item_with_id(item_id) for item_id, _ in book.spine]
    found = [
        re.search(r"The lamp on shelf (\d+) burned low\.", item.get_content().decode())
        for item in items
        if item.get_name().startswith("chapter-")
    ]
    return [int(match.group(1)) if match else None for match in found]


def shelf_at(position: int, fault: int) -> int:
    return position if position < fault else position + 1


@pytest.mark.parametrize(
    ("count", "fault", "chapters", "book", "numbers", "moved", "list_pages"),
    [
        (120, ("repeat", 70), "all", "", (1, 119), (70, 71), [1, 3, 2]),
        (120, ("repeat", 110), "100-", " (100-)", (100, 119), (110, 111), [1, 3, 2]),
        (120, ("repeat", 55), "40-60", " (40-60)", (40, 60), (55, 56), [1, 3, 2]),
        (200, ("repeat", 70), "all", "", (1, 199), (70, 71), [1, 4, 2, 3]),
        (
            200,
            ("repeat", 70),
            "100-200",
            " (100-200)",
            (100, 199),
            (100, 101),
            [1, 4, 2, 3],
        ),
        (120, ("repeat", 30), "50-120", " (50-120)", (50, 119), (50, 51), [1, 3, 2]),
        (120, ("repeat", 110), "101-110", " (101-110)", (101, 110), (110, 111), [1, 3]),
        (120, ("missing", 75), "70-120", " (70-120)", (70, 119), (75, 76), [1, 3, 2]),
    ],
)
def test_a_repeated_or_missing_link_numbers_the_chapters_with_no_gap_to_the_end_of_the_list(
    tmp_path,
    capsys,
    no_terminal,
    count,
    fault,
    chapters,
    book,
    numbers,
    moved,
    list_pages,
):
    site = pages.site(count)
    kind, link = fault
    if kind == "repeat":
        link_to_the_chapter_before(site, link)
    else:
        without_the_link(site, link)

    code, fetcher = run_command(
        site, pages.NOVEL_URL, "-c", chapters, "-o", str(tmp_path)
    )

    assert code == 0
    path = tmp_path / f"The Lantern Archivist{book}.epub"
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [path.name]
    first, last = numbers
    expected = [shelf_at(n, link) for n in range(first, last + 1)]
    assert shelves(path) == expected
    number, chapter = moved
    assert expected[number - first] == chapter
    shown = capsys.readouterr()
    assert shown.err == ""
    saved = last - first + 1
    later = chapters in ("all", "100-")
    lines = shown.out.splitlines()
    assert lines[-2 if later else -1].startswith(
        f"Saved {path} ({saved} of {saved} chapters, "
    )
    assert (
        lines[-1] == "To get new chapters later, type: lightnovel-get --update"
    ) is later
    assert f" {saved}/{saved} " in shown.out
    assert list_requests(fetcher) == [pages.list_url(page) for page in list_pages]
    assert [url for url in fetcher.requests if "/chapter-" in url] == [
        pages.chapter_url(shelf) for shelf in expected
    ]


def test_a_selection_after_the_end_of_the_list_is_a_usage_error(
    tmp_path, capsys, no_terminal
):
    site = pages.site(120)
    link_to_the_chapter_before(site, 110)

    code, fetcher = run_command(site, pages.NOVEL_URL, "-c", "120", "-o", str(tmp_path))

    assert code == 2
    assert list(tmp_path.iterdir()) == []
    shown = capsys.readouterr()
    assert shown.err.startswith("usage: lightnovel-get ")
    assert shown.err.endswith(
        "lightnovel-get: error: --chapters: The selection has no chapter in 1-119.\n"
    )
    assert shown.out.splitlines()[-1].startswith("╰")
    assert fetcher.requests == [pages.list_url(1), pages.list_url(3)]


def test_a_selection_on_one_middle_list_page_reads_only_that_list_page(
    tmp_path, no_terminal
):
    code, fetcher = run_command(
        pages.site(200), pages.NOVEL_URL, "-c", "51-60", "-o", str(tmp_path)
    )

    assert code == 0
    assert list_requests(fetcher) == [
        pages.list_url(1),
        pages.list_url(4),
        pages.list_url(2),
    ]


def test_a_missing_page_after_a_repeated_link_gets_a_note_and_the_same_command_gets_it(
    tmp_path, capsys, no_terminal
):
    site = pages.site(120)
    link_to_the_chapter_before(site, 70)
    page = site.pop(pages.chapter_url(81))
    expected = [shelf_at(n, 70) for n in range(1, 120)]

    code, fetcher = run_command(site, pages.NOVEL_URL, "-c", "all", "-o", str(tmp_path))

    assert code == 1
    book = tmp_path / "The Lantern Archivist.epub"
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [book.name]
    assert shelves(book) == [None if shelf == 81 else shelf for shelf in expected]
    assert [url for url in fetcher.requests if "/chapter-" in url] == [
        pages.chapter_url(shelf) for shelf in expected
    ]
    shown = capsys.readouterr()
    assert shown.err == (
        "Chapter 80 has no text on the site. The book has a note in its place.\n"
    )
    assert shown.out.splitlines()[-1].startswith(f"Saved {book} (118 of 119 chapters, ")
    site[pages.chapter_url(81)] = page

    code, fetcher = run_command(site, pages.NOVEL_URL, "-o", str(tmp_path))

    assert code == 0
    assert shelves(book) == expected
    assert [url for url in fetcher.requests if "/chapter-" in url] == [
        pages.chapter_url(81)
    ]


def test_a_file_name_of_the_output_is_kept_when_the_list_ends_before_the_count(
    tmp_path, capsys, no_terminal
):
    site = pages.site(120)
    link_to_the_chapter_before(site, 70)
    target = tmp_path / "lanterns.epub"

    code, _ = run_command(site, pages.NOVEL_URL, "-c", "all", "-o", str(target))

    assert code == 0
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["lanterns.epub"]
    assert shelves(target) == [shelf_at(n, 70) for n in range(1, 120)]
    lines = capsys.readouterr().out.splitlines()
    assert lines[-2].startswith(f"Saved {target} (119 of 119 chapters, ")
    assert lines[-1] == "To get new chapters later, type: lightnovel-get --update"


@pytest.mark.parametrize(
    ("count", "added", "links", "list_pages"),
    [(120, 1, 51, [1, 3, 2]), (200, 10, 60, [1, 4, 2]), (200, 60, 110, [1, 4, 2])],
)
def test_a_run_of_all_chapters_stops_before_any_chapter_at_a_list_page_with_more_links(
    tmp_path, capsys, no_terminal, count, added, links, list_pages
):
    site = pages.site(count)
    with_added_links(site, 2, added_chapters(added))

    code, fetcher = run_command(site, pages.NOVEL_URL, "-c", "all", "-o", str(tmp_path))

    assert code == 1
    assert list(tmp_path.iterdir()) == []
    assert list_requests(fetcher) == [pages.list_url(page) for page in list_pages]
    assert fetcher.requests == [pages.list_url(page) for page in list_pages]
    assert capsys.readouterr().err == (
        f"The page {pages.list_url(2)} does not have the expected layout: "
        f"the list page has {links} chapters, more than 50.\n"
        "Nothing was saved.\n"
    )


def test_a_selection_that_starts_on_a_list_page_with_more_links_than_the_page_size_saves_nothing(
    tmp_path, capsys, no_terminal
):
    site = pages.site(120)
    with_added_links(site, 2, added_chapters(1))

    code, fetcher = run_command(
        site, pages.NOVEL_URL, "-c", "51-60", "-o", str(tmp_path)
    )

    assert code == 1
    assert list(tmp_path.iterdir()) == []
    assert fetcher.requests == [pages.list_url(1), pages.list_url(3), pages.list_url(2)]
    assert capsys.readouterr().err == (
        f"The page {pages.list_url(2)} does not have the expected layout: "
        "the list page has 51 chapters, more than 50.\n"
        "Nothing was saved.\n"
    )


def test_a_selection_that_needs_no_middle_list_page_does_not_read_one_with_more_links(
    tmp_path, capsys, no_terminal
):
    site = pages.site(120)
    with_added_links(site, 2, added_chapters(1))

    code, fetcher = run_command(
        site, pages.NOVEL_URL, "-c", "101-110", "-o", str(tmp_path)
    )

    assert code == 0
    book = tmp_path / "The Lantern Archivist (101-110).epub"
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [book.name]
    assert shelves(book) == list(range(101, 111))
    assert fetcher.requests == [
        pages.list_url(1),
        pages.list_url(3),
        *(pages.chapter_url(n) for n in range(101, 111)),
    ]
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("chapters", ["all", "1-10", "101-110"])
def test_a_last_list_page_with_more_links_than_the_page_size_stops_before_any_chapter(
    tmp_path, capsys, no_terminal, chapters
):
    site = pages.site(120)
    with_added_links(site, 3, added_chapters(31))

    code, fetcher = run_command(
        site, pages.NOVEL_URL, "-c", chapters, "-o", str(tmp_path)
    )

    assert code == 1
    assert list(tmp_path.iterdir()) == []
    assert fetcher.requests == [pages.list_url(1), pages.list_url(3)]
    assert capsys.readouterr().err == (
        f"The page {pages.list_url(3)} does not have the expected layout: "
        "the list page has 51 chapters, more than 50.\n"
    )


def test_a_novel_with_one_list_page_takes_each_link_of_that_page(
    tmp_path, capsys, no_terminal
):
    site = {url: html for url, html in pages.site(60).items() if "/chapter-" in url}
    site[pages.NOVEL_URL] = pages.novel_page(first=1, last=60)

    code, fetcher = run_command(site, pages.NOVEL_URL, "-c", "all", "-o", str(tmp_path))

    assert code == 0
    book = tmp_path / "The Lantern Archivist.epub"
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [book.name]
    assert chapter_documents(book) == [f"chapter-{n:05d}.xhtml" for n in range(1, 61)]
    assert fetcher.requests == [
        pages.NOVEL_URL,
        *(pages.chapter_url(n) for n in range(1, 61)),
    ]
    assert capsys.readouterr().err == ""


TEMPLATE_FIRST = (
    '<html><body><template><div id="chapter-content"><p>tpl</p></div></template>'
    '<div id="chapter-content"><p>real</p></div></body></html>'
)


TEMPLATE_WITH_ID_FIRST = TEMPLATE_FIRST.replace("<template>", '<template id="t">')
NESTED_CONTENT = (
    '<html><body><div id="chapter-content"><p>out</p>'
    '<div id="chapter-content"><p>in</p></div></div></body></html>'
)


@pytest.mark.parametrize("html", [TEMPLATE_FIRST, TEMPLATE_WITH_ID_FIRST])
def test_extract_chapter_skips_a_content_element_in_a_template(html):
    assert html.count("<template") == 1
    assert extract_chapter(html, pages.chapter_url(1)) == (
        '<div id="chapter-content"><p>real</p></div>'
    )


def test_extract_chapter_gives_the_outer_of_two_nested_content_elements():
    assert extract_chapter(NESTED_CONTENT, pages.chapter_url(1)) == (
        '<div id="chapter-content"><p>out</p>'
        '<div id="chapter-content"><p>in</p></div></div>'
    )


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
    (TEMPLATE_FIRST, "<p>real</p>"),
    (TEMPLATE_WITH_ID_FIRST, "<p>real</p>"),
    (NESTED_CONTENT, "<p>out</p><div><p>in</p></div>"),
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


SEARCH_PAGE = "https://novels.test/search?keyword=lantern"


def hit(title: str, path: str, authors: tuple[str, ...] = (), latest: str = "") -> Hit:
    return Hit(title, "https://novels.test" + path, "novelfull", authors, latest)


def result_page(*rows: str) -> str:
    rows_html = "".join('<div class="row">' + row + "</div>" for row in rows)
    return '<html><body><div class="list-truyen">' + rows_html + "</div></body></html>"


def title_row(href: str, title: str) -> str:
    return f'<h3 class="truyen-title"><a href="{href}" title="{title}">{title}</a></h3>'


FIRST = title_row("/first-good.html", "First Good")
LAST = title_row("/last-good.html", "Last Good")
GOOD_HITS = (hit("First Good", "/first-good.html"), hit("Last Good", "/last-good.html"))


def test_novelfull_source_is_searchable():
    source, _ = source_with({})

    class NoSearch:
        name = "nosearch"

        def matches(self, url: str) -> bool:
            return False

    assert isinstance(source, Searchable)
    assert not isinstance(NoSearch(), Searchable)
    assert not hasattr(Source, "search")


@pytest.mark.parametrize(
    ("query", "address"),
    [
        ("dust & brass's", "https://novels.test/search?keyword=dust+%26+brass%27s"),
        ("  lantern \n", "https://novels.test/search?keyword=lantern"),
        ("the lantern", "https://novels.test/search?keyword=the+lantern"),
        ("a#b?c=d", "https://novels.test/search?keyword=a%23b%3Fc%3Dd"),
        ("夜灯", "https://novels.test/search?keyword=%E5%A4%9C%E7%81%AF"),
        ("lamp\udcffoil", "https://novels.test/search?keyword=lamp%3Foil"),
    ],
)
def test_search_sends_one_request_with_the_encoded_query(query, address):
    source, fetcher = source_with({address: pages.results_page([])})

    assert source.search(query) == ()
    assert fetcher.requests == [address]


@pytest.mark.parametrize("query", ["", " ", "\t\n  "])
def test_search_of_a_query_with_no_text_sends_no_request(query):
    source, fetcher = source_with({})

    assert source.search(query) == ()
    assert fetcher.requests == []


def test_search_gives_the_hits_of_the_page():
    address = "https://novels.test/search?keyword=dust"
    source, _ = source_with({address: pages.search_page("dust")})

    assert source.search("dust") == (
        hit(
            "Dust and Brass",
            "/dust-and-brass.html",
            ("Wendell Ashgrove",),
            "Chapter 12: The Gear of Hour 12",
        ),
    )


def test_search_reads_a_row_link_against_the_address_of_the_result_page():
    fetcher = FakeFetcher(
        {
            "https://novels.test/shelf/search?keyword=lamp": result_page(
                title_row("lantern.html", "Lantern")
            )
        }
    )
    source = NovelfullSource(fetcher, base_url="https://novels.test/shelf")

    assert [found.url for found in source.search("lamp")] == [
        "https://novels.test/shelf/lantern.html"
    ]


class RaisingFetcher:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def text(self, url: str) -> str:
        raise self.error


@pytest.mark.parametrize(
    "error",
    [
        RobotsError(SEARCH_PAGE, "does not permit this address"),
        BotCheckError(SEARCH_PAGE, "HTTP 403, a bot check"),
        LoginWallError(SEARCH_PAGE, "the site sent the request to /auth/login"),
        NotFoundError(SEARCH_PAGE, "HTTP 404, the page does not exist"),
        HostBusyError(SEARCH_PAGE, "a second lightnovel-get run uses novels.test now"),
        FetchError(SEARCH_PAGE, "HTTP 500 (after 4 attempts)"),
    ],
)
def test_search_gives_each_error_of_the_fetch_client_to_the_caller(error):
    source = NovelfullSource(RaisingFetcher(error), base_url=pages.BASE)

    with pytest.raises(type(error)) as raised:
        source.search("lantern")

    assert raised.value is error


def test_parse_search_reads_title_address_author_and_latest_chapter():
    hits = parse_search(pages.search_page("a"), SEARCH_PAGE)

    assert hits == (
        Hit(
            title="Lantern of the Archive",
            url="https://novels.test/lantern-of-the-archive.html",
            source="novelfull",
            authors=("Tomas Reyes",),
            latest="Chapter 95",
        ),
        Hit(
            title="The Lantern Archivist",
            url="https://novels.test/the-lantern-archivist.html",
            source="novelfull",
            authors=("Mira Okonkwo-Vale",),
            latest="Chapter 120: Shelf 120 of the Archive",
        ),
        Hit(
            title="Dust and Brass",
            url="https://novels.test/dust-and-brass.html",
            source="novelfull",
            authors=("Wendell Ashgrove",),
            latest="Chapter 12: The Gear of Hour 12",
        ),
    )


@pytest.mark.parametrize(
    "html",
    [
        pages.search_page("zzzz"),
        pages.results_page([]),
        "<html><body><p>The layout changed.</p></body></html>",
        "",
        '<div class="list-side"><div class="row">' + FIRST + "</div></div>",
    ],
)
def test_parse_search_of_a_page_with_no_result_is_empty(html):
    assert parse_search(html, SEARCH_PAGE) == ()


@pytest.mark.parametrize(
    "row",
    [
        '<h3 class="truyen-title">No Link</h3>',
        '<a href="/no-heading.html" title="No Heading">No Heading</a>',
        '<h3 class="truyen-title"><a title="No Address">No Address</a></h3>',
        title_row("http://[x/bad.html", "Bad Address"),
        title_row("https://novels.test:abc/bad.html", "Bad Port"),
        title_row("ftp://novels.test/bad.html", "Not HTTP"),
        title_row("https://user:pw@novels.test/bad.html", "With A User"),
        title_row("https://other.test/bad.html", "Other Host"),
        title_row("https://novels.test.evil.test/bad.html", "Longer Host"),
        title_row("mailto:keeper@novels.test", "Mail"),
        '<h3 class="truyen-title"><a href="/no-title.html" title=""> </a></h3>',
        '<h3 class="truyen-title"><a href="/no-title.html" title=" \t"><span>\n</span></a></h3>',
    ],
)
def test_parse_search_skips_a_row_that_is_not_a_hit(row):
    assert parse_search(result_page(FIRST, row, LAST), SEARCH_PAGE) == GOOD_HITS


@pytest.mark.parametrize(
    "href",
    [
        "",
        "#top",
        "?page=2",
        "/search",
        "/search?keyword=oil",
        "search",
        ".",
        "/",
        "https://novels.test",
    ],
)
def test_parse_search_skips_a_row_link_to_the_result_page_or_the_site_root(href):
    page = result_page(FIRST, title_row(href, "Lamp"), LAST)

    assert parse_search(page, "https://novels.test/search?keyword=lamp") == GOOD_HITS


@pytest.mark.parametrize("href", ["/search/", "/search.html"])
def test_parse_search_keeps_a_row_link_whose_path_only_starts_like_the_result_page(
    href,
):
    page = result_page(title_row(href, "Lamp"))

    assert parse_search(page, "https://novels.test/search?keyword=lamp") == (
        hit("Lamp", href),
    )


def test_parse_search_keeps_a_row_link_whose_path_is_only_parameters():
    page = result_page(title_row(";x", "Lamp"))

    assert parse_search(page, "https://novels.test/search?keyword=lamp") == (
        hit("Lamp", "/;x"),
    )


@pytest.mark.parametrize(
    ("href", "hits"),
    [
        ("/shelf/search", ()),
        ("search", ()),
        ("/search", (hit("Lamp", "/search"),)),
    ],
)
def test_parse_search_reads_the_path_of_the_result_page_of_a_base_with_a_path(
    href, hits
):
    page = result_page(title_row(href, "Lamp"))

    assert parse_search(page, "https://novels.test/shelf/search?keyword=lamp") == hits


XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>\n'


def test_parse_search_reads_a_page_after_an_xml_declaration_with_no_warning():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        hits = parse_search(XML_DECLARATION + pages.search_page("lantern"), SEARCH_PAGE)

    assert hits == (
        hit(
            "Lantern of the Archive",
            "/lantern-of-the-archive.html",
            ("Tomas Reyes",),
            "Chapter 95",
        ),
        hit(
            "The Lantern Archivist",
            "/the-lantern-archivist.html",
            ("Mira Okonkwo-Vale",),
            "Chapter 120: Shelf 120 of the Archive",
        ),
    )
    assert [str(warning.message) for warning in caught] == []


def test_parse_search_of_a_body_that_is_only_an_address_gives_no_warning():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        hits = parse_search(
            "https://novels.test/the-lantern-archivist.html", SEARCH_PAGE
        )

    assert hits == ()
    assert [str(warning.message) for warning in caught] == []


def test_parse_search_leaves_the_warning_filters_of_the_process_alone():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        parse_search(XML_DECLARATION + pages.search_page("dust"), SEARCH_PAGE)
        parse_search("https://novels.test/the-lantern-archivist.html", SEARCH_PAGE)
        warnings.warn("a later parse", XMLParsedAsHTMLWarning)
        warnings.warn("a later parse", MarkupResemblesLocatorWarning)

    assert [warning.category for warning in caught] == [
        XMLParsedAsHTMLWarning,
        MarkupResemblesLocatorWarning,
    ]


LIST_PAGE = pages.list_url(2)
CHAPTER_PAGE = pages.BASE + pages.chapter_path(1)
ADDRESS_BODY = "https://novels.test/the-lantern-archivist.html"


def parse_the_novel_page(html: str) -> object:
    return parse_novel_page(html, pages.NOVEL_URL)


def parse_the_list_page(html: str) -> object:
    return parse_chapter_links(html, LIST_PAGE)


def read_the_chapter_content(html: str) -> object:
    return extract_chapter(html, CHAPTER_PAGE)


PARSE_CALLS = [
    pytest.param(
        parse_the_novel_page, pages.novel_page(first=1, last=3), id="novel page"
    ),
    pytest.param(
        parse_the_list_page,
        pages.novel_page(first=51, last=53, page=2, last_page=2),
        id="list page",
    ),
    pytest.param(
        read_the_chapter_content,
        pages.chapter_page(["The lamp went dark."]),
        id="chapter content",
    ),
]


@pytest.mark.parametrize(("call", "page"), PARSE_CALLS)
def test_a_page_after_an_xml_declaration_is_read_with_no_warning(call, page):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        read = call(XML_DECLARATION + page)

    assert read == call(page)
    assert [str(warning.message) for warning in caught] == []


@pytest.mark.parametrize(("call", "page"), PARSE_CALLS)
def test_a_body_that_is_only_an_address_gives_no_warning(call, page):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(ParseError):
            call(ADDRESS_BODY)

    assert [str(warning.message) for warning in caught] == []


@pytest.mark.parametrize(("call", "page"), PARSE_CALLS)
def test_each_parse_call_leaves_the_warning_filters_of_the_process_alone(call, page):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        call(XML_DECLARATION + page)
        with pytest.raises(ParseError):
            call(ADDRESS_BODY)
        warnings.warn("a later parse", XMLParsedAsHTMLWarning)
        warnings.warn("a later parse", MarkupResemblesLocatorWarning)

    assert [warning.category for warning in caught] == [
        XMLParsedAsHTMLWarning,
        MarkupResemblesLocatorWarning,
    ]


def test_a_novel_title_has_u_fffd_in_place_of_u_0000():
    page = pages.novel_page(first=1, last=3, title="The Lantern\x00Archivist")

    assert parse_novel_page(page, pages.NOVEL_URL).title == "The Lantern�Archivist"


def test_a_chapter_title_of_a_list_page_has_u_fffd_in_place_of_u_0000():
    page = pages.novel_page(
        first=51,
        last=51,
        page=2,
        last_page=2,
        links=[(pages.chapter_path(51), "Chapter 51:\x00The Lamp")],
    )

    (link,) = parse_chapter_links(page, LIST_PAGE)

    assert link.title == "Chapter 51:�The Lamp"


@pytest.mark.parametrize(
    ("page", "href", "address"),
    [
        (SEARCH_PAGE, "/x.html?page=2#top", "https://novels.test/x.html"),
        (SEARCH_PAGE, "x.html", "https://novels.test/x.html"),
        (SEARCH_PAGE, "http://www.novels.test/x.html", "https://novels.test/x.html"),
        (SEARCH_PAGE, "HTTPS://NOVELS.TEST/X.html", "https://novels.test/X.html"),
        (SEARCH_PAGE, "https://novels.test:8443/x.html", "https://novels.test/x.html"),
        (
            "http://127.0.0.1:8123/search?keyword=x",
            "/x.html",
            "http://127.0.0.1:8123/x.html",
        ),
        (
            "http://127.0.0.1:8123/search?keyword=x",
            "https://127.0.0.1:9999/x.html#a",
            "http://127.0.0.1:8123/x.html",
        ),
    ],
)
def test_hit_address_has_the_scheme_host_and_port_of_the_result_page(
    page, href, address
):
    hits = parse_search(result_page(title_row(href, "Found")), page)

    assert [found.url for found in hits] == [address]


def test_the_first_of_two_rows_with_the_same_address_is_the_hit():
    rows = (
        title_row("/same.html", "First Title"),
        title_row("https://www.novels.test/same.html?page=2", "Second Title"),
        LAST,
    )

    assert parse_search(result_page(*rows), SEARCH_PAGE) == (
        hit("First Title", "/same.html"),
        hit("Last Good", "/last-good.html"),
    )


@pytest.mark.parametrize(
    ("link", "title"),
    [
        ('<a href="/t.html" title="  Spaced \n  Title ">Link Text</a>', "Spaced Title"),
        ('<a href="/t.html" title=" \t ">Link  \n <b>Text</b> </a>', "Link Text"),
        ('<a href="/t.html">Only   Text</a>', "Only Text"),
    ],
)
def test_hit_title_is_the_title_attribute_or_else_the_link_text(link, title):
    page = result_page(f'<h3 class="truyen-title">{link}</h3>')

    assert [found.title for found in parse_search(page, SEARCH_PAGE)] == [title]


def test_hit_authors_and_latest_chapter_come_from_their_own_row():
    page = result_page(
        title_row("/bare.html", "Bare")
        + '<span class="author"> </span><span class="chapter-text"></span>',
        title_row("/full.html", "Full")
        + '<span class="author"> Ann  Bell, Cy Dorn </span>'
        + '<a href="/full/9.html"><span class="chapter-text"> Chapter  9 </span></a>',
        title_row("/none.html", "None"),
    )

    assert parse_search(page, SEARCH_PAGE) == (
        hit("Bare", "/bare.html"),
        hit("Full", "/full.html", ("Ann Bell, Cy Dorn",), "Chapter 9"),
        hit("None", "/none.html"),
    )


def test_hit_keeps_each_character_of_the_site_that_is_not_white_space():
    title = "Lamp\x01Oil \u202eDusk"
    assert not any(char.isspace() for char in "\x01\u202e")
    page = result_page(
        title_row("/odd.html", title)
        + '<span class="author">Ann\x01Bell</span>'
        + '<span class="chapter-text">Chapter\u202e 3</span>'
    )

    assert parse_search(page, SEARCH_PAGE) == (
        hit(title, "/odd.html", ("Ann\x01Bell",), "Chapter\u202e 3"),
    )


def test_hit_keeps_letters_that_are_not_ascii_in_each_value():
    page = result_page(
        '<h3 class="truyen-title"><a href="/attribute.html" title="夜灯 Écrivain">Lamp</a></h3>'
        + '<span class="author">夜灯 Écrivain</span>'
        + '<span class="chapter-text">第3章 Éclat</span>',
        '<h3 class="truyen-title"><a href="/link-text.html">夜灯 Écrivain</a></h3>',
    )

    assert parse_search(page, SEARCH_PAGE) == (
        hit("夜灯 Écrivain", "/attribute.html", ("夜灯 Écrivain",), "第3章 Éclat"),
        hit("夜灯 Écrivain", "/link-text.html"),
    )


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (
            '<h3 class="truyen-title"><a href="/attribute.html" title="Lamp\x00Oil">Lamp</a></h3>',
            hit("Lamp\ufffdOil", "/attribute.html"),
        ),
        (
            '<h3 class="truyen-title"><a href="/link-text.html">Lamp\x00Oil</a></h3>',
            hit("Lamp\ufffdOil", "/link-text.html"),
        ),
        (
            title_row("/author.html", "Lamp") + '<span class="author">A\x00B</span>',
            hit("Lamp", "/author.html", ("A\ufffdB",)),
        ),
        (
            title_row("/latest.html", "Lamp")
            + '<span class="chapter-text">C\x003</span>',
            hit("Lamp", "/latest.html", (), "C\ufffd3"),
        ),
    ],
)
def test_hit_has_u_fffd_in_place_of_u_0000_in_each_value(row, expected):
    assert parse_search(result_page(row), SEARCH_PAGE) == (expected,)


@pytest.fixture
def local_source(tmp_path):
    servers: list[fixture_site.FixtureServer] = []
    fetchers: list[Fetcher] = []

    def start(*flags: str) -> tuple[NovelfullSource, fixture_site.FixtureServer]:
        server = fixture_site.build(["--chapters", "3", *flags]).start()
        assert server.url.startswith("http://127.0.0.1:")
        fetcher = Fetcher(delay=0)
        servers.append(server)
        fetchers.append(fetcher)
        return NovelfullSource(fetcher, base_url=server.url), server

    yield start
    for fetcher in fetchers:
        fetcher.close()
    for server in servers:
        server.close()


def test_search_sends_one_search_request_after_the_robots_request(local_source):
    source, server = local_source()

    hits = source.search("lantern")

    assert server.paths == ["/robots.txt", "/search?keyword=lantern"]
    assert [(found.title, found.url) for found in hits] == [
        ("Lantern of the Archive", server.url + "/lantern-of-the-archive.html"),
        ("The Lantern Archivist", server.url + "/the-lantern-archivist.html"),
    ]


def test_search_of_a_query_with_no_text_sends_no_robots_request(local_source):
    source, server = local_source()

    assert source.search(" \t ") == ()
    assert server.paths == []


def test_search_that_robots_txt_does_not_permit_sends_no_search_request(
    local_source, tmp_path
):
    rules = tmp_path / "rules.txt"
    rules.write_text("User-agent: *\nDisallow: /search\n")
    source, server = local_source("--robots", str(rules))

    with pytest.raises(RobotsError):
        source.search("lantern")

    assert server.paths == ["/robots.txt"]


@pytest.mark.parametrize(
    ("query", "title", "total"),
    [
        ("the lantern archivist", "The Lantern Archivist", 3),
        ("dust", "Dust and Brass", 12),
    ],
)
def test_novel_of_a_hit_address_has_the_same_address(local_source, query, title, total):
    source, _ = local_source()

    (found,) = source.search(query)
    novel, toc = source.novel(found.url)

    assert novel.url == found.url
    assert novel.title == title
    assert toc_total(toc) == total


def test_hit_has_the_fields_of_the_contract_in_their_order():
    found = Hit("A Title", "https://novels.test/a.html", "novelfull")

    assert found == Hit(
        title="A Title",
        url="https://novels.test/a.html",
        source="novelfull",
        authors=(),
        latest="",
    )
    with pytest.raises(AttributeError):
        found.title = "Another Title"


def test_hit_fields_are_exactly_those_of_the_contract_in_their_order():
    assert [field.name for field in dataclasses.fields(Hit)] == [
        "title",
        "url",
        "source",
        "authors",
        "latest",
    ]


def test_hit_with_no_source_raises_type_error():
    with pytest.raises(TypeError):
        Hit("Lamp", "https://novels.test/lamp.html")


def test_parse_search_reads_only_the_result_rows_of_the_container():
    page = (
        '<div class="list-truyen">'
        + '<div class="row">'
        + FIRST
        + "</div>"
        + '<div class="featured">'
        + title_row("/featured.html", "Featured")
        + "</div>"
        + '<div class="row">'
        + LAST
        + "</div>"
        + "</div>"
    )

    assert parse_search(page, SEARCH_PAGE) == GOOD_HITS


def test_parse_search_keeps_each_hit_of_a_long_page_in_page_order():
    rows = [
        pages.SearchRow(f"Invented Title {n}", f"/invented-{n}.html")
        for n in range(1, 26)
    ]

    hits = parse_search(pages.results_page(rows), SEARCH_PAGE)

    assert [found.url for found in hits] == [
        f"https://novels.test/invented-{n}.html" for n in range(1, 26)
    ]
