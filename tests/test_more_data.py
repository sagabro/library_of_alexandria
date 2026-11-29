"""The Open Greek Corpus, papyri, inscriptions, and the plus datasets built from them."""
import hashlib
import json
import sqlite3
from collections import Counter

import httpx

from library import config, corpus, documents, sources, store
from library.dates import DateRange
from ml import dataset, evaluate

MODERN = "Αυτό είναι ένα κείμενο στα νέα ελληνικά που δεν πρέπει να μπει στη βιβλιοθήκη " * 20


def greek(seed, letters="αβγδεζηθ"):
    """A few hundred different polytonic words: copies are recognised by sampled word sequences."""
    return " ".join(f"{seed}ῶ{a}{b}{c}" for a in letters for b in letters for c in letters[:4])


def everything():
    with corpus.connect() as con:
        return {w.source_url: w for w in corpus.iterate(con)}


# --- Open Greek Corpus ----------------------------------------------------------------

def test_chapters_follow_the_top_citation_unit(monkeypatch):
    lines = [json.dumps({"locus": "1.1", "text": "α"}), json.dumps({"locus": "1.2", "text": "β"}), "",
             json.dumps({"locus": "2.1", "text": " γ "}), json.dumps({"locus": "3", "text": ""})]
    assert sources.open_greek_sections(lines) == [["section 1", "α\nβ"], ["section 2", "γ"]]
    monkeypatch.setattr(sources, "OPEN_GREEK_SECTIONS", 2)
    many = [json.dumps({"locus": f"{n}.1", "text": f"t{n}"}) for n in range(1, 6)]
    assert [name for name, _ in sources.open_greek_sections(many)] == ["section 1–3", "section 4–5"]


def test_open_greek_adds_new_works_and_keeps_late_ones_for_training_only(monkeypatch):
    class Dater:
        def date(self, author, work):
            early, late = DateRange(10, 20, "test"), DateRange(400, 450, "test")
            return {"0001": DateRange(-700, -650, "test"), "0002": early, "0005": early,
                    "0003": late, "0004": late}.get(author)

    monkeypatch.setattr(sources, "greek_dater", lambda client: Dater())
    with corpus.connect() as con:
        corpus.save(con, corpus.Work("https://x/data/tlg0001/tlg001/a.xml", "greek", "Homerus", "tlg0001", "Ilias",
                                     "", -700, -650, "t", "held", "Perseus", "t", "collection",
                                     [["text", greek("κ")]]))
    texts = {"held.work": greek("ρ"), "early.work": greek("λ"), "late.work": greek("μ"),
             "late-raw.work": greek("σ"), "nameless.fragmenta": greek("ν"), "same.author": greek("ξ"),
             "vernacular.work": greek("τ"), "modern.work": MODERN, "copy.work": greek("κ"), "bad.sum": greek("π")}
    rows = [
        {"slug": "held.work", "tlg": "tlg0001.tlg001"},
        {"slug": "early.work", "tlg": "tlg0002.tlg001", "author": "Early", "correction": "auto-corrected"},
        {"slug": "late.work", "tlg": "tlg0003.tlg001", "author": "Late"},
        {"slug": "late-raw.work", "tlg": "tlg0004.tlg001", "correction": "raw-ocr"},
        {"slug": "nameless.fragmenta", "author": "abron-vel-habron", "author_id": "oga9", "title": ""},
        {"slug": "same.author", "tlg": "tlg0001.tlg002", "author": "homerus", "correction": "raw-ocr"},
        {"slug": "vernacular.work", "source": "byzantine_vernacular"},
        {"slug": "modern.work"},
        {"slug": "copy.work", "tlg": "tlg0005.tlg001"},
        {"slug": "bad.sum", "sha256": "0" * 64},
    ]
    files = {slug: json.dumps({"locus": "1.1", "text": text}).encode() for slug, text in texts.items()}
    columns = ["slug", "tlg", "author", "author_id", "title", "source", "correction", "license", "sha256"]
    defaults = {"tlg": "", "author": "Someone", "author_id": "oga1", "title": "Opera", "source": "ocr",
                "correction": "not-ocr", "license": "PD"}
    lines = ["\t".join(columns)]
    for row in rows:
        row = {**defaults, "sha256": hashlib.sha256(files[row["slug"]]).hexdigest(), **row}
        lines.append("\t".join(row[c] for c in columns))
    requested = []

    def handler(request):
        path = request.url.path
        requested.append(path.rsplit("/", 1)[-1])
        if path.endswith("corpus_catalog.tsv"):
            return httpx.Response(200, text="\n".join(lines) + "\n")
        return httpx.Response(200, content=files[path.rsplit("/", 1)[-1].removesuffix(".jsonl")])

    monkeypatch.setattr(sources, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    sources.fetch_open_greek()
    assert sorted(requested) == sorted(["corpus_catalog.tsv"] + [f"{slug}.jsonl" for slug in (
        "early.work", "late.work", "nameless.fragmenta", "same.author", "modern.work", "copy.work", "bad.sum")])
    new = {w.source_url.rsplit("/", 1)[-1]: w for w in everything().values() if w.kind == "extra"}
    assert {slug: (w.status, w.author, w.author_key, w.source) for slug, w in new.items()} == {
        "early.work.jsonl": ("held", "Early", "tlg0002", "Open Greek Corpus (corrected OCR)"),
        "late.work.jsonl": ("excluded", "Late", "tlg0003", "Open Greek Corpus"),
        "nameless.fragmenta.jsonl": ("unknown", "Abron Vel Habron", "ogc:oga9", "Open Greek Corpus"),
        "same.author.jsonl": ("held", "Homerus", "tlg0001", "Open Greek Corpus (uncorrected OCR)"),
    }
    assert new["nameless.fragmenta.jsonl"].title == "fragmenta"
    with corpus.connect() as con:
        skipped = {url.rsplit("/", 1)[-1]: why for url, why in con.execute("SELECT url, reason FROM skipped")}
    assert skipped == {"modern.work.jsonl": "not ancient Greek", "copy.work.jsonl": "duplicate"}
    assert "bad.sum" in (config.DATA / "fetch_failures.tsv").read_text(encoding="utf-8")
    requested.clear()
    sources.fetch_open_greek()
    assert requested == ["bad.sum.jsonl"]  # nothing else again; the catalogue is kept
    store.load_library()
    with sqlite3.connect("my_library.db") as con:
        loaded = {row[0].rsplit("/", 1)[-1] for row in con.execute("SELECT source_url FROM provenance")}
    assert loaded == {"a.xml", "early.work.jsonl", "nameless.fragmenta.jsonl", "same.author.jsonl"}


# --- Papyri -------------------------------------------------------------------------------

def ddb(tm, hgv, body, ddb_id="p.test;12;34", lang="grc"):
    return f"""<TEI xmlns="http://www.tei-c.org/ns/1.0"><teiHeader><fileDesc><publicationStmt>
<idno type="ddb-hybrid">{ddb_id}</idno><idno type="HGV">{hgv}</idno><idno type="TM">{tm}</idno>
<availability><licence target="http://creativecommons.org/licenses/by/3.0/">CC</licence></availability>
</publicationStmt></fileDesc></teiHeader><text><body><head>Title</head>
<div xml:lang="{lang}" type="edition" xml:space="preserve"><ab>{body}</ab></div></body></text></TEI>""".encode()


def hgv(*dates, place="Oxyrhynchos"):
    stamped = "".join(f"<origDate {date}>d</origDate>" for date in dates)
    return (f'<TEI xmlns="http://www.tei-c.org/ns/1.0"><teiHeader><fileDesc><sourceDesc><msDesc><history>'
            f"<origin><origPlace>{place}</origPlace>{stamped}</origin></history></msDesc></sourceDesc>"
            f"</fileDesc></teiHeader></TEI>").encode()


def test_papyrus_text_keeps_what_survives_in_the_regularised_spelling():
    body = """
<lb n="1"/>ἀντίγραφον κα<supplied reason="lost">ὶ ἄλλα</supplied> ὁμολογίας
<lb n="2"/><choice><reg>Περσίνη</reg><orig>Περσίνηι</orig></choice> ἐ<supplied reason="omitted">ν</supplied> τῷ <gap reason="lost" quantity="2" unit="character"/>
<lb n="3"/>προσ<lb n="4" break="no"/>γράφων <expan>ἔτ<ex>ους</ex></expan><surplus>ι</surplus> <g type="stauros"/> <note>a note</note>
"""
    parsed = documents.parse_ddb(ddb(5, "5a 5b", body))
    assert parsed["text"] == "ἀντίγραφον κα … ὁμολογίας Περσίνη ἐν τῷ … προσγράφων ἔτους"
    assert (parsed["restored"], parsed["tm"], parsed["hgv"], parsed["ddb"]) == (5, "5", ["5a", "5b"], "p.test;12;34")
    assert parsed["license"] == "http://creativecommons.org/licenses/by/3.0/"
    assert documents.parse_ddb(ddb(6, "6", "arma uirumque", lang="la")) is None


def test_papyrus_dates_merge_alternatives_and_keep_open_bounds():
    assert documents.parse_hgv(hgv('notBefore="0250" notAfter="0299"', 'when="-0099-05-01"')) == {
        "start": -99, "end": 299, "place": "Oxyrhynchos"}
    assert documents.parse_hgv(hgv('notAfter="0200"'))["start"] is None
    assert documents.parse_hgv(hgv()) is None
    assert [documents.label(*bounds) for bounds in [(None, 200), (-99, 299), (271, None), (None, None)]] == [
        0, None, 1, None]


def test_papyri_are_stored_as_training_documents_and_never_join_the_library(monkeypatch):
    monkeypatch.setattr(documents, "_clone_papyri", lambda folder, refresh: None)
    folder = config.RAW / "idp.data"
    long, other = greek("κ"), greek("λ")
    texts = {
        "1": ddb(1, "1", long, "p.test;1;1"),
        "2": ddb(2, "2", other, "p.test;;9"),
        "3": ddb(3, "1", "μόνον ὀλίγα"),
        "4": ddb(4, "1", f"κα <supplied reason='lost'>{greek('μ') * 3}</supplied> {greek('ν')}"),
        "5": ddb(1, "1", greek("ξ")),  # another edition of papyrus 1
        "6": ddb(6, "99", greek("ο")),  # no dated record
        "7": ddb(7, "1", "arma uirumque cano", lang="la"),
    }
    for name, content in texts.items():
        (folder / "DDbDP" / "0").mkdir(parents=True, exist_ok=True)
        (folder / "DDbDP" / "0" / f"{name}.xml").write_bytes(content)
    (folder / "HGV_meta_EpiDoc" / "HGV1").mkdir(parents=True)
    (folder / "HGV_meta_EpiDoc" / "HGV1" / "1.xml").write_bytes(hgv('when="0100"'))
    (folder / "HGV_meta_EpiDoc" / "HGV1" / "2.xml").write_bytes(hgv('notBefore="0400" notAfter="0450"',
                                                                    place="Hermopolis"))
    documents.fetch_papyri()
    with documents.connect() as con:
        rows = {row["id"]: dict(row) for row in con.execute("SELECT * FROM documents")}
    assert set(rows) == {"papyrus:1", "papyrus:2"}
    assert (rows["papyrus:1"]["group_key"], rows["papyrus:1"]["start"], rows["papyrus:1"]["text"]) == (
        "papyri:p.test;1", 100, long)
    assert (rows["papyrus:2"]["group_key"], rows["papyrus:2"]["place"], rows["papyrus:2"]["end"]) == (
        "papyri:p.test", "Hermopolis", 450)
    assert documents.summary() == [("papyrus", "after AD 270", 1, len(other) / 1e6),
                                   ("papyrus", "by AD 270", 1, len(long) / 1e6)]
    store.load_library()
    with sqlite3.connect("my_library.db") as con:
        assert con.execute("SELECT COUNT(*) FROM books").fetchone()[0] == 0


# --- Inscriptions ---------------------------------------------------------------------

def test_inscription_text_drops_restorations_and_html_but_keeps_erasures():
    edition = ('[ἐπὶ] Φιλοκράτ[εο]<u>ς</u> Ἀφροδίται &lt;δ&gt; {ι} [[ἐρασμένα]]<td class="id"> col. I.2 '
               "ἀγορανόμοι")
    assert documents.parse_inscription(edition) == (
        "… Φιλοκράτ … ς Ἀφροδίται <δ> ἐρασμένα col. I.2 ἀγορανόμοι", 5)


def test_inscriptions_use_the_edition_never_the_synthetic_text():
    def record(phi, edition, tpq="-400", taq="-301", region="Attica"):
        return json.dumps({"PHI_ID": phi, "edition": edition, "tpq": tpq, "taq": taq, "main_region": "Greece",
                           "sub_region": region, "synthetic": "machine-made " + greek("ω")})

    lines = [record("1", greek("κ")), record("2", greek("κ")), record("3", greek("λ"), "400", "450", "Lycia"),
             record("4", greek("μ"), None, None), record("5", "βραχύ")]
    path = config.RAW / f"inscriptions-{config.INSCRIPTIONS[1][:12]}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    documents.fetch_inscriptions()
    with documents.connect() as con:
        rows = {row["id"]: dict(row) for row in con.execute("SELECT * FROM documents")}
    assert set(rows) == {"inscription:phi1", "inscription:phi3"}
    assert rows["inscription:phi1"]["text"] == greek("κ")
    assert (rows["inscription:phi3"]["group_key"], rows["inscription:phi3"]["start"]) == ("inscriptions:Lycia", 400)
    assert "PHI" in rows["inscription:phi1"]["license"]


# --- Datasets ------------------------------------------------------------------------------

def latin(number, words=600):
    letters = "abcdefghik"
    return " ".join(letters[(i + number) % 10] + letters[(i * 3 + number) % 10] for i in range(words))


def test_greek_works_after_byzantium_are_not_trained_on():
    def late(start):
        return corpus.Work("u", "greek", "a", "a", "t", "", start, start + 10, "t", "excluded", "s", "l",
                           "collection", [])

    assert (dataset.label_of(late(400)), dataset.label_of(late(1500))) == (1, None)


def test_plus_files_add_new_material_without_touching_validation_or_test():
    def work(number, author, status="held", kind="collection", source="test"):
        start, end = (1, 100) if status == "held" else (400, 450)
        return corpus.Work(f"test:{number}", "latin", author, author, f"Work {number}", "prose", start, end, "t",
                           status, source, "t", kind, [["one", latin(number)]])

    with corpus.connect() as con:
        for i in range(20):
            corpus.save(con, work(i, f"early{i}"))
            corpus.save(con, work(100 + i, f"late{i}", "excluded"))
    dataset.build("latin", max_per_class=1000)
    folder = config.DATASETS / "latin"
    before = {name: (folder / f"{name}.jsonl").read_bytes() for name in ("val", "test")}
    val_author = next(a for a, split in json.loads((folder / "splits.json").read_text()).items() if split == "val")
    assert not (folder / "train_plus.jsonl").exists()

    ocr = "Open Greek Corpus (corrected OCR)"
    with corpus.connect() as con:
        corpus.save(con, work(1000, val_author, kind="extra"))
        for i in range(10):
            corpus.save(con, work(2000 + i, f"new-early{i}", kind="extra"))
            corpus.save(con, work(2100 + i, f"new-late{i}", "excluded", "extra"))
            corpus.save(con, work(2200 + i, f"ocr-early{i}", kind="extra", source=ocr))
            corpus.save(con, work(2300 + i, f"ocr-late{i}", "excluded", "extra", ocr))
        corpus.save(con, work(2400, "raw", "excluded", "extra", "Open Greek Corpus (uncorrected OCR)"))
        corpus.save(con, work(2500, "h1", kind="holdout"))
        corpus.save(con, work(2501, "h1", kind="extra"))
    with documents.connect() as con:
        for i in range(20):
            early = i < 10
            documents._save(con, id=f"papyrus:{i}", lang="latin", medium="papyrus", source="papyri.info",
                            title=f"P {i}", place="", group_key=f"papyri:{'early' if early else 'late'}{i}",
                            start=-100 if early else 400, end=-50 if early else None, license="t",
                            text=latin(3000 + i))
    dataset.build("latin", max_per_class=1000)

    assert {name: (folder / f"{name}.jsonl").read_bytes() for name in ("val", "test")} == before
    splits = json.loads((folder / "splits.json").read_text())
    assert (splits["h1"], splits[val_author]) == ("test", "val")
    sets = {name: dataset.read("latin", name) for name in ("train_plus", "plus_val", "plus_test", "val", "test")}
    sides = {name: {r["author"] for r in rows} for name, rows in sets.items()}
    for name in ("plus_val", "plus_test", "val", "test"):
        assert not sides["train_plus"] & sides[name], name
    assert not sides["plus_val"] & sides["plus_test"]
    for name in ("train_plus", "plus_val", "plus_test"):
        counts = Counter((dataset.material(r), r["label"]) for r in sets[name])
        assert all(counts[(kind, 0)] == counts[(kind, 1)] for kind, _ in counts), name
    assert {dataset.material(r) for r in sets["train_plus"]} == {"literature", "literature, OCR", "papyrus"}
    everything_new = sets["train_plus"] + sets["plus_val"] + sets["plus_test"]
    assert not any("uncorrected" in r["source"] for r in everything_new)
    # val and test already hold the standard works, so the plus files never repeat them.
    held_out = sets["plus_val"] + sets["plus_test"]
    assert all(int(r["work"][5:]) >= 1000 for r in held_out if r["work"].startswith("test:"))
    assert all(r["start"] is not None and r["end"] is not None for r in everything_new)  # open dates filled


def test_scores_are_reported_by_material():
    rows = [{"label": 0, "work": "a", "start": 1, "end": 2, "genre": "g"},
            {"label": 1, "work": "b", "start": 400, "end": 450, "genre": "g", "medium": "papyrus", "source": "p"},
            {"label": 1, "work": "c", "start": 400, "end": 450, "genre": "g", "source": "Open Greek Corpus (corrected OCR)"}]
    report = evaluate.evaluate(rows, [0.2, 0.9, 0.3])
    assert {key: value["accuracy"] for key, value in report["material"].items()} == {
        "literature": 1.0, "papyrus": 1.0, "literature, OCR": 0.0}


# --- Moving data between computers -------------------------------------------------------

def test_bundles_carry_datasets_and_models_and_keep_what_they_replace(monkeypatch):
    from library import bundle

    monkeypatch.setattr(config, "ROOT", config.DATA.parent)
    (config.DATASETS / "greek").mkdir(parents=True)
    (config.DATASETS / "greek" / "train.jsonl").write_text('{"text": "λόγος"}\n', encoding="utf-8")
    (config.MODELS / "greek-plus" / "best").mkdir(parents=True)
    (config.MODELS / "greek-plus" / "best" / "model.safetensors").write_bytes(b"weights")
    (config.MODELS / "greek-plus" / "checkpoint.pt").write_bytes(b"half-finished")
    data, models = bundle.make("datasets"), bundle.make("models")
    import zipfile
    assert zipfile.ZipFile(models).namelist() == ["models/greek-plus/best/model.safetensors"]
    (config.DATASETS / "greek" / "train.jsonl").write_text("changed", encoding="utf-8")
    bundle.unpack(data)
    assert (config.DATASETS / "greek" / "train.jsonl").read_text(encoding="utf-8") == '{"text": "λόγος"}\n'
    kept = list((config.ROOT / "bundles").glob("replaced-*/data/datasets/greek/train.jsonl"))
    assert [p.read_text(encoding="utf-8") for p in kept] == ["changed"]
    evil = config.ROOT / "bundles" / "evil.zip"
    with zipfile.ZipFile(evil, "w") as archive:
        archive.writestr("data/datasets/../../outside.txt", "x")
    import pytest
    with pytest.raises(SystemExit):
        bundle.unpack(evil)
    assert not (config.ROOT.parent / "outside.txt").exists()


def test_training_picks_an_available_device_and_mixed_precision_only_on_nvidia():
    import torch
    from ml import train

    where = train.device()
    expected = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    assert where.type == expected
    plain = train.autocast(torch.device("cpu"))
    assert type(plain).__name__ == "nullcontext"
    with train.keep_awake():
        pass
