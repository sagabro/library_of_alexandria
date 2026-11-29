import json
import os
import sqlite3
import sys
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from gui import jobs
from library import config, corpus, crawler, discover, sources, store


def made_up(seed, letters="αβγδεζηθ"):
    """A few hundred different words: copies are recognised by a sample of word sequences, so texts need length."""
    return " ".join(seed + a + b + c for a in letters for b in letters for c in letters[:4])


GREEK, OTHER_GREEK, THIRD_GREEK = made_up("κ"), made_up("λ"), made_up("μ")


def saved(url, text, lang="greek", kind="collection", author="A", start=1, end=100, status="held"):
    return corpus.Work(
        source_url=url, lang=lang, author=author, author_key=author, title=url, genre="", start=start, end=end,
        date_source="test", status=status, source="test", license="test", kind=kind, sections=[["text", text]])


def everything():
    with corpus.connect() as con:
        return {w.source_url: w for w in corpus.iterate(con)}


def mock_client(monkeypatch, pages):
    requests = []

    def handler(request):
        requests.append(str(request.url))
        for ending, content in pages.items():
            if str(request.url).endswith(ending):
                return httpx.Response(200, content=content)
        return httpx.Response(404)

    monkeypatch.setattr(sources, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    return requests


# --- GLAUx -------------------------------------------------------------------

def treebank(text, book=None):
    division = f' div_book="{book}"' if book else ""
    words = "".join(f'<word form="{form}"{division}/>' for form in text.split())
    return f"<treebank><sentence>{words}</sentence></treebank>".encode()


def test_glaux_text_is_readable_and_split_into_books():
    xml = ('<treebank><sentence><word form="ἀρχόμενος" div_book="1"/><word form="," div_book="1"/>'
           '<word form="Φοῖβε" div_book="1"/><word form="(" div_book="1"/><word form="δ’" div_book="1"/>'
           '<word form=")" div_book="1"/><word form="." div_book="1"/>'
           '<word form="unwritten" artificial="elliptic"/></sentence>'
           '<sentence><word form="ἄλλο" div_book="2"/></sentence></treebank>').encode()
    assert sources.parse_glaux_sections(xml) == [["book 1", "ἀρχόμενος, Φοῖβε (δ’)."], ["book 2", "ἄλλο"]]


def test_glaux_adds_new_texts_once_and_checks_the_test_texts(monkeypatch):
    rows = {key: {"AUTHOR_STANDARD": "Writer", "TITLE_STANDARD": f"Work {key[1]}", "GENRE_STANDARD": "Epic",
                  "SOURCE": "somewhere", "SOURCE_LICENSE": "NA"}
            for key in [("0001", "001"), ("0002", "001"), ("0002", "002")]}

    class Dater:
        glaux = rows

        def date(self, author, work):
            from library.dates import DateRange
            return DateRange(10, 20, "GLAUx")

    monkeypatch.setattr(sources, "greek_dater", lambda client: Dater())
    with corpus.connect() as con:
        corpus.save(con, saved("https://x/data/tlg0001/tlg001/a.xml", GREEK))
        corpus.save(con, saved("https://x/xml/0003-001.xml", THIRD_GREEK, kind="holdout"))
        corpus.save(con, saved("https://x/xml/0003-002.xml", GREEK, kind="holdout"))  # a copy
    requests = mock_client(monkeypatch, {"0002-001.xml": treebank(OTHER_GREEK), "0002-002.xml": treebank(GREEK)})
    sources.fetch_glaux_extra()
    new = everything()[f"{config.GLAUX_BASE}/xml/0002-001.xml"]
    assert (new.kind, new.status, new.end, new.title) == ("extra", "held", 20, "Work 001")
    assert new.license == "not stated (see GLAUx metadata)"
    assert len(everything()) == 4  # the copy of a held book was not added
    assert len(requests) == 2  # the book already held was not downloaded
    store.load_library()
    with sqlite3.connect("my_library.db") as con:
        urls = {row[0] for row in con.execute("SELECT source_url FROM provenance")}
    assert "https://x/xml/0003-001.xml" in urls and "https://x/xml/0003-002.xml" not in urls
    requests.clear()
    sources.fetch_glaux_extra()
    assert requests == []


# --- Latin editions ------------------------------------------------------------

def tei(text):
    return (f"<TEI><teiHeader><titleStmt><title>Carmina</title></titleStmt></teiHeader>"
            f"<text><body><p>{text}</p></body></text></TEI>").encode()


def words(seed):
    return made_up(seed, "abcdefgh")


def test_latin_editions_take_dates_from_latinise_and_skip_copies(monkeypatch):
    with corpus.connect() as con:
        corpus.save(con, saved("latinise:1", words("arma"), lang="latin", author="Horatius", start=-44, end=2))
        corpus.save(con, saved("latinise:2", words("late"), lang="latin", author="Hieronymus Stridonensis",
                               start=337, end=430, status="excluded"))
    tree = lambda *paths: json.dumps({"tree": [{"path": p, "type": "blob"} for p in paths]}).encode()
    paths = [f"data/{g}/{w}/{g}.{w}.perseus-lat{n}.xml"
             for g, w, n in [("phi1", "phi001", 1), ("phi1", "phi001", 2), ("phi1", "phi002", 1),
                             ("stoa2", "stoa001", 1), ("stoa3", "stoa001", 1)]]
    group = lambda name: f"<ti:textgroup><ti:groupname>{name}</ti:groupname></ti:textgroup>".encode()
    requests = mock_client(monkeypatch, {
        "canonical-latinLit/git/trees/master?recursive=1": tree(*paths),
        "csel-dev/git/trees/master?recursive=1": tree(),
        "phi1.phi001.perseus-lat2.xml": tei(words("nova")),
        "phi1.phi002.perseus-lat1.xml": tei(words("arma")),  # already held
        "stoa2.stoa001.perseus-lat1.xml": tei(words("sero")),
        "stoa3.stoa001.perseus-lat1.xml": tei(words("ignot")),
        "data/phi1/__cts__.xml": group("Horace"),
        "data/stoa2/__cts__.xml": group("Jerome, Saint"),
        "data/stoa3/__cts__.xml": group("Nemo Notus"),
    })
    sources.fetch_latin_editions()
    new = {w.author: w for w in everything().values() if w.kind == "extra"}
    assert {a: (w.status, w.end) for a, w in new.items()} == {
        "Horace": ("held", 2), "Jerome, Saint": ("excluded", 430), "Nemo Notus": ("unknown", None)}
    assert new["Horace"].author_key == "la:horatius"
    assert not any(url.endswith("lat1.xml") and "phi001" in url for url in requests)  # newest edition only
    requests.clear()
    sources.fetch_latin_editions()
    assert not any(url.endswith(".xml") for url in requests)


def test_anonymous_and_shared_names_date_nobody():
    with corpus.connect() as con:
        corpus.save(con, saved("1", "x", lang="latin", author="[Auctor incertus]"))
        corpus.save(con, saved("2", "x", lang="latin", author="Victor", start=1, end=50))
        corpus.save(con, saved("3", "x", lang="latin", author="Victor", start=900, end=950))
        corpus.save(con, saved("4", "x", lang="latin", author="Catullus", start=-95, end=-45))
        assert [name for name, _ in sources.latin_author_dates(con).values()] == ["Catullus"]


# --- Crawler depth ----------------------------------------------------------------

def crawl(pages, monkeypatch, **options):
    host = "www.thelatinlibrary.com"
    monkeypatch.setattr(config, "CRAWL_SITES", {
        host: {"prefixes": ["/"], "license": "test", "seeds": [f"https://{host}/start.html"]}})
    seen = []

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="")
        seen.append(request.url.path)
        links = "".join(f'<a href="{link}">x</a>' for link in pages.get(request.url.path, []))
        return httpx.Response(200, text=f"<html><body>{links}</body></html>",
                              headers={"content-type": "text/html"})

    crawler.crawl(client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None, **options)
    return seen


def test_a_deeper_crawl_follows_links_left_behind(monkeypatch):
    pages = {"/start.html": ["a.html"], "/a.html": ["b.html"], "/b.html": ["c.html"]}
    assert crawl(pages, monkeypatch, max_depth=1) == ["/start.html", "/a.html"]
    assert crawl(pages, monkeypatch, max_depth=1) == []
    assert crawl(pages, monkeypatch, max_depth=3) == ["/a.html", "/b.html", "/c.html"]


def test_a_queue_from_before_depth_was_recorded_is_upgraded():
    config.CRAWL_DB.parent.mkdir(parents=True)
    old = sqlite3.connect(config.CRAWL_DB)
    old.execute("CREATE TABLE frontier(url TEXT PRIMARY KEY, host TEXT, depth INTEGER, state TEXT NOT NULL)")
    old.executemany("INSERT INTO frontier VALUES (?, 'h', ?, ?)",
                    [("shallow", 2, "kept"), ("deep", 3, "no text kept"), ("gone", 3, "missing"),
                     ("waiting", 3, "queued")])
    old.commit()
    old.close()
    frontier = crawler.Frontier()
    assert [u for (u,) in frontier.con.execute("SELECT url FROM frontier WHERE cut=1")] == ["deep"]
    frontier.deepen(8)
    assert frontier.counts() == {"kept": 1, "missing": 1, "queued": 2}


# --- Estimates for new works only ----------------------------------------------------

def test_scoring_new_works_leaves_earlier_estimates(monkeypatch):
    from ml import predict

    with corpus.connect() as con:
        for number in (1, 2):
            corpus.save(con, saved(f"{number}", "arma uirumque cano " * 30, lang="latin", start=None, end=None,
                                   status="unknown", kind="crawl"))
    store.load_library()
    with sqlite3.connect("my_library.db") as con:
        con.execute("UPDATE provenance SET model_score=0.9, model_label='kept' WHERE source_url='1'")
    (config.MODELS / "latin" / "best").mkdir(parents=True)

    class Fake:
        @staticmethod
        def from_pretrained(folder):
            return Fake()

        def to(self, device):
            return self

    monkeypatch.setattr(predict, "AutoTokenizer", Fake)
    monkeypatch.setattr(predict, "AutoModelForSequenceClassification", Fake)
    monkeypatch.setattr(predict.train, "predict", lambda model, tokenizer, passages: [0.1] * len(passages))
    predict.score_library("latin", only_new=True)
    with sqlite3.connect("my_library.db") as con:
        rows = con.execute("SELECT model_label FROM provenance ORDER BY source_url").fetchall()
    assert rows == [("kept",), ("estimate: written by AD 270",)]


# --- The whole search -------------------------------------------------------------

def test_discover_runs_every_step_and_counts_what_it_found(monkeypatch, capsys):
    def add(url, **more):
        with corpus.connect() as con:
            corpus.save(con, saved(url, "text", **more))

    add("old")
    store.load_library()

    def broken():
        raise httpx.ConnectError("no network")

    monkeypatch.setattr(sources, "fetch_glaux_extra", broken)
    monkeypatch.setattr(sources, "fetch_open_greek", lambda: None)
    monkeypatch.setattr(sources, "fetch_latin_editions", lambda: add("edition", lang="latin"))
    monkeypatch.setattr(crawler, "crawl", lambda pages, depth: add(
        "page", kind="crawl", start=None, end=None, status="unknown"))
    counts = discover.run(max_pages=5)
    assert (counts["books"], counts["greek"], counts["latin"], counts["held"], counts["unknown"],
            counts["no estimate"]) == (2, 1, 1, 1, 1, 1)
    assert discover.running() is None
    log = discover.log_file().read_text(encoding="utf-8")
    assert "did not finish: no network" in log and "Found 2 new books" in log
    assert "No trained greek model" in log and log.strip() in capsys.readouterr().out.strip()


def test_only_one_search_at_a_time():
    config.DATA.mkdir(parents=True)
    discover.lock_file().write_text(str(os.getppid()))  # another process that is certainly alive
    with pytest.raises(SystemExit, match="already running"):
        discover.run()
    assert discover.lock_file().exists()
    discover.lock_file().write_text("999999999")  # a search that has gone
    assert discover.running() is None


def test_the_interface_starts_watches_and_stops_a_search(monkeypatch):
    from gui.app import app

    monkeypatch.setattr(jobs, "command", lambda pages: [sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(config, "ROOT", config.DATA.parent)
    web = TestClient(app, base_url="http://127.0.0.1")
    assert web.get("/api/discover").json() == {"running": False, "log": "", "wikisource": False}
    assert web.delete("/api/discover").status_code == 409
    # Another website can only send a plain form, which must not start anything.
    forged = web.post("/api/discover", content='{"max_pages": 5}', headers={"content-type": "text/plain"})
    assert forged.status_code == 422 and not discover.running()
    assert web.post("/api/discover", json={"max_pages": -1}).status_code == 422
    try:
        assert web.post("/api/discover", json={"max_pages": 5}).json()["running"] is True
        assert web.post("/api/discover", json={}).status_code == 409
        assert web.delete("/api/discover").status_code == 200
        for _ in range(100):
            if not web.get("/api/discover").json()["running"]:
                break
            time.sleep(0.05)
        assert web.get("/api/discover").json()["running"] is False
    finally:
        if jobs._process and jobs._process.poll() is None:
            jobs._process.kill()
