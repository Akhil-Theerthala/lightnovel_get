from __future__ import annotations

import os
import re
import zipfile
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path

from ebooklib import epub

from lightnovel_get.model import Cover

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
_FORBIDDEN_IN_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


@dataclass(frozen=True)
class BookChapter:
    file_name: str
    title: str
    body: str


@dataclass(frozen=True)
class Book:
    identifier: str
    title: str
    language: str
    authors: tuple[str, ...]
    genres: tuple[str, ...]
    status: str | None
    description: str
    source_url: str
    cover: Cover | None
    chapters: tuple[BookChapter, ...]
    total: int


def cover_from_bytes(data: bytes) -> Cover | None:
    for media_type, signature in _COVER_SIGNATURES.items():
        if signature.match(data):
            return Cover(data, media_type)
    return None


def xml_safe(text: str) -> str:
    return _FORBIDDEN_IN_XML.sub("", text)


class _DeflatedWriter(epub.EpubWriter):
    def zipinfo(self, name: str) -> zipfile.ZipInfo:
        info = super().zipinfo(name)
        info.compress_type = zipfile.ZIP_DEFLATED
        return info


def write_epub(book: Book, path: Path) -> None:
    book = _xml_safe_book(book)
    package = epub.EpubBook()
    package.set_identifier(book.identifier)
    package.set_title(book.title)
    package.set_language(book.language)
    for author in book.authors:
        package.add_author(author)
    if book.description:
        package.add_metadata("DC", "description", book.description)
    for genre in book.genres:
        package.add_metadata("DC", "subject", genre)
    package.add_metadata("DC", "source", book.source_url)
    if book.cover is not None:
        package.set_cover(book.cover.file_name, book.cover.data, create_page=False)

    style = epub.EpubItem(
        uid="style", file_name="style.css", media_type="text/css", content=_CSS
    )
    package.add_item(style)

    title_page = epub.EpubHtml(
        title=book.title, file_name="title.xhtml", content=_title_page(book)
    )
    documents = [title_page]
    for chapter in book.chapters:
        documents.append(
            epub.EpubHtml(
                title=chapter.title,
                file_name=chapter.file_name,
                content=f"<h1>{escape(chapter.title)}</h1>\n{chapter.body}",
            )
        )
    for document in documents:
        document.add_item(style)
        package.add_item(document)

    package.toc = documents
    package.add_item(epub.EpubNcx())
    package.add_item(epub.EpubNav(title="Contents"))
    package.spine = [title_page, "nav", *documents[1:]]

    # A crash during the write leaves only this file, and the next run overwrites it.
    partial = path.with_name(f".{path.name}.part")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with partial.open("wb") as file:
            writer = _DeflatedWriter(file, package)
            writer.process()
            writer.write()
            file.flush()
            os.fsync(file.fileno())
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)

    # The book is written. The folder sync only keeps its new name after a power
    # loss, and some systems refuse it, such as Windows and a folder with no read access.
    try:
        folder = os.open(path.parent, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(folder)
    except OSError:
        pass
    finally:
        os.close(folder)


def _xml_safe_book(book: Book) -> Book:
    return replace(
        book,
        identifier=xml_safe(book.identifier),
        title=xml_safe(book.title),
        language=xml_safe(book.language),
        authors=tuple(map(xml_safe, book.authors)),
        genres=tuple(map(xml_safe, book.genres)),
        status=None if book.status is None else xml_safe(book.status),
        description=xml_safe(book.description),
        source_url=xml_safe(book.source_url),
        chapters=tuple(
            BookChapter(
                xml_safe(chapter.file_name),
                xml_safe(chapter.title),
                xml_safe(chapter.body),
            )
            for chapter in book.chapters
        ),
    )


def _title_page(book: Book) -> str:
    facts = [
        ("Status", book.status or ""),
        ("Genres", ", ".join(book.genres)),
    ]
    parts = ['<section class="title-page">', f"<h1>{escape(book.title)}</h1>"]
    if book.authors:
        parts.append(f'<p class="authors">{escape(", ".join(book.authors))}</p>')
    parts.extend(
        f'<p class="facts">{label}: {escape(value)}</p>'
        for label, value in facts
        if value
    )
    parts.extend(
        f"<p>{escape(paragraph)}</p>"
        for paragraph in book.description.split("\n\n")
        if paragraph
    )
    link = escape(book.source_url, quote=True)
    parts.append(f'<p class="facts">Source: <a href="{link}">{link}</a></p>')
    parts.append("</section>")
    return "\n".join(parts)
