from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from support import JPEG

from lightnovel_get.epub import Book, BookChapter, cover_from_bytes, write_epub
from lightnovel_get.model import Cover

pytestmark = [
    pytest.mark.epubcheck,
    pytest.mark.skipif(
        shutil.which("epubcheck") is None, reason="epubcheck is not installed"
    ),
]


def a_book(cover: Cover | None) -> Book:
    return Book(
        identifier="https://novels.test/the-lantern-archivist.html",
        title="The Lantern Archivist",
        language="en",
        authors=("Mira Okonkwo-Vale",),
        genres=("Fantasy", "Mystery"),
        status="Ongoing",
        description="Odalys keeps the lamps.\n\nOne night a lamp goes dark.",
        source_url="https://novels.test/the-lantern-archivist.html",
        cover=cover,
        chapters=tuple(
            BookChapter(
                f"chapter-{number:05d}.xhtml",
                f"Chapter {number}",
                f"<p>The lamp on shelf {number} burned low.</p>",
            )
            for number in range(1, 6)
        ),
        total=5,
    )


def assert_no_epubcheck_error(book: Path) -> None:
    assert book.is_file()
    report = book.with_name("epubcheck.json")

    subprocess.run(["epubcheck", str(book), "--json", str(report)], check=False)

    result = json.loads(report.read_text())
    errors = [
        message
        for message in result["messages"]
        if message["severity"] in ("FATAL", "ERROR")
    ]
    assert (result["checker"]["nFatal"], result["checker"]["nError"]) == (0, 0), errors


def test_a_small_book_has_no_epubcheck_error(tmp_path):
    book = tmp_path / "book.epub"
    write_epub(a_book(cover_from_bytes(JPEG)), book)

    assert_no_epubcheck_error(book)


def test_a_book_with_no_cover_has_no_epubcheck_error(tmp_path):
    book = tmp_path / "book.epub"
    write_epub(a_book(None), book)

    assert_no_epubcheck_error(book)
