"""Working store for everything collected (data/corpus.db), separate from your library."""
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import config


@dataclass
class Work:
    source_url: str
    lang: str
    author: str
    author_key: str
    title: str
    genre: str
    start: int | None
    end: int | None
    date_source: str
    status: str
    source: str
    license: str
    kind: str  # collection (trains the models) | extra | crawl | holdout (tests them)
    sections: list = field(default_factory=list)  # [[title, text], ...]

    @property
    def text(self) -> str:
        return "\n".join(body for _, body in self.sections)


@contextmanager
def connect(path: Path | None = None):
    path = path or config.CORPUS_DB
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute(
        """CREATE TABLE IF NOT EXISTS works(
        source_url TEXT PRIMARY KEY, lang TEXT, author TEXT, author_key TEXT, title TEXT, genre TEXT,
        start INTEGER, "end" INTEGER, date_source TEXT, status TEXT, source TEXT, license TEXT,
        kind TEXT, sections TEXT)"""
    )
    # Downloads that added nothing (so they are not repeated), and test texts the library may show.
    con.execute("CREATE TABLE IF NOT EXISTS skipped(url TEXT PRIMARY KEY, reason TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS approved(url TEXT PRIMARY KEY)")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def save(con: sqlite3.Connection, work: Work) -> None:
    row = asdict(work)
    row["sections"] = json.dumps(row["sections"], ensure_ascii=False)
    names = ",".join(f'"{name}"' for name in row)
    marks = ",".join("?" for _ in row)
    con.execute(f"INSERT OR REPLACE INTO works({names}) VALUES ({marks})", list(row.values()))


def known_urls(con: sqlite3.Connection) -> set[str]:
    return {row[0] for row in con.execute("SELECT source_url FROM works")}


def skip(con: sqlite3.Connection, url: str, reason: str) -> None:
    con.execute("INSERT OR REPLACE INTO skipped VALUES (?, ?)", (url, reason))


def skipped(con: sqlite3.Connection) -> set[str]:
    return {row[0] for row in con.execute("SELECT url FROM skipped")}


def iterate(con: sqlite3.Connection, where: str = "1", params: tuple = ()):
    for row in con.execute(f"SELECT * FROM works WHERE {where} ORDER BY source_url", params):
        values = dict(row)
        values["sections"] = json.loads(values["sections"])
        yield Work(**values)


def redate(con: sqlite3.Connection, dater) -> int:
    """Re-apply dates to Greek collection works (after editing data_overrides/dates.csv)."""
    from .dates import status

    changed = 0
    rows = con.execute(
        "SELECT source_url, author_key, start, \"end\" FROM works WHERE lang='greek' AND kind='collection' "
        "AND source_url LIKE '%/data/tlg%'"
    ).fetchall()
    for row in rows:
        author = row["author_key"].removeprefix("tlg")
        work = row["source_url"].rsplit("/", 2)[-2].removeprefix("tlg")
        date = dater.date(author, work)
        new = (date.start, date.end) if date else (None, None)
        if new != (row["start"], row["end"]):
            con.execute(
                'UPDATE works SET start=?, "end"=?, date_source=?, status=? WHERE source_url=?',
                (*new, date.source if date else "", status(date), row["source_url"]),
            )
            changed += 1
    return changed
