from __future__ import annotations

import re
import warnings
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from bs4 import (
    BeautifulSoup,
    Comment,
    MarkupResemblesLocatorWarning,
    Tag,
    XMLParsedAsHTMLWarning,
)
from bs4.filter import SoupStrainer

from lightnovel_get.fetch import Fetcher, FetchError, same_origin
from lightnovel_get.model import ChapterRef, Novel, Paged
from lightnovel_get.sources import Hit, ParseError

PAGE_SIZE = 50
MAX_LIST_PAGES = 10000

_REMOVED_TAGS = ("script", "style", "ins", "iframe", "noscript", "img")
_SITE_NOTICE = "report chapter"
_APOSTROPHES = re.compile("['\u2019]")
_NOT_SLUG = re.compile(r"[^a-z0-9]+")


class _ContentOrTemplate(SoupStrainer):
    """select_one does not match an element in a template, so the parse keeps the templates too."""

    def allow_tag_creation(
        self, nsprefix: str | None, name: str, attrs: Mapping[str, object] | None
    ) -> bool:
        return name == "template" or (
            name == "div" and (attrs or {}).get("id") == "chapter-content"
        )


_CONTENT = _ContentOrTemplate()


@dataclass(frozen=True)
class NovelPage:
    title: str
    authors: tuple[str, ...]
    genres: tuple[str, ...]
    status: str | None
    description: str
    cover_url: str | None
    page_count: int
    links: tuple[ChapterRef, ...]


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

    def novel(self, url: str) -> tuple[Novel, Paged]:
        url = _canonical(url, self._base_url)
        page = parse_novel_page(self._fetcher.text(url), url)
        last_page = page.links
        if page.page_count > 1:
            if len(page.links) != PAGE_SIZE:
                raise ParseError(
                    url,
                    f"the first list page has {len(page.links)} chapters, not {PAGE_SIZE}",
                )
            last_page = self._read_page(url, page.page_count)
        novel = Novel(
            title=page.title,
            url=url,
            authors=page.authors,
            genres=page.genres,
            status=page.status,
            description=page.description,
            cover_url=page.cover_url,
            source=self.name,
        )
        toc = Paged(
            page_size=PAGE_SIZE,
            page_count=page.page_count,
            first_page=page.links,
            last_page=last_page,
            read_page=partial(self._read_page, url),
        )
        return novel, toc

    def search(self, query: str) -> tuple[Hit, ...]:
        query = query.strip()
        if not query:
            return ()
        keyword = urlencode({"keyword": query}, errors="replace")
        url = f"{self._base_url}/search?{keyword}"
        return parse_search(self._fetcher.text(url), url)

    def chapter(self, ref: ChapterRef) -> str:
        return extract_chapter(self._fetcher.text(ref.url), ref.url)

    def clean(self, raw: str, url: str) -> str:
        content = _content(raw)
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

    def _read_page(self, novel_url: str, number: int) -> tuple[ChapterRef, ...]:
        url = _list_url(novel_url, number)
        links = parse_chapter_links(self._fetcher.text(url), url)
        if len(links) > PAGE_SIZE:
            raise ParseError(
                url, f"the list page has {len(links)} chapters, more than {PAGE_SIZE}"
            )
        return links


def parse_novel_page(html: str, url: str) -> NovelPage:
    soup = _soup(html)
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


def parse_chapter_links(html: str, url: str) -> tuple[ChapterRef, ...]:
    return _chapter_links(_soup(html), url)


def extract_chapter(html: str, url: str) -> str:
    content = _content(html)
    if content is None:
        raise ParseError(url, "the chapter content was not found")
    return str(content)


def parse_search(html: str, url: str) -> tuple[Hit, ...]:
    soup = _soup(html)
    hits: dict[str, Hit] = {}
    for row in soup.select("div.list-truyen div.row"):
        hit = _hit(row, url)
        if hit is not None and hit.url not in hits:
            hits[hit.url] = hit
    return tuple(hits.values())


def _hit(row: Tag, page_url: str) -> Hit | None:
    link = row.select_one("h3.truyen-title a[href]")
    if link is None:
        return None
    try:
        address = urljoin(page_url, str(link["href"]))
        if _host(address) != _host(page_url):
            return None
        address = _canonical(address, page_url)
        if urlsplit(address).path in ("", "/", urlsplit(page_url).path):
            return None
    except (ValueError, FetchError):
        return None
    title = " ".join(str(link.get("title") or "").split()) or _text(link)
    if not title:
        return None
    author = _row_text(row, "span.author")
    return Hit(
        title=title,
        url=address,
        source=NovelfullSource.name,
        authors=(author,) if author else (),
        latest=_row_text(row, "span.chapter-text"),
    )


def _row_text(row: Tag, selector: str) -> str:
    tag = row.select_one(selector)
    return _text(tag) if tag is not None else ""


def _canonical(url: str, site: str) -> str:
    typed = urlsplit(url)._replace(query="", fragment="")
    # Raises the FetchError of the fetch client for an address that it refuses.
    same_origin(typed.geturl(), site)
    base = urlsplit(site)
    return typed._replace(scheme=base.scheme, netloc=base.netloc).geturl()


def _content(html: str) -> Tag | None:
    return _soup(html, _CONTENT).select_one("div#chapter-content")


def _soup(html: str, parse_only: SoupStrainer | None = None) -> BeautifulSoup:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", MarkupResemblesLocatorWarning)
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        return BeautifulSoup(html, "lxml", parse_only=parse_only)


def _is_ad(div: Tag) -> bool:
    return any(name.startswith("ads") for name in div.get("class") or ())


def _is_site_notice(div: Tag) -> bool:
    # The site ends each chapter with a plain div that asks the reader to report errors.
    return div.find(True) is None and _SITE_NOTICE in div.get_text().casefold()


def _cover_url(src: str, url: str) -> str:
    try:
        return urljoin(url, src)
    except ValueError:
        return src


def _chapter_links(soup: BeautifulSoup, url: str) -> tuple[ChapterRef, ...]:
    try:
        links = tuple(
            _chapter_ref(urljoin(url, str(anchor["href"])), anchor)
            for anchor in soup.select("ul.list-chapter li a[href]")
        )
    except ValueError:
        raise ParseError(url, "a chapter link has an address that the tool cannot read")
    if not links:
        raise ParseError(url, "no chapter links were found")
    return links


def _chapter_ref(url: str, anchor: Tag) -> ChapterRef:
    return ChapterRef(
        key=urlsplit(url).path,
        url=url,
        title=str(anchor.get("title") or "").strip() or _text(anchor),
    )


def _page_count(soup: BeautifulSoup, url: str) -> int:
    last = soup.select_one("li.last a[href]")
    if last is None:
        return 1
    try:
        page = parse_qs(urlsplit(str(last["href"])).query).get("page", [""])[0]
    except ValueError:
        page = ""
    digits = page.lstrip("0") if page.isascii() and page.isdigit() else ""
    if not digits:
        raise ParseError(url, "the link to the last list page has no page number")
    if len(digits) > len(str(MAX_LIST_PAGES)) or int(digits) > MAX_LIST_PAGES:
        raise ParseError(
            url,
            f"the link to the last list page has a page number above {MAX_LIST_PAGES}",
        )
    return int(digits)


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
