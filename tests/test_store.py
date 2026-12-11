import gc
import hashlib
import itertools
import os
import random
import signal
import sqlite3
import string
import subprocess
import sys
import time
import warnings
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

import lightnovel_get.store as store_module
from lightnovel_get.model import (
    Access,
    ChapterRef,
    ChapterSelection,
    Cover,
    Novel,
    State,
)
from lightnovel_get.store import (
    NovelRecord,
    Shifted,
    Store,
    StoredChapter,
    StoreError,
    TocDiff,
    default_home,
)

NOW = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
LATER = datetime(2026, 12, 2, 18, 5, 7, tzinfo=UTC)
URL = "https://novels.test/the-lantern-archivist.html"
COVER_A = "https://novels.test/covers/lantern-a.jpg"
COVER_B = "https://novels.test/covers/lantern-b.jpg"
BODY = "<p>Chapter {n}: the archivist lit lantern {n} and read the old map.</p>"
CHAPTER_COLUMNS = (
    "key, seq, position, title, url, state, raw, sha256, attempts, last_error, "
    "fetched_at"
)


def a_novel(
    title: str = "The Lantern Archivist",
    url: str = URL,
    source: str = "novelfull",
    cover_url: str | None = COVER_A,
    authors: tuple[str, ...] = ("Mira Vell",),
) -> Novel:
    return Novel(
        title=title,
        url=url,
        authors=authors,
        genres=("Fantasy", "Mystery"),
        status="Ongoing",
        description="An archivist keeps the lanterns of a city that forgets.",
        cover_url=cover_url,
        source=source,
    )


def key(n: int) -> str:
    return f"/lantern/{n}.html"


def ref(n: int, access: Access = Access.FREE, title: str = "") -> ChapterRef:
    return ChapterRef(
        key=key(n),
        url=f"https://novels.test{key(n)}",
        title=title or f"Chapter {n}",
        access=access,
    )


def numbered(*numbers: int, access: Access = Access.FREE) -> dict[int, ChapterRef]:
    return {position: ref(n, access) for position, n in enumerate(numbers, start=1)}


def body(n: int, repeat: int = 1) -> str:
    return BODY.format(n=n) * repeat


@pytest.fixture
def store(home: Path) -> Iterator[Store]:
    opened = Store.open(home)
    yield opened
    opened.close()


def read_bodies(store: Store, novel_id: int) -> list[tuple[str, str]]:
    items = list(itertools.islice(store.bodies(novel_id), 10_001))
    assert len(items) <= 10_000, "bodies gave more than 10000 items"
    return items


@contextmanager
def connect(home: Path) -> Iterator[sqlite3.Connection]:
    path = home / "library.sqlite3"
    assert path.is_file(), f"no library file at {path}"
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, autocommit=True)
    try:
        yield db
    finally:
        db.close()


def chapter_rows(home: Path, novel_id: int) -> list[tuple[object, ...]]:
    with connect(home) as db:
        rows = db.execute(
            f"SELECT {CHAPTER_COLUMNS} FROM chapter WHERE novel_id = ? ORDER BY seq",
            (novel_id,),
        ).fetchall()
    return rows


def all_rows(home: Path) -> dict[str, list[tuple[object, ...]]]:
    with connect(home) as db:
        tables = {
            table: db.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
            for table in ("novel", "alias", "chapter")
        }
    return tables


def positions(home: Path, novel_id: int) -> dict[str, tuple[int, int | None, str]]:
    return {row[0]: (row[1], row[2], row[5]) for row in chapter_rows(home, novel_id)}


def saved(store: Store, count: int = 3) -> NovelRecord:
    record = store.save_novel(a_novel(), count, NOW)
    store.sync_toc(record.id, numbered(*range(1, count + 1)), complete=True)
    return record


def test_open_makes_the_home_and_a_library_of_version_1_in_wal_mode(home):
    assert not home.exists()

    store = Store.open(home)
    try:
        values = [
            store._db.execute(f"PRAGMA {name}").fetchall()[0][0]
            for name in ("synchronous", "foreign_keys", "busy_timeout")
        ]
    finally:
        store.close()

    assert values == [2, 1, 5000]
    with connect(home) as db:
        assert db.execute("PRAGMA user_version").fetchall() == [(1,)]
        assert db.execute("PRAGMA journal_mode").fetchall() == [("wal",)]


def test_the_tables_have_the_columns_of_the_plan(store, home):
    with connect(home) as db:
        columns = {
            table: [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
            for table in ("novel", "alias", "chapter")
        }

    assert columns == {
        "novel": [
            "id",
            "source",
            "url",
            "title",
            "info",
            "total",
            "cover_url",
            "cover",
            "cover_media_type",
            "book_path",
            "book_selection",
            "book_fingerprint",
            "checked_at",
        ],
        "alias": ["text", "novel_id"],
        "chapter": [
            "novel_id",
            "key",
            "seq",
            "position",
            "title",
            "url",
            "state",
            "raw",
            "sha256",
            "attempts",
            "last_error",
            "fetched_at",
        ],
    }


SCHEMA = (
    """CREATE TABLE novel(
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, url TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL, info TEXT NOT NULL, total INTEGER NOT NULL,
  cover_url TEXT, cover BLOB, cover_media_type TEXT,
  book_path TEXT, book_selection TEXT, book_fingerprint TEXT, checked_at TEXT)""",
    """CREATE TABLE alias(
  text TEXT PRIMARY KEY,
  novel_id INTEGER NOT NULL REFERENCES novel(id) ON DELETE CASCADE)""",
    """CREATE TABLE chapter(
  novel_id INTEGER NOT NULL REFERENCES novel(id) ON DELETE CASCADE,
  key TEXT NOT NULL, seq INTEGER NOT NULL, position INTEGER,
  title TEXT NOT NULL, url TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('pending','done','locked','failed')),
  raw BLOB, sha256 TEXT, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, fetched_at TEXT,
  PRIMARY KEY (novel_id, key), UNIQUE (novel_id, seq), UNIQUE (novel_id, position),
  CHECK ((state = 'done') = (raw IS NOT NULL)))""",
)


def test_the_tables_are_made_with_the_sql_of_the_plan(store, home):
    with connect(home) as db:
        made = [
            row[0]
            for row in db.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' ORDER BY rowid"
            )
        ]

    assert [" ".join(sql.split()) for sql in made] == [
        " ".join(sql.split()) for sql in SCHEMA
    ]


def test_close_leaves_only_the_library_file(home):
    store = Store.open(home)
    record = saved(store)
    store.save_body(record.id, key(1), body(1), NOW)
    assert (home / "library.sqlite3-wal").exists()

    store.close()

    assert sorted(p.name for p in home.iterdir()) == ["library.sqlite3"]


def test_sync_toc_gives_new_keys_their_seq_in_position_order(store, home):
    record = store.save_novel(a_novel(), 3, NOW)

    diff = store.sync_toc(record.id, {3: ref(3), 1: ref(1), 2: ref(2)}, complete=True)

    assert diff.added == (1, 2, 3)
    assert [row[:3] for row in chapter_rows(home, record.id)] == [
        (key(1), 1, 1),
        (key(2), 2, 2),
        (key(3), 3, 3),
    ]


def test_a_second_open_keeps_the_stored_novel(home):
    store = Store.open(home)
    record = saved(store)
    store.save_body(record.id, key(1), body(1), NOW)
    store.close()

    again = Store.open(home)
    try:
        assert again.novels() == [record]
        assert read_bodies(again, record.id) == [(key(1), body(1))]
    finally:
        again.close()


@pytest.mark.parametrize(
    ("platform", "variables", "expected"),
    [
        ("darwin", {"LIGHTNOVEL_GET_HOME": "own"}, "own"),
        ("linux", {"LIGHTNOVEL_GET_HOME": "own", "XDG_DATA_HOME": "data"}, "own"),
        (
            "darwin",
            {"XDG_DATA_HOME": "data"},
            "user/Library/Application Support/lightnovel-get",
        ),
        ("linux", {"XDG_DATA_HOME": "data"}, "data/lightnovel-get"),
        ("linux", {}, "user/.local/share/lightnovel-get"),
        ("linux", {"XDG_DATA_HOME": ""}, "user/.local/share/lightnovel-get"),
        (
            "darwin",
            {"LIGHTNOVEL_GET_HOME": ""},
            "user/Library/Application Support/lightnovel-get",
        ),
        (
            "linux",
            {"LIGHTNOVEL_GET_HOME": "", "XDG_DATA_HOME": "data"},
            "data/lightnovel-get",
        ),
        ("linux", {"LIGHTNOVEL_GET_HOME": ""}, "user/.local/share/lightnovel-get"),
    ],
)
def test_default_home_follows_the_variables_and_the_platform(
    tmp_path, monkeypatch, platform, variables, expected
):
    monkeypatch.delenv("LIGHTNOVEL_GET_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setattr(sys, "platform", platform)
    for name, value in variables.items():
        monkeypatch.setenv(name, str(tmp_path / value) if value else "")

    assert default_home() == tmp_path / expected
    assert list(tmp_path.iterdir()) == []


def test_open_makes_a_home_whose_parent_folders_do_not_exist(tmp_path):
    home = tmp_path / "missing" / "parent" / "home"

    Store.open(home).close()

    with connect(home) as db:
        assert db.execute("PRAGMA user_version").fetchall() == [(1,)]


def test_save_novel_gives_the_record_and_novels_lists_it(store):
    record = store.save_novel(a_novel(), 120, NOW)

    assert record == NovelRecord(
        id=record.id,
        novel=a_novel(cover_url=None),
        total=120,
        book_path=None,
        book_selection=None,
        book_fingerprint=None,
        checked_at=NOW,
    )
    assert store.novels() == [record]
    assert store.novel_at(URL) == record
    assert store.novel_at("https://novels.test/other.html") is None


def test_save_novel_again_changes_the_total_the_time_and_the_details(store, home):
    first = store.save_novel(a_novel(), 120, NOW)

    second = store.save_novel(a_novel(authors=("Mira Vell", "Oren Tal")), 130, LATER)

    assert second.id == first.id
    assert second.total == 130
    assert second.checked_at == LATER
    assert second.novel.authors == ("Mira Vell", "Oren Tal")
    with connect(home) as db:
        assert db.execute(
            "SELECT count(*), total, checked_at FROM novel"
        ).fetchall() == [(1, 130, "2026-12-02T18:05:07+00:00")]


def test_novels_gives_the_novels_in_the_order_of_their_first_save(store):
    for title, url in (
        ("Dust and Brass", "https://novels.test/m.html"),
        ("Amber Gate", "https://novels.test/z.html"),
        ("Cold Harbor", "https://novels.test/a.html"),
    ):
        store.save_novel(a_novel(title, url), 3, NOW)
    order = ["Dust and Brass", "Amber Gate", "Cold Harbor"]
    assert [record.novel.title for record in store.novels()] == order

    store.save_novel(a_novel("Dust and Brass", "https://novels.test/m.html"), 4, LATER)

    assert [record.novel.title for record in store.novels()] == order


def test_novel_at_gives_the_novel_at_exactly_that_address(store):
    store.save_novel(
        a_novel("The Lantern Archivist", "http://novel.test/axb.html"), 3, NOW
    )
    store.save_novel(a_novel("Dust and Brass", "http://novel.test/a_b.html"), 3, NOW)

    first = store.novel_at("http://novel.test/axb.html")
    second = store.novel_at("http://novel.test/a_b.html")

    assert first is not None and first.novel.title == "The Lantern Archivist"
    assert second is not None and second.novel.title == "Dust and Brass"
    assert store.novel_at("http://novel.test/a%b.html") is None


def test_a_novel_keeps_the_order_of_its_authors_and_genres(store):
    novel = replace(a_novel(), authors=("Zed", "Amy"), genres=("Mystery", "Adventure"))

    records = [store.save_novel(novel, 3, NOW), store.novels()[0], store.novel_at(URL)]

    for record in records:
        assert record is not None
        assert (record.novel.authors, record.novel.genres) == (
            ("Zed", "Amy"),
            ("Mystery", "Adventure"),
        )


def test_a_time_is_stored_in_utc_and_read_back_as_the_same_instant(store, home):
    india = timezone(timedelta(hours=5, minutes=30))
    local = datetime(2026, 12, 1, 15, 0, tzinfo=india)

    record = store.save_novel(a_novel(), 3, local)
    store.sync_toc(record.id, numbered(1), complete=True)
    store.save_body(record.id, key(1), body(1), local)

    assert record.checked_at == local
    assert record.checked_at is not None and record.checked_at.utcoffset() == timedelta(
        0
    )
    with connect(home) as db:
        assert db.execute("SELECT checked_at FROM novel").fetchall() == [
            ("2026-12-01T09:30:00+00:00",)
        ]
        assert db.execute("SELECT fetched_at FROM chapter").fetchall() == [
            ("2026-12-01T09:30:00+00:00",)
        ]


@pytest.mark.parametrize("call", ["save_novel", "save_body"])
def test_a_time_with_no_zone_is_refused_and_nothing_changes(store, home, call):
    record = saved(store)
    before = all_rows(home)
    naive = datetime(2026, 12, 1, 9, 30)

    with pytest.raises(ValueError, match="time zone"):
        if call == "save_novel":
            store.save_novel(a_novel(), 9, naive)
        else:
            store.save_body(record.id, key(1), body(1), naive)

    assert all_rows(home) == before


def test_save_body_sets_state_and_text_in_one_transaction(store, home):
    record = saved(store)
    text = "<p>The archivist’s lantern — “Chapter 2”.</p>" * 40

    store.save_body(record.id, key(2), text, NOW)

    rows = chapter_rows(home, record.id)
    assert [row[5] for row in rows] == ["pending", "done", "pending"]
    assert [row[6] for row in rows][0::2] == [None, None]
    done = rows[1]
    assert zlib.decompress(done[6]).decode() == text
    assert len(done[6]) < len(text.encode())
    assert done[7] == hashlib.sha256(text.encode()).hexdigest()
    assert done[10] == "2026-12-01T09:30:00+00:00"
    assert read_bodies(store, record.id) == [(key(2), text)]


def test_save_body_again_replaces_the_text(store, home):
    record = saved(store)
    store.save_body(record.id, key(1), body(1), NOW)

    store.save_body(record.id, key(1), body(1, 2), LATER)

    assert read_bodies(store, record.id) == [(key(1), body(1, 2))]
    assert chapter_rows(home, record.id)[0][10] == "2026-12-02T18:05:07+00:00"


def test_bodies_gives_each_done_chapter_in_seq_order(store):
    record = saved(store, 130)
    for n in (120, 3, 57, 1, 130):
        store.save_body(record.id, key(n), body(n), NOW)
    store.sync_toc(record.id, numbered(130, *range(1, 130)), complete=True)

    assert read_bodies(store, record.id) == [
        (key(n), body(n)) for n in (1, 3, 57, 120, 130)
    ]


def test_a_write_during_a_read_of_the_bodies_does_not_fail(store, home):
    record = saved(store, 121)
    for n in range(1, 121):
        store.save_body(record.id, key(n), body(n), NOW)
    bodies = store.bodies(record.id)
    assert next(bodies) == (key(1), body(1))
    other = Store.open(home)
    try:
        other.mark_written(record.id, "fingerprint-2")
    finally:
        other.close()

    store.save_failure(record.id, key(121), "the first process")
    store.save_body(record.id, key(2), body(2, 3), NOW)

    assert len(list(itertools.islice(bodies, 200))) == 119
    assert store.chapters(record.id)[120].state is State.FAILED
    assert store.novels()[0].book_fingerprint == "fingerprint-2"


def test_a_done_row_with_no_text_is_refused_by_the_schema(store, home):
    record = saved(store)
    store.save_body(record.id, key(1), body(1), NOW)
    before = chapter_rows(home, record.id)
    db = sqlite3.connect(home / "library.sqlite3", autocommit=True)

    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        db.execute("UPDATE chapter SET state = 'done' WHERE key = ?", (key(2),))
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        db.execute("UPDATE chapter SET raw = x'00' WHERE key = ?", (key(3),))
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        db.execute("UPDATE chapter SET state = 'pending' WHERE key = ?", (key(1),))
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        db.execute("UPDATE chapter SET state = 'lost' WHERE key = ?", (key(2),))
    db.close()

    assert chapter_rows(home, record.id) == before


def test_sync_toc_complete_gives_new_keys_the_next_seq_and_the_state_of_the_list(
    store, home
):
    record = store.save_novel(a_novel(), 4, NOW)

    diff = store.sync_toc(
        record.id,
        {1: ref(1), 2: ref(2, Access.LOCKED), 3: ref(3), 4: ref(4, Access.LOCKED)},
        complete=True,
    )

    assert diff == TocDiff(added=(1, 2, 3, 4), inserted=(), unlocked=(), gone=0)
    assert store.chapters(record.id) == [
        StoredChapter(key(1), ref(1).url, "Chapter 1", 1, 1, State.PENDING, 0, None),
        StoredChapter(key(2), ref(2).url, "Chapter 2", 2, 2, State.LOCKED, 0, None),
        StoredChapter(key(3), ref(3).url, "Chapter 3", 3, 3, State.PENDING, 0, None),
        StoredChapter(key(4), ref(4).url, "Chapter 4", 4, 4, State.LOCKED, 0, None),
    ]
    assert store.snapshot(record.id) == {1: key(1), 2: key(2), 3: key(3), 4: key(4)}


def test_sync_toc_complete_keeps_seq_and_moves_positions_after_an_insert(store, home):
    record = store.save_novel(a_novel(), 120, NOW)
    store.sync_toc(record.id, numbered(*range(1, 121)), complete=True)

    diff = store.sync_toc(
        record.id, numbered(*range(1, 40), 500, *range(40, 121)), complete=True
    )

    assert diff == TocDiff(added=(40,), inserted=(40,), unlocked=(), gone=0)
    rows = positions(home, record.id)
    assert {k: rows[key(k)][:2] for k in (1, 39, 40, 41, 120)} == {
        1: (1, 1),
        39: (39, 39),
        40: (40, 41),
        41: (41, 42),
        120: (120, 121),
    }
    assert rows[key(500)] == (121, 40, "pending")
    assert all(rows[key(n)][0] == n for n in range(1, 121))


def test_sync_toc_complete_with_new_keys_at_the_end_inserts_none(store):
    record = saved(store, 3)

    diff = store.sync_toc(record.id, numbered(1, 2, 3, 4, 5), complete=True)

    assert diff == TocDiff(added=(4, 5), inserted=(), unlocked=(), gone=0)


PAGES_1_AND_3 = (*range(1, 51), *range(101, 121))
ALL_120 = tuple(range(1, 121))
X, Y = 500, 501


@pytest.mark.parametrize(
    ("stored", "placed", "complete", "added", "inserted"),
    [
        pytest.param(
            PAGES_1_AND_3,
            numbered(*ALL_120),
            True,
            tuple(range(51, 101)),
            (),
            id="a full list fills a gap of the store",
        ),
        pytest.param(
            PAGES_1_AND_3,
            {p: ref(p) for p in range(51, 101)},
            False,
            tuple(range(51, 101)),
            (),
            id="a partial list fills a gap of the store",
        ),
        pytest.param(
            PAGES_1_AND_3,
            numbered(*range(1, 40), X, *range(40, 121)),
            True,
            (40, *range(52, 102)),
            (40,),
            id="a new key in page 1 and a gap of the store",
        ),
        pytest.param(
            ALL_120,
            numbered(*range(1, 40), X, *range(41, 121)),
            True,
            (40,),
            (),
            id="a new key in place of a stored key",
        ),
        pytest.param(
            ALL_120,
            numbered(*range(1, 127)),
            True,
            tuple(range(121, 127)),
            (),
            id="new keys at the end",
        ),
        pytest.param(
            ALL_120,
            numbered(X, *ALL_120),
            True,
            (1,),
            (1,),
            id="a new key at position 1",
        ),
        pytest.param(
            ALL_120,
            numbered(*range(1, 40), X, Y, *range(40, 121)),
            True,
            (40, 41),
            (40, 41),
            id="two new keys before position 40",
        ),
        pytest.param(
            ALL_120,
            numbered(*range(1, 40), X, *range(40, 121)),
            True,
            (40,),
            (40,),
            id="a new key before position 40",
        ),
        pytest.param(
            ALL_120,
            {0: ref(X), 1: ref(1)},
            False,
            (0,),
            (),
            id="a partial list with a new key at position 0",
        ),
        pytest.param(
            ALL_120,
            {-3: ref(X), 1: ref(1)},
            False,
            (-3,),
            (),
            id="a partial list with a new key at position -3",
        ),
    ],
)
def test_inserted_is_a_new_key_between_two_stored_neighbours(
    store, stored, placed, complete, added, inserted
):
    record = store.save_novel(a_novel(), 120, NOW)
    store.sync_toc(record.id, {p: ref(p) for p in stored}, complete=False)

    diff = store.sync_toc(record.id, placed, complete=complete)

    assert (diff.added, diff.inserted) == (added, inserted)


@pytest.mark.parametrize(
    ("listed", "added", "inserted"),
    [
        pytest.param((1, 2, 3, X, 4, 5), (4,), (4,), id="after a key with no position"),
        pytest.param(
            (1, 2, X, 3, 4, 5), (3,), (3,), id="before a key with no position"
        ),
        pytest.param((1, 2, X, Y, 4, 5), (3, 4), (3, 4), id="two between neighbours"),
        pytest.param((X, 2, 4, 5), (1,), (), id="first, before old position 2"),
        pytest.param(
            (1, X, Y, 4, 5), (2, 3), (), id="two between old positions 1 and 3"
        ),
        pytest.param((2, X, 1, 4, 5), (2,), (), id="between old positions 2 and 1"),
    ],
)
def test_inserted_needs_old_neighbours_that_were_next_to_each_other(
    store, listed, added, inserted
):
    record = saved(store, 5)
    store.sync_toc(record.id, numbered(1, 2, 4, 5), complete=True)

    diff = store.sync_toc(record.id, numbered(*listed), complete=True)

    assert (diff.added, diff.inserted) == (added, inserted)


def test_inserted_follows_the_positions_of_an_unordered_list(store):
    record = saved(store, 3)
    placed = {4: ref(3), 3: ref(2), 2: ref(X), 1: ref(1)}

    diff = store.sync_toc(record.id, placed, complete=True)

    assert (diff.added, diff.inserted) == ((2,), (2,))


def test_sync_toc_complete_writes_the_new_title_and_address_of_a_stored_key(
    store, home
):
    record = saved(store, 2)
    moved = ChapterRef(key(2), "https://novels.test/new/2.html", "Chapter 2: The Map")

    store.sync_toc(record.id, {1: ref(1), 2: moved}, complete=True)

    assert chapter_rows(home, record.id)[1][3:5] == (
        "Chapter 2: The Map",
        "https://novels.test/new/2.html",
    )


def test_a_locked_chapter_becomes_pending_when_the_list_says_free(store, home):
    record = store.save_novel(a_novel(), 180, NOW)
    locked = set(range(110, 181))
    store.sync_toc(
        record.id,
        {
            n: ref(n, Access.LOCKED if n in locked else Access.FREE)
            for n in range(1, 181)
        },
        complete=True,
    )
    freed = set(range(110, 120))

    diff = store.sync_toc(
        record.id,
        {
            n: ref(n, Access.LOCKED if n in locked - freed else Access.FREE)
            for n in range(1, 181)
        },
        complete=True,
    )

    assert diff == TocDiff(
        added=(), inserted=(), unlocked=tuple(range(110, 120)), gone=0
    )
    states = {k: state for k, (_, _, state) in positions(home, record.id).items()}
    assert sorted(k for k, state in states.items() if state == "locked") == sorted(
        key(n) for n in locked - freed
    )
    assert all(states[key(n)] == "pending" for n in freed)


def test_a_stored_key_gets_its_state_from_the_list(store, home):
    record = saved(store, 4)
    store.save_failure(record.id, key(1), "no text")
    store.save_failure(record.id, key(2), "no text")
    store.save_body(record.id, key(3), body(3), NOW)

    store.sync_toc(
        record.id,
        {
            1: ref(1),
            2: ref(2, Access.LOCKED),
            3: ref(3, Access.LOCKED),
            4: ref(4, Access.LOCKED),
        },
        complete=True,
    )

    assert [row[5] for row in chapter_rows(home, record.id)] == [
        "failed",
        "locked",
        "done",
        "locked",
    ]


def test_a_done_chapter_stays_done_when_the_list_drops_it(store, home):
    record = saved(store, 4)
    store.save_body(record.id, key(2), body(2), NOW)

    diff = store.sync_toc(record.id, numbered(1, 3, 4), complete=True)

    assert diff == TocDiff(added=(), inserted=(), unlocked=(), gone=1)
    rows = chapter_rows(home, record.id)
    assert [(row[0], row[1], row[2], row[5]) for row in rows] == [
        (key(1), 1, 1, "pending"),
        (key(2), 2, None, "done"),
        (key(3), 3, 2, "pending"),
        (key(4), 4, 3, "pending"),
    ]
    assert read_bodies(store, record.id) == [(key(2), body(2))]
    assert store.snapshot(record.id) == {1: key(1), 2: key(3), 3: key(4)}
    assert store.chapters(record.id)[1].position is None


SHORTER = numbered(*range(1, 21), *range(41, 121))


@pytest.mark.parametrize(
    ("calls_before", "placed", "complete", "gone"),
    [
        pytest.param(0, SHORTER, True, 10, id="a full list drops 20 keys"),
        pytest.param(1, SHORTER, True, 0, id="the same full list again"),
        pytest.param(
            1, {p: ref(p) for p in range(1, 21)}, False, 0, id="a partial list"
        ),
        pytest.param(
            1, {p: ref(p) for p in range(1, 11)}, False, 0, id="a partial list of 10"
        ),
    ],
)
def test_gone_counts_each_done_chapter_that_leaves_the_full_list(
    store, calls_before, placed, complete, gone
):
    record = saved(store, 120)
    for n in range(1, 31):
        store.save_body(record.id, key(n), body(n), NOW)
    for _ in range(calls_before):
        store.sync_toc(record.id, SHORTER, complete=True)

    diff = store.sync_toc(record.id, placed, complete=complete)

    assert diff.gone == gone


def test_sync_toc_partial_writes_only_the_given_positions(store, home):
    record = saved(store, 3)
    store.save_body(record.id, key(2), body(2), NOW)

    diff = store.sync_toc(
        record.id,
        {2: ref(2, title="Chapter 2: The Map"), 3: ref(3, Access.LOCKED), 9: ref(9)},
        complete=False,
    )

    assert diff == TocDiff(added=(9,), inserted=(), unlocked=(), gone=0)
    assert [row[:6] for row in chapter_rows(home, record.id)] == [
        (key(1), 1, 1, "Chapter 1", ref(1).url, "pending"),
        (key(2), 2, 2, "Chapter 2: The Map", ref(2).url, "done"),
        (key(3), 3, 3, "Chapter 3", ref(3).url, "locked"),
        (key(9), 4, 9, "Chapter 9", ref(9).url, "pending"),
    ]


def test_sync_toc_partial_marks_no_new_key_as_inserted(store):
    record = store.save_novel(a_novel(), 5, NOW)
    store.sync_toc(record.id, {1: ref(1), 5: ref(5)}, complete=False)

    diff = store.sync_toc(
        record.id, {3: ref(3, Access.LOCKED), 4: ref(4)}, complete=False
    )

    assert diff == TocDiff(added=(3, 4), inserted=(), unlocked=(), gone=0)


def test_sync_toc_partial_gives_the_unlocked_positions(store):
    record = store.save_novel(a_novel(), 3, NOW)
    store.sync_toc(record.id, numbered(1, 2, 3, access=Access.LOCKED), complete=True)

    diff = store.sync_toc(record.id, {2: ref(2), 3: ref(3)}, complete=False)

    assert diff == TocDiff(added=(), inserted=(), unlocked=(2, 3), gone=0)


@pytest.mark.parametrize(
    "placed",
    [
        {4: ref(5), 6: ref(2)},
        {4: ref(5), 3: ref(9)},
        {4: ref(5), 2: ref(1)},
    ],
    ids=["key at another position", "position of another key", "a swap"],
)
def test_sync_toc_partial_raises_shifted_and_writes_nothing(store, home, placed):
    record = saved(store, 3)
    store.save_body(record.id, key(2), body(2), NOW)
    before = all_rows(home)

    with pytest.raises(Shifted):
        store.sync_toc(record.id, placed, complete=False)

    assert all_rows(home) == before


def test_sync_toc_partial_raises_shifted_for_a_key_that_left_the_list(store, home):
    record = saved(store, 3)
    store.sync_toc(record.id, numbered(1, 3), complete=True)
    before = all_rows(home)

    with pytest.raises(Shifted):
        store.sync_toc(record.id, {3: ref(2)}, complete=False)

    assert all_rows(home) == before


def test_sync_toc_partial_writes_a_position_above_each_stored_position(store, home):
    record = saved(store, 3)

    diff = store.sync_toc(record.id, {200: ref(200)}, complete=False)

    assert diff == TocDiff(added=(200,), inserted=(), unlocked=(), gone=0)
    assert positions(home, record.id)[key(200)] == (4, 200, "pending")


def test_save_failure_does_not_change_a_done_row(store, home):
    record = saved(store)
    store.save_body(record.id, key(1), body(1), NOW)
    before = chapter_rows(home, record.id)[0]

    store.save_failure(record.id, key(1), "no text on the page")

    assert chapter_rows(home, record.id)[0] == before


def test_save_failure_counts_each_attempt_and_keeps_the_last_error(store, home):
    record = saved(store)

    store.save_failure(record.id, key(2), "no text on the page")
    store.save_failure(record.id, key(2), "the page is gone")

    row = chapter_rows(home, record.id)[1]
    assert (row[5], row[6], row[8], row[9]) == ("failed", None, 2, "the page is gone")
    assert store.chapters(record.id)[1] == StoredChapter(
        key(2), ref(2).url, "Chapter 2", 2, 2, State.FAILED, 2, "the page is gone"
    )


def test_forget_removes_the_chapters_and_the_aliases(store, home):
    record = saved(store, 120)
    store.save_body(record.id, key(7), body(7), NOW)
    store.remember(record.id, "lantern book")
    other = store.save_novel(
        a_novel("Dust and Brass", "https://novels.test/dust.html"), 2, NOW
    )
    store.sync_toc(other.id, numbered(1, 2), complete=True)
    store.remember(other.id, "dust book")

    store.forget(record.id)

    with connect(home) as db:
        assert db.execute("SELECT id FROM novel").fetchall() == [(other.id,)]
        assert db.execute("SELECT DISTINCT novel_id FROM chapter").fetchall() == [
            (other.id,)
        ]
        assert db.execute("SELECT * FROM alias").fetchall() == [("dust book", other.id)]
    assert store.novels() == [other]


def test_forget_of_an_unknown_novel_changes_nothing(store, home):
    saved(store)
    before = all_rows(home)

    store.forget(999)

    assert all_rows(home) == before


@pytest.mark.parametrize(
    "text",
    [
        "The Lantern Archivist",
        "the lantern archivist",
        "Lantern Archivist",
        "  LANTERN   archivist ",
        "lantern-archivist",
        "Lantern Archivist!",
        "A lantern archivist",
        "an lantern, archivist?",
    ],
)
def test_novel_for_matches_the_title_and_a_remembered_text(store, text):
    record = store.save_novel(a_novel(), 3, NOW)
    store.save_novel(a_novel("Dust and Brass", "https://novels.test/dust.html"), 2, NOW)
    store.remember(record.id, "The Archivist's Lamp")

    assert store.novel_for(text) == record
    assert store.novel_for("archivist s lamp") == record
    assert store.novel_for("ARCHIVIST'S LAMP.") == record
    assert store.novel_for("lantern") is None
    assert store.novel_for("the archivist lamp book") is None


LANTERN = "The Lantern Archivist"
CAFE_WITH_A_MARK = "Café Lantern"


@pytest.mark.parametrize(
    ("text", "title"),
    [
        pytest.param(
            "dust and brass second shelf",
            "Dust and Brass ~Second Shelf~",
            id="a title with tildes",
        ),
        pytest.param("Lantern~Archivist", LANTERN, id="a tilde between two words"),
        pytest.param(
            "lantern + archivist™", LANTERN, id="a plus sign and a trade mark sign"
        ),
        *(
            pytest.param(
                f"lantern{char}archivist", LANTERN, id=f"string.punctuation {char}"
            )
            for char in string.punctuation
        ),
        pytest.param("lantern book", LANTERN, id="a remembered text with a tilde"),
        pytest.param("lantern-archivist", LANTERN, id="a hyphen"),
        pytest.param("LANTERN  ARCHIVIST!", LANTERN, id="capitals and an exclamation"),
        pytest.param("Cafe Lantern", "Cafe Lantern", id="a title with no mark"),
        pytest.param(CAFE_WITH_A_MARK, CAFE_WITH_A_MARK, id="a title with a mark"),
        pytest.param("lantern 2", "Lantern 2", id="a digit"),
    ],
)
def test_the_text_rule_takes_punctuation_and_symbols_as_spaces_and_keeps_marks_and_digits(
    store, text, title
):
    titles = (
        "Dust and Brass ~Second Shelf~",
        LANTERN,
        "Cafe Lantern",
        CAFE_WITH_A_MARK,
        "Lantern 1",
        "Lantern 2",
    )
    for n, saved_title in enumerate(titles):
        record = store.save_novel(
            a_novel(saved_title, f"https://novels.test/{n}.html"), 3, NOW
        )
        if saved_title == LANTERN:
            store.remember(record.id, "Lantern~Book")

    found = store.novel_for(text)

    assert found is not None
    assert found.novel.title == title


def test_the_text_rule_removes_one_leading_article(store):
    store.save_novel(a_novel(LANTERN), 3, NOW)

    found = store.novel_for("a lantern archivist")

    assert found is not None and found.novel.title == LANTERN
    assert store.novel_for("the the lantern archivist") is None


def test_remember_writes_the_text_in_its_plain_form(store, home):
    record = store.save_novel(a_novel(), 3, NOW)

    store.remember(record.id, "The  Lantern-Book!")
    store.remember(record.id, "lantern book")

    with connect(home) as db:
        assert db.execute("SELECT * FROM alias").fetchall() == [
            ("lantern book", record.id)
        ]


def test_remember_moves_a_text_to_the_novel_of_the_last_choice(store):
    first = store.save_novel(a_novel(), 3, NOW)
    second = store.save_novel(
        a_novel("Dust and Brass", "https://novels.test/dust.html"), 2, NOW
    )
    store.remember(first.id, "the book")

    store.remember(second.id, "the book")

    assert store.novel_for("book") == second


def test_novel_for_gives_a_title_match_first_and_then_the_novel_stored_first(
    store, home
):
    first = store.save_novel(a_novel(), 3, NOW)
    second = store.save_novel(
        a_novel("The Lantern Archivist", "https://other.test/lantern.html", "other"),
        3,
        NOW,
    )
    third = store.save_novel(
        a_novel("Dust and Brass", "https://novels.test/dust.html"), 2, NOW
    )
    store.remember(third.id, "brass")
    store.remember(first.id, "Dust and Brass")
    before = all_rows(home)

    assert store.novel_for("lantern archivist") == first
    assert store.novel_for("lantern archivist", "other") == second
    assert store.novel_for("dust and brass") == third
    assert store.novel_for("brass") == third
    assert all_rows(home) == before


def test_novel_for_gives_the_first_of_two_titles_also_when_the_first_is_on_a_later_site(
    store,
):
    first = store.save_novel(
        a_novel("The Lantern Archivist", "https://other.test/lantern.html", "other"),
        3,
        NOW,
    )
    store.save_novel(a_novel(), 3, NOW)

    assert store.novel_for("lantern archivist") == first


def test_novel_for_with_a_source_looks_only_at_the_novels_of_that_source(store):
    novels_site = store.save_novel(a_novel(), 3, NOW)
    other_site = store.save_novel(
        a_novel("Dust and Brass", "https://other.test/dust.html", "other"), 2, NOW
    )
    store.remember(other_site.id, "brass book")
    store.remember(novels_site.id, "lamp book")

    assert store.novel_for("lantern archivist", "novelfull") == novels_site
    assert store.novel_for("lantern archivist", "other") is None
    assert store.novel_for("dust and brass", "novelfull") is None
    assert store.novel_for("dust and brass", "other") == other_site
    assert store.novel_for("brass book", "novelfull") is None
    assert store.novel_for("brass book", "other") == other_site
    assert store.novel_for("lamp book", "other") is None
    assert store.novel_for("lamp book", "nowhere") is None


@pytest.mark.parametrize(
    ("title", "text"),
    [
        ("Café Noir", "Café Noir"),
        ("Café Noir", "Café Noir"),
        ("Ｔｈｅ　Ｌａｍｐ １２", "lamp 12"),
        ("Lantern™ Oil", "lantern oil"),
        ("Lamp ½", "lamp 1 2"),
        ("ﬁre Lamp", "fire lamp"),
        ("Lamp Ⅳ", "LAMP IV"),
        ("\U0001d40b\U0001d41a\U0001d426\U0001d429", "Lamp"),
    ],
)
def test_novel_for_and_remember_use_one_form_for_the_unicode_forms_of_a_text(
    store, home, title, text
):
    record = store.save_novel(a_novel(title), 3, NOW)
    other = store.save_novel(
        a_novel("Dust and Brass", "https://novels.test/dust.html"), 2, NOW
    )
    store.remember(other.id, title)

    assert store.novel_for(text) == record
    with connect(home) as db:
        (remembered,) = db.execute("SELECT text FROM alias").fetchone()
    store.remember(other.id, text)
    with connect(home) as db:
        assert db.execute("SELECT text FROM alias").fetchall() == [(remembered,)]


@pytest.mark.parametrize("text", ["", "   ", "The", "the !?", "a"])
def test_a_text_with_no_words_matches_nothing_and_is_not_remembered(store, home, text):
    store.save_novel(a_novel("The"), 3, NOW)
    record = store.save_novel(a_novel(url="https://novels.test/two.html"), 3, NOW)

    store.remember(record.id, text)

    assert store.novel_for(text) is None
    with connect(home) as db:
        assert db.execute("SELECT count(*) FROM alias").fetchall() == [(0,)]


def test_a_failed_cover_is_asked_again_only_for_a_new_address(store):
    first = store.save_novel(a_novel(cover_url=COVER_A), 3, NOW)
    assert first.novel.cover_url is None

    store.save_cover(first.id, COVER_A, None)
    again = store.save_novel(a_novel(cover_url=COVER_A), 3, LATER)

    assert again.novel.cover_url == COVER_A
    assert store.cover(first.id) is None

    moved = store.save_novel(a_novel(cover_url=COVER_B), 3, LATER)
    assert moved.novel.cover_url == COVER_A

    cover = Cover(b"\xff\xd8\xff lantern", "image/jpeg")
    store.save_cover(first.id, COVER_B, cover)
    assert store.cover(first.id) == cover
    assert (
        store.save_novel(a_novel(cover_url=COVER_B), 3, LATER).novel.cover_url
        == COVER_B
    )


def test_a_failed_cover_at_a_new_address_keeps_the_stored_cover(store):
    record = store.save_novel(a_novel(cover_url=COVER_A), 3, NOW)
    cover = Cover(b"\xff\xd8\xff lantern", "image/jpeg")
    store.save_cover(record.id, COVER_A, cover)

    store.save_cover(record.id, COVER_B, None)

    assert store.cover(record.id) == cover
    assert (
        store.save_novel(a_novel(cover_url=COVER_B), 3, LATER).novel.cover_url
        == COVER_B
    )


@pytest.mark.parametrize(
    ("data", "media_type", "file_name"),
    [
        (b"\xff\xd8\xff\xe0 lantern", "image/jpeg", "cover.jpg"),
        (b"\x89PNG\r\n\x1a\n lantern", "image/png", "cover.png"),
        (b"GIF89a lantern", "image/gif", "cover.gif"),
        (b"RIFF\x10\x00\x00\x00WEBPVP8 lantern", "image/webp", "cover.webp"),
    ],
    ids=["jpeg", "png", "gif", "webp"],
)
def test_a_cover_of_each_media_type_comes_back_with_its_type(
    store, home, data, media_type, file_name
):
    record = store.save_novel(a_novel(), 3, NOW)

    store.save_cover(record.id, COVER_A, Cover(data, media_type))

    cover = store.cover(record.id)
    assert cover is not None
    assert (cover.data, cover.media_type, cover.file_name) == (
        data,
        media_type,
        file_name,
    )
    with connect(home) as db:
        assert db.execute("SELECT cover, cover_media_type FROM novel").fetchall() == [
            (data, media_type)
        ]


def test_set_book_remembers_the_path_and_the_selection(store, tmp_path):
    record = store.save_novel(a_novel(), 3, NOW)
    path = tmp_path / "books" / "The Lantern Archivist.epub"

    store.set_book(record.id, path, ChapterSelection.parse("1-50, 60, 100-"))
    store.mark_written(record.id, "fingerprint-1")

    stored = store.novel_at(URL)
    assert stored is not None
    assert stored.book_path == path
    assert stored.book_selection == ChapterSelection.parse("1-50, 60, 100-")
    assert stored.book_fingerprint == "fingerprint-1"


@pytest.mark.parametrize(
    ("path", "selection", "fingerprint"),
    [
        ("a.epub", "all", "fingerprint-1"),
        ("b.epub", "all", None),
        ("a.epub", "10-", None),
    ],
)
def test_set_book_keeps_the_fingerprint_only_for_the_same_book(
    store, tmp_path, path, selection, fingerprint
):
    record = store.save_novel(a_novel(), 3, NOW)
    store.set_book(record.id, tmp_path / "a.epub", ChapterSelection.parse("all"))
    store.mark_written(record.id, "fingerprint-1")

    store.set_book(record.id, tmp_path / path, ChapterSelection.parse(selection))

    stored = store.novel_at(URL)
    assert stored is not None
    assert stored.book_path == tmp_path / path
    assert stored.book_selection == ChapterSelection.parse(selection)
    assert stored.book_fingerprint == fingerprint


def test_mark_written_before_set_book_is_cleared_by_set_book(store, tmp_path):
    record = store.save_novel(a_novel(), 3, NOW)

    store.mark_written(record.id, "fingerprint-1")
    assert store.novels()[0].book_fingerprint == "fingerprint-1"
    store.set_book(record.id, tmp_path / "a.epub", ChapterSelection.parse("all"))

    assert store.novels()[0].book_fingerprint is None


@pytest.mark.parametrize(
    "call",
    [
        lambda store, novel_id: store.save_body(novel_id, "/nowhere", "<p>x</p>", NOW),
        lambda store, novel_id: store.save_body(999, key(1), "<p>x</p>", NOW),
        lambda store, novel_id: store.save_failure(novel_id, "/nowhere", "gone"),
        lambda store, novel_id: store.save_failure(999, key(1), "gone"),
        lambda store, novel_id: store.save_cover(999, COVER_A, None),
        lambda store, novel_id: store.set_book(
            999, Path("a.epub"), ChapterSelection.parse("all")
        ),
        lambda store, novel_id: store.mark_written(999, "fingerprint-1"),
        lambda store, novel_id: store.remember(999, "lantern book"),
        lambda store, novel_id: store.sync_toc(999, numbered(1), complete=True),
    ],
    ids=[
        "save_body key",
        "save_body novel",
        "save_failure key",
        "save_failure novel",
        "save_cover",
        "set_book",
        "mark_written",
        "remember",
        "sync_toc",
    ],
)
def test_a_novel_or_a_key_that_the_store_does_not_have_is_refused(store, home, call):
    record = saved(store)
    before = all_rows(home)

    with pytest.raises(StoreError):
        call(store, record.id)

    assert all_rows(home) == before


@pytest.mark.parametrize(
    "call",
    [
        lambda store: store.remember(99, "some text"),
        lambda store: store.sync_toc(99, {1: ref(1)}, complete=True),
        lambda store: store.sync_toc(99, {1: ref(1)}, complete=False),
        lambda store: store.sync_toc(99, {}, complete=True),
        lambda store: store.sync_toc(99, {}, complete=False),
    ],
    ids=[
        "remember",
        "sync_toc complete",
        "sync_toc partial",
        "empty sync_toc complete",
        "empty sync_toc partial",
    ],
)
def test_remember_and_sync_toc_refuse_a_novel_that_the_library_does_not_have(
    store, home, call
):
    saved(store)
    before = all_rows(home)

    with pytest.raises(StoreError) as caught:
        call(store)

    assert str(caught.value) == "The library has no novel 99."
    assert all_rows(home) == before


def test_remember_with_no_words_for_a_novel_that_the_library_does_not_have(store, home):
    saved(store)
    before = all_rows(home)

    store.remember(99, "!!!")

    assert all_rows(home) == before


@pytest.mark.parametrize("complete", [True, False])
def test_sync_toc_checks_the_list_before_the_novel(store, home, complete):
    saved(store)
    before = all_rows(home)

    with pytest.raises(ValueError, match="two positions"):
        store.sync_toc(99, {1: ref(1), 2: ref(1)}, complete=complete)

    assert all_rows(home) == before


@pytest.mark.parametrize(
    ("old", "new", "old_text_finds_it"),
    [
        pytest.param("Lantern Archivst", "Lantern Archivist", False, id="spelling"),
        pytest.param("The lantern archivist", "The Lantern Archivist", True, id="case"),
    ],
)
def test_save_novel_writes_the_new_title_of_a_stored_address(
    store, home, tmp_path, old, new, old_text_finds_it
):
    first = store.save_novel(a_novel(title=old), 3, NOW)
    store.sync_toc(first.id, numbered(1, 2, 3), complete=True)
    store.save_body(first.id, key(2), body(2), NOW)
    store.remember(first.id, "lantern book")
    store.save_cover(first.id, COVER_A, Cover(b"\xff\xd8\xff lantern", "image/jpeg"))
    store.set_book(first.id, tmp_path / "a.epub", ChapterSelection.parse("100-"))
    store.mark_written(first.id, "fingerprint-1")
    before = all_rows(home)

    record = store.save_novel(
        a_novel(title=new, authors=("Mira Vell", "Oren Tal")), 4, LATER
    )

    assert record == NovelRecord(
        id=first.id,
        novel=a_novel(title=new, authors=("Mira Vell", "Oren Tal")),
        total=4,
        book_path=tmp_path / "a.epub",
        book_selection=ChapterSelection.parse("100-"),
        book_fingerprint="fingerprint-1",
        checked_at=LATER,
    )
    with connect(home) as db:
        assert db.execute(
            "SELECT id, source, url, title, total, checked_at, cover_url, cover,"
            " cover_media_type, book_path, book_selection, book_fingerprint FROM novel"
        ).fetchall() == [
            (
                first.id,
                "novelfull",
                URL,
                new,
                4,
                "2026-12-02T18:05:07+00:00",
                COVER_A,
                b"\xff\xd8\xff lantern",
                "image/jpeg",
                str(tmp_path / "a.epub"),
                "100-",
                "fingerprint-1",
            )
        ]
    after = all_rows(home)
    assert after["alias"] == before["alias"] == [("lantern book", first.id)]
    assert after["chapter"] == before["chapter"]
    assert [row[5] for row in chapter_rows(home, first.id)] == [
        "pending",
        "done",
        "pending",
    ]
    assert read_bodies(store, first.id) == [(key(2), body(2))]
    assert store.novel_for(new) == record
    assert store.novel_for(old) == (record if old_text_finds_it else None)


@pytest.mark.parametrize(
    "title",
    ["The Lantern Archivist", "The Lantern Keeper"],
    ids=["same title", "new title"],
)
def test_save_novel_refuses_a_stored_address_from_another_source(store, home, title):
    record = saved(store)
    before = all_rows(home)

    with pytest.raises(StoreError) as caught:
        store.save_novel(a_novel(title=title, source="other"), 9, LATER)

    assert str(caught.value) == f"The library has {URL} from novelfull, not from other."
    assert all_rows(home) == before
    assert store.novel_at(URL) == record


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE chapter SET raw = x'00010203' WHERE key = '/lantern/2.html'",
        "UPDATE chapter SET sha256 = 'abc' WHERE key = '/lantern/2.html'",
        "UPDATE chapter SET raw = ? WHERE key = '/lantern/2.html'",
    ],
    ids=["not zlib", "other sha256", "not utf-8"],
)
def test_a_stored_text_that_does_not_expand_or_agree_is_refused(store, home, damage):
    record = saved(store)
    for n in (1, 2, 3):
        store.save_body(record.id, key(n), body(n), NOW)
    db = sqlite3.connect(home / "library.sqlite3", autocommit=True)
    db.execute(damage, (zlib.compress(b"\xff\xfe lantern"),) if "?" in damage else ())
    db.close()
    before = all_rows(home)

    bodies = store.bodies(record.id)
    assert next(bodies) == (key(1), body(1))
    with pytest.raises(StoreError, match=key(2)):
        next(bodies)

    assert all_rows(home) == before


def test_a_failed_write_leaves_no_part_and_the_store_still_works(store, home):
    record = saved(store, 3)
    before = all_rows(home)
    broken = ChapterRef(key(9), ref(9).url, None)

    with pytest.raises(StoreError, match="NOT NULL"):
        store.sync_toc(record.id, {1: ref(3), 2: ref(1), 3: broken}, complete=True)
    store.save_body(record.id, key(1), body(1), NOW)

    after = all_rows(home)
    assert after["novel"] == before["novel"]
    assert [row[:4] for row in chapter_rows(home, record.id)] == [
        (key(1), 1, 1, "Chapter 1"),
        (key(2), 2, 2, "Chapter 2"),
        (key(3), 3, 3, "Chapter 3"),
    ]
    assert [row[5] for row in chapter_rows(home, record.id)] == [
        "done",
        "pending",
        "pending",
    ]


def test_a_refused_open_closes_its_connection(home):
    plain_database(home, "CREATE TABLE notes(text TEXT)")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            Store.open(home)
        except StoreError:
            pass
        gc.collect()

    assert [str(w.message) for w in caught if w.category is ResourceWarning] == []


def test_a_write_over_the_page_limit_keeps_the_rows_and_gives_the_full_disk_text(
    store, home
):
    record = saved(store)
    store.save_body(record.id, key(1), body(1), NOW)
    pages = store._db.execute("PRAGMA page_count").fetchall()[0][0]
    store._db.execute(f"PRAGMA max_page_count = {pages + 2}")
    before = all_rows(home)
    big = random.Random(5).randbytes(200_000).hex()

    with pytest.raises(StoreError, match="database or disk is full"):
        store.save_body(record.id, key(2), big, NOW)

    assert all_rows(home) == before
    store._db.execute("PRAGMA max_page_count = 1073741823")
    store.save_body(record.id, key(2), body(2), NOW)
    assert read_bodies(store, record.id) == [(key(1), body(1)), (key(2), body(2))]


class InterruptAfterCommit(sqlite3.Connection):
    def execute(self, sql, *args):
        cursor = super().execute(sql, *args)
        if sql == "COMMIT":
            raise KeyboardInterrupt
        return cursor


def test_an_interrupt_after_a_commit_stays_an_interrupt_and_the_write_stays(home):
    opened = Store.open(home)
    record = saved(opened)
    opened.close()
    path = home / "library.sqlite3"
    db = sqlite3.connect(path, autocommit=True, factory=InterruptAfterCommit)
    interrupted = Store(path, db)

    with pytest.raises(KeyboardInterrupt):
        interrupted.save_body(record.id, key(1), body(1), NOW)
    db.close()

    assert [row[5] for row in chapter_rows(home, record.id)] == [
        "done",
        "pending",
        "pending",
    ]


def test_save_body_sets_each_column_of_the_row_in_its_first_commit(home):
    opened = Store.open(home)
    record = saved(opened)
    opened.close()
    path = home / "library.sqlite3"
    db = sqlite3.connect(path, autocommit=True, factory=InterruptAfterCommit)
    interrupted = Store(path, db)
    text = body(2, 5)

    try:
        with pytest.raises(KeyboardInterrupt):
            interrupted.save_body(record.id, key(2), text, LATER)
        row = chapter_rows(home, record.id)[1]
    finally:
        db.close()

    assert row[0] == key(2)
    assert row[5] == "done"
    assert zlib.decompress(row[6]).decode() == text
    assert row[7] == hashlib.sha256(text.encode()).hexdigest()
    assert row[10] == "2026-12-02T18:05:07+00:00"


class InterruptBeforeCommit(sqlite3.Connection):
    interrupts = 1

    def execute(self, sql, *args):
        if sql == "COMMIT" and self.interrupts:
            self.interrupts -= 1
            raise KeyboardInterrupt
        return super().execute(sql, *args)


@pytest.mark.parametrize(
    "call",
    [
        lambda store, novel_id: store.save_body(novel_id, key(2), body(2), LATER),
        lambda store, novel_id: store.sync_toc(
            novel_id, numbered(3, 9, 1, 2), complete=True
        ),
    ],
    ids=["save_body", "sync_toc"],
)
def test_an_interrupt_before_the_commit_leaves_no_part_of_the_write(home, call):
    opened = Store.open(home)
    record = saved(opened)
    opened.save_body(record.id, key(1), body(1), NOW)
    opened.close()
    before = chapter_rows(home, record.id)
    path = home / "library.sqlite3"
    db = sqlite3.connect(path, autocommit=True, factory=InterruptBeforeCommit)
    interrupted = Store(path, db)
    try:
        expected = interrupted.chapters(record.id)
        assert [(c.key, c.position, c.state) for c in expected] == [
            (key(1), 1, State.DONE),
            (key(2), 2, State.PENDING),
            (key(3), 3, State.PENDING),
        ]

        with pytest.raises(KeyboardInterrupt):
            call(interrupted, record.id)

        assert interrupted.chapters(record.id) == expected
        assert read_bodies(interrupted, record.id) == [(key(1), body(1))]
        interrupted.save_body(record.id, key(3), body(3), LATER)
    finally:
        db.close()

    after = chapter_rows(home, record.id)
    assert len(after) == 3
    assert after[:2] == before[:2]
    assert after[2][:6] == (key(3), 3, 3, "Chapter 3", ref(3).url, "done")
    assert zlib.decompress(after[2][6]).decode() == body(3)


@pytest.mark.parametrize("complete", [True, False])
@pytest.mark.parametrize(
    "placed",
    [{1: ref(1), 2: ref(2), 3: ref(1)}, {1: ref(1), 2: ref(9), 3: ref(9)}],
    ids=["a stored key twice", "a new key twice"],
)
def test_sync_toc_refuses_a_list_with_a_key_at_two_positions(
    store, home, placed, complete
):
    record = saved(store)
    before = all_rows(home)

    with pytest.raises(ValueError, match="two positions"):
        store.sync_toc(record.id, placed, complete=complete)

    assert all_rows(home) == before


def test_the_text_of_two_refused_calls_and_of_a_file_of_a_later_version(store, home):
    record = saved(store)
    texts = []
    for call in (
        lambda: store.save_body(record.id, "/nowhere", "<p>x</p>", NOW),
        lambda: store.save_novel(a_novel(source="other"), 3, NOW),
    ):
        with pytest.raises(StoreError) as caught:
            call()
        texts.append(str(caught.value))

    assert texts == [
        f"The library has no chapter /nowhere of novel {record.id}.",
        f"The library has {URL} from novelfull, not from other.",
    ]
    later = home.parent / "later"
    plain_database(later, "CREATE TABLE novel(id INTEGER)", "PRAGMA user_version = 2")
    with pytest.raises(StoreError) as caught:
        Store.open(later)
    assert str(caught.value) == (
        f"The library {later / 'library.sqlite3'} cannot be used."
        " A later version of lightnovel-get made it."
    )
    assert caught.value.path == later / "library.sqlite3"
    assert caught.value.reason == str(caught.value)


def test_a_home_that_is_a_file_is_refused(home):
    home.write_bytes(b"not a folder")

    with pytest.raises(StoreError) as caught:
        Store.open(home)

    path = home / "library.sqlite3"
    assert str(caught.value).startswith(f"The library {path} cannot be opened: ")
    assert caught.value.path == path
    assert home.read_bytes() == b"not a folder"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write each folder")
def test_a_home_that_cannot_be_written_is_refused(home):
    home.mkdir()
    home.chmod(0o500)
    try:
        with pytest.raises(StoreError):
            Store.open(home)
        assert list(home.iterdir()) == []
    finally:
        home.chmod(0o700)


def write_library(home: Path, content: bytes) -> Path:
    home.mkdir()
    path = home / "library.sqlite3"
    path.write_bytes(content)
    return path


def plain_database(home: Path, *statements: str) -> bytes:
    home.mkdir()
    path = home / "library.sqlite3"
    db = sqlite3.connect(path, autocommit=True)
    for statement in statements:
        db.execute(statement)
    db.close()
    return path.read_bytes()


@pytest.mark.parametrize(
    "statements",
    [
        ("CREATE TABLE novel(id INTEGER PRIMARY KEY)", "PRAGMA user_version = 2"),
        ("CREATE TABLE notes(text TEXT)",),
    ],
    ids=["a later version", "tables with no version"],
)
def test_a_file_of_another_program_or_version_is_refused_and_kept(home, statements):
    content = plain_database(home, *statements)

    with pytest.raises(StoreError, match="lightnovel-get"):
        Store.open(home)

    assert (home / "library.sqlite3").read_bytes() == content
    assert sorted(p.name for p in home.iterdir()) == ["library.sqlite3"]


def test_a_file_that_is_not_sqlite_is_refused_and_kept(home):
    content = b"lantern notes, not a database\n" * 200
    path = write_library(home, content)

    with pytest.raises(StoreError):
        Store.open(home)

    assert path.read_bytes() == content
    assert sorted(p.name for p in home.iterdir()) == ["library.sqlite3"]


def test_a_damaged_file_is_refused_and_kept(home):
    store = Store.open(home)
    record = saved(store, 200)
    for n in range(1, 201):
        store.save_body(record.id, key(n), body(n, 30), NOW)
    store.close()
    path = home / "library.sqlite3"
    content = bytearray(path.read_bytes())
    content[4096 * 2 :] = b"\xa5" * (len(content) - 4096 * 2)
    path.write_bytes(bytes(content))

    with pytest.raises(StoreError):
        damaged = Store.open(home)
        try:
            damaged.chapters(record.id)
            read_bodies(damaged, record.id)
        finally:
            damaged.close()

    assert path.read_bytes() == bytes(content)


WAL = "PRAGMA journal_mode = WAL"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.pauses: list[float] = []

    def read(self) -> float:
        return self.now

    def pause(self, seconds: float) -> None:
        self.pauses.append(seconds)
        assert len(self.pauses) <= 1000, "the open paused 1000 times"
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(store_module, "_clock", fake.read)
    monkeypatch.setattr(store_module, "_pause", fake.pause)
    return fake


class LockAtModeChange:
    def __init__(
        self,
        home: Path,
        clock: Clock,
        held: Callable[[int], bool],
        cost: float = 0.0,
        raised: sqlite3.Error | None = None,
    ) -> None:
        self.path = home / "library.sqlite3"
        self.clock = clock
        self.held = held
        self.cost = cost
        self.raised = raised
        self.attempts = 0
        self.errors: list[sqlite3.Error] = []
        self.connections: list[sqlite3.Connection] = []
        self.other: sqlite3.Connection | None = None

    def open(self, monkeypatch: pytest.MonkeyPatch) -> Store:
        real_connect = sqlite3.connect
        lock = self

        class Watched(sqlite3.Connection):
            def execute(self, sql, *args):
                if sql != WAL:
                    return super().execute(sql, *args)
                return lock.attempt(real_connect, self, sql, *args)

        def connect_watched(path, **options):
            db = real_connect(path, factory=Watched, **options)
            self.connections.append(db)
            return db

        try:
            with monkeypatch.context() as patch:
                patch.setattr(sqlite3, "connect", connect_watched)
                return Store.open(self.path.parent)
        finally:
            if self.other is not None:
                self.other.close()

    def attempt(self, real_connect, db, sql, *args):
        self.attempts += 1
        assert self.attempts <= 1000, "the open sent the mode statement 1000 times"
        if self.raised is not None:
            raise self.raised
        hold = self.held(self.attempts)
        if hold:
            if self.other is None:
                self.other = real_connect(self.path, autocommit=True)
            self.other.execute("BEGIN IMMEDIATE")
        try:
            return sqlite3.Connection.execute(db, sql, *args)
        except sqlite3.Error as error:
            self.errors.append(error)
            self.clock.now += self.cost
            raise
        finally:
            if hold:
                self.other.execute("COMMIT")


def test_an_open_waits_for_a_write_lock_at_the_change_to_wal_mode(
    home, clock, monkeypatch
):
    lock = LockAtModeChange(home, clock, held=lambda attempt: attempt == 1)

    lock.open(monkeypatch).close()

    assert [error.sqlite_errorname for error in lock.errors] == ["SQLITE_BUSY"]
    assert lock.attempts == 2
    assert clock.pauses == [0.05]
    with connect(home) as db:
        assert db.execute("PRAGMA journal_mode").fetchall() == [("wal",)]
        assert db.execute("PRAGMA user_version").fetchall() == [(1,)]


def test_an_open_stops_waiting_for_a_write_lock_at_the_change_to_wal_mode_after_5_s(
    home, clock, monkeypatch
):
    lock = LockAtModeChange(home, clock, held=lambda attempt: True)

    with pytest.raises(StoreError) as caught:
        lock.open(monkeypatch)

    path = home / "library.sqlite3"
    assert str(caught.value) == (
        f"The library {path} cannot be used. SQLite says: database is locked."
    )
    assert caught.value.__cause__ is lock.errors[-1]
    assert lock.errors[-1].sqlite_errorname == "SQLITE_BUSY"
    assert 100 <= len(clock.pauses) <= 102
    assert set(clock.pauses) == {0.05}
    assert lock.attempts == len(clock.pauses) + 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        lock.connections[0].execute("SELECT 1")


def test_an_open_gets_the_change_to_wal_mode_shortly_before_the_5_s_end(
    home, clock, monkeypatch
):
    lock = LockAtModeChange(home, clock, held=lambda attempt: attempt <= 98)

    lock.open(monkeypatch).close()

    assert clock.pauses == [0.05] * 98
    assert lock.attempts == 99
    with connect(home) as db:
        assert db.execute("PRAGMA journal_mode").fetchall() == [("wal",)]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write each file")
def test_a_read_only_file_that_is_not_in_wal_mode_is_refused_with_no_wait(
    home, clock, monkeypatch
):
    Store.open(home).close()
    path = home / "library.sqlite3"
    db = sqlite3.connect(path, autocommit=True)
    assert db.execute("PRAGMA journal_mode = DELETE").fetchall() == [("delete",)]
    db.close()
    path.chmod(0o444)
    lock = LockAtModeChange(home, clock, held=lambda attempt: False)

    try:
        with pytest.raises(StoreError) as caught:
            lock.open(monkeypatch)
    finally:
        path.chmod(0o644)

    assert str(caught.value) == (
        f"The library {path} cannot be used."
        " SQLite says: attempt to write a readonly database."
    )
    assert caught.value.__cause__.sqlite_errorname == "SQLITE_READONLY"
    assert lock.attempts == 1
    assert clock.pauses == []


def test_an_error_with_no_sqlite_code_at_the_change_to_wal_mode_does_not_wait(
    home, clock, monkeypatch
):
    error = sqlite3.OperationalError("database is locked")
    assert not hasattr(error, "sqlite_errorcode")
    lock = LockAtModeChange(home, clock, held=lambda attempt: False, raised=error)

    with pytest.raises(StoreError) as caught:
        lock.open(monkeypatch)

    path = home / "library.sqlite3"
    assert str(caught.value) == (
        f"The library {path} cannot be used. SQLite says: database is locked."
    )
    assert caught.value.__cause__ is error
    assert lock.attempts == 1
    assert clock.pauses == []


@pytest.mark.parametrize("in_wal_mode", [False, True], ids=["new", "in WAL mode"])
def test_an_open_with_no_lock_conflict_sends_the_mode_statement_once(
    home, clock, monkeypatch, in_wal_mode
):
    if in_wal_mode:
        Store.open(home).close()
    lock = LockAtModeChange(home, clock, held=lambda attempt: in_wal_mode)

    lock.open(monkeypatch).close()

    assert lock.errors == []
    assert lock.attempts == 1
    assert clock.pauses == []


def test_an_attempt_that_takes_the_5_s_ends_the_wait_at_the_change_to_wal_mode(
    home, clock, monkeypatch
):
    lock = LockAtModeChange(home, clock, held=lambda attempt: True, cost=6.0)

    with pytest.raises(StoreError, match="database is locked") as caught:
        lock.open(monkeypatch)

    assert caught.value.__cause__ is lock.errors[0]
    assert lock.attempts == 1
    assert clock.pauses == []


def test_the_wait_reads_the_monotonic_clock_and_sleeps():
    assert store_module._clock is time.monotonic
    assert store_module._pause is time.sleep


CHILD_WRITER = """
import sys
from datetime import UTC, datetime
from pathlib import Path
from lightnovel_get.store import Store
home, novel_id, count, line = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
store = Store.open(home)
for n in range(1, count + 1):
    store.save_body(novel_id, f"/lantern/{n}.html", line.format(n=n) * 60, datetime.now(UTC))
"""


def done_count(home: Path) -> int:
    try:
        with connect(home) as db:
            count = db.execute("SELECT count(*) FROM chapter WHERE state = 'done'")
            value = int(count.fetchall()[0][0])
    except sqlite3.OperationalError:
        return 0
    return value


def test_a_kill_during_many_writes_leaves_each_done_row_with_its_text(home):
    count = 5000
    store = Store.open(home)
    record = saved(store, count)
    store.close()
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            CHILD_WRITER,
            str(home),
            str(record.id),
            str(count),
            BODY,
        ],
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 60
        while done_count(home) < 50:
            assert child.poll() is None, "the writer ended before the kill"
            assert time.monotonic() < deadline, "the writer saved no 50 bodies in 60 s"
            time.sleep(0.01)
        child.send_signal(signal.SIGKILL)
        _, errors = child.communicate(timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=30)
    assert child.returncode == -signal.SIGKILL, errors

    with connect(home) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        rows = db.execute(
            "SELECT key, state, raw, sha256 FROM chapter ORDER BY seq"
        ).fetchall()
    done = [row for row in rows if row[1] == "done"]
    assert 50 <= len(done) < count
    assert len(rows) == count
    for found, state, raw, sha256 in rows:
        assert (state == "done") == (raw is not None)
    for n, (found, _, raw, sha256) in enumerate(done, start=1):
        expected = BODY.format(n=n) * 60
        assert found == key(n)
        assert zlib.decompress(raw).decode() == expected
        assert sha256 == hashlib.sha256(expected.encode()).hexdigest()


CHILD_WORKER = """
import sys, time
from datetime import UTC, datetime
from pathlib import Path
from lightnovel_get.model import ChapterRef
from lightnovel_get.store import Store
home, novel_id, role, count = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
store = Store.open(home)
placed = {n: ChapterRef(f"/lantern/{n}.html", f"https://novels.test/lantern/{n}.html", f"Chapter {n}") for n in range(1, 201)}
for rounds in range(1, count + 1):
    if role == "reader":
        store.novels()
        store.chapters(novel_id)
        for _ in store.bodies(novel_id):
            pass
    else:
        store.sync_toc(novel_id, placed, complete=True)
        store.save_body(novel_id, f"/lantern/{rounds % 200 + 1}.html", "<p>lantern</p>" * 500, datetime.now(UTC))
        store.save_failure(novel_id, f"/lantern/{(rounds * 7) % 200 + 1}.html", "busy")
        time.sleep(0.01)
store.close()
print(rounds)
"""


def test_two_writers_and_a_reader_on_one_home_get_no_locked_error(home):
    store = Store.open(home)
    record = saved(store, 200)
    store.close()
    roles = ("writer", "writer", "reader")
    children = [
        subprocess.Popen(
            [sys.executable, "-c", CHILD_WORKER, str(home), str(record.id), role, "60"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for role in roles
    ]
    results = []
    try:
        for child in children:
            out, errors = child.communicate(timeout=60)
            results.append((child.returncode, out.strip(), errors))
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=30)

    for role, (returncode, out, errors) in zip(roles, results, strict=True):
        assert returncode == 0, errors
        assert "locked" not in errors
        assert out == "60", f"the {role} did {out} rounds"


CHILD_OPENER = """
import sys
from pathlib import Path
from lightnovel_get.store import Store
store = Store.open(Path(sys.argv[1]))
print(len(store.novels()))
store.close()
"""


def test_two_processes_that_open_a_new_home_at_once_both_succeed(tmp_path):
    for attempt in range(5):
        home = tmp_path / f"home-{attempt}"
        children = [
            subprocess.Popen(
                [sys.executable, "-c", CHILD_OPENER, str(home)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(2)
        ]
        for child in children:
            out, errors = child.communicate(timeout=60)
            assert (child.returncode, out.strip()) == (0, "0"), errors
        with connect(home) as db:
            assert db.execute("PRAGMA user_version").fetchall() == [(1,)]
            assert db.execute("PRAGMA journal_mode").fetchall() == [("wal",)]
