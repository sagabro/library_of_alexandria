"""Load collected works into your library (my_library.db), using data_base.py."""
import sqlite3
from datetime import datetime
from pathlib import Path

from . import config, corpus

DB_NAME = "my_library.db"  # relative, like data_base.py


def _database():
    # Imported late: data_base creates its database in the current directory on import.
    import data_base

    data_base.init_db()
    with data_base.get_db_cursor() as cursor:
        cursor.execute(
            """CREATE TABLE IF NOT EXISTS provenance(
            book_id INTEGER PRIMARY KEY,
            source_url TEXT NOT NULL UNIQUE,
            license TEXT, language TEXT, status TEXT,
            start_year INTEGER, end_year INTEGER, date_source TEXT,
            model_score REAL, model_label TEXT, kind TEXT,
            FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE)"""
        )
    return data_base


def backup() -> Path | None:
    if not Path(DB_NAME).exists():
        return None
    config.BACKUPS.mkdir(parents=True, exist_ok=True)
    target = config.BACKUPS / f"my_library.{datetime.now():%Y%m%d-%H%M%S}.db"
    source, copy = sqlite3.connect(DB_NAME), sqlite3.connect(target)
    with copy:
        source.backup(copy)
    source.close()
    copy.close()
    # The library is hundreds of megabytes, so keep only the two most recent automatic backups.
    for old in sorted(config.BACKUPS.glob("my_library.2*.db"))[:-2]:
        old.unlink()
    return target


def _author_id(cursor, name: str) -> int:
    cursor.execute("SELECT id FROM authors WHERE name = ?", (name,))
    found = cursor.fetchone()
    if found:
        return found[0]
    cursor.execute("INSERT INTO authors (name) VALUES (?)", (name,))
    return cursor.lastrowid


def add_work(database, work: corpus.Work) -> bool:
    """Insert or refresh one work. Returns True if a new book was added."""
    # `date` is the latest plausible year of composition.
    values = (work.status, work.start, work.end, work.date_source)
    with database.get_db_cursor() as cursor:
        cursor.execute("SELECT book_id FROM provenance WHERE source_url = ?", (work.source_url,))
        found = cursor.fetchone()
        if found:
            cursor.execute(
                "UPDATE provenance SET status=?, start_year=?, end_year=?, date_source=? WHERE book_id=?",
                (*values, found[0]),
            )
            cursor.execute("UPDATE books SET date=? WHERE id=?", (work.end, found[0]))
            if work.status == "held":  # a firm date replaces any earlier model estimate
                cursor.execute(
                    "UPDATE provenance SET model_score=NULL, model_label=NULL WHERE book_id=?", (found[0],))
            return False
        cursor.execute(
            "INSERT INTO books (title, author_id, date, origin, genre) VALUES (?, ?, ?, ?, ?)",
            (work.title, _author_id(cursor, work.author), work.end, work.source, work.genre or None),
        )
        book_id = cursor.lastrowid
        cursor.executemany(
            "INSERT INTO chapters (book_id, chapter_number, title, body) VALUES (?, ?, ?, ?)",
            [(book_id, number, title, body) for number, (title, body) in enumerate(work.sections, 1)],
        )
        cursor.execute(
            """INSERT INTO provenance (book_id, source_url, license, language, status, start_year,
            end_year, date_source, kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (book_id, work.source_url, work.license, work.lang, *values, work.kind),
        )
    return True


def load_library() -> None:
    """Copy new works into the library. Works written after the cutoff are never loaded."""
    saved = backup()
    database = _database()
    added = removed = 0
    with corpus.connect() as con:
        # Test texts appear only once `discover` has checked that they do not duplicate other works.
        wanted = "status != 'excluded' AND (kind != 'holdout' OR source_url IN (SELECT url FROM approved))"
        for work in corpus.iterate(con, wanted):
            added += add_work(database, work)
        excluded = [row[0] for row in con.execute("SELECT source_url FROM works WHERE status='excluded'")]
    # A corrected date can move an already loaded work past the cutoff.
    with database.get_db_cursor() as cursor:
        for url in excluded:
            cursor.execute("SELECT book_id FROM provenance WHERE source_url=?", (url,))
            found = cursor.fetchone()
            if found:
                cursor.execute("DELETE FROM books WHERE id=?", (found[0],))
                removed += 1
    print(f"Library: {added} works added, {removed} removed. Backup: {saved}")
