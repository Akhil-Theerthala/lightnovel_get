import os
import stat
import zipfile
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree

import ebooklib
import pytest
from ebooklib import epub
from support import JPEG, PNG

from lightnovel_get.epub import (
    Book,
    BookChapter,
    cover_from_bytes,
    write_epub,
    xml_safe,
)
from lightnovel_get.model import Cover

GIF = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
WEBP = b"RIFF\x0c\x00\x00\x00WEBPVP8 "

BOOK = Book(
    identifier="https://novels.test/salt-and-lanterns.html#chapters=3-10",
    title="Salt & Lanterns <Draft>",
    language="en",
    authors=("Mira Okonkwo-Vale", "夜灯"),
    genres=("Fantasy", "Mystery"),
    status="Ongoing",
    description="A ferry crosses a dry sea.\n\nNobody asks where it goes.",
    source_url="https://novels.test/salt-and-lanterns.html",
    cover=None,
    chapters=(),
    total=40,
)


def chapter(number: int) -> BookChapter:
    return BookChapter(
        f"chapter-{number:05d}.xhtml",
        f"Chapter {number}: Tide <{number}> & Salt",
        f"<p>The ferry bell rang {number} times.</p>",
    )


def a_book(*numbers: int, cover: Cover | None = None) -> Book:
    return replace(BOOK, cover=cover, chapters=tuple(map(chapter, numbers)))


def metadata(book: epub.EpubBook, name: str) -> list[str]:
    return [value for value, _ in book.get_metadata("DC", name)]


def spine_documents(book: epub.EpubBook) -> list[str]:
    return [book.get_item_with_id(item_id).get_name() for item_id, _ in book.spine]


def body_text(book: epub.EpubBook, name: str) -> str:
    return book.get_item_with_href(name).get_body_content().decode()


def cover_image(path: Path) -> tuple[str, str, bytes]:
    with zipfile.ZipFile(path) as archive:
        package = ElementTree.fromstring(archive.read("EPUB/content.opf"))
        (item,) = package.iterfind(
            ".//{http://www.idpf.org/2007/opf}item[@properties='cover-image']"
        )
        href, media_type = item.attrib["href"], item.attrib["media-type"]
        return href, media_type, archive.read(f"EPUB/{href}")


def test_metadata_cover_and_spine_are_read_back(tmp_path: Path):
    path = tmp_path / "book.epub"

    write_epub(a_book(3, 4, 10, cover=Cover(PNG, "image/png")), path)

    book = epub.read_epub(str(path))
    assert metadata(book, "title") == ["Salt & Lanterns <Draft>"]
    assert metadata(book, "creator") == ["Mira Okonkwo-Vale", "夜灯"]
    assert metadata(book, "description") == [
        "A ferry crosses a dry sea.\n\nNobody asks where it goes."
    ]
    assert metadata(book, "subject") == ["Fantasy", "Mystery"]
    assert metadata(book, "source") == [BOOK.source_url]
    assert metadata(book, "identifier") == [BOOK.identifier]
    assert metadata(book, "language") == ["en"]

    (cover,) = book.get_items_of_type(ebooklib.ITEM_COVER)
    assert cover.get_name() == "cover.png"
    assert cover.media_type == "image/png"
    assert cover.get_content() == PNG

    assert spine_documents(book) == [
        "title.xhtml",
        "nav.xhtml",
        "chapter-00003.xhtml",
        "chapter-00004.xhtml",
        "chapter-00010.xhtml",
    ]


def test_chapter_document_has_the_title_as_heading_and_the_chapter_text(tmp_path: Path):
    path = tmp_path / "book.epub"

    write_epub(a_book(3), path)

    body = body_text(epub.read_epub(str(path)), "chapter-00003.xhtml")
    assert "<h1>Chapter 3: Tide &lt;3&gt; &amp; Salt</h1>" in body
    assert "<p>The ferry bell rang 3 times.</p>" in body


def test_title_page_shows_the_novel_facts(tmp_path: Path):
    path = tmp_path / "book.epub"

    write_epub(a_book(1), path)

    body = body_text(epub.read_epub(str(path)), "title.xhtml")
    for expected in (
        "Salt &amp; Lanterns &lt;Draft&gt;",
        "Mira Okonkwo-Vale, 夜灯",
        "Ongoing",
        "Fantasy, Mystery",
        "<p>A ferry crosses a dry sea.</p>",
        "<p>Nobody asks where it goes.</p>",
        f'href="{BOOK.source_url}"',
    ):
        assert expected in body


def test_contents_list_links_every_chapter_in_order(tmp_path: Path):
    path = tmp_path / "book.epub"

    write_epub(a_book(1, 2), path)

    book = epub.read_epub(str(path))
    assert [(link.href, link.title) for link in book.toc] == [
        ("title.xhtml", BOOK.title),
        ("chapter-00001.xhtml", "Chapter 1: Tide <1> & Salt"),
        ("chapter-00002.xhtml", "Chapter 2: Tide <2> & Salt"),
    ]


def test_book_without_a_cover_has_no_cover_item(tmp_path: Path):
    path = tmp_path / "book.epub"

    write_epub(a_book(1), path)

    book = epub.read_epub(str(path))
    assert list(book.get_items_of_type(ebooklib.ITEM_COVER)) == []
    assert spine_documents(book)[0] == "title.xhtml"


def test_write_replaces_an_existing_file_and_leaves_no_other_file(tmp_path: Path):
    path = tmp_path / "out" / "book.epub"
    path.parent.mkdir()
    path.write_bytes(b"old")

    write_epub(a_book(1), path)

    assert [entry.name for entry in path.parent.iterdir()] == ["book.epub"]
    assert metadata(epub.read_epub(str(path)), "title") == [BOOK.title]


def test_failed_write_keeps_the_existing_file(tmp_path: Path):
    path = tmp_path / "book.epub"
    path.write_bytes(b"old")
    unwritable_cover = Cover(data=object(), media_type="image/png")

    with pytest.raises(TypeError):
        write_epub(a_book(1, cover=unwritable_cover), path)

    assert path.read_bytes() == b"old"
    assert [entry.name for entry in tmp_path.iterdir()] == ["book.epub"]


def test_the_book_and_then_its_folder_are_synced_around_the_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    path = tmp_path / "book.epub"
    events: list[str] = []
    synced_sizes: list[int] = []
    fsync, replace_file = os.fsync, os.replace

    def record_fsync(fd: int) -> None:
        kind = "folder" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file"
        events.append(f"fsync {kind}")
        if kind == "file":
            synced_sizes.append(os.fstat(fd).st_size)
        fsync(fd)

    def record_replace(source: str | Path, target: str | Path) -> None:
        events.append(f"replace {Path(source).name} with {Path(target).name}")
        replace_file(source, target)

    monkeypatch.setattr(os, "fsync", record_fsync)
    monkeypatch.setattr(os, "replace", record_replace)

    write_epub(a_book(1), path)

    assert events == [
        "fsync file",
        "replace .book.epub.part with book.epub",
        "fsync folder",
    ]
    assert synced_sizes == [path.stat().st_size]


def test_a_folder_that_cannot_be_synced_does_not_fail_the_write(tmp_path: Path):
    folder = tmp_path / "out"
    folder.mkdir()
    path = folder / "book.epub"
    path.write_bytes(b"old")
    folder.chmod(0o333)
    try:
        if os.access(folder, os.R_OK):
            pytest.skip("this user can read a folder with the mode 333")
        write_epub(a_book(1, 2, 3), path)
    finally:
        folder.chmod(0o755)

    assert [entry.name for entry in folder.iterdir()] == ["book.epub"]
    assert spine_documents(epub.read_epub(str(path))) == [
        "title.xhtml",
        "nav.xhtml",
        "chapter-00001.xhtml",
        "chapter-00002.xhtml",
        "chapter-00003.xhtml",
    ]


def test_a_failed_folder_sync_does_not_fail_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    path = tmp_path / "book.epub"
    path.write_bytes(b"old")
    fsync = os.fsync

    def refuse_folder(fd: int) -> None:
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("the folder cannot be synced")
        fsync(fd)

    monkeypatch.setattr(os, "fsync", refuse_folder)

    write_epub(a_book(1), path)

    assert [entry.name for entry in tmp_path.iterdir()] == ["book.epub"]
    assert metadata(epub.read_epub(str(path)), "title") == [BOOK.title]


def test_a_failed_replace_keeps_the_existing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    path = tmp_path / "book.epub"
    path.write_bytes(b"old")

    def refuse(source: str | Path, target: str | Path) -> None:
        raise OSError("the file cannot be replaced")

    monkeypatch.setattr(os, "replace", refuse)

    with pytest.raises(OSError):
        write_epub(a_book(1), path)

    assert path.read_bytes() == b"old"
    assert [entry.name for entry in tmp_path.iterdir()] == ["book.epub"]


def test_each_entry_except_mimetype_is_deflated(tmp_path: Path):
    path = tmp_path / "book.epub"

    write_epub(a_book(1, 2, cover=Cover(PNG, "image/png")), path)

    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
    assert len(entries) > 5
    assert {
        entry.filename: entry.compress_type
        for entry in entries
        if entry.filename != "mimetype"
    } == {entry.filename: zipfile.ZIP_DEFLATED for entry in entries[1:]}


def test_mimetype_is_the_first_entry_and_is_stored(tmp_path: Path):
    path = tmp_path / "book.epub"

    write_epub(a_book(1), path)

    with zipfile.ZipFile(path) as archive:
        first = archive.infolist()[0]
        assert archive.read(first) == b"application/epub+zip"
    assert (first.filename, first.compress_type) == ("mimetype", zipfile.ZIP_STORED)


@pytest.mark.parametrize("cover", [None, Cover(PNG, "image/png")])
def test_the_spine_starts_with_title_and_nav_with_and_without_a_cover(
    tmp_path: Path, cover: Cover | None
):
    path = tmp_path / "book.epub"

    write_epub(a_book(1, 2, cover=cover), path)

    book = epub.read_epub(str(path))
    assert spine_documents(book) == [
        "title.xhtml",
        "nav.xhtml",
        "chapter-00001.xhtml",
        "chapter-00002.xhtml",
    ]
    documents = book.get_items_of_type(ebooklib.ITEM_DOCUMENT)
    assert sorted(item.get_name() for item in documents) == [
        "chapter-00001.xhtml",
        "chapter-00002.xhtml",
        "nav.xhtml",
        "title.xhtml",
    ]


@pytest.mark.parametrize(
    ("data", "media_type", "file_name"),
    [
        (JPEG, "image/jpeg", "cover.jpg"),
        (PNG, "image/png", "cover.png"),
        (GIF, "image/gif", "cover.gif"),
        (b"GIF87a" + GIF[6:], "image/gif", "cover.gif"),
        (WEBP, "image/webp", "cover.webp"),
        (b"RIFF\n\x00\x00\x00" + WEBP[8:], "image/webp", "cover.webp"),
    ],
)
def test_cover_media_type_comes_from_the_bytes(
    tmp_path: Path, data: bytes, media_type: str, file_name: str
):
    path = tmp_path / "book.epub"

    write_epub(a_book(1, cover=cover_from_bytes(data)), path)

    assert cover_image(path) == (file_name, media_type, data)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"<!DOCTYPE html><title>Not found</title>",
        b"RIFF\x0c\x00\x00\x00WAVEfmt ",
        PNG[1:],
        b"x" + PNG,
    ],
)
def test_a_cover_that_is_not_an_image_is_refused(data: bytes):
    assert cover_from_bytes(data) is None


def test_xml_safe_removes_only_the_characters_that_xml_forbids():
    allowed = "Tide\t\n\r é \ud7ff\ue000\ufffd \U0001f56f\U0010ffff"
    forbidden = "\x00\x01\x08\x0b\x0c\x0e\x1f\ud800\udfff\ufffe\uffff"

    assert xml_safe(forbidden[:5] + allowed + forbidden[5:]) == allowed


def test_a_control_character_in_a_title_does_not_stop_the_write(tmp_path: Path):
    path = tmp_path / "book.epub"

    def bad(text: str) -> str:
        return f"{text[:1]}\x01{text[1:]}"

    clean = a_book(7)
    (seventh,) = clean.chapters
    write_epub(
        replace(
            clean,
            identifier=bad(clean.identifier),
            title=bad(clean.title),
            language=bad(clean.language),
            authors=tuple(map(bad, clean.authors)),
            genres=tuple(map(bad, clean.genres)),
            status=bad("Ongoing"),
            description=bad(clean.description),
            source_url=bad(clean.source_url),
            chapters=(
                BookChapter(seventh.file_name, bad(seventh.title), bad(seventh.body)),
            ),
        ),
        path,
    )

    with zipfile.ZipFile(path) as archive:
        assert [
            entry.filename
            for entry in archive.infolist()
            if b"\x01" in archive.read(entry)
        ] == []
    book = epub.read_epub(str(path))
    assert metadata(book, "identifier") == [clean.identifier]
    assert metadata(book, "title") == [clean.title]
    assert metadata(book, "language") == [clean.language]
    assert metadata(book, "creator") == list(clean.authors)
    assert metadata(book, "subject") == list(clean.genres)
    assert metadata(book, "description") == [clean.description]
    assert metadata(book, "source") == [clean.source_url]
    assert [link.title for link in book.toc] == [clean.title, seventh.title]
    assert "Status: Ongoing" in body_text(book, "title.xhtml")
    chapter_body = body_text(book, seventh.file_name)
    assert "<h1>Chapter 7: Tide &lt;7&gt; &amp; Salt</h1>" in chapter_body
    assert seventh.body in chapter_body
