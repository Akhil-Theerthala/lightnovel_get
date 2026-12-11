from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import time
import unicodedata
import zlib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lightnovel_get.model import (
    ChapterRef,
    ChapterSelection,
    Cover,
    Novel,
    State,
    on_listed,
)

FILE_NAME = "library.sqlite3"
VERSION = 1
_ARTICLES = ("the", "a", "an")
_BATCH = 50
_SCHEMA = (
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
  raw BLOB, sha256 TEXT, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
  fetched_at TEXT,
  PRIMARY KEY (novel_id, key), UNIQUE (novel_id, seq), UNIQUE (novel_id, position),
  CHECK ((state = 'done') = (raw IS NOT NULL)))""",
)
_NOVEL = (
    "SELECT id, source, url, title, info, total, cover_url, book_path,"
    " book_selection, book_fingerprint, checked_at FROM novel"
)
_clock = time.monotonic
_pause = time.sleep


def default_home() -> Path:
    if home := os.environ.get("LIGHTNOVEL_GET_HOME"):
        return Path(home)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "lightnovel-get"
    if data := os.environ.get("XDG_DATA_HOME"):
        return Path(data) / "lightnovel-get"
    return Path.home() / ".local" / "share" / "lightnovel-get"


@dataclass(frozen=True)
class NovelRecord:
    id: int
    novel: Novel
    total: int
    book_path: Path | None
    book_selection: ChapterSelection | None
    book_fingerprint: str | None
    checked_at: datetime | None


@dataclass(frozen=True)
class StoredChapter:
    key: str
    url: str
    title: str
    position: int | None
    seq: int
    state: State
    attempts: int
    last_error: str | None


@dataclass(frozen=True)
class TocDiff:
    added: tuple[int, ...]
    inserted: tuple[int, ...]
    unlocked: tuple[int, ...]
    gone: int


class Shifted(Exception):
    pass


class StoreError(Exception):
    def __init__(self, path: Path, reason: str) -> None:
        super().__init__(reason)
        self.path = path
        self.reason = reason


class Store:
    def __init__(self, path: Path, db: sqlite3.Connection) -> None:
        self._path = path
        self._db = db

    @classmethod
    def open(cls, home: Path) -> Store:
        path = home / FILE_NAME
        try:
            home.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(path, autocommit=True)
        except (OSError, sqlite3.Error) as error:
            raise StoreError(
                path, f"The library {path} cannot be opened: {error}."
            ) from error
        store = cls(path, db)
        try:
            store._prepare()
        except BaseException:
            db.close()
            raise
        return store

    def _prepare(self) -> None:
        with self._errors():
            self._db.execute("PRAGMA busy_timeout = 5000")
            with self._write():
                version = self._value("PRAGMA user_version")
                if version > VERSION:
                    raise self._unusable("A later version of lightnovel-get made it.")
                if version == 0 and self._value("SELECT count(*) FROM sqlite_master"):
                    raise self._unusable("It is not a lightnovel-get library.")
                if version == 0:
                    for statement in _SCHEMA:
                        self._db.execute(statement)
                    self._db.execute(f"PRAGMA user_version = {VERSION}")
            # For a file that is not yet in WAL mode, SQLite reports the write lock
            # of a different connection at once at this statement, and busy_timeout
            # does not wait there.
            start = _clock()
            while True:
                try:
                    self._db.execute("PRAGMA journal_mode = WAL")
                    break
                except sqlite3.Error as error:
                    code = getattr(error, "sqlite_errorcode", None)
                    if code != sqlite3.SQLITE_BUSY or _clock() - start >= 5:
                        raise
                _pause(0.05)
            self._db.execute("PRAGMA synchronous = FULL")
            self._db.execute("PRAGMA foreign_keys = ON")

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _errors(self) -> Iterator[None]:
        try:
            yield
        except sqlite3.Error as error:
            raise self._unusable(f"SQLite says: {error}.") from error

    @contextmanager
    def _write(self) -> Iterator[None]:
        # BEGIN IMMEDIATE takes the write lock before the first read. In WAL mode,
        # a transaction that reads first and writes later can fail at once with
        # "database is locked" (SQLITE_BUSY_SNAPSHOT), and busy_timeout does not
        # wait in that case.
        with self._errors():
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def _rows(self, sql: str, *args: object) -> list[Any]:
        with self._errors():
            return self._db.execute(sql, args).fetchall()

    def _value(self, sql: str, *args: object) -> Any:
        return self._rows(sql, *args)[0][0]

    def _unusable(self, reason: str) -> StoreError:
        return StoreError(
            self._path, f"The library {self._path} cannot be used. {reason}"
        )

    def _missing(self, what: str) -> StoreError:
        return StoreError(self._path, f"The library has no {what}.")

    def _require_novel(self, novel_id: int) -> None:
        if not self._rows("SELECT 1 FROM novel WHERE id = ?", novel_id):
            raise self._missing(f"novel {novel_id}")

    def novels(self) -> list[NovelRecord]:
        return [_record(row) for row in self._rows(f"{_NOVEL} ORDER BY id")]

    def novel_at(self, url: str) -> NovelRecord | None:
        rows = self._rows(f"{_NOVEL} WHERE url = ?", url)
        return _record(rows[0]) if rows else None

    def novel_for(self, text: str, source: str | None = None) -> NovelRecord | None:
        wanted = norm(text)
        if not wanted:
            return None
        records = [
            record
            for record in self.novels()
            if source is None or record.novel.source == source
        ]
        for record in records:
            if norm(record.novel.title) == wanted:
                return record
        rows = self._rows("SELECT novel_id FROM alias WHERE text = ?", wanted)
        ids = {row[0] for row in rows}
        return next((record for record in records if record.id in ids), None)

    def remember(self, novel_id: int, text: str) -> None:
        if plain := norm(text):
            with self._write():
                self._require_novel(novel_id)
                self._db.execute(
                    "INSERT OR REPLACE INTO alias(text, novel_id) VALUES (?, ?)",
                    (plain, novel_id),
                )

    def save_novel(self, novel: Novel, total: int, now: datetime) -> NovelRecord:
        checked_at = _stamp(now)
        info = json.dumps(
            {
                "authors": novel.authors,
                "genres": novel.genres,
                "status": novel.status,
                "description": novel.description,
            }
        )
        with self._write():
            rows = self._rows("SELECT source FROM novel WHERE url = ?", novel.url)
            if not rows:
                self._db.execute(
                    "INSERT INTO novel(source, url, title, info, total, checked_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (novel.source, novel.url, novel.title, info, total, checked_at),
                )
            elif rows[0][0] != novel.source:
                raise StoreError(
                    self._path,
                    f"The library has {novel.url} from {rows[0][0]},"
                    f" not from {novel.source}.",
                )
            else:
                self._db.execute(
                    "UPDATE novel SET title = ?, info = ?, total = ?, checked_at = ?"
                    " WHERE url = ?",
                    (novel.title, info, total, checked_at, novel.url),
                )
            return _record(self._rows(f"{_NOVEL} WHERE url = ?", novel.url)[0])

    def save_cover(self, novel_id: int, url: str, cover: Cover | None) -> None:
        with self._write():
            changed = self._db.execute(
                "UPDATE novel SET cover_url = ?, cover = coalesce(?, cover),"
                " cover_media_type = coalesce(?, cover_media_type) WHERE id = ?",
                (
                    url,
                    cover.data if cover else None,
                    cover.media_type if cover else None,
                    novel_id,
                ),
            )
            if changed.rowcount == 0:
                raise self._missing(f"novel {novel_id}")

    def cover(self, novel_id: int) -> Cover | None:
        rows = self._rows(
            "SELECT cover, cover_media_type FROM novel WHERE id = ? AND cover IS NOT NULL",
            novel_id,
        )
        return Cover(rows[0][0], rows[0][1]) if rows else None

    def snapshot(self, novel_id: int) -> dict[int, str]:
        rows = self._rows(
            "SELECT position, key FROM chapter WHERE novel_id = ? AND position IS NOT NULL",
            novel_id,
        )
        return dict(rows)

    def sync_toc(
        self, novel_id: int, placed: Mapping[int, ChapterRef], complete: bool
    ) -> TocDiff:
        if len({ref.key for ref in placed.values()}) != len(placed):
            raise ValueError("The list has a chapter key at two positions.")
        with self._write():
            self._require_novel(novel_id)
            stored: dict[str, tuple[int | None, State]] = {
                key: (position, State(state))
                for key, position, state in self._rows(
                    "SELECT key, position, state FROM chapter WHERE novel_id = ?",
                    novel_id,
                )
            }
            if complete:
                self._db.execute(
                    "UPDATE chapter SET position = NULL WHERE novel_id = ?", (novel_id,)
                )
            else:
                _check_in_step(stored, placed)
            seq = self._value(
                "SELECT coalesce(max(seq), 0) + 1 FROM chapter WHERE novel_id = ?",
                novel_id,
            )
            added: list[int] = []
            unlocked: list[int] = []
            for position, ref in sorted(placed.items()):
                before = stored[ref.key][1] if ref.key in stored else None
                state = on_listed(before, ref.access)
                if ref.key in stored:
                    self._db.execute(
                        "UPDATE chapter SET position = ?, title = ?, url = ?, state = ?"
                        " WHERE novel_id = ? AND key = ?",
                        (position, ref.title, ref.url, state, novel_id, ref.key),
                    )
                    if before is State.LOCKED and state is State.PENDING:
                        unlocked.append(position)
                else:
                    self._db.execute(
                        "INSERT INTO chapter(novel_id, key, seq, position, title, url,"
                        " state) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (novel_id, ref.key, seq, position, ref.title, ref.url, state),
                    )
                    seq += 1
                    added.append(position)
            listed = {ref.key for ref in placed.values()}
            done = {
                key
                for key, (position, state) in stored.items()
                if position is not None and state is State.DONE
            }
            return TocDiff(
                added=tuple(added),
                inserted=_inserted(stored, placed) if complete else (),
                unlocked=tuple(unlocked),
                gone=len(done - listed) if complete else 0,
            )

    def chapters(self, novel_id: int) -> list[StoredChapter]:
        rows = self._rows(
            "SELECT key, url, title, position, seq, state, attempts, last_error"
            " FROM chapter WHERE novel_id = ? ORDER BY seq",
            novel_id,
        )
        return [
            StoredChapter(key, url, title, position, seq, State(state), attempts, error)
            for key, url, title, position, seq, state, attempts, error in rows
        ]

    def save_body(self, novel_id: int, key: str, raw: str, now: datetime) -> None:
        data = raw.encode()
        values = (zlib.compress(data), hashlib.sha256(data).hexdigest(), _stamp(now))
        with self._write():
            changed = self._db.execute(
                "UPDATE chapter SET state = 'done', raw = ?, sha256 = ?, fetched_at = ?"
                " WHERE novel_id = ? AND key = ?",
                (*values, novel_id, key),
            )
            if changed.rowcount == 0:
                raise self._missing(f"chapter {key} of novel {novel_id}")

    def save_failure(self, novel_id: int, key: str, reason: str) -> None:
        with self._write():
            rows = self._rows(
                "SELECT state FROM chapter WHERE novel_id = ? AND key = ?",
                novel_id,
                key,
            )
            if not rows:
                raise self._missing(f"chapter {key} of novel {novel_id}")
            if rows[0][0] != State.DONE:
                self._db.execute(
                    "UPDATE chapter SET state = 'failed', attempts = attempts + 1,"
                    " last_error = ? WHERE novel_id = ? AND key = ?",
                    (reason, novel_id, key),
                )

    def bodies(self, novel_id: int) -> Iterator[tuple[str, str]]:
        last = 0
        while rows := self._rows(
            "SELECT seq, key, raw, sha256 FROM chapter"
            " WHERE novel_id = ? AND state = 'done' AND seq > ? ORDER BY seq LIMIT ?",
            novel_id,
            last,
            _BATCH,
        ):
            for last, key, raw, sha256 in rows:
                yield key, self._expand(key, raw, sha256)

    def _expand(self, key: str, raw: bytes, sha256: str) -> str:
        try:
            data = zlib.decompress(raw)
            text = data.decode()
        except (zlib.error, UnicodeDecodeError) as error:
            raise self._unusable(
                f"The text of chapter {key} does not expand: {error}."
            ) from error
        if hashlib.sha256(data).hexdigest() != sha256:
            raise self._unusable(
                f"The text of chapter {key} does not agree with its sha256."
            )
        return text

    def set_book(self, novel_id: int, path: Path, selection: ChapterSelection) -> None:
        book = (str(path), selection.label())
        with self._write():
            rows = self._rows(
                "SELECT book_path, book_selection FROM novel WHERE id = ?", novel_id
            )
            if not rows:
                raise self._missing(f"novel {novel_id}")
            if tuple(rows[0]) != book:
                self._db.execute(
                    "UPDATE novel SET book_path = ?, book_selection = ?,"
                    " book_fingerprint = NULL WHERE id = ?",
                    (*book, novel_id),
                )

    def mark_written(self, novel_id: int, fingerprint: str) -> None:
        with self._write():
            changed = self._db.execute(
                "UPDATE novel SET book_fingerprint = ? WHERE id = ?",
                (fingerprint, novel_id),
            )
            if changed.rowcount == 0:
                raise self._missing(f"novel {novel_id}")

    def forget(self, novel_id: int) -> None:
        with self._write():
            self._db.execute("DELETE FROM novel WHERE id = ?", (novel_id,))


def _check_in_step(
    stored: Mapping[str, tuple[int | None, State]], placed: Mapping[int, ChapterRef]
) -> None:
    at = {
        position: key for key, (position, _) in stored.items() if position is not None
    }
    for position, ref in placed.items():
        if ref.key in stored and stored[ref.key][0] != position:
            raise Shifted(
                f"The store has {ref.key} at {stored[ref.key][0]}, the site at {position}."
            )
        if at.get(position, ref.key) != ref.key:
            raise Shifted(
                f"The store has {at[position]} at {position}, the site has {ref.key}."
            )


def _inserted(
    stored: Mapping[str, tuple[int | None, State]], placed: Mapping[int, ChapterRef]
) -> tuple[int, ...]:
    inserted: list[int] = []
    gap: list[int] = []
    earlier = 0
    for position, ref in sorted(placed.items()):
        if ref.key not in stored:
            gap.append(position)
        elif (old := stored[ref.key][0]) is not None:
            if old == earlier + 1:
                inserted += gap
            gap = []
            earlier = old
    return tuple(inserted)


def _record(row: Any) -> NovelRecord:
    (
        novel_id,
        source,
        url,
        title,
        info,
        total,
        cover_url,
        book_path,
        selection,
        fingerprint,
        checked_at,
    ) = row
    details = json.loads(info)
    return NovelRecord(
        id=novel_id,
        novel=Novel(
            title=title,
            url=url,
            authors=tuple(details["authors"]),
            genres=tuple(details["genres"]),
            status=details["status"],
            description=details["description"],
            cover_url=cover_url,
            source=source,
        ),
        total=total,
        book_path=Path(book_path) if book_path is not None else None,
        book_selection=ChapterSelection.parse(selection) if selection else None,
        book_fingerprint=fingerprint,
        checked_at=datetime.fromisoformat(checked_at) if checked_at else None,
    )


def _stamp(now: datetime) -> str:
    if now.utcoffset() is None:
        raise ValueError(f"The time {now} has no time zone.")
    return now.astimezone(UTC).isoformat()


def norm(text: str) -> str:
    # NFKC can make a symbol, as U+2044 from U+00BD, so symbols become spaces before and after it.
    text = _spaced(unicodedata.normalize("NFKC", _spaced(text)).lower())
    words = text.split()
    if words and words[0] in _ARTICLES:
        words = words[1:]
    return " ".join(words)


def _spaced(text: str) -> str:
    return "".join(
        " " if unicodedata.category(char).startswith(("P", "S")) else char
        for char in text
    )
