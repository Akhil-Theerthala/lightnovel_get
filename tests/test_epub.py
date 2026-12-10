import os
import shutil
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
    book_path,
    book_seqs,
    cover_from_bytes,
    fingerprint,
    note_seqs,
    plan_book,
    read_identity,
    write_epub,
    xml_safe,
)
from lightnovel_get.model import ChapterSelection, Cover, Novel, State
from lightnovel_get.store import NovelRecord, StoredChapter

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


NOVEL = Novel(
    title="Dust and Brass",
    url="https://novels.test/dust-and-brass.html",
    authors=("Mira Okonkwo-Vale",),
    genres=("Fantasy",),
    status="Ongoing",
    description="A clockmaker repairs a town that forgot the hour.",
    cover_url=None,
    source="novelfull",
)
RECORD = NovelRecord(
    id=1,
    novel=NOVEL,
    total=5,
    book_path=None,
    book_selection=None,
    book_fingerprint=None,
    checked_at=None,
)
ALL = ChapterSelection.parse("all")


def stored(position: int | None, seq: int, state: State) -> StoredChapter:
    return StoredChapter(
        key=f"/dust/{seq}",
        url=f"https://novels.test/dust/{seq}",
        title=f"Gear {seq}",
        position=position,
        seq=seq,
        state=state,
        attempts=0,
        last_error=None,
    )


def texts(rows: list[StoredChapter]) -> dict[str, str]:
    return {
        row.key: f"<p>Gear {row.seq} turned.</p>"
        for row in rows
        if row.state is State.DONE
    }


def test_a_failed_chapter_between_done_chapters_gets_a_note_page():
    rows = [
        stored(1, 1, State.DONE),
        stored(2, 2, State.FAILED),
        stored(3, 3, State.LOCKED),
        stored(4, 4, State.DONE),
        stored(5, 5, State.FAILED),
    ]

    book = plan_book(RECORD, rows, texts(rows), ALL, None)

    assert book is not None
    assert [chapter.file_name for chapter in book.chapters] == [
        f"chapter-{n:05d}.xhtml" for n in (1, 2, 3, 4)
    ]
    assert [chapter.title for chapter in book.chapters] == [
        "Gear 1",
        "Gear 2",
        "Gear 3",
        "Gear 4",
    ]
    assert book.chapters[0].body == "<p>Gear 1 turned.</p>"
    assert "Gear" not in book.chapters[1].body
    assert "not downloaded" in book.chapters[1].body
    assert "locked" in book.chapters[2].body
    assert book.chapters[3].body == "<p>Gear 4 turned.</p>"


def test_a_pending_chapter_before_a_done_chapter_gets_a_note_page():
    rows = [stored(1, 1, State.PENDING), stored(2, 2, State.DONE)]

    book = plan_book(RECORD, rows, texts(rows), ALL, None)

    assert book is not None
    assert [chapter.file_name for chapter in book.chapters] == [
        "chapter-00001.xhtml",
        "chapter-00002.xhtml",
    ]
    assert "not downloaded" in book.chapters[0].body


def test_no_done_chapter_in_the_selection_gives_no_book():
    rows = [stored(1, 1, State.DONE), stored(2, 2, State.FAILED)]

    assert (
        plan_book(RECORD, rows, texts(rows), ChapterSelection.parse("2"), None) is None
    )
    assert plan_book(RECORD, [], {}, ALL, None) is None


def test_a_chapter_that_left_the_site_keeps_its_place_by_seq():
    rows = [
        stored(1, 1, State.DONE),
        stored(None, 2, State.DONE),
        stored(2, 3, State.DONE),
        stored(None, 6, State.DONE),
        stored(3, 5, State.DONE),
        stored(None, 7, State.DONE),
    ]

    book = plan_book(RECORD, rows, texts(rows), ALL, None)

    assert book is not None
    assert [chapter.file_name for chapter in book.chapters] == [
        f"chapter-{n:05d}.xhtml" for n in (1, 2, 3, 5, 6, 7)
    ]
    part = plan_book(RECORD, rows, texts(rows), ChapterSelection.parse("1-2"), None)
    assert part is not None
    assert [chapter.file_name for chapter in part.chapters] == [
        f"chapter-{n:05d}.xhtml" for n in (1, 2, 3)
    ]


def test_an_inserted_chapter_is_in_list_order_and_keeps_its_seq_file_name():
    rows = [
        stored(1, 1, State.DONE),
        stored(3, 2, State.DONE),
        stored(2, 3, State.DONE),
    ]

    book = plan_book(RECORD, rows, texts(rows), ALL, None)

    assert book is not None
    assert [chapter.file_name for chapter in book.chapters] == [
        "chapter-00001.xhtml",
        "chapter-00003.xhtml",
        "chapter-00002.xhtml",
    ]


def test_the_book_takes_the_facts_of_the_record_and_the_selection():
    cover = Cover(PNG, "image/png")
    rows = [stored(1, 1, State.DONE), stored(2, 2, State.DONE)]

    whole = plan_book(RECORD, rows, texts(rows), ALL, cover)
    part = plan_book(RECORD, rows, texts(rows), ChapterSelection.parse("2-"), None)

    assert whole is not None and part is not None
    assert whole.identifier == NOVEL.url
    assert part.identifier == f"{NOVEL.url}#chapters=2-"
    assert (whole.title, whole.authors, whole.genres) == (
        "Dust and Brass",
        ("Mira Okonkwo-Vale",),
        ("Fantasy",),
    )
    assert (whole.status, whole.description, whole.source_url) == (
        "Ongoing",
        NOVEL.description,
        NOVEL.url,
    )
    assert (whole.language, whole.total, whole.cover) == ("en", 5, cover)
    assert part.cover is None
    assert [chapter.file_name for chapter in part.chapters] == ["chapter-00002.xhtml"]


@pytest.mark.parametrize(
    ("output", "selection", "name"),
    [
        ("shelf", "all", "shelf/Dust and Brass.epub"),
        ("shelf", "1-50, 60", "shelf/Dust and Brass (1-50, 60).epub"),
        ("shelf", "100-", "shelf/Dust and Brass (100-).epub"),
        ("shelf/brass.epub", "all", "shelf/brass.epub"),
        ("shelf/brass.epub", "3-4", "shelf/brass.epub"),
    ],
)
def test_book_path_comes_from_the_selection(tmp_path, output, selection, name):
    (tmp_path / "shelf").mkdir()

    path = book_path(
        tmp_path / output, "Dust and Brass", ChapterSelection.parse(selection)
    )

    assert path == tmp_path / name


def test_book_path_removes_the_characters_that_a_file_name_cannot_have(tmp_path):
    assert book_path(tmp_path, 'Dust: "Brass" / Hours?', ALL) == (
        tmp_path / "Dust Brass  Hours.epub"
    )
    assert book_path(tmp_path, " .. ", ALL) == tmp_path / "novel.epub"


def test_book_path_for_a_folder_that_ends_in_epub_is_in_that_folder(tmp_path):
    folder = tmp_path / "books.epub"
    folder.mkdir()

    assert book_path(folder, "Dust", ALL) == folder / "Dust.epub"


@pytest.mark.parametrize(
    ("title", "selection"),
    [
        ("L" * 300, "all"),
        ("\u706f" * 100, "all"),
        ("\u706f" * 100, "1-50, 60, 100-"),
        ("L" * 300, "1-50, 60, 100-"),
    ],
)
def test_a_long_title_is_cut_so_that_the_part_name_fits(tmp_path, title, selection):
    path = book_path(tmp_path, title, ChapterSelection.parse(selection))

    part = f".{path.name}.part"
    assert len(part.encode()) <= 255
    assert len(part.encode()) > 240
    assert path.name.endswith(".epub" if selection == "all" else f" ({selection}).epub")
    assert title.startswith(path.name.split(" (")[0].removesuffix(".epub"))
    write_epub(a_book(1), path)
    assert path.exists()


def test_a_short_title_is_not_cut(tmp_path):
    assert book_path(tmp_path, "L" * 200, ALL).name == "L" * 200 + ".epub"


def test_fingerprint_changes_with_a_new_chapter_and_with_a_new_cover():
    base = a_book(1, 2)

    assert fingerprint(base) == fingerprint(a_book(1, 2))
    others = [
        a_book(1, 2, 3),
        a_book(1, 2, cover=Cover(PNG, "image/png")),
        a_book(1, 2, cover=Cover(JPEG, "image/jpeg")),
        replace(base, title="Salt"),
        replace(base, identifier="x"),
        replace(base, authors=()),
        replace(base, genres=()),
        replace(base, status=None),
        replace(base, description=""),
        replace(base, source_url="y"),
        replace(base, language="fr"),
        replace(base, chapters=(chapter(1), replace(chapter(2), body="<p>x</p>"))),
        replace(base, chapters=(chapter(1), replace(chapter(2), title="x"))),
        replace(base, chapters=(chapter(1), replace(chapter(2), file_name="x"))),
        replace(base, chapters=(chapter(2), chapter(1))),
    ]
    prints = {fingerprint(book) for book in others}
    assert len(prints) == len(others)
    assert fingerprint(base) not in prints


def test_fingerprint_does_not_change_with_the_site_total_that_the_file_does_not_hold():
    base = a_book(1, 2)

    assert fingerprint(replace(base, total=41)) == fingerprint(base)


def test_fingerprint_changes_with_the_package_version(monkeypatch):
    before = fingerprint(a_book(1))
    monkeypatch.setattr("lightnovel_get.epub.__version__", "0.0.0.test")

    assert fingerprint(a_book(1)) != before


def test_read_identity_of_a_book_and_of_a_text_file(tmp_path):
    book = tmp_path / "book.epub"
    write_epub(a_book(3, 4, 10, cover=Cover(PNG, "image/png")), book)
    text = tmp_path / "notes.epub"
    text.write_text("not a book")
    empty = tmp_path / "empty.epub"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")

    assert read_identity(book) == (BOOK.identifier, 3)
    assert read_identity(text) is None
    assert read_identity(empty) is None
    assert read_identity(tmp_path / "missing.epub") is None


def test_a_selection_label_that_is_too_long_for_a_file_name_is_cut(tmp_path):
    odd = ChapterSelection.parse(", ".join(str(n) for n in range(1, 400, 2)))

    path = book_path(tmp_path, "Dust", odd)

    assert len(f".{path.name}.part".encode()) <= 255
    assert path.name.startswith("Dust (1, 3, 5, ")
    assert path.name.endswith("\N{HORIZONTAL ELLIPSIS}).epub")
    assert book_path(tmp_path, "Dust", odd) == path


def test_a_long_title_and_a_long_label_give_a_name_that_fits(tmp_path):
    odd = ChapterSelection.parse(", ".join(str(n) for n in range(1, 400, 2)))

    path = book_path(tmp_path, "L" * 300, odd)

    assert len(f".{path.name}.part".encode()) <= 255
    assert path.name.startswith("L")


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("encrypted"),
        NotImplementedError("method"),
        zipfile.LargeZipFile("large"),
        __import__("zlib").error("data"),
        EOFError("short"),
    ],
)
def test_read_identity_of_a_zip_that_cannot_be_read_is_none(
    tmp_path, monkeypatch, error
):
    book = tmp_path / "book.epub"
    write_epub(a_book(3), book)

    def fail(self, name, pwd=None):
        raise error

    monkeypatch.setattr(zipfile.ZipFile, "read", fail)

    assert read_identity(book) is None


def test_book_seqs_gives_the_seq_of_each_chapter_file(tmp_path):
    book = tmp_path / "book.epub"
    write_epub(a_book(3, 4, 10), book)
    text = tmp_path / "notes.epub"
    text.write_text("not a book")

    assert book_seqs(book) == {3, 4, 10}
    assert book_seqs(text) == frozenset()
    assert book_seqs(tmp_path / "missing.epub") == frozenset()


def test_a_chapter_in_the_old_book_stays_when_the_selection_no_longer_has_it():
    rows = [stored(n, n, State.DONE) for n in range(1, 6)]
    moved = [stored(n + 1, n, State.DONE) for n in range(1, 6)] + [
        stored(1, 6, State.DONE)
    ]
    part = ChapterSelection.parse("1-5")

    book = plan_book(RECORD, moved, texts(moved), part, None, keep={1, 2, 3, 4, 5})

    assert book is not None
    assert [chapter.file_name for chapter in book.chapters] == [
        f"chapter-{seq:05d}.xhtml" for seq in (6, 1, 2, 3, 4, 5)
    ]
    assert plan_book(RECORD, rows, texts(rows), part, None) is not None


def test_a_removed_chapter_of_the_old_book_stays_after_the_end_of_a_part():
    rows = [stored(n, n, State.DONE) for n in range(1, 5)] + [
        stored(None, 5, State.DONE)
    ]
    part = ChapterSelection.parse("1-5")

    kept = plan_book(RECORD, rows, texts(rows), part, None, keep={1, 2, 3, 4, 5})
    fresh = plan_book(RECORD, rows, texts(rows), part, None)

    assert kept is not None and fresh is not None
    assert [chapter.file_name for chapter in kept.chapters][-1] == "chapter-00005.xhtml"
    assert len(fresh.chapters) == 4


def test_a_removed_chapter_of_the_old_book_stays_when_its_next_chapter_is_outside_the_part():
    rows = [
        stored(1, 5, State.DONE),
        stored(2, 1, State.DONE),
        stored(3, 2, State.DONE),
        stored(None, 3, State.DONE),
        stored(4, 4, State.DONE),
    ]
    part = ChapterSelection.parse("2-3")

    kept = plan_book(RECORD, rows, texts(rows), part, None, keep={2, 3})

    assert kept is not None
    assert [chapter.file_name for chapter in kept.chapters] == [
        f"chapter-{seq:05d}.xhtml" for seq in (1, 2, 3)
    ]


@pytest.mark.parametrize(
    ("listed", "unlisted", "expected"),
    [
        pytest.param(
            [1, 2, 3, 4, 6, 7, 8], [5], [1, 2, 3, 4, 5, 6, 7, 8], id="no-insert"
        ),
        pytest.param(
            [1, 2, 3, 9, 4, 6, 7, 8],
            [5],
            [1, 2, 3, 9, 4, 5, 6, 7, 8],
            id="insert-before-the-place",
        ),
        pytest.param(
            [6, 1, 2, 4, 5], [3], [6, 1, 2, 3, 4, 5], id="insert-at-the-start"
        ),
        pytest.param(
            [6, 1, 2, 3, 4, 5, 8],
            [7],
            [6, 1, 2, 3, 4, 5, 7, 8],
            id="insert-at-the-start-then-new-chapters",
        ),
        pytest.param(
            [1, 2, 3, 4, 5, 11, 12, 13, 14, 15, 6, 7, 9, 10],
            [8],
            [1, 2, 3, 4, 5, 11, 12, 13, 14, 15, 6, 7, 8, 9, 10],
            id="first-run-was-a-part",
        ),
        pytest.param(
            [1, 2, 3, 4, 5, 11, 12, 14, 15, 6, 7, 8, 9, 10],
            [13],
            [1, 2, 3, 4, 5, 11, 12, 13, 14, 15, 6, 7, 8, 9, 10],
            id="first-run-was-a-part-middle",
        ),
        pytest.param([2, 3, 4], [1], [1, 2, 3, 4], id="the-first-chapter"),
        pytest.param([1, 2, 3], [4, 5], [1, 2, 3, 4, 5], id="the-last-chapters"),
        pytest.param(
            [6, 1, 2, 3, 4],
            [5],
            [6, 1, 2, 3, 4, 5],
            id="insert-at-the-start-then-the-last-chapter-left",
        ),
        pytest.param(
            [1, 2, 3, 6, 7], [4, 5], [1, 2, 3, 4, 5, 6, 7], id="two-next-to-each-other"
        ),
        pytest.param(
            [1, 2, 3, 4, 9, 6], [5], [1, 2, 3, 4, 5, 9, 6], id="a-new-address-there"
        ),
        pytest.param(
            [1, 2, 3, 4, 5, 6, 7, 8],
            [9],
            [1, 2, 3, 4, 5, 6, 7, 8, 9],
            id="an-insert-that-left-the-list",
        ),
        pytest.param(
            [1, 2, 3, 9, 5, 6, 7, 8],
            [4],
            [1, 2, 3, 4, 9, 5, 6, 7, 8],
            id="an-insert-directly-before-the-chapter",
        ),
        pytest.param(
            [6, 1, 2, 3, 4, 7, 8],
            [5],
            [6, 1, 2, 3, 4, 5, 7, 8],
            id="first-run-was-a-part-the-first-chapter-of-the-list",
        ),
    ],
)
def test_a_chapter_that_left_the_list_keeps_its_place_by_seq(
    listed, unlisted, expected
):
    rows = [
        stored(position, seq, State.DONE)
        for position, seq in enumerate(listed, start=1)
    ] + [stored(None, seq, State.DONE) for seq in unlisted]

    book = plan_book(RECORD, rows, texts(rows), ALL, None)

    assert book is not None
    assert [chapter.file_name for chapter in book.chapters] == [
        f"chapter-{seq:05d}.xhtml" for seq in expected
    ]


@pytest.mark.parametrize(
    ("listed", "unlisted", "spec", "keep", "expected"),
    [
        pytest.param(
            [1, 2, 3, 4, 6, 7, 8], [5], "1-4", set(), [1, 2, 3, 4], id="after-the-part"
        ),
        pytest.param(
            [1, 2, 3, 4, 6, 7, 8], [5], "5-7", set(), [5, 6, 7, 8], id="before-the-part"
        ),
        pytest.param(
            [1, 2, 3, 4, 6, 7, 8],
            [5],
            "1-4",
            {5},
            [1, 2, 3, 4, 5],
            id="the-old-book-has-it",
        ),
        pytest.param(
            [1, 2, 3, 9, 4, 6, 7, 8],
            [5],
            "1-5",
            set(),
            [1, 2, 3, 9, 4],
            id="an-insert-in-the-part",
        ),
        pytest.param(
            [1, 2, 3, 9, 4, 6, 7, 8],
            [5],
            "6-8",
            set(),
            [5, 6, 7, 8],
            id="the-part-after-the-insert",
        ),
        pytest.param([1, 2, 3], [4, 5], "1-3", set(), [1, 2, 3], id="a-closed-part"),
        pytest.param([1, 2, 3], [4, 5], "2-", set(), [2, 3, 4, 5], id="an-open-part"),
    ],
)
def test_the_listed_chapter_after_the_place_decides_the_part(
    listed, unlisted, spec, keep, expected
):
    rows = [
        stored(position, seq, State.DONE)
        for position, seq in enumerate(listed, start=1)
    ] + [stored(None, seq, State.DONE) for seq in unlisted]
    part = ChapterSelection.parse(spec)

    book = plan_book(RECORD, rows, texts(rows), part, None, keep=keep)

    assert book is not None
    assert [chapter.file_name for chapter in book.chapters] == [
        f"chapter-{seq:05d}.xhtml" for seq in expected
    ]


@pytest.mark.parametrize("state", [State.PENDING, State.FAILED, State.LOCKED])
def test_a_removed_chapter_that_is_not_done_gets_no_note_page(state):
    rows = [stored(1, 1, State.DONE), stored(None, 2, state), stored(2, 3, State.DONE)]

    book = plan_book(RECORD, rows, texts(rows), ALL, None)

    assert book is not None
    assert [chapter.file_name for chapter in book.chapters] == [
        "chapter-00001.xhtml",
        "chapter-00003.xhtml",
    ]


def test_a_selection_past_the_stored_list_gives_no_book():
    rows = [stored(n, n, State.DONE) for n in range(1, 4)]

    assert (
        plan_book(RECORD, rows, texts(rows), ChapterSelection.parse("9-"), None) is None
    )


def test_read_identity_counts_the_chapters_with_text_and_not_the_note_pages(tmp_path):
    rows = [
        stored(1, 1, State.DONE),
        stored(2, 2, State.FAILED),
        stored(3, 3, State.LOCKED),
        stored(4, 4, State.DONE),
        stored(5, 5, State.DONE),
    ]
    planned = plan_book(RECORD, rows, texts(rows), ALL, None)
    assert planned is not None
    book = tmp_path / "book.epub"

    write_epub(planned, book)

    assert read_identity(book) == ("https://novels.test/dust-and-brass.html", 3)
    assert book_seqs(book) == {1, 2, 3, 4, 5}


def test_read_identity_counts_each_chapter_of_a_book_with_no_note_mark(tmp_path):
    rows = [
        stored(1, 1, State.DONE),
        stored(2, 2, State.FAILED),
        stored(3, 3, State.DONE),
    ]
    planned = plan_book(RECORD, rows, texts(rows), ALL, None)
    assert planned is not None
    unmarked = replace(
        planned,
        chapters=tuple(
            BookChapter(chapter.file_name, chapter.title, chapter.body)
            for chapter in planned.chapters
        ),
    )
    book = tmp_path / "book.epub"

    write_epub(unmarked, book)

    assert read_identity(book) == ("https://novels.test/dust-and-brass.html", 3)


def test_a_chapter_text_cannot_make_a_note_mark(tmp_path):
    rows = [stored(1, 1, State.DONE), stored(2, 2, State.DONE)]
    mark = '<meta name="lightnovel-get-notes" content="chapter-00001.xhtml"/>'
    bodies = {row.key: f"<p>Gear {row.seq}.</p>{mark}" for row in rows}
    planned = plan_book(RECORD, rows, bodies, ALL, None)
    assert planned is not None
    book = tmp_path / "book.epub"

    write_epub(planned, book)

    assert read_identity(book) == ("https://novels.test/dust-and-brass.html", 2)


def a_book_with_two_note_pages(path: Path) -> None:
    rows = [
        stored(1, 1, State.DONE),
        stored(2, 2, State.FAILED),
        stored(3, 3, State.LOCKED),
        stored(4, 4, State.DONE),
    ]
    planned = plan_book(RECORD, rows, texts(rows), ALL, None)
    assert planned is not None
    write_epub(planned, path)


def test_note_seqs_gives_the_chapters_that_the_note_mark_names(tmp_path):
    book = tmp_path / "book.epub"
    a_book_with_two_note_pages(book)

    assert note_seqs(book) == {2, 3}


def test_note_seqs_of_a_book_with_no_note_page_and_of_a_text_file_is_empty(tmp_path):
    book = tmp_path / "book.epub"
    write_epub(a_book(3, 4, 10), book)
    text = tmp_path / "notes.epub"
    text.write_text("not a book")

    assert note_seqs(book) == frozenset()
    assert note_seqs(text) == frozenset()
    assert note_seqs(tmp_path / "missing.epub") == frozenset()


def test_note_seqs_of_a_zip_that_cannot_be_read_is_empty(tmp_path, monkeypatch):
    book = tmp_path / "book.epub"
    a_book_with_two_note_pages(book)

    def fail(self, name, pwd=None):
        raise RuntimeError("encrypted")

    monkeypatch.setattr(zipfile.ZipFile, "read", fail)

    assert note_seqs(book) == frozenset()


def test_note_seqs_leaves_out_a_marked_name_that_the_book_has_no_document_for(
    tmp_path,
):
    book = tmp_path / "book.epub"
    a_book_with_two_note_pages(book)
    with zipfile.ZipFile(book) as archive:
        entries = [(info, archive.read(info)) for info in archive.infolist()]
    old, new = b'content="chapter-00002', b'content="chapter-00009.xhtml chapter-00002'
    with zipfile.ZipFile(book, "w") as archive:
        for info, data in entries:
            if info.filename == "EPUB/content.opf":
                assert old in data
                data = data.replace(old, new)
            archive.writestr(info, data)

    assert note_seqs(book) == {2, 3}


def test_read_identity_counts_a_chapter_file_with_a_number_of_5000_digits(tmp_path):
    book = tmp_path / "book.epub"
    with zipfile.ZipFile(book, "w") as archive:
        archive.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="EPUB/content.opf"/></rootfiles>'
            "</container>",
        )
        archive.writestr(
            "EPUB/content.opf",
            '<package xmlns="http://www.idpf.org/2007/opf">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:identifier>https://novels.test/dust-and-brass.html</dc:identifier>"
            "</metadata></package>",
        )
        archive.writestr("EPUB/chapter-00001.xhtml", "<p>Gear 1 turned.</p>")
        archive.writestr(f"EPUB/chapter-{'9' * 5000}.xhtml", "<p>Gear turned.</p>")

    assert read_identity(book) == ("https://novels.test/dust-and-brass.html", 2)


def test_a_note_page_is_marked_in_the_book_plan():
    rows = [
        stored(1, 1, State.DONE),
        stored(2, 2, State.FAILED),
        stored(3, 3, State.LOCKED),
        stored(4, 4, State.PENDING),
        stored(5, 5, State.DONE),
        stored(6, 6, State.DONE),
    ]
    bodies = {**texts(rows), "/dust/6": ""}

    book = plan_book(RECORD, rows, bodies, ALL, None)

    assert book is not None
    assert [chapter.note for chapter in book.chapters] == [
        False,
        True,
        True,
        True,
        False,
        True,
    ]


@pytest.mark.epubcheck
@pytest.mark.skipif(
    shutil.which("epubcheck") is None,
    reason="epubcheck is not installed",
)
def test_a_book_with_note_pages_has_no_epubcheck_error(tmp_path):
    from test_epubcheck import assert_no_epubcheck_error

    rows = [
        stored(1, 1, State.DONE),
        stored(2, 2, State.FAILED),
        stored(3, 3, State.LOCKED),
        stored(4, 4, State.DONE),
    ]
    planned = plan_book(RECORD, rows, texts(rows), ALL, None)
    assert planned is not None
    book = tmp_path / "book.epub"
    write_epub(planned, book)
    assert read_identity(book) == ("https://novels.test/dust-and-brass.html", 2)

    assert_no_epubcheck_error(book)
