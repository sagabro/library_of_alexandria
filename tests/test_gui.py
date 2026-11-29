import pytest
from fastapi.testclient import TestClient

from gui import api, estimator
from library import corpus, store

GREEK = "μῆνιν ἄειδε θεὰ Πηληϊάδεω Ἀχιλῆος οὐλομένην ἣ μυρί’ Ἀχαιοῖς ἄλγε’ ἔθηκε "


def collected(number, author, title, status="held", start=1, end=100, lang="latin", genre="prose"):
    return corpus.Work(
        source_url=f"test:{number}", lang=lang, author=author, author_key=author, title=title, genre=genre,
        start=start, end=end, date_source="test", status=status, source="Test collection", license="test",
        kind="collection", sections=[["one", f"text of {title}"], ["two", "finis"]])


@pytest.fixture
def web():
    from gui.app import app  # imported late: the database is created in the current directory

    with corpus.connect() as con:
        for item in (
            collected(1, "[Auctor incertus]", "Zeta", start=-150, end=-101),
            collected(2, "Ὅμηρος", "Ἰλιάς", start=-800, end=-701, lang="greek", genre="Epic poetry"),
            collected(3, "Seneca", "Epistulae", status="possible", start=201, end=300),
            collected(4, "Seneca", "De ira", status="unknown", start=None, end=None),
        ):
            corpus.save(con, item)
    store.load_library()
    with store._database().get_db_cursor() as cursor:
        cursor.execute("UPDATE provenance SET model_score=0.9, model_label='estimate: written after AD 270' "
                       "WHERE source_url='test:3'")
    return TestClient(app, base_url="http://127.0.0.1")


def titles(web, **query):
    response = web.get("/api/books", params=query)
    assert response.status_code == 200, response.text
    return [book["title"] for book in response.json()["books"]]


def add(web, title="Mine", author="Me", **more):
    return web.post("/books", json={"title": title, "author": author, **more}).json()["book_id"]


def test_search_ignores_case_and_accents_and_needs_every_word(web):
    assert titles(web, q="ομηρος") == ["Ἰλιάς"]
    assert titles(web, q="ΙΛΙΑΣ ομηρ") == ["Ἰλιάς"]
    assert titles(web, q="seneca ira") == ["De ira"]
    assert titles(web, q="seneca zeta") == []
    assert titles(web, q="100% _") == []  # no wildcard characters


def test_filters(web):
    assert titles(web, language="greek") == ["Ἰλιάς"]
    assert titles(web, status="possible") == ["Epistulae"]
    assert titles(web, estimate="after") == ["Epistulae"]
    assert titles(web, estimate="pending") == ["De ira"]
    assert titles(web, century="-2") == ["Zeta"]
    assert titles(web, century="3") == ["Epistulae"]
    assert titles(web, century="none") == ["De ira"]
    assert titles(web, genre="Epic poetry") == ["Ἰλιάς"]
    assert titles(web, source="Test collection", language="latin", sort="title") == ["De ira", "Epistulae", "Zeta"]
    assert web.get("/api/books", params={"century": "0"}).status_code == 422
    assert web.get("/api/books", params={"sort": "id; DROP TABLE books"}).status_code == 422


def test_sorting_and_pages(web):
    assert titles(web) == ["Zeta", "De ira", "Epistulae", "Ἰλιάς"]  # '[Auctor incertus]' files under A
    assert titles(web, sort="oldest") == ["Ἰλιάς", "Zeta", "Epistulae", "De ira"]  # undated last
    assert titles(web, sort="newest") == ["Epistulae", "Zeta", "Ἰλιάς", "De ira"]
    second = web.get("/api/books", params={"per_page": 3, "page": 2}).json()
    assert (second["total"], second["pages"], second["page"], len(second["books"])) == (4, 2, 2, 1)
    assert web.get("/api/books", params={"per_page": 3, "page": 99}).json()["page"] == 2


@pytest.mark.parametrize("year, century", [(-800, -8), (-701, -8), (-101, -2), (-100, -1), (-1, -1), (0, 1),
                                           (1, 1), (100, 1), (101, 2), (270, 3), (300, 3), (301, 4)])
def test_centuries_agree_in_both_directions(year, century):
    assert api.century_of(year) == century
    low, high = api.century_bounds(century)
    assert low <= year <= high


def test_summary(web):
    add(web, date=-45)
    data = web.get("/api/summary").json()
    assert data["totals"] == {"books": 5, "authors": 4, "chapters": 8}
    assert [c["value"] for c in data["centuries"]] == [-8, -2, -1, 3, "none"]
    statuses = {item["value"]: item["total"] for item in data["statuses"]}
    assert statuses == {"held": 2, "possible": 1, "unknown": 1, "manual": 1}
    assert {item["value"]: item["total"] for item in data["estimates"]} == {"after": 1, "pending": 1}
    seneca = next(a for a in data["authors"] if a["name"] == "Seneca")
    assert (seneca["latin"], seneca["greek"], seneca["total"]) == (2, 0, 2)


def test_book_and_chapters(web):
    book_id = web.get("/api/books", params={"q": "epistulae"}).json()["books"][0]["id"]
    book = web.get(f"/api/books/{book_id}").json()
    assert (book["author"], book["status"], book["estimate"], book["chapters"]) == ("Seneca", "possible", "after", 2)
    assert [c["number"] for c in book["contents"]] == [1, 2]
    assert web.get(f"/api/books/{book_id}/chapters/2").json()["body"] == "finis"
    assert web.get(f"/api/books/{book_id}/chapters/3").status_code == 404
    assert web.get("/api/books/999").status_code == 404


def test_adding_a_book_with_only_a_title_and_author(web):
    book_id = add(web, author="Seneca")
    book = web.get(f"/api/books/{book_id}").json()
    assert (book["status"], book["language"], book["date"], book["origin"], book["contents"]) == (
        "manual", None, None, None, [])
    chapter = {"book_id": book_id, "chapter_number": 1, "title": "c", "body": "b"}
    assert web.post("/chapters", json=chapter).status_code == 200


def test_only_hand_added_books_can_be_deleted(web):
    collected_id = web.get("/api/books", params={"q": "epistulae"}).json()["books"][0]["id"]
    assert web.delete(f"/api/books/{collected_id}").status_code == 409
    mine = add(web, author="Only Me")
    shared = add(web, author="Seneca")
    web.post("/chapters", json={"book_id": mine, "chapter_number": 1, "title": "c", "body": "b"})
    assert web.delete(f"/api/books/{mine}").status_code == 204
    assert web.delete(f"/api/books/{shared}").status_code == 204
    assert web.delete(f"/api/books/{mine}").status_code == 404
    totals = web.get("/api/summary").json()["totals"]
    # The chapter went with its book, an author left without books went too, and Seneca stayed.
    assert totals == {"books": 4, "authors": 3, "chapters": 8}


def test_pages_are_served_and_other_sites_are_kept_out(web):
    assert web.get("/", follow_redirects=False).headers["location"] == "/ui/"
    assert "Library of Alexandria" in web.get("/ui/").text
    assert web.get("/ui", follow_redirects=False).headers["location"] == "/ui/"
    for asset in ("style.css", "js/main.js"):
        response = web.get(f"/ui/{asset}")
        assert (response.status_code, response.headers["cache-control"]) == (200, "no-cache")
    assert web.get("/books").status_code == 200  # the original API is still there
    assert web.get("/api/summary", headers={"host": "attacker.example"}).status_code == 400
    # A form on another website cannot send JSON without the browser asking first.
    forged = web.post("/books", content='{"title":"x","author":"y"}', headers={"content-type": "text/plain"})
    assert forged.status_code == 422


def test_stored_estimate_wording_is_understood():
    from ml import predict

    assert {predict.verdict(p) for p in (0.1, 0.5, 0.9)} <= set(api.ESTIMATES)


def test_estimating_a_passage(web, monkeypatch):
    seen = []
    monkeypatch.setattr(estimator, "probabilities", lambda lang, passages: seen.append(lang) or [0.9] * len(passages))
    result = web.post("/api/estimate", json={"text": GREEK * 30}).json()
    assert (result["language"], result["estimate"], result["words"]) == ("greek", "after", 330)
    assert len(result["passages"]) == result["passages_total"] == 2  # the last 20 words are too few
    assert result["warnings"] == [] and seen == ["greek"]
    short = web.post("/api/estimate", json={"text": "arma uirumque cano " * 20, "language": "latin"}).json()
    assert short["language"] == "latin" and len(short["warnings"]) == 2  # short, and few everyday Latin words


def test_estimate_problems_are_explained(web):
    assert web.post("/api/estimate", json={"text": "λόγος"}).status_code == 422
    assert "40 Latin words" in web.post("/api/estimate", json={"text": ""}).json()["detail"]
    missing = web.post("/api/estimate", json={"text": GREEK * 10})
    assert missing.status_code == 503 and "train --lang greek" in missing.json()["detail"]
    assert web.post("/api/books/999/estimate").status_code == 404


def test_estimating_a_book_saves_nothing(web, monkeypatch):
    monkeypatch.setattr(estimator, "probabilities", lambda lang, passages: [0.1] * len(passages))
    book_id = add(web)
    web.post("/chapters", json={"book_id": book_id, "chapter_number": 1, "title": "c", "body": GREEK * 20})
    result = web.post(f"/api/books/{book_id}/estimate").json()
    assert (result["language"], result["estimate"]) == ("greek", "before")
    assert web.get(f"/api/books/{book_id}").json()["model_score"] is None
