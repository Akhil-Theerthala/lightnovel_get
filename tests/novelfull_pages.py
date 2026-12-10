"""Invented pages that copy only the HTML structure of a Novelfull site."""

from __future__ import annotations

from collections.abc import Sequence
from html import escape

BASE = "https://novels.test"
SLUG = "the-lantern-archivist"
NOVEL_URL = f"{BASE}/{SLUG}.html"
PAGE_SIZE = 50


def chapter_title(number: int) -> str:
    return f"Chapter {number}: Shelf {number} of the Archive"


def chapter_path(number: int) -> str:
    return f"/{SLUG}/chapter-{number}.html"


def chapter_url(number: int) -> str:
    return BASE + chapter_path(number)


def inserted_path(position: int) -> str:
    return f"/{SLUG}/new-before-{position}.html"


def inserted_title(position: int) -> str:
    return f"A Lamp Relit before Shelf {position}"


def list_url(page: int) -> str:
    return NOVEL_URL if page == 1 else f"{NOVEL_URL}?page={page}"


def novel_page(
    *,
    first: int,
    last: int,
    page: int = 1,
    last_page: int = 1,
    title: str = "The Lantern Archivist",
    info_rows: str | None = None,
    description: str = "<p>Odalys keeps the lamps of a library that has no doors.</p>"
    "<p>Each lamp holds one book. One night a lamp goes dark.</p>",
    cover: str = '<img src="/uploads/thumbs/lantern-archivist.jpg" alt="The Lantern Archivist">',
    links: Sequence[tuple[str, str]] | None = None,
) -> str:
    """One page of the novel address with chapters first..last, or with the given links, in the chapter list."""
    if links is None:
        links = [(chapter_path(n), chapter_title(n)) for n in range(first, last + 1)]
    middle = (len(links) + 1) // 2
    return f"""<!DOCTYPE html>
<html><head><title>{escape(title)}</title></head><body>
<div class="col-xs-12 col-info-desc">
  <div class="col-xs-12 col-sm-4 col-md-4 info-holder">
    <div class="books">
      <div class="desc"><h3 class="title">{escape(title)}</h3></div>
      <div class="book">{cover}</div>
    </div>
    <div class="info">{DEFAULT_INFO_ROWS if info_rows is None else info_rows}</div>
  </div>
  <div class="col-xs-12 col-sm-8 col-md-8 desc">
    <h3 class="title">{escape(title)}</h3>
    <div class="desc-text">{description}</div>
    <div class="l-chapter">
      <div class="l-title"><h3>Latest chapters</h3></div>
      <ul class="l-chapters">
        <li><span class="glyphicon glyphicon-certificate"></span>
          <a href="/{SLUG}/epilogue.html" title="Epilogue"><span class="chapter-text">Epilogue</span></a></li>
        <li><span class="glyphicon glyphicon-certificate"></span>
          <a href="/{SLUG}/chapter-9999.html" title="Chapter 9999"><span class="chapter-text">Chapter 9999</span></a></li>
      </ul>
    </div>
  </div>
</div>
<div id="list-chapter">
  <div class="title-list"><h2>Chapter List</h2></div>
  <div class="row">
    <div class="col-xs-12 col-sm-6 col-md-6">{_chapter_list(links[:middle])}</div>
    <div class="col-xs-12 col-sm-6 col-md-6">{_chapter_list(links[middle:])}</div>
  </div>
  <input id="total-page" type="hidden" value="2">
  {_pagination(page, last_page)}
</div>
</body></html>"""


DEFAULT_INFO_ROWS = """
      <div><h3>Alternative names:</h3>Keeper of Small Lights, TLA</div>
      <div><h3>Status:</h3><a href="/status/Ongoing">Ongoing</a></div>
      <div><h3>Author:</h3><a href="/author/Mira+Okonkwo-Vale">Mira Okonkwo-Vale</a>, <a href="/author/x">夜灯</a></div>
      <div><h3>Source:</h3>Paper Moth Press</div>
      <div><h3>Genre:</h3><a href="/genre/Fantasy">Fantasy</a>, <a href="/genre/Mystery">Mystery</a>, <a href="/genre/Slice+of+Life">Slice of Life</a></div>
"""


def chapter_page(paragraphs: list[str], *, content_id: str = "chapter-content") -> str:
    """A chapter page with ad blocks, scripts, comments, empty blocks, and the site notice."""
    ad = """<div class="ads ads-holder ads-middle text-center">
      <script async src="https://ads.example/loader.js"></script>
      <ins class="adsbygoogle" style="display:block" data-ad-slot="12345"></ins>
      <script>(window.adqueue = window.adqueue || []).push({});</script>
      <span>Sponsored: lamp oil at half price</span>
    </div>
    <!-- ad slot middle -->"""
    body = f"\n{ad}\n".join(
        f'<p style="margin: 0" class="line" data-n="{index}">{text}</p>'
        for index, text in enumerate(paragraphs)
    )
    return f"""<!DOCTYPE html>
<html><head><title>Chapter</title><script>var tracking = 1;</script></head><body>
<div id="chapter" class="chapter container">
  <a class="truyen-title" href="/{SLUG}.html">The Lantern Archivist</a>
  <h2><a class="chapter-title" href="#"><span class="chapter-text">Chapter</span></a></h2>
  <div class="row"><div class="col-xs-12">
    <div id="{content_id}" class="chapter-c" style="font-size: 18px; line-height: 160%;">
    {body}
    <div align="left">Tell the keeper about a torn page &lt; report chapter &gt; and the keeper mends it.</div>
    <p></p>
    <p>&nbsp;</p>
    <div></div>
    <style>.promo {{ color: red; }}</style>
    <iframe src="https://ads.example/frame"></iframe>
    <noscript><img src="https://ads.example/pixel.gif"></noscript>
    <img src="https://ads.example/banner.png" alt="banner">
    </div>
  </div></div>
</div>
</body></html>"""


def site(chapter_count: int, insert_before: Sequence[int] = ()) -> dict[str, str]:
    """Every page of an invented novel with chapter_count chapters, keyed by address.

    Each position in insert_before gets one new chapter before the chapter at that
    position of the list with no insert.
    """
    links: list[tuple[str, str]] = []
    for number in range(1, chapter_count + 2):
        links += [
            (inserted_path(number), inserted_title(number))
            for position in insert_before
            if position == number
        ]
        if number <= chapter_count:
            links.append((chapter_path(number), chapter_title(number)))
    last_page = (len(links) - 1) // PAGE_SIZE + 1
    pages = {
        list_url(page): novel_page(
            first=0,
            last=0,
            page=page,
            last_page=last_page,
            links=links[(page - 1) * PAGE_SIZE : page * PAGE_SIZE],
        )
        for page in range(1, last_page + 1)
    }
    for number in range(1, chapter_count + 1):
        pages[chapter_url(number)] = chapter_page(
            [
                f"The lamp on shelf {number} burned low.",
                f"Odalys counted {number} moths.",
            ]
        )
    for position in insert_before:
        pages[BASE + inserted_path(position)] = chapter_page(
            [f"A new lamp burned before shelf {position}.", "Odalys lit it twice."]
        )
    return pages


def _chapter_list(links: Sequence[tuple[str, str]]) -> str:
    items = "".join(
        f'<li><span class="glyphicon glyphicon-certificate"></span>'
        f'<a href="{path}" title="{escape(title)}">'
        f'<span class="chapter-text">{escape(title)}</span></a></li>'
        for path, title in links
    )
    return f'<ul class="list-chapter">{items}</ul>'


def _pagination(page: int, last_page: int) -> str:
    if last_page == 1:
        return ""

    def link(target: int) -> str:
        href = f"/{SLUG}.html" if target == 1 else f"/{SLUG}.html?page={target}"
        return f'<a href="{href}" data-page="{target - 1}">{target}</a>'

    numbered = "".join(
        f'<li class="active">{link(target)}</li>'
        if target == page
        else f"<li>{link(target)}</li>"
        for target in range(1, last_page + 1)
    )
    if page == last_page:
        tail = '<li class="next disabled"><span>Next</span></li><li class="last disabled"><span>Last</span></li>'
    else:
        tail = f'<li class="next">{link(page + 1)}</li><li class="last">{link(last_page)}</li>'
    return f'<ul class="pagination pagination-sm">{numbered}{tail}</ul>'
