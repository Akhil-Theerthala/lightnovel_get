from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup, Comment, Tag

from lightnovel_get.fetch import Fetcher
from lightnovel_get.model import Chapter, ChapterRef, Novel
from lightnovel_get.sources import ParseError

PAGE_SIZE = 50

_REMOVED_TAGS = ("script", "style", "ins", "iframe", "noscript", "img")
_SITE_NOTICE = "report chapter"
_APOSTROPHES = re.compile("['\u2019]")
_NOT_SLUG = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class ChapterLink:
    title: str
    url: str


@dataclass(frozen=True)
class NovelPage:
    title: str
    authors: tuple[str, ...]
    genres: tuple[str, ...]
    status: str | None
    description: str
    cover_url: str | None
    page_count: int
    links: tuple[ChapterLink, ...]


class NovelfullSource:
    name = "novelfull"

    def __init__(
        self, fetcher: Fetcher, base_url: str = "https://novelfull.com"
    ) -> None:
        self._fetcher = fetcher
        self._base_url = base_url.rstrip("/")

    def matches(self, url: str) -> bool:
        return _host(url) == _host(self._base_url)

    def url_for(self, name: str) -> str:
        slug = _NOT_SLUG.sub("-", _APOSTROPHES.sub("", name.casefold())).strip("-")
        return f"{self._base_url}/{slug}.html"

    def novel(self, url: str) -> Novel:
        url = urlsplit(url)._replace(query="", fragment="").geturl()
        page = parse_novel_page(self._fetcher.text(url), url)
        last_links = page.links
        if page.page_count > 1:
            if len(page.links) != PAGE_SIZE:
                raise ParseError(
                    url,
                    f"the first list page has {len(page.links)} chapters, not {PAGE_SIZE}",
                )
            last_url = _list_url(url, page.page_count)
            last_links = parse_chapter_links(self._fetcher.text(last_url), last_url)
        return Novel(
            title=page.title,
            url=url,
            authors=page.authors,
            genres=page.genres,
            status=page.status,
            description=page.description,
            cover_url=page.cover_url,
            chapter_count=(page.page_count - 1) * PAGE_SIZE + len(last_links),
            source=self.name,
        )

    def chapters(self, novel: Novel, numbers: Sequence[int]) -> Iterator[Chapter]:
        list_number = 0
        list_url = novel.url
        links: tuple[ChapterLink, ...] = ()
        for number in sorted(numbers):
            wanted, index = divmod(number - 1, PAGE_SIZE)
            if wanted + 1 != list_number:
                list_number = wanted + 1
                list_url = _list_url(novel.url, list_number)
                links = parse_chapter_links(self._fetcher.text(list_url), list_url)
            if index >= len(links):
                raise ParseError(
                    list_url, f"chapter {number} is not in the chapter list"
                )
            link = links[index]
            html = parse_chapter_content(self._fetcher.text(link.url), link.url)
            yield Chapter(ChapterRef(number, link.title, link.url), html)

    def clean(self, raw: str, url: str) -> str:
        content = BeautifulSoup(raw, "lxml").select_one("div#chapter-content")
        if content is None:
            raise ParseError(url, "the chapter content was not found")
        for comment in content.find_all(string=lambda text: isinstance(text, Comment)):
            comment.extract()
        for tag in content.find_all(_REMOVED_TAGS):
            if not tag.decomposed:
                tag.decompose()
        for div in content.find_all("div"):
            if not div.decomposed and (_is_ad(div) or _is_site_notice(div)):
                div.decompose()
        # Reversed, so that a block is examined after the blocks inside it are gone.
        for block in reversed(content.find_all(["p", "div"])):
            if not block.get_text(strip=True):
                block.decompose()
        for tag in content.find_all(True):
            tag.attrs = {}
        fragment = content.decode_contents().strip()
        if not fragment:
            raise ParseError(url, "the chapter has no text")
        return fragment


def parse_novel_page(html: str, url: str) -> NovelPage:
    soup = BeautifulSoup(html, "lxml")
    title = soup.select_one("h3.title")
    if title is None:
        raise ParseError(url, "the novel title was not found")
    rows = _info_rows(soup)
    cover = soup.select_one("div.book img[src]")
    return NovelPage(
        title=_text(title),
        authors=_row_links(rows.get("author")),
        genres=_row_links(rows.get("genre")),
        status=_row_value(rows.get("status")),
        description=_description(soup),
        cover_url=_cover_url(str(cover["src"]), url) if cover else None,
        page_count=_page_count(soup, url),
        links=_chapter_links(soup, url),
    )


def parse_chapter_links(html: str, url: str) -> tuple[ChapterLink, ...]:
    return _chapter_links(BeautifulSoup(html, "lxml"), url)


def extract_chapter(html: str, url: str) -> str:
    content = BeautifulSoup(html, "lxml").select_one("div#chapter-content")
    if content is None:
        raise ParseError(url, "the chapter content was not found")
    return str(content)


def parse_chapter_content(html: str, url: str) -> str:
    content = BeautifulSoup(html, "lxml").select_one("div#chapter-content")
    if content is None:
        raise ParseError(url, "the chapter content was not found")
    for comment in content.find_all(string=lambda text: isinstance(text, Comment)):
        comment.extract()
    for tag in content.find_all(_REMOVED_TAGS):
        if not tag.decomposed:
            tag.decompose()
    for div in content.find_all("div"):
        if not div.decomposed and (_is_ad(div) or _is_site_notice(div)):
            div.decompose()
    # Reversed, so that a block is examined after the blocks inside it are gone.
    for block in reversed(content.find_all(["p", "div"])):
        if not block.get_text(strip=True):
            block.decompose()
    for tag in content.find_all(True):
        tag.attrs = {}
    fragment = content.decode_contents().strip()
    if not fragment:
        raise ParseError(url, "the chapter has no text")
    return fragment


def _is_ad(div: Tag) -> bool:
    return any(name.startswith("ads") for name in div.get("class") or ())


def _is_site_notice(div: Tag) -> bool:
    # The site ends each chapter with a plain div that asks the reader to report errors.
    return div.find(True) is None and _SITE_NOTICE in div.get_text().casefold()


def _cover_url(src: str, url: str) -> str:
    # An address that urljoin cannot read goes to the client as the page gives it, and the client refuses it.
    try:
        return urljoin(url, src)
    except ValueError:
        return src


def _chapter_links(soup: BeautifulSoup, url: str) -> tuple[ChapterLink, ...]:
    try:
        links = tuple(
            ChapterLink(
                title=str(anchor.get("title") or "").strip() or _text(anchor),
                url=urljoin(url, str(anchor["href"])),
            )
            for anchor in soup.select("ul.list-chapter li a[href]")
        )
    except ValueError:
        raise ParseError(url, "a chapter link has an address that the tool cannot read")
    if not links:
        raise ParseError(url, "no chapter links were found")
    return links


def _page_count(soup: BeautifulSoup, url: str) -> int:
    last = soup.select_one("li.last a[href]")
    if last is None:
        return 1
    try:
        pages = parse_qs(urlsplit(str(last["href"])).query).get("page", [""])
        if pages[0].isascii() and pages[0].isdigit() and int(pages[0]) >= 1:
            return int(pages[0])
    except ValueError:
        pass
    raise ParseError(url, "the link to the last list page has no page number")


def _info_rows(soup: BeautifulSoup) -> dict[str, Tag]:
    rows: dict[str, Tag] = {}
    for row in soup.select("div.info > div"):
        label = row.find("h3")
        if label is not None:
            rows[_text(label).rstrip(":").strip().casefold()] = row
    return rows


def _row_links(row: Tag | None) -> tuple[str, ...]:
    if row is None:
        return ()
    return tuple(text for anchor in row.find_all("a") if (text := _text(anchor)))


def _row_value(row: Tag | None) -> str | None:
    if row is None:
        return None
    label = row.find("h3")
    return _text(row).removeprefix(_text(label) if label else "").strip() or None


def _description(soup: BeautifulSoup) -> str:
    block = soup.select_one("div.desc-text")
    if block is None:
        return ""
    paragraphs = [_text(paragraph) for paragraph in block.find_all("p")]
    if not paragraphs:
        paragraphs = [
            " ".join(line.split()) for line in block.get_text("\n").splitlines()
        ]
    return "\n\n".join(paragraph for paragraph in paragraphs if paragraph)


def _text(tag: Tag) -> str:
    return " ".join(tag.get_text(" ").split())


def _list_url(novel_url: str, number: int) -> str:
    # The site links its first list page without a query.
    return novel_url if number == 1 else f"{novel_url}?page={number}"


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").removeprefix("www.")
    except ValueError:
        return ""
