import sqlite3
from fastapi import FastAPI, Depends, HTTPException
from pydantic import BaseModel
from contextlib import contextmanager

@contextmanager
def get_db_cursor():
    con = sqlite3.connect("my_library.db", check_same_thread=False)
    con.execute("Pragma foreign_keys = ON")
    cursor = con.cursor()
    try:
        yield cursor
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def init_db():
    with get_db_cursor() as cursor:

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS authors(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL ) """)

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS books (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        author_id INTEGER NOT NULL,
        date INTEGER,
        origin TEXT,
        genre TEXT,
        FOREIGN KEY (author_id) REFERENCES authors(id) ON DELETE CASCADE) """)

        cursor.execute("""CREATE TABLE IF NOT EXISTS chapters(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        book_id INTEGER NOT NULL,
        chapter_number INTEGER NOT NULL,
        title TEXT,
        body TEXT NOT NULL,
        FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE,
        UNIQUE(book_id, chapter_number)
    );""")

        # One row per author name, so a name typed again reuses its author.
        cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS authors_name ON authors(name)")

init_db()
app = FastAPI(title="My Digital Library of Alexandria")

class book_schema(BaseModel):
    title: str
    author: str
    date: int | None = None
    origin: str | None = None
    genre: str | None = None

class author_schema(BaseModel):
    name: str

class chapter_schema(BaseModel):
    book_id: int
    chapter_number: int
    title: str
    body: str

@app.get("/")
def check_connection():
    return {"message": "connected"}

@app.get("/books")
def get_books(title: str = None):
    with get_db_cursor() as cursor:
        if title:
            cursor.execute("SELECT * FROM books WHERE title = ?", (title,))
        else:
            cursor.execute("SELECT * FROM books")
        return {"books": cursor.fetchall()}

@app.post("/books")
def add_book(book:book_schema):
    with get_db_cursor() as cursor:
        cursor.execute("SELECT id FROM authors WHERE name = (?)", (book.author,))
        author = cursor.fetchone()
        if author:
            author_id = author[0]
        else:
            cursor.execute("INSERT INTO authors (name) VALUES (?)", (book.author,))
            author_id = cursor.lastrowid
        cursor.execute("SELECT id FROM books WHERE title = ? AND author_id = ?", (book.title, author_id))
        if cursor.fetchone():
            raise HTTPException(status_code=409, detail="That author already has a book with this title")
        cursor.execute("INSERT INTO books"
        "(title, author_id, date, origin, genre) VALUES (?, ?, ?, ?, ?)",
            (book.title, author_id, book.date, book.origin, book.genre))
        return {"message": "Book added successfully", "author_id": author_id, "book_id": cursor.lastrowid}

@app.post("/chapters")
def add_chapter(chapter:chapter_schema):
    with get_db_cursor() as cursor:
        cursor.execute("SELECT id FROM books WHERE id = ?", (chapter.book_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="No book has that id")
        try:
            cursor.execute("INSERT INTO chapters"
            "(book_id, chapter_number, title, body) VALUES (?, ?, ?, ?)",
        (chapter.book_id, chapter.chapter_number, chapter.title, chapter.body))
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="That book already has a chapter with this number")
        return {"message": "Chapter added successfully"}