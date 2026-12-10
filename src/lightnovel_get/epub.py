from __future__ import annotations

import hashlib
import json
import os
import re
import zipfile
import zlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path
from xml.etree import ElementTree

from ebooklib import epub

from lightnovel_get import __version__
from lightnovel_get.model import ChapterSelection, Cover, SelectionError, State
from lightnovel_get.store import NovelRecord, StoredChapter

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
_ILLEGAL_IN_FILE_NAMES = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_NAME_BYTES = 255
_CHAPTER_FILE = re.compile(r"(?:.*/)?chapter-([0-9]+)\.xhtml")
_UNREADABLE = (
    OSError,
    EOFError,
    RuntimeError,
    NotImplementedError,
    KeyError,
    zipfile.BadZipFile,
    zipfile.LargeZipFile,
    zlib.error,
    ElementTree.ParseError,
)
_DC = "{http://purl.org/dc/elements/1.1/}"
_OPF = "{http://www.idpf.org/2007/opf}"
_NOTE_MARK = "lightnovel-get-notes"
_NOTES = {
    State.FAILED: "This chapter was not downloaded. The site gave no text for it. "
    "A later run of lightnovel-get tries it again.",
    State.LOCKED: "This chapter is locked on the site. lightnovel-get does not get "
    "locked chapters. A later run gets it when the site frees it.",
    State.PENDING: "This chapter is not downloaded yet. "
    "Type the same command again to get it.",
    State.DONE: "lightnovel-get cannot read the stored text of this chapter.",
}


@dataclass(frozen=True)
class BookChapter:
    file_name: str
    title: str
    body: str
    note: bool = False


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


def book_identifier(url: str, selection: ChapterSelection) -> str:
    label = selection.label()
    return url if label == "all" else f"{url}#chapters={label}"


def book_path(output: Path, title: str, selection: ChapterSelection) -> Path:
    if output.suffix.lower() == ".epub" and not output.is_dir():
        return output
    suffix = _suffix(selection.label())
    whole = _ILLEGAL_IN_FILE_NAMES.sub("", title).strip(" .")
    stem = next(
        whole[:end]
        for end in range(len(whole), -1, -1)
        if _fits(f"{whole[:end]}{suffix}")
    )
    return output / f"{stem.rstrip(' .') or 'novel'}{suffix}"


def _suffix(label: str) -> str:
    if label == "all":
        return ".epub"
    whole = f" ({label}).epub"
    if _fits(f"novel{whole}"):
        return whole
    cuts = (
        f" ({label[:end].rstrip(', -')}\N{HORIZONTAL ELLIPSIS}).epub"
        for end in range(len(label), -1, -1)
    )
    return next(cut for cut in cuts if _fits(f"novel{cut}"))


def _fits(name: str) -> bool:
    return len(f".{name}.part".encode()) <= _NAME_BYTES


def plan_book(
    record: NovelRecord,
    rows: Sequence[StoredChapter],
    cleaned: Mapping[str, str],
    selection: ChapterSelection,
    cover: Cover | None,
    keep: Collection[int] = frozenset(),
) -> Book | None:
    listed = sorted(
        (row for row in rows if row.position is not None),
        key=lambda row: row.position or 0,
    )
    wanted = set(numbers_in(selection, len(listed) and (listed[-1].position or 0)))
    chosen: list[StoredChapter] = []
    unlisted = sorted(
        (row for row in rows if row.position is None and row.state is State.DONE),
        key=lambda row: row.seq,
    )
    slots: dict[int, list[StoredChapter]] = {}
    for gone in unlisted:
        slots.setdefault(_slot(listed, gone.seq), []).append(gone)
    for index, row in enumerate(listed):
        taken = row.position in wanted or row.seq in keep
        chosen += [gone for gone in slots.get(index, ()) if taken or gone.seq in keep]
        if taken:
            chosen.append(row)
    chosen += [
        row
        for row in slots.get(len(listed), ())
        if selection.is_open or row.seq in keep
    ]
    last = max(
        (index for index, row in enumerate(chosen) if row.state is State.DONE),
        default=-1,
    )
    chosen = chosen[: last + 1]
    if not chosen:
        return None
    novel = record.novel
    return Book(
        identifier=book_identifier(novel.url, selection),
        title=novel.title,
        language="en",
        authors=novel.authors,
        genres=novel.genres,
        status=novel.status,
        description=novel.description,
        source_url=novel.url,
        cover=cover,
        chapters=tuple(_chapter(row, cleaned.get(row.key)) for row in chosen),
        total=record.total,
    )


def _chapter(row: StoredChapter, text: str | None) -> BookChapter:
    if text:
        return BookChapter(chapter_file(row.seq), row.title, text)
    note = f"<p>{escape(_NOTES[row.state])}</p>"
    return BookChapter(chapter_file(row.seq), row.title, note, note=True)


def _slot(listed: Sequence[StoredChapter], seq: int) -> int:
    lower = [index for index, row in enumerate(listed) if row.seq < seq]
    if lower:
        after = max(lower, key=lambda index: listed[index].seq) + 1
        if after == len(listed) or listed[after].seq > seq:
            return after
    return next(
        (index for index, row in enumerate(listed) if row.seq > seq), len(listed)
    )


def numbers_in(selection: ChapterSelection, count: int) -> list[int]:
    try:
        return selection.resolve(count)
    except SelectionError:
        return []


def chapter_file(seq: int) -> str:
    return f"chapter-{seq:05d}.xhtml"


def fingerprint(book: Book) -> str:
    cover = book.cover
    fields = [
        __version__,
        book.identifier,
        book.title,
        book.language,
        list(book.authors),
        list(book.genres),
        book.status,
        book.description,
        book.source_url,
        None if cover is None else [cover.media_type, cover.data.hex()],
        [[chapter.file_name, chapter.title, chapter.body] for chapter in book.chapters],
    ]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def _read_package(path: Path) -> tuple[ElementTree.Element, list[str]] | None:
    try:
        with zipfile.ZipFile(path) as archive:
            container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
            rootfile = container.find(
                ".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile"
            )
            if rootfile is None:
                return None
            package = ElementTree.fromstring(archive.read(rootfile.attrib["full-path"]))
            return package, archive.namelist()
    except _UNREADABLE:
        return None


def _chapter_files(
    package: ElementTree.Element, names: list[str]
) -> list[tuple[str, bool]]:
    notes = {
        note
        for meta in package.iter(f"{_OPF}meta")
        if meta.get("name") == _NOTE_MARK
        for note in meta.get("content", "").split()
    }
    return [
        (match.group(1), name.rsplit("/", 1)[-1] in notes)
        for name in names
        if (match := _CHAPTER_FILE.fullmatch(name))
    ]


def read_identity(path: Path) -> tuple[str, int] | None:
    read = _read_package(path)
    if read is None:
        return None
    package, names = read
    identifier = package.findtext(f".//{_DC}identifier")
    if identifier is None:
        return None
    return identifier, sum(not note for _, note in _chapter_files(package, names))


def note_seqs(path: Path) -> frozenset[int]:
    read = _read_package(path)
    if read is None:
        return frozenset()
    return frozenset(int(digits) for digits, note in _chapter_files(*read) if note)


def book_seqs(path: Path) -> frozenset[int]:
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
    except _UNREADABLE:
        return frozenset()
    return frozenset(
        int(match.group(1))
        for name in names
        if (match := _CHAPTER_FILE.fullmatch(name))
    )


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
    notes = " ".join(chapter.file_name for chapter in book.chapters if chapter.note)
    if notes:
        package.add_metadata(
            "OPF", _NOTE_MARK, "", {"name": _NOTE_MARK, "content": notes}
        )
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
    _try_to_sync_folder(path.parent)


def _try_to_sync_folder(path: Path) -> None:
    # Windows and a folder with no read access refuse to open a folder for fsync.
    try:
        folder = os.open(path, os.O_RDONLY)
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
            replace(
                chapter,
                file_name=xml_safe(chapter.file_name),
                title=xml_safe(chapter.title),
                body=xml_safe(chapter.body),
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
