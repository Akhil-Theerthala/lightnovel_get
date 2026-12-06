from __future__ import annotations

import os
import re
from collections.abc import Sequence
from html import escape
from pathlib import Path

from ebooklib import epub

from lightnovel_get.model import Chapter, Cover, Novel

_CSS = """\
body { margin: 5%; line-height: 1.5; }
h1 { font-size: 1.4em; margin: 1.5em 0 1em; text-align: center; }
p { margin: 0 0 0.8em; text-align: left; }
.title-page h1 { font-size: 1.8em; }
.title-page .authors { text-align: center; }
.title-page .facts { font-size: 0.9em; }
"""
_COVER_SIGNATURES = {
    "image/jpeg": re.compile(rb"\xff\xd8\xff"),
    "image/png": re.compile(rb"\x89PNG\r\n\x1a\n"),
    "image/gif": re.compile(rb"GIF8[79]a"),
    "image/webp": re.compile(rb"RIFF.{4}WEBP", re.DOTALL),
}


def cover_from_bytes(data: bytes) -> Cover | None:
    for media_type, signature in _COVER_SIGNATURES.items():
        if signature.match(data):
            return Cover(data, media_type)
    return None


def write_epub(
    novel: Novel, chapters: Sequence[Chapter], cover: Cover | None, path: Path
) -> None:
    book = epub.EpubBook()
    book.set_identifier(novel.url)
    book.set_title(novel.title)
    book.set_language("en")
    for author in novel.authors:
        book.add_author(author)
    if novel.description:
        book.add_metadata("DC", "description", novel.description)
    for genre in novel.genres:
        book.add_metadata("DC", "subject", genre)
    book.add_metadata("DC", "source", novel.url)
    if cover is not None:
        book.set_cover(cover.file_name, cover.data, create_page=False)
        cover_page = epub.EpubCoverHtml(image_name=cover.file_name)
        # ebooklib marks the cover page as non-linear, and epubcheck rejects a
        # non-linear page that no link reaches.
        cover_page.is_linear = True
        book.add_item(cover_page)

    style = epub.EpubItem(
        uid="style", file_name="style.css", media_type="text/css", content=_CSS
    )
    book.add_item(style)

    title_page = epub.EpubHtml(
        title=novel.title, file_name="title.xhtml", content=_title_page(novel)
    )
    documents = [title_page]
    for chapter in chapters:
        documents.append(
            epub.EpubHtml(
                title=chapter.ref.title,
                file_name=f"chapter-{chapter.ref.number:05d}.xhtml",
                content=f"<h1>{escape(chapter.ref.title)}</h1>\n{chapter.html}",
            )
        )
    for document in documents:
        document.add_item(style)
        book.add_item(document)

    book.toc = documents
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav(title="Contents"))
    book.spine = [
        *(["cover"] if cover is not None else []),
        title_page,
        "nav",
        *documents[1:],
    ]

    # A crash during the write leaves only this file, and the next run overwrites it.
    partial = path.with_name(f".{path.name}.part")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # Without this option, ebooklib returns False on a write failure and raises nothing.
        epub.write_epub(str(partial), book, {"raise_exceptions": True})
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def _title_page(novel: Novel) -> str:
    facts = [
        ("Status", novel.status or ""),
        ("Genres", ", ".join(novel.genres)),
    ]
    parts = ['<section class="title-page">', f"<h1>{escape(novel.title)}</h1>"]
    if novel.authors:
        parts.append(f'<p class="authors">{escape(", ".join(novel.authors))}</p>')
    parts.extend(
        f'<p class="facts">{label}: {escape(value)}</p>'
        for label, value in facts
        if value
    )
    parts.extend(
        f"<p>{escape(paragraph)}</p>"
        for paragraph in novel.description.split("\n\n")
        if paragraph
    )
    link = escape(novel.url, quote=True)
    parts.append(f'<p class="facts">Source: <a href="{link}">{link}</a></p>')
    parts.append("</section>")
    return "\n".join(parts)
