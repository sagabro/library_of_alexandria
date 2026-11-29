import hashlib
import json

import httpx

from library import config, corpus, sources


def latin_doc(title, word, author="uncertain"):
    return [f'<doc id="IT" n="LAT1" author="{author}" date="ca.345-420A.D." century="cent. 4-5 A. D." '
            f'title="{title}" genre="prose">', f"{word}\tN\t{word}", "</doc>"]


def test_latin_documents_with_identical_metadata_are_all_kept(monkeypatch):
    lines = [*latin_doc("Vulgata", "genesis"), *latin_doc("Vulgata", "exodus"), *latin_doc("Other", "arma")]
    content = ("\n".join(lines) + "\n").encode()
    config.RAW.mkdir(parents=True)
    (config.RAW / "latin14.txt").write_bytes(content)
    monkeypatch.setattr(config, "LATINISE_SHA256", hashlib.sha256(content).hexdigest())
    sources.fetch_latin()
    sources.fetch_latin()  # running again must not add copies
    with corpus.connect() as con:
        works = {w.source_url: w for w in corpus.iterate(con)}
    first, second = works["latinise:IT:LAT1:Vulgata"], works["latinise:IT:LAT1:Vulgata#2"]
    assert (len(works), first.text, second.text) == (3, "genesis", "exodus")
    # Anonymous parts of one collection count as one author, so they stay in the same training split.
    assert first.author_key == second.author_key == "latinise:IT:LAT1:Vulgata"


def test_patristic_author_without_a_group_file_is_named_from_the_text(monkeypatch):
    path = "data/pta0002/pta161/pta0002.pta161.pta-grc1.xml"
    tei = ("<TEI><teiHeader><titleStmt><title>Homiliae</title><author>Joannes Chrysostomus</author>"
           "</titleStmt></teiHeader><text><body><p>λόγος ἀγαθός</p></body></text></TEI>").encode()

    def handler(request):
        if request.url.host == "api.github.com":
            return httpx.Response(200, text=json.dumps({"tree": [{"path": path, "type": "blob"}]}))
        if request.url.path.endswith(path):
            return httpx.Response(200, content=tei)
        return httpx.Response(404)

    monkeypatch.setattr(sources, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    sources.fetch_patristic()
    with corpus.connect() as con:
        [work] = list(corpus.iterate(con))
    assert (work.author, work.title, work.status) == ("Joannes Chrysostomus", "Homiliae", "unknown")


def test_failure_log_collects_every_step_and_starts_fresh_each_run():
    log = config.DATA / "fetch_failures.tsv"
    sources.reset_failures()
    sources._report_failures([("a", "first line\nsecond line")])
    sources._report_failures([("b", "other")])
    assert log.read_text(encoding="utf-8") == "a\tfirst line second line\nb\tother\n"
    sources.reset_failures()
    assert not log.exists()
