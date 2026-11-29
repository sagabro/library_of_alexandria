from fastapi.testclient import TestClient


def client():
    import data_base  # imported late: it creates its database in the current directory

    data_base.init_db()
    return TestClient(data_base.app, raise_server_exceptions=False)


def test_adding_books_reuses_the_author():
    api = client()
    book = {"title": "T", "author": "A", "date": 1, "origin": "o", "genre": "g"}
    first = api.post("/books", json=book).json()
    second = api.post("/books", json={**book, "title": "U"}).json()
    assert first["author_id"] == second["author_id"]
    assert [row[1] for row in api.get("/books").json()["books"]] == ["T", "U"]
    assert [row[1] for row in api.get("/books", params={"title": "U"}).json()["books"]] == ["U"]
    assert api.post("/books", json=book).status_code == 409  # the same title by the same author


def test_chapter_mistakes_are_explained():
    api = client()
    api.post("/books", json={"title": "T", "author": "A", "date": 1, "origin": "o", "genre": "g"})
    chapter = {"book_id": 1, "chapter_number": 1, "title": "c", "body": "b"}
    assert api.post("/chapters", json=chapter).status_code == 200
    assert api.post("/chapters", json=chapter).status_code == 409
    assert api.post("/chapters", json={**chapter, "book_id": 99}).status_code == 404
