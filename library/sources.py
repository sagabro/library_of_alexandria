"""Downloaders and parsers for the trusted collections.

Downloaded files are parsed as data and then discarded; only extracted text is kept.
"""
import csv
import hashlib
import io
import json
import re
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import httpx
from lxml import etree

from . import config, corpus, dates, normalize

SKIP_TAGS = {"teiHeader", "note", "rdg", "del", "figure", "head", "speaker", "fw", "bibl", "front", "back"}
BLOCK_TAGS = {"p", "l", "lg", "div", "sp", "ab", "list", "item", "quote"}


def _client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": config.USER_AGENT}, timeout=120, follow_redirects=True)


def _get(client: httpx.Client, url: str, attempts: int = 4) -> bytes:
    for attempt in range(attempts):
        try:
            response = client.get(url)
            response.raise_for_status()
            return response.content
        except httpx.HTTPError as error:
            permanent = isinstance(error, httpx.HTTPStatusError) and error.response.status_code in (403, 404)
            if permanent or attempt == attempts - 1:
                raise
            time.sleep(2 ** (attempt + 1))


def _cached(client: httpx.Client, url: str, name: str) -> bytes:
    path = config.RAW / name
    if not path.exists():
        content = _get(client, url)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return path.read_bytes()


# --- TEI ----------------------------------------------------------------------

def _local(element) -> str:
    return etree.QName(element).localname if isinstance(element.tag, str) else ""


def _walk(element, out: list[str], skip=None) -> None:
    """`skip(element)` may return text to stand in for an element and everything inside it."""
    tag = _local(element)
    parent = element.getparent()
    in_choice = parent is not None and _local(parent) == "choice"
    replacement = skip(element) if skip and tag else None
    if replacement:
        out.append(replacement)
    skipped = (not tag or tag in SKIP_TAGS or (in_choice and tag in {"sic", "orig", "abbr"})
               or replacement is not None)
    if not skipped:
        if tag == "lb":
            if element.get("break") == "no":
                # Rejoin a word split across lines.
                while out and not out[-1].strip():
                    out.pop()
                if out:
                    out[-1] = out[-1].rstrip().removesuffix("-")
                element.tail = (element.tail or "").lstrip()
            else:
                out.append(" ")
        if element.text:
            # Source line breaks are layout only.
            out.append(re.sub(r"\s+", " ", element.text))
        for child in element:
            _walk(child, out, skip)
        if tag in BLOCK_TAGS:
            out.append("\n")
    if element.tail:
        out.append(re.sub(r"\s+", " ", element.tail))


def _element_text(element) -> str:
    out: list[str] = []
    tail, element.tail = element.tail, None
    _walk(element, out)
    element.tail = tail
    return normalize.clean_text("".join(out))


def parse_tei(content: bytes) -> dict:
    """Return {title, author, license, sections} from a TEI XML file."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True, huge_tree=True)
    root = etree.fromstring(content, parser)
    if root is None:
        raise ValueError("not XML")

    def find(path):
        found = root.xpath(path)
        return " ".join(" ".join(found[0].itertext()).split()) if found else ""

    header = "//*[local-name()='titleStmt']/*[local-name()='{}']"
    licence = root.xpath("//*[local-name()='licence']/@target")
    bodies = root.xpath("//*[local-name()='text']/*[local-name()='body']")
    if not bodies:
        raise ValueError("no TEI body")
    node = bodies[0]
    # Step through wrapper divs (usually a single 'edition' div) to the first real divisions.
    while True:
        divs = [c for c in node if _local(c) == "div"]
        if len(divs) == 1 and any(_local(c) == "div" for c in divs[0]):
            node = divs[0]
        else:
            break
    sections = []
    if len(divs) > 1:
        for number, div in enumerate(divs, 1):
            title = " ".join(filter(None, [div.get("subtype") or div.get("type"), div.get("n")]))
            sections.append([title or f"part {number}", _element_text(div)])
    else:
        sections.append(["text", _element_text(node)])
    return {
        "title": find(header.format("title")),
        "author": find(header.format("author")),
        "license": licence[0] if licence else "CC BY-SA 4.0",
        "sections": [s for s in sections if s[1]],
    }


# --- Greek collections ----------------------------------------------------------

_EDITION = re.compile(r"^data/tlg(\d{4})/tlg(\w+)/tlg\d{4}\.tlg\w+\.[\w-]*?-grc(\d+)\.xml$")


def pick_editions(trees: list[tuple[str, str, str, list[str]]]) -> list[dict]:
    """One edition per work: earlier repository first, then the highest edition number."""
    chosen: dict[tuple[str, str], dict] = {}
    for rank, (repo, branch, label, paths) in enumerate(trees):
        for path in paths:
            match = _EDITION.match(path)
            if not match:
                continue
            key = (match[1], match[2])
            order = (-rank, int(match[3]), path)
            if key not in chosen or order > chosen[key]["order"]:
                url = f"https://raw.githubusercontent.com/{repo}/{branch}/{path}"
                chosen[key] = {"author": key[0], "work": key[1], "url": url, "source": label, "order": order}
    return [chosen[key] for key in sorted(chosen)]


def greek_dater(client: httpx.Client) -> dates.GreekDater:
    _cached(client, f"{config.GLAUX_BASE}/metadata.txt", "glaux_metadata.tsv")
    return dates.GreekDater(
        dates.load_glaux(config.RAW / "glaux_metadata.tsv"),
        dates.wikidata_ranges(dates.fetch_wikidata(config.RAW / "wikidata_tlg.json")),
        dates.load_overrides(config.OVERRIDES),
    )


def _spread(items: list, limit: int | None) -> list:
    """Take `limit` items evenly spaced through the list (a trial run sees many authors)."""
    if not limit or limit >= len(items):
        return items
    return [items[i * len(items) // limit] for i in range(limit)]


def fetch_greek(limit: int | None = None, workers: int = 8) -> None:
    config.require_free_space(4)
    with _client() as client, corpus.connect() as con:
        trees = []
        for repo, branch, label in config.GREEK_REPOS:
            listing = json.loads(_cached(
                client,
                f"https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1",
                f"tree_{repo.replace('/', '_')}.json",
            ))
            if listing.get("truncated"):
                raise SystemExit(f"File listing for {repo} was truncated; cannot continue safely.")
            trees.append((repo, branch, label, [x["path"] for x in listing["tree"] if x["type"] == "blob"]))
        dater = greek_dater(client)
        redated = corpus.redate(con, dater)
        done = corpus.known_urls(con)
        todo = [e for e in _spread(pick_editions(trees), limit) if e["url"] not in done]
        print(f"Greek: {len(todo)} works to download ({redated} existing works re-dated)")

        def download(edition):
            try:
                return edition, parse_tei(_get(client, edition["url"])), None
            except (httpx.HTTPError, ValueError, etree.XMLSyntaxError) as error:
                return edition, None, error

        failures = []
        with ThreadPoolExecutor(workers) as pool:
            for count, (edition, parsed, error) in enumerate(pool.map(download, todo), 1):
                if error or not parsed["sections"]:
                    failures.append((edition["url"], str(error or "empty text")))
                    continue
                key = (edition["author"], edition["work"])
                meta = dater.glaux.get(key, {})
                date = dater.date(*key)
                corpus.save(con, corpus.Work(
                    source_url=edition["url"], lang="greek",
                    author=meta.get("AUTHOR_STANDARD") or parsed["author"] or "Unknown",
                    author_key=f"tlg{edition['author']}",
                    title=meta.get("TITLE_STANDARD") or parsed["title"] or f"TLG {key[0]}.{key[1]}",
                    genre=meta.get("GENRE_STANDARD", ""),
                    start=date.start if date else None, end=date.end if date else None,
                    date_source=date.source if date else "", status=dates.status(date),
                    source=edition["source"], license=parsed["license"], kind="collection",
                    sections=parsed["sections"],
                ))
                if count % 100 == 0:
                    con.commit()
                    print(f"  {count}/{len(todo)}", flush=True)
        _report_failures(failures)


def _failure_log():
    return config.DATA / "fetch_failures.tsv"


def reset_failures() -> None:
    """Start a new failure log; each download step of the run then adds to it."""
    _failure_log().unlink(missing_ok=True)


def _report_failures(failures: list) -> None:
    if failures:
        log = _failure_log()
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as handle:
            handle.writelines(f"{url}\t{' '.join(why.split())}\n" for url, why in failures)
        print(f"  {len(failures)} files failed; see {log}")


# --- Patristic Text Archive ------------------------------------------------------

def parse_creation_date(content: bytes) -> dates.DateRange | None:
    """The composition date recorded in a TEI header. Placeholder-wide ranges count as unknown."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True, huge_tree=True)
    root = etree.fromstring(content, parser)
    found = root.xpath("//*[local-name()='creation']/*[local-name()='date']") if root is not None else []
    if not found:
        return None
    try:
        start = int(found[0].get("notBefore") or found[0].get("when"))
        end = int(found[0].get("notAfter") or found[0].get("when"))
    except (TypeError, ValueError):
        return None
    if start > end or end - start >= 500:
        return None
    return dates.DateRange(start, end, "Patristic Text Archive")


def _group_name(client: httpx.Client, url: str) -> str:
    """The author's name from a group's metadata file; empty if the archive has no such file."""
    try:
        found = re.findall(rb"groupname[^>]*>([^<]+)<", _get(client, url))
    except httpx.HTTPStatusError as error:
        if error.response.status_code != 404:
            raise
        return ""
    return found[0].decode().strip() if found else ""


def fetch_patristic() -> None:
    from .crawler import Deduplicator, shingles

    config.require_free_space(4)
    repo, branch, label = config.PATRISTIC_REPO
    with _client() as client, corpus.connect() as con:
        listing = json.loads(_cached(
            client, f"https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1",
            f"tree_{repo.replace('/', '_')}.json"))
        if listing.get("truncated"):
            raise SystemExit(f"File listing for {repo} was truncated; cannot continue safely.")
        pattern = re.compile(r"^data/(pta\d{4})/(pta\w+)/[\w.]+-grc(\d+)\.xml$")
        chosen = {}
        for item in listing["tree"]:
            match = pattern.match(item["path"])
            if match and match[1] not in config.PATRISTIC_SKIP:
                key = (match[1], match[2])
                chosen[key] = max(chosen.get(key, (0, "")), (int(match[3]), item["path"]))
        base = f"https://raw.githubusercontent.com/{repo}/{branch}/"
        done = corpus.known_urls(con)
        dedup = Deduplicator(corpus.iterate(
            con, "lang='greek' AND kind='collection' AND source != ?", (label,)))
        names, failures, added, duplicates = {}, [], 0, 0
        for (group, number), (_, path) in sorted(chosen.items()):
            url = base + path
            if url in done:
                continue
            try:
                if group not in names:
                    names[group] = _group_name(client, f"{base}data/{group}/__cts__.xml")
                content = _get(client, url)
                parsed = parse_tei(content)
                date = parse_creation_date(content)
            except (httpx.HTTPError, ValueError, etree.XMLSyntaxError) as error:
                failures.append((url, str(error)))
                continue
            sections = parsed["sections"]
            if not sections:
                continue
            if dedup.is_duplicate(shingles("\n".join(s[1] for s in sections), "greek")):
                duplicates += 1
                continue
            corpus.save(con, corpus.Work(
                source_url=url, lang="greek", author=names[group] or parsed["author"] or "Unknown",
                author_key=config.PATRISTIC_AUTHORS.get(group, group), title=parsed["title"] or number,
                genre="", start=date.start if date else None, end=date.end if date else None,
                date_source=date.source if date else "", status=dates.status(date), source=label,
                license=parsed["license"], kind="collection", sections=sections))
            added += 1
        print(f"{label}: {added} works added, {duplicates} already in the collections")
        _report_failures(failures)


# --- GLAUx holdout (different digitisation sources, used for testing only) ----------

def parse_glaux_xml(content: bytes) -> str:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True, huge_tree=True)
    root = etree.fromstring(content, parser)
    if root is None:
        raise ValueError("not XML")
    forms = (word.get("form") for word in root.iter("word") if not word.get("artificial"))
    return normalize.clean_text(" ".join(f for f in forms if f))


def fetch_holdout(limit: int = 60) -> None:
    config.require_free_space(4)
    with _client() as client, corpus.connect() as con:
        dater = greek_dater(client)
        in_repos = {
            (row[0].removeprefix("tlg"), row[1].rsplit("/", 2)[-2].removeprefix("tlg"))
            for row in con.execute(
                "SELECT author_key, source_url FROM works WHERE lang='greek' AND kind='collection' "
                "AND source_url LIKE '%/data/tlg%'")
        }
        if not in_repos:
            raise SystemExit("Run `fetch` for Greek first.")
        candidates = [
            (key, row) for key, row in sorted(dater.glaux.items())
            if key not in in_repos
            and row["SOURCE"] not in ("Perseus", "First1K")
            and 300 <= int(row["TOKENS"] or 0) <= 60000
        ]
        # Every late candidate is kept (there are very few); early ones are spread evenly.
        late = [c for c in candidates if int(c[1]["STARTDATE"]) > config.CUTOFF_YEAR]
        early = [c for c in candidates if int(c[1]["ENDDATE"]) <= config.CUTOFF_YEAR]
        chosen = late + _spread(early, limit)
        print(f"GLAUx holdout: {len(chosen)} works ({len(late)} late)")
        failures = []
        for key, row in chosen:
            url = f"{config.GLAUX_BASE}/xml/{key[0]}-{key[1]}.xml"
            try:
                text = parse_glaux_xml(_get(client, url))
            except (httpx.HTTPError, ValueError) as error:
                failures.append((url, str(error)))
                continue
            date = dates.DateRange(int(row["STARTDATE"]), int(row["ENDDATE"]), "GLAUx")
            corpus.save(con, corpus.Work(
                source_url=url, lang="greek", author=row["AUTHOR_STANDARD"], author_key=f"tlg{key[0]}",
                title=row["TITLE_STANDARD"], genre=row["GENRE_STANDARD"], start=date.start, end=date.end,
                date_source="GLAUx", status=dates.status(date), source=f"GLAUx: {row['SOURCE']}",
                license=row["SOURCE_LICENSE"], kind="holdout", sections=[["text", text]],
            ))
            con.commit()
        _report_failures(failures)


# --- Further texts for `discover` ------------------------------------------------
# Saved with kind 'extra': they join the library but are never used to train or test the models.

_TIGHT = set(",.;:!?··;)]}»”")  # punctuation written against the word before it
_OPENERS = set("([{«“")


def _join_forms(forms) -> str:
    text, glue = "", True
    for form in forms:
        if not glue and not set(form) <= _TIGHT:
            text += " "
        text += form
        glue = form in _OPENERS
    return text


def parse_glaux_sections(content: bytes) -> list:
    """A readable GLAUx text: one line per sentence, one section per book."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True, huge_tree=True)
    root = etree.fromstring(content, parser)
    if root is None:
        raise ValueError("not XML")
    sections: list = []
    for sentence in root.iter("sentence"):
        words = [w for w in sentence.iter("word") if w.get("form") and not w.get("artificial")]
        if not words:
            continue
        label = f"book {words[0].get('div_book')}" if words[0].get("div_book") else "text"
        if not sections or sections[-1][0] != label:
            sections.append([label, []])
        sections[-1][1].append(_join_forms(w.get("form") for w in words))
    return [[label, normalize.clean_text("\n".join(lines))] for label, lines in sections]


def _text_of(sections: list) -> str:
    return "\n".join(body for _, body in sections)


def held_greek_works(con) -> set[tuple[str, str]]:
    """(TLG author, TLG work) for every Greek text already collected under a TLG number."""
    held = set()
    for (url,) in con.execute("SELECT source_url FROM works WHERE lang='greek'"):
        found = re.search(r"/data/tlg(\d{4})/tlg(\w+)/", url) or re.search(r"/xml/(\d{4})-(\w+)\.xml$", url)
        if found:
            held.add((found[1], found[2]))
    return held


def fetch_glaux_extra(workers: int = 4) -> None:
    """Every dated Greek text GLAUx offers that the library does not have yet."""
    from .crawler import Deduplicator, shingles

    config.require_free_space(3)
    with _client() as client, corpus.connect() as con:
        dater = greek_dater(client)
        have = held_greek_works(con)
        if not have:
            raise SystemExit("Run `python -m library fetch --lang greek` first.")
        done = corpus.skipped(con)
        todo = [(key, row, f"{config.GLAUX_BASE}/xml/{key[0]}-{key[1]}.xml")
                for key, row in sorted(dater.glaux.items()) if key not in have]
        todo = [item for item in todo if item[2] not in done]
        waiting = con.execute(
            "SELECT COUNT(*) FROM works WHERE lang='greek' AND kind='holdout' AND source_url NOT IN "
            "(SELECT url FROM approved) AND source_url NOT IN (SELECT url FROM skipped)").fetchone()[0]
        if not todo and not waiting:
            print("GLAUx: nothing new")
            return
        print(f"GLAUx: {len(todo)} texts to download, {waiting} test texts to check", flush=True)
        dedup = Deduplicator(corpus.iterate(con, "lang='greek' AND (kind IN ('collection', 'extra') "
                                                 "OR source_url IN (SELECT url FROM approved))"))
        approved = 0
        for work in list(corpus.iterate(con, "lang='greek' AND kind='holdout'")):
            if work.source_url in done or con.execute(
                    "SELECT 1 FROM approved WHERE url=?", (work.source_url,)).fetchone():
                continue
            sample = shingles(work.text, "greek")
            if dedup.is_duplicate(sample):
                corpus.skip(con, work.source_url, "duplicate")
            else:
                dedup.seen |= sample
                con.execute("INSERT INTO approved VALUES (?)", (work.source_url,))
                approved += 1
        con.commit()

        def download(item):
            try:
                return item, parse_glaux_sections(_get(client, item[2])), None
            except (httpx.HTTPError, ValueError, etree.XMLSyntaxError) as error:
                return item, None, error

        added, duplicates, failures = 0, 0, []
        with ThreadPoolExecutor(workers) as pool:
            for count, ((key, row, url), sections, error) in enumerate(pool.map(download, todo), 1):
                if error or not sections:
                    failures.append((url, str(error or "empty text")))
                    continue
                sample = shingles(_text_of(sections), "greek")
                if dedup.is_duplicate(sample):
                    corpus.skip(con, url, "duplicate")
                    duplicates += 1
                else:
                    dedup.seen |= sample
                    date = dater.date(*key)
                    licence = row["SOURCE_LICENSE"]
                    corpus.save(con, corpus.Work(
                        source_url=url, lang="greek", author=row["AUTHOR_STANDARD"] or "Unknown",
                        author_key=f"tlg{key[0]}", title=row["TITLE_STANDARD"] or f"TLG {key[0]}.{key[1]}",
                        genre=row["GENRE_STANDARD"], start=date.start if date else None,
                        end=date.end if date else None, date_source=date.source if date else "",
                        status=dates.status(date), source=f"GLAUx: {row['SOURCE']}",
                        license="not stated (see GLAUx metadata)" if licence in ("", "NA") else licence,
                        kind="extra", sections=sections))
                    added += 1
                con.commit()
                if count % 25 == 0:
                    print(f"  {count}/{len(todo)}", flush=True)
        print(f"GLAUx: {added + approved} texts added ({approved} of them test texts), "
              f"{duplicates} already in the library")
        _report_failures(failures)


_LATIN_EDITION = re.compile(r"^data/(\w+)/(\w+)/\1\.\2\.[\w-]*?lat(\d+)\.xml$")


def pick_latin_editions(trees: list[tuple[str, str, str, list[str]]]) -> list[dict]:
    """One edition per work: earlier repository first, then the highest edition number."""
    chosen: dict[tuple[str, str], dict] = {}
    for rank, (repo, branch, label, paths) in enumerate(trees):
        for path in paths:
            match = _LATIN_EDITION.match(path)
            if not match:
                continue
            key = (match[1], match[2])
            order = (-rank, int(match[3]), path)
            if key not in chosen or order > chosen[key]["order"]:
                base = f"https://raw.githubusercontent.com/{repo}/{branch}/"
                chosen[key] = {"group": key[0], "work": key[1], "url": base + path, "source": label,
                               "names": f"{base}data/{key[0]}/__cts__.xml", "order": order}
    return [chosen[key] for key in sorted(chosen)]


def _name_key(name: str) -> frozenset:
    plain = "".join(c for c in unicodedata.normalize("NFD", name) if not unicodedata.combining(c))
    return frozenset(word for word in re.findall(r"[a-z]+", plain.lower()) if len(word) > 1)


def latin_author_dates(con) -> dict[frozenset, tuple[str, dates.DateRange]]:
    """Each named LatinISE author's writing period, taken from the dates of their works."""
    anonymous = {"unknown", "anonymous", "anonymus", "incertus", "uncertain", "auctor", "auctores"}
    query = ('SELECT author, MIN(start), MAX("end") FROM works WHERE lang=\'latin\' AND kind=\'collection\' '
             "AND start IS NOT NULL GROUP BY author")
    found = {}
    for author, start, end in con.execute(query):
        key = _name_key(author)
        # A very long span means several people share the name, so it dates nobody.
        if key and not key & anonymous and end - start <= 400:
            found[key] = author, dates.DateRange(start, end, f"LatinISE dates for {author}")
    return found


def fetch_latin_editions(workers: int = 8) -> None:
    """Latin editions that LatinISE does not already cover."""
    from .crawler import Deduplicator, shingles

    config.require_free_space(3)
    with _client() as client, corpus.connect() as con:
        authors = latin_author_dates(con)
        if not authors:
            raise SystemExit("Run `python -m library fetch --lang latin` first.")
        trees = []
        for repo, branch, label in config.LATIN_REPOS:
            listing = json.loads(_cached(
                client, f"https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1",
                f"tree_{repo.replace('/', '_')}.json"))
            if listing.get("truncated"):
                raise SystemExit(f"File listing for {repo} was truncated; cannot continue safely.")
            trees.append((repo, branch, label, [x["path"] for x in listing["tree"] if x["type"] == "blob"]))
        done = corpus.known_urls(con) | corpus.skipped(con)
        todo = [edition for edition in pick_latin_editions(trees) if edition["url"] not in done]
        if not todo:
            print("Latin editions: nothing new")
            return
        print(f"Latin editions: {len(todo)} to download", flush=True)
        dedup = Deduplicator(corpus.iterate(con, "lang='latin' AND kind != 'crawl'"))

        def download(edition):
            try:
                return edition, parse_tei(_get(client, edition["url"])), None
            except (httpx.HTTPError, ValueError, etree.XMLSyntaxError) as error:
                return edition, None, error

        names: dict[str, str] = {}
        added, duplicates, failures = 0, 0, []
        with ThreadPoolExecutor(workers) as pool:
            for count, (edition, parsed, error) in enumerate(pool.map(download, todo), 1):
                if count % 50 == 0:
                    con.commit()
                    print(f"  {count}/{len(todo)}", flush=True)
                if error or not parsed["sections"]:
                    failures.append((edition["url"], str(error or "empty text")))
                    continue
                sample = shingles(_text_of(parsed["sections"]), "latin")
                if dedup.is_duplicate(sample):
                    corpus.skip(con, edition["url"], "duplicate")
                    duplicates += 1
                    continue
                group = edition["group"]
                if group not in names:
                    try:
                        names[group] = " ".join(_group_name(client, edition["names"]).split())
                    except httpx.HTTPError as problem:
                        failures.append((edition["url"], str(problem)))
                        continue
                author = names[group] or parsed["author"] or "Unknown"
                known = authors.get(_name_key(config.LATIN_NAMES.get(author, author)))
                date = known[1] if known else None
                dedup.seen |= sample
                corpus.save(con, corpus.Work(
                    source_url=edition["url"], lang="latin", author=author,
                    author_key="la:" + known[0].lower() if known else group,
                    title=parsed["title"] or f"{group} {edition['work']}", genre="",
                    start=date.start if date else None, end=date.end if date else None,
                    date_source=date.source if date else "", status=dates.status(date),
                    source=edition["source"], license=parsed["license"], kind="extra",
                    sections=parsed["sections"]))
                added += 1
        print(f"Latin editions: {added} works kept, {duplicates} already in the library "
              "(works dated after AD 270 are kept out of the library)")
        _report_failures(failures)


# --- Open Greek Corpus ---------------------------------------------------------------
# Works dated after AD 270 are saved too: they never join the library, but they are what the Greek model
# most lacks for training.

OPEN_GREEK_SECTIONS = 300  # more citation units than this are grouped into fewer, longer chapters
_OPEN_GREEK_LABELS = {"not-ocr": "Open Greek Corpus", "raw-ocr": "Open Greek Corpus (uncorrected OCR)"}


def open_greek_sections(lines) -> list:
    """Chapters from the rows of one work: one per top-level citation unit (a book, a fragment number)."""
    units: list = []
    for line in lines:
        row = json.loads(line) if line.strip() else {}
        text = normalize.clean_text(row.get("text") or "")
        if not text:
            continue
        top = str(row.get("locus") or "").split(".")[0] or "text"
        if units and units[-1][0] == top:
            units[-1][1].append(text)
        else:
            units.append([top, [text]])
    step = max(1, -(-len(units) // OPEN_GREEK_SECTIONS))
    sections = []
    for i in range(0, len(units), step):
        group = units[i:i + step]
        name = group[0][0] if len(group) == 1 else f"{group[0][0]}–{group[-1][0]}"
        sections.append([f"section {name}", "\n".join(text for _, texts in group for text in texts)])
    return sections


def _ancient_greek(text: str) -> bool:
    """Polytonic Greek that is not modern Greek. A few lines are too few to judge, so they pass."""
    sample = text[:200_000]
    if normalize.detect_language(sample, min_words=40) == "greek":
        return True
    letters = [c for c in sample if c.isalpha()]
    greek = sum("Ͱ" <= c <= "Ͽ" or "ἀ" <= c <= "῿" for c in letters)
    return greek > 0.6 * len(letters) and len(normalize.words(sample, "greek")) < 40


def _display_name(name: str) -> str:
    """The catalogue gives some authors only as a web address slug ('abron-vel-habron-batiensis')."""
    if re.fullmatch(r"[a-z0-9-]+", name or ""):
        return " ".join(part.capitalize() for part in name.split("-"))
    return name or "Unknown"


def fetch_open_greek(workers: int = 8) -> None:
    """Works in the Open Greek Corpus that the library lacks, dated through their TLG numbers."""
    from .crawler import Deduplicator, shingles

    config.require_free_space(3)
    repo, release = config.OPEN_GREEK
    base = f"https://raw.githubusercontent.com/{repo}/{release}/data/"
    with _client() as client, corpus.connect() as con:
        held = held_greek_works(con)
        if not held:
            raise SystemExit("Run `python -m library fetch --lang greek` first.")
        listing = _cached(client, base + "corpus_catalog.tsv", f"open_greek_catalog_{release}.tsv")
        catalogue = list(csv.DictReader(io.StringIO(listing.decode("utf-8")), delimiter="\t"))
        dater = greek_dater(client)
        done = corpus.known_urls(con) | corpus.skipped(con)
        todo = []
        for row in catalogue:
            url = f"{base}corpus/{row['slug']}.jsonl"
            tlg = re.fullmatch(r"tlg(\d{4})\.tlg(\w+)", row.get("tlg") or "")
            if url in done or row["source"] in config.OPEN_GREEK_SKIP or (tlg and (tlg[1], tlg[2]) in held):
                continue
            date = dater.date(tlg[1], tlg[2]) if tlg else None
            if row["correction"] == "raw-ocr" and dates.status(date) == "excluded":
                continue  # neither a book for the library nor clean enough to train on
            todo.append((row, url, tlg, date))
        if not todo:
            print("Open Greek Corpus: nothing new")
            return
        print(f"Open Greek Corpus: {len(todo)} works to download", flush=True)
        # Works by authors already in the library keep the name the library uses for them.
        names = dict(con.execute(
            "SELECT author_key, author FROM works WHERE lang='greek' AND author_key LIKE 'tlg%' GROUP BY author_key"))
        dedup = Deduplicator(corpus.iterate(con, "lang='greek' AND kind != 'crawl'"))

        def download(item):
            row, url = item[0], item[1]
            try:
                content = _get(client, url)
                if row.get("sha256") and hashlib.sha256(content).hexdigest() != row["sha256"]:
                    raise ValueError("the file does not match the checksum in the catalogue")
                return item, open_greek_sections(content.decode("utf-8").splitlines()), None
            except (httpx.HTTPError, ValueError) as error:
                return item, None, error

        tally, failures = Counter(), []
        with ThreadPoolExecutor(workers) as pool:
            for count, ((row, url, tlg, date), sections, error) in enumerate(pool.map(download, todo), 1):
                if count % 100 == 0:
                    con.commit()
                    print(f"  {count}/{len(todo)}", flush=True)
                if error or not sections:
                    failures.append((url, str(error or "empty text")))
                    continue
                text = _text_of(sections)
                if not _ancient_greek(text):
                    corpus.skip(con, url, "not ancient Greek")
                    tally["not ancient Greek"] += 1
                    continue
                sample = shingles(text, "greek")
                if dedup.is_duplicate(sample):
                    corpus.skip(con, url, "duplicate")
                    tally["already held"] += 1
                    continue
                dedup.seen |= sample
                key = f"tlg{tlg[1]}" if tlg else f"ogc:{row['author_id']}"
                status = dates.status(date)
                corpus.save(con, corpus.Work(
                    source_url=url, lang="greek", author=names.get(key) or _display_name(row["author"]),
                    author_key=key, title=row["title"] or row["slug"].split(".", 1)[-1].replace("-", " "),
                    genre="", start=date.start if date else None, end=date.end if date else None,
                    date_source=date.source if date else "", status=status,
                    source=_OPEN_GREEK_LABELS.get(row["correction"], "Open Greek Corpus (corrected OCR)"),
                    license=row["license"], kind="extra", sections=sections))
                tally[status] += 1
        print(f"Open Greek Corpus: {tally['held']} works dated by AD 270, {tally['possible']} straddling it and "
              f"{tally['unknown']} undated (these join the library); {tally['excluded']} later works kept for "
              f"training only; {tally['already held']} already held; {tally['not ancient Greek']} not ancient Greek")
        _report_failures(failures)


# --- LatinISE -------------------------------------------------------------------

_ATTRIBUTE = re.compile(r'(\w+)="([^"]*)"')


def parse_latinise(lines):
    """Yield (attributes, sections) for each <doc> of the LatinISE vertical file."""
    meta, sections, pieces, glue, label = None, [], [], False, "text"

    def flush():
        text = normalize.clean_text("".join(pieces))
        if text:
            sections.append([label, text])
        pieces.clear()

    for line in lines:
        line = line.rstrip("\n")
        if line.startswith("<") and line.endswith(">"):
            if line.startswith("<doc "):
                meta, sections, label, glue = dict(_ATTRIBUTE.findall(line)), [], "text", False
                pieces.clear()
            elif line.startswith("</doc"):
                if meta is not None:
                    flush()
                    yield meta, sections
                meta = None
            elif line.startswith(("<book", "<section ")) or line == "<section>":
                flush()
                attributes = dict(_ATTRIBUTE.findall(line))
                name = line[1:].split()[0].rstrip(">")
                label = f"{name} {attributes.get('title') or attributes.get('n') or len(sections) + 1}"
            elif line == "<g/>":
                glue = True
            elif line in ("</line>", "</p>"):
                pieces.append("\n")
        elif meta is not None and line:
            token = line.split("\t")[0]
            if pieces and not glue and not pieces[-1].endswith("\n"):
                pieces.append(" ")
            pieces.append(token)
            glue = False


def fetch_latin(limit: int | None = None) -> None:
    config.require_free_space(4)
    path = config.RAW / "latin14.txt"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".part")
        print("Latin: downloading LatinISE (227 MB)")
        with _client() as client, client.stream("GET", config.LATINISE_URL) as response:
            response.raise_for_status()
            with open(partial, "wb") as handle:
                for chunk in response.iter_bytes(1 << 20):
                    handle.write(chunk)
        partial.rename(path)
    with open(path, "rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    if digest != config.LATINISE_SHA256:
        raise SystemExit(f"{path} does not match the expected checksum; delete it and re-run.")

    with open(path, encoding="utf-8") as handle, corpus.connect() as con:
        count, seen = 0, Counter()
        for meta, sections in parse_latinise(handle):
            if not sections or meta.get("translation"):
                continue
            # Some documents share all of these (each part of the Vulgate does), so repeats are numbered.
            key = f"latinise:{meta.get('id')}:{meta.get('n')}:{meta.get('title')}"
            seen[key] += 1
            url = key if seen[key] == 1 else f"{key}#{seen[key]}"
            date = dates.parse_latinise_date(meta.get("date", ""), meta.get("century", ""))
            author = meta.get("author", "").strip() or "Unknown"
            anonymous = author.lower() in ("unknown", "uncertain", "anonymus", "anonymous", "incertus")
            corpus.save(con, corpus.Work(
                source_url=url, lang="latin", author=author,
                author_key=key if anonymous else "la:" + author.lower(),
                title=meta.get("title") or "Untitled", genre=meta.get("genre", ""),
                start=date.start if date else None, end=date.end if date else None,
                date_source=date.source if date else "", status=dates.status(date),
                source="LatinISE v6", license="CC BY-SA 4.0", kind="collection", sections=sections,
            ))
            count += 1
            if limit and count >= limit:
                break
        print(f"Latin: {count} works")
