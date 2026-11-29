"""What the web interface reads, plus the few actions it adds.

Books and chapters are still added through the endpoints in data_base.py.
"""
import re
import unicodedata
from collections import Counter, defaultdict
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from library import store

from . import estimator, jobs

router = APIRouter(prefix="/api")

# The wording ml/predict.py stores, and the short names the interface uses.
ESTIMATES = {
    "estimate: written by AD 270": "before",
    "estimate: written after AD 270": "after",
    "estimate: uncertain": "uncertain",
    "estimate: too short to judge": "short",
}
LABELS = {short: label for label, short in ESTIMATES.items()}

TABLES = """FROM books b JOIN authors a ON a.id = b.author_id
            LEFT JOIN provenance p ON p.book_id = b.id"""
STATUS = "COALESCE(p.status, 'manual')"  # books added by hand have no provenance
PENDING = "p.status IN ('unknown', 'possible') AND p.model_label IS NULL"
COLUMNS = f"""b.id, b.title, a.name AS author, b.author_id, b.date, b.origin, b.genre, p.language,
    {STATUS} AS status, p.start_year, p.end_year, p.model_score, p.model_label,
    (SELECT COUNT(*) FROM chapters c WHERE c.book_id = b.id) AS chapters"""
ORDERS = {
    "author": "sortkey(a.name), sortkey(b.title)",
    "title": "sortkey(b.title), sortkey(a.name)",
    "oldest": "b.date IS NULL, b.date, sortkey(a.name), sortkey(b.title)",
    "newest": "b.date IS NULL, b.date DESC, sortkey(a.name), sortkey(b.title)",
    "late": "p.model_score IS NULL, p.model_score DESC, sortkey(a.name)",
    "early": "p.model_score IS NULL, p.model_score, sortkey(a.name)",
    "added": "b.id DESC",
}


def fold(text: str | None) -> str:
    """Text without case or accents, so that 'ομηρος' finds 'Ὅμηρος'."""
    decomposed = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def sort_key(text: str | None) -> str:
    return re.sub(r"^[\W_]+", "", fold(text))  # '[Auctor incertus]' files under A


def century_of(year: int) -> int:
    """Positive for AD, negative for BC: 270 gives 3, -400 gives -4."""
    return -((-year - 1) // 100 + 1) if year < 0 else (max(year, 1) - 1) // 100 + 1


def century_bounds(century: int) -> tuple[int, int]:
    if century < 0:
        return century * 100, (century + 1) * 100 - 1
    return (0 if century == 1 else (century - 1) * 100 + 1), century * 100


@contextmanager
def library():
    database = store._database()  # makes sure every table exists
    with database.get_db_cursor() as cursor:
        cursor.connection.create_function("fold", 1, fold, deterministic=True)
        cursor.connection.create_function("sortkey", 1, sort_key, deterministic=True)
        yield cursor


def _rows(cursor) -> list[dict]:
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _book(row: dict) -> dict:
    row["estimate"] = ESTIMATES.get(row.pop("model_label"))
    return row


@router.get("/books")
def list_books(
    q: str = "",
    language: Literal["greek", "latin"] | None = None,
    status: Literal["held", "possible", "unknown", "manual"] | None = None,
    estimate: Literal["before", "after", "uncertain", "short", "pending"] | None = None,
    century: str | None = Query(None, pattern=r"^(none|-?[1-9]\d?)$"),
    source: str | None = None,
    genre: str | None = None,
    author: int | None = None,
    sort: Literal["author", "title", "oldest", "newest", "late", "early", "added"] = "author",
    page: int = Query(1, ge=1),
    per_page: int = Query(40, ge=1, le=100),
):
    """One page of books. Every word of `q` must appear in the title or the author's name."""
    where, values = [], []
    for term in q.split()[:8]:
        where.append("(instr(fold(b.title), ?) > 0 OR instr(fold(a.name), ?) > 0)")
        values += [fold(term)] * 2
    equals = {"p.language": language, STATUS: status, "p.model_label": LABELS.get(estimate),
              "b.origin": source, "b.genre": genre, "b.author_id": author}
    for column, value in equals.items():
        if value is not None:
            where.append(f"{column} = ?")
            values.append(value)
    if estimate == "pending":
        where.append(PENDING)
    if century == "none":
        where.append("b.date IS NULL")
    elif century:
        where.append("b.date BETWEEN ? AND ?")
        values += century_bounds(int(century))
    clause = "WHERE " + " AND ".join(where) if where else ""
    with library() as cursor:
        total = cursor.execute(f"SELECT COUNT(*) {TABLES} {clause}", values).fetchone()[0]
        pages = max(1, -(-total // per_page))
        page = min(page, pages)
        cursor.execute(f"SELECT {COLUMNS} {TABLES} {clause} ORDER BY {ORDERS[sort]}, b.id LIMIT ? OFFSET ?",
                       [*values, per_page, (page - 1) * per_page])
        books = [_book(row) for row in _rows(cursor)]
    return {"total": total, "page": page, "pages": pages, "books": books}


@router.get("/books/{book_id}")
def get_book(book_id: int):
    with library() as cursor:
        cursor.execute(f"""SELECT {COLUMNS}, p.source_url, p.license, p.date_source, p.kind
                       {TABLES} WHERE b.id = ?""", (book_id,))
        found = _rows(cursor)
        if not found:
            raise HTTPException(status_code=404, detail="No book has that id")
        cursor.execute("""SELECT chapter_number AS number, title, LENGTH(body) AS length FROM chapters
                       WHERE book_id = ? ORDER BY chapter_number""", (book_id,))
        contents = _rows(cursor)
    return _book(found[0]) | {"contents": contents}


@router.get("/books/{book_id}/chapters/{number}")
def get_chapter(book_id: int, number: int):
    with library() as cursor:
        cursor.execute("""SELECT chapter_number AS number, title, body FROM chapters
                       WHERE book_id = ? AND chapter_number = ?""", (book_id, number))
        found = _rows(cursor)
    if not found:
        raise HTTPException(status_code=404, detail="That book has no chapter with this number")
    return found[0]


@router.delete("/books/{book_id}", status_code=204)
def delete_book(book_id: int):
    """Delete a book added by hand, with its chapters. Collected books are protected."""
    with library() as cursor:
        found = cursor.execute(f"SELECT b.author_id, p.book_id {TABLES} WHERE b.id = ?", (book_id,)).fetchone()
        if not found:
            raise HTTPException(status_code=404, detail="No book has that id")
        author_id, collected = found
        if collected is not None:
            raise HTTPException(status_code=409, detail="Only books added by hand can be deleted. "
                                "A collected book would come back at the next fetch.")
        cursor.execute("DELETE FROM books WHERE id = ?", (book_id,))
        cursor.execute("DELETE FROM authors WHERE id = ? AND NOT EXISTS "
                       "(SELECT 1 FROM books WHERE author_id = ?)", (author_id, author_id))


@router.get("/summary")
def summary():
    """Counts for the filters and the overview, each split by language."""
    with library() as cursor:
        cursor.execute(f"""SELECT p.language, {STATUS} AS status, p.model_label, ({PENDING}) AS pending,
                       b.date, b.genre, b.origin, a.id AS author_id, a.name AS author {TABLES}""")
        rows = _rows(cursor)
        chapters = cursor.execute("SELECT COUNT(*) FROM chapters").fetchone()[0]
    groups = {name: defaultdict(Counter) for name in
              ("statuses", "estimates", "centuries", "genres", "sources", "authors")}
    names = {}
    for row in rows:
        language = row["language"] or "other"
        names[row["author_id"]] = row["author"]
        keys = {
            "statuses": row["status"],
            "estimates": "pending" if row["pending"] else ESTIMATES.get(row["model_label"]),
            "centuries": "none" if row["date"] is None else century_of(row["date"]),
            "genres": row["genre"],
            "sources": row["origin"],
            "authors": row["author_id"],
        }
        for group, key in keys.items():
            if key not in (None, ""):
                groups[group][key][language] += 1

    def listed(group: str) -> list[dict]:
        items = [{"value": key, "greek": c["greek"], "latin": c["latin"], "other": c["other"],
                  "total": sum(c.values())} for key, c in groups[group].items()]
        return sorted(items, key=lambda item: (-item["total"], str(item["value"])))

    result = {name: listed(name) for name in groups}
    result["centuries"].sort(key=lambda item: (item["value"] == "none",
                                               0 if item["value"] == "none" else item["value"]))
    for item in result["authors"]:
        item["name"] = names[item["value"]]
    result["totals"] = {"books": len(rows), "authors": len(names), "chapters": chapters}
    return result


class Search(BaseModel):
    max_pages: int = Field(1000, ge=0, le=100_000)


@router.get("/discover")
def search_status():
    return jobs.status()


@router.post("/discover", status_code=202)
def start_search(search: Search):
    """Starts `python -m library discover`. A JSON body is required, so other websites cannot send this."""
    try:
        jobs.start(search.max_pages)
    except jobs.Busy as error:
        raise HTTPException(status_code=409, detail=str(error))
    return jobs.status()


@router.delete("/discover")
def stop_search():
    if not jobs.stop():
        raise HTTPException(status_code=409, detail="No search is running.")
    return jobs.status()


class Passage(BaseModel):
    text: str = Field(max_length=1_000_000)
    language: Literal["auto", "greek", "latin"] = "auto"


def _estimate(text: str, language: str | None) -> dict:
    try:
        result = estimator.estimate(text, language)
    except estimator.TooShort as error:
        raise HTTPException(status_code=422, detail=str(error))
    except estimator.ModelMissing as error:
        raise HTTPException(status_code=503, detail=str(error))
    result["estimate"] = ESTIMATES[result.pop("label")]
    return result


@router.post("/estimate")
def estimate_passage(passage: Passage):
    return _estimate(passage.text, None if passage.language == "auto" else passage.language)


@router.post("/books/{book_id}/estimate")
def estimate_book(book_id: int):
    """Run the model on a whole book without saving anything."""
    with library() as cursor:
        found = cursor.execute(f"SELECT p.language {TABLES} WHERE b.id = ?", (book_id,)).fetchone()
        if not found:
            raise HTTPException(status_code=404, detail="No book has that id")
        cursor.execute("SELECT body FROM chapters WHERE book_id = ? ORDER BY chapter_number", (book_id,))
        text = "\n".join(row[0] for row in cursor.fetchall())
    return _estimate(text, found[0])
