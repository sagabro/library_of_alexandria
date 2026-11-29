"""Dated texts that are not books: documentary papyri and inscriptions. They are extra training data only,
kept in their own database (data/documents.db), and never join the library.

    python -m library documents                 # papyri from papyri.info
    python -m library documents --inscriptions  # also PHI inscriptions (no licence asserted; see README)

Only what survives on the papyrus or stone is kept: modern restorations are dropped, because editors
often restore the formulae they expect for the date they assign. Spelling is the editors' regularised
form, which is how literary editions print Greek too.
"""
import html
import json
import re
import shutil
import sqlite3
import subprocess
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

import httpx
from lxml import etree

from . import config, normalize, sources

MIN_WORDS = 40       # the shortest text that makes a training passage
MIN_PRESERVED = 0.5  # texts mostly restored by modern editors are left out
LOST = " … "         # stands where text is lost or was restored by an editor
PERIODS = {0: "by AD 270", 1: "after AD 270", None: "straddles AD 270"}

_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, recover=True, huge_tree=True)
_XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


@contextmanager
def connect(path: Path | None = None):
    path = path or config.DOCUMENTS_DB
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute(
        """CREATE TABLE IF NOT EXISTS documents(
        id TEXT PRIMARY KEY, lang TEXT, medium TEXT, source TEXT, title TEXT, place TEXT, group_key TEXT,
        start INTEGER, "end" INTEGER, license TEXT, text TEXT)"""
    )
    try:
        yield con
        con.commit()
    finally:
        con.close()


def iterate(con, lang: str):
    yield from con.execute("SELECT * FROM documents WHERE lang=? ORDER BY id", (lang,))


def label(start: int | None, end: int | None, cutoff: int = config.CUTOFF_YEAR) -> int | None:
    """The library's convention: 0 written by the cutoff, 1 after it, None if the date range straddles it.
    A missing bound means that side of the range is open."""
    if end is not None and end <= cutoff:
        return 0
    if start is not None and start > cutoff:
        return 1
    return None


def _save(con, **document) -> None:
    con.execute(
        'INSERT OR REPLACE INTO documents (id, lang, medium, source, title, place, group_key, start, "end", '
        "license, text) VALUES (:id, :lang, :medium, :source, :title, :place, :group_key, :start, :end, "
        ":license, :text)", document)


def _usable(text: str, restored_letters: int) -> str | None:
    """Why a text cannot be used, or None if it can."""
    if len(normalize.words(text, "greek")) < MIN_WORDS:
        return "too short"
    kept = sum(c.isalpha() for c in text)
    if kept < MIN_PRESERVED * (kept + restored_letters):
        return "mostly restored"
    return None


def _report(name: str, tally: Counter) -> None:
    kept = {PERIODS[key]: tally[key] for key in PERIODS if tally[key]}
    left = {key: count for key, count in tally.items() if isinstance(key, str)}
    print(f"{name}: kept {sum(kept.values())} ({', '.join(f'{n} {p}' for p, n in kept.items()) or 'none'}); "
          f"left out {', '.join(f'{n} {why}' for why, n in left.items()) or 'none'}")


# --- Documentary papyri (papyri.info) ------------------------------------------------

def _year(value) -> int | None:
    """'0100-10-19' -> 100, '-0099' -> -99 (BC years are negative)."""
    found = re.match(r"\s*(-?)(\d+)", str(value or ""))
    return int(found[2]) * (-1 if found[1] else 1) if found else None


def parse_hgv(content: bytes) -> dict | None:
    """Date range and place from one HGV record. Alternative dates are merged; an open bound stays None."""
    root = etree.fromstring(content, _PARSER)
    if root is None:
        return None
    starts, ends = [], []
    for date in root.iter("{*}origDate"):
        starts.append(_year(date.get("notBefore") or date.get("when")))
        ends.append(_year(date.get("notAfter") or date.get("when")))
    if not starts or all(value is None for value in starts + ends):
        return None
    place = next((" ".join("".join(p.itertext()).split()) for p in root.iter("{*}origPlace")), "")
    return {"start": None if None in starts else min(starts), "end": None if None in ends else max(ends),
            "place": place}


def _not_ancient(element, restored: list) -> str | None:
    """What stands in the text for parts that are not ancient: restorations, gaps, editorial symbols."""
    tag = etree.QName(element).localname
    if tag == "supplied" and element.get("reason") not in ("omitted", "subaudible"):
        restored.append(sum(c.isalpha() for c in "".join(element.itertext())))
        return LOST
    if tag == "gap":
        return LOST
    if tag in ("g", "space"):
        return " "
    if tag == "surplus":  # letters the scribe wrote by mistake
        return ""
    return None


def parse_ddb(content: bytes) -> dict | None:
    """The Greek text of one DDbDP edition, without modern restorations. None if not Greek."""
    root = etree.fromstring(content, _PARSER)
    if root is None:
        return None
    editions = root.xpath("//*[local-name()='div'][@type='edition']")
    if not editions or any(not edition.get(_XML_LANG, "grc").startswith("grc") for edition in editions):
        return None
    out, restored = [], []
    for edition in editions:
        tail, edition.tail = edition.tail, None
        sources._walk(edition, out, lambda element: _not_ancient(element, restored))
        edition.tail = tail

    def idno(kind):
        found = root.xpath(f"//*[local-name()='idno'][@type='{kind}']/text()")
        return found[0].strip() if found else ""

    licence = root.xpath("//*[local-name()='licence']/@target")
    return {"tm": idno("TM"), "hgv": idno("HGV").split(), "ddb": idno("ddb-hybrid"),
            "text": normalize.clean_text("".join(out)), "restored": sum(restored),
            "license": licence[0] if licence else "CC BY 3.0"}


def _clone_papyri(folder: Path, refresh: bool) -> None:
    """A shallow copy of just the folders needed, so that neither the history nor other data is fetched."""
    def git(*args):
        subprocess.run(["git", *args], check=True)

    if (folder / ".git").exists():
        if refresh:
            git("-C", str(folder), "fetch", "--depth", "1", "origin")
            git("-C", str(folder), "reset", "--hard", "FETCH_HEAD")
        return
    partial = folder.with_name(folder.name + ".part")
    shutil.rmtree(partial, ignore_errors=True)  # a download that was interrupted
    partial.parent.mkdir(parents=True, exist_ok=True)
    print("Papyri: downloading papyri.info texts and metadata (about 1 GB on disk)", flush=True)
    git("clone", "--depth", "1", "--filter=blob:none", "--sparse", config.IDP_REPOSITORY, str(partial))
    git("-C", str(partial), "sparse-checkout", "set", *config.IDP_FOLDERS)
    partial.rename(folder)


def fetch_papyri(refresh: bool = False) -> None:
    """Greek documentary papyri (DDbDP), dated by their HGV records and grouped by publication volume."""
    config.require_free_space(3)
    folder = config.RAW / "idp.data"
    _clone_papyri(folder, refresh)
    records = {path.stem: path for path in (folder / "HGV_meta_EpiDoc").rglob("*.xml")}
    texts = sorted((folder / "DDbDP").rglob("*.xml"))
    print(f"Papyri: reading {len(texts)} texts", flush=True)
    tally, seen = Counter(), set()
    with connect() as con:
        con.execute("DELETE FROM documents WHERE medium='papyrus'")  # a fresh copy of what papyri.info holds
        for count, path in enumerate(texts, 1):
            if count % 10000 == 0:
                print(f"  {count}/{len(texts)}", flush=True)
            document = parse_ddb(path.read_bytes())
            if not document or not document["text"]:
                tally["not Greek or no text"] += 1
                continue
            if document["tm"] in seen:
                tally["another edition of the same papyrus"] += 1
                continue
            problem = _usable(document["text"], document["restored"])
            if problem:
                tally[problem] += 1
                continue
            found = [parse_hgv(records[hgv].read_bytes()) for hgv in document["hgv"] if hgv in records]
            found = [record for record in found if record]
            if not found:
                tally["undated"] += 1
                continue
            start = None if any(r["start"] is None for r in found) else min(r["start"] for r in found)
            end = None if any(r["end"] is None for r in found) else max(r["end"] for r in found)
            seen.add(document["tm"])
            # Papyri published together usually come from one find or archive, so they stay together.
            series, volume = (document["ddb"].split(";") + ["", ""])[:2]
            _save(con, id=f"papyrus:{document['tm'] or document['ddb']}", lang="greek", medium="papyrus",
                  source="papyri.info (DDbDP, HGV)", title=" ".join(document["ddb"].replace(";", " ").split()),
                  place=found[0]["place"], group_key=f"papyri:{series};{volume}" if volume else f"papyri:{series}",
                  start=start, end=end, license=document["license"], text=document["text"])
            tally[label(start, end)] += 1
    _report("Papyri", tally)


# --- Inscriptions (PHI, via Ericu950/Inscriptions_2) -----------------------------------

_RESTORED = re.compile(r"\[(?!\[)[^\[\]]*\]")  # [restored] but not [[erased in antiquity]]


def parse_inscription(edition: str) -> tuple[str, int]:
    """A PHI edition without modern restorations, and how many letters were restored."""
    text = re.sub(r"<[^>]*>", " ", edition)  # PHI's own HTML; Leiden's ⟨ ⟩ arrive escaped, so they survive
    text = html.unescape(text)
    text = re.sub(r"\[\[(.*?)\]\]", r"\1", text)
    restored = sum(sum(c.isalpha() for c in match) for match in _RESTORED.findall(text))
    text = _RESTORED.sub(LOST, text)
    text = re.sub(r"\{[^{}]*\}", "", text)  # letters the engraver cut by mistake
    return normalize.clean_text(text), restored


def fetch_inscriptions() -> None:
    """Dated Greek inscriptions. Only the transcribed edition is read: the dataset's `synthetic` fields
    were generated by a language model."""
    from .crawler import Deduplicator, shingles

    config.require_free_space(3)
    repo, revision, name = config.INSCRIPTIONS
    path = config.RAW / f"inscriptions-{revision[:12]}.jsonl"
    if not path.exists():
        print("Inscriptions: downloading (about 400 MB)", flush=True)
        partial = path.with_suffix(".part")
        partial.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://huggingface.co/datasets/{repo}/resolve/{revision}/{name}"
        with sources._client() as client, client.stream("GET", url) as response:
            response.raise_for_status()
            with open(partial, "wb") as handle:
                for chunk in response.iter_bytes(1 << 20):
                    handle.write(chunk)
        partial.rename(path)
    tally, dedup = Counter(), Deduplicator()
    with connect() as con, open(path, encoding="utf-8") as handle:
        con.execute("DELETE FROM documents WHERE medium='inscription'")
        for line in handle:
            record = json.loads(line)
            start, end = _year(record.get("tpq")), _year(record.get("taq"))
            if start is None and end is None:
                tally["undated"] += 1
                continue
            text, restored = parse_inscription(record.get("edition") or "")
            problem = _usable(text, restored)
            if problem:
                tally[problem] += 1
                continue
            # PHI often holds one stone more than once, as published in different corpora.
            sample = shingles(text, "greek")
            if dedup.is_duplicate(sample):
                tally["another edition of the same stone"] += 1
                continue
            dedup.seen |= sample
            region = record.get("sub_region") or record.get("main_region") or "unknown region"
            place = ", ".join(part for part in (record.get("main_region"), record.get("sub_region")) if part)
            _save(con, id=f"inscription:phi{record['PHI_ID']}", lang="greek", medium="inscription",
                  source="PHI Greek Inscriptions (via Ericu950/Inscriptions_2)", title=f"PHI {record['PHI_ID']}",
                  place=place, group_key=f"inscriptions:{region}", start=start, end=end,
                  license="none asserted (PHI's own terms of use apply)", text=text)
            tally[label(start, end)] += 1
    _report("Inscriptions", tally)


def summary() -> list[tuple]:
    """(medium, period, documents, MB of text) for the report."""
    if not config.DOCUMENTS_DB.exists():
        return []
    with connect() as con:
        rows = con.execute('SELECT medium, start, "end", LENGTH(text) FROM documents').fetchall()
    counts: Counter = Counter()
    sizes: Counter = Counter()
    for medium, start, end, size in rows:
        key = (medium, PERIODS[label(start, end)])
        counts[key] += 1
        sizes[key] += size / 1e6
    return [(*key, counts[key], sizes[key]) for key in sorted(counts)]
