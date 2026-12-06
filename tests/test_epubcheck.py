from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from support import JPEG

from lightnovel_get.epub import cover_from_bytes, write_epub
from lightnovel_get.model import Chapter, ChapterRef, Novel

pytestmark = [
    pytest.mark.epubcheck,
    pytest.mark.skipif(
        shutil.which("epubcheck") is None, reason="epubcheck is not installed"
    ),
]


def test_a_small_book_has_no_epubcheck_error(tmp_path):
    novel = Novel(
        title="The Lantern Archivist",
        url="https://novels.test/the-lantern-archivist.html",
        authors=("Mira Okonkwo-Vale",),
        genres=("Fantasy", "Mystery"),
        status="Ongoing",
        description="Odalys keeps the lamps.\n\nOne night a lamp goes dark.",
        cover_url="https://novels.test/cover.jpg",
        chapter_count=5,
        source="novelfull",
    )
    chapters = [
        Chapter(
            ChapterRef(number, f"Chapter {number}", f"{novel.url}/{number}"),
            f"<p>The lamp on shelf {number} burned low.</p>",
        )
        for number in range(1, 6)
    ]
    book = tmp_path / "book.epub"
    report = tmp_path / "epubcheck.json"
    write_epub(novel, chapters, cover_from_bytes(JPEG), book)

    subprocess.run(["epubcheck", str(book), "--json", str(report)], check=False)

    result = json.loads(report.read_text())
    errors = [
        message
        for message in result["messages"]
        if message["severity"] in ("FATAL", "ERROR")
    ]
    assert (result["checker"]["nFatal"], result["checker"]["nError"]) == (0, 0), errors
