import random
import sqlite3

from library import corpus, store
from ml import dataset, evaluate


def work(number, status="held", start=1, end=100, lang="latin", author=None, words=600, kind="collection"):
    letters = "abcdefghik"
    body = " ".join(letters[(i + number) % 10] + letters[(i * 3) % 10] for i in range(words))
    return corpus.Work(
        source_url=f"test:{number}", lang=lang, author=author or f"Author {number}",
        author_key=author or f"a{number}", title=f"Work {number}", genre="prose", start=start, end=end,
        date_source="test", status=status, source="test", license="test", kind=kind,
        sections=[["one", body], ["two", "finis"]])


def count(table):
    with sqlite3.connect("my_library.db") as con:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_loading_adds_once_keeps_existing_rows_and_skips_late_works():
    import data_base

    data_base.init_db()
    with data_base.get_db_cursor() as cursor:
        cursor.execute("INSERT INTO authors (name) VALUES ('Mine')")
        cursor.execute("INSERT INTO books (title, author_id) VALUES ('My book', 1)")
    with corpus.connect() as con:
        corpus.save(con, work(1, author="Same"))
        corpus.save(con, work(2, author="Same", status="possible", start=201, end=300))
        corpus.save(con, work(3, status="excluded", start=400, end=450))
        corpus.save(con, work(4, status="unknown", start=None, end=None))
        corpus.save(con, work(5, kind="holdout"))
    store.load_library()
    store.load_library()
    assert (count("books"), count("authors"), count("chapters"), count("provenance")) == (4, 3, 6, 3)
    with data_base.get_db_cursor() as cursor:
        cursor.execute("SELECT date FROM books ORDER BY id")
        assert [r[0] for r in cursor.fetchall()] == [None, 100, 300, None]
    assert list((store.config.BACKUPS).glob("*.db"))


def test_a_corrected_date_removes_a_work_that_turns_out_late():
    with corpus.connect() as con:
        corpus.save(con, work(1))
    store.load_library()
    with corpus.connect() as con:
        corpus.save(con, work(1, status="excluded", start=500, end=600))
    store.load_library()
    assert (count("books"), count("chapters"), count("provenance")) == (0, 0, 0)


def test_a_firm_date_clears_an_earlier_model_estimate():
    with corpus.connect() as con:
        corpus.save(con, work(1, status="unknown", start=None, end=None))
        corpus.save(con, work(2, status="unknown", start=None, end=None))
    store.load_library()
    with sqlite3.connect("my_library.db") as con:
        con.execute("UPDATE provenance SET model_score=0.9, model_label='estimate'")
    with corpus.connect() as con:
        corpus.save(con, work(1, status="held", start=1, end=100))
    store.load_library()
    with sqlite3.connect("my_library.db") as con:
        rows = con.execute("SELECT status, model_score, model_label FROM provenance ORDER BY source_url")
        assert rows.fetchall() == [("held", None, None), ("unknown", 0.9, "estimate")]


def test_authors_never_cross_splits_and_classes_are_balanced():
    works = [work(i, author=f"early{i % 20}", words=3000) for i in range(40)]
    works += [work(100 + i, status="excluded", start=400, end=500, author=f"late{i % 20}", words=3000)
              for i in range(40)]
    works.append(work(999, status="possible", start=200, end=300))
    works.append(work(998, status="excluded", start=1500, end=1600))  # too late for Latin
    with corpus.connect() as con:
        for item in works:
            corpus.save(con, item)
    dataset.build("latin", max_per_class=100)
    splits = {name: dataset.read("latin", name) for name in dataset.SPLITS}
    authors = {name: {r["author"] for r in rows} for name, rows in splits.items()}
    assert not (authors["train"] & authors["val"] or authors["train"] & authors["test"]
                or authors["val"] & authors["test"])
    for rows in splits.values():
        assert sum(r["label"] for r in rows) * 2 == len(rows) > 0
    assert not {"test:999", "test:998"} & {r["work"] for rows in splits.values() for r in rows}
    assert sum(r["label"] == 0 for r in splits["train"]) <= 100


def test_caps_per_work_and_author():
    works = [work(i, author="prolific", words=20000) for i in range(12)]
    grouped = dataset.collect(works, "latin", random.Random(0))
    assert len(grouped["prolific"]) == dataset.PER_AUTHOR
    assert len(dataset.collect(works[:1], "latin", random.Random(0))["prolific"]) == dataset.PER_WORK


def test_metrics_report_the_boundary():
    rows = [{"label": 0, "work": "a", "start": 220, "end": 250, "genre": "g"},
            {"label": 1, "work": "b", "start": 300, "end": 340, "genre": "g"},
            {"label": 0, "work": "c", "start": -400, "end": -350, "genre": "h"}]
    report = evaluate.evaluate(rows, [0.2, 0.4, 0.1])
    assert report["boundary"]["200-270"]["accuracy"] == 1.0
    assert report["boundary"]["271-400"]["accuracy"] == 0.0
    assert list(report["century"]) == ["4 BC", "3 AD", "4 AD"]
    assert report["works"]["n"] == 3
