"""A small, polite, resumable crawler limited to the sites in config.CRAWL_SITES."""
import hashlib
import sqlite3
import time
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from . import config, corpus, normalize

MIN_DELAY = 1.0  # seconds between requests to one host
MAX_BYTES = 3_000_000
SHINGLE = 8
SAMPLE = 16  # keep one word sequence in sixteen
DUPLICATE_SHARE = 0.4
RETRY = "failed, will retry"

# Wiki pages that are about the wiki rather than literature.
SKIP_NAMESPACES = (
    "special", "specialis", "ειδικό", "user", "usor", "χρήστης", "talk", "disputatio", "συζήτηση",
    "file", "fasciculus", "αρχείο", "template", "formula", "πρότυπο", "help", "auxilium", "βοήθεια",
    "wikisource", "vicifons", "βικιθήκη", "mediawiki", "module", "modulus", "portal", "index",
)


def canonical(url: str, base: str = "") -> str | None:
    """Absolute, fragment-free URL if it is in scope; otherwise None."""
    try:
        parts = urlsplit(urljoin(base, url))
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:  # a malformed link on a page must not end the crawl
        return None
    if host == "thelatinlibrary.com":
        host = "www.thelatinlibrary.com"
    site = config.CRAWL_SITES.get(host)
    if parts.scheme not in ("http", "https") or not site or parts.query or port not in (None, 80, 443):
        return None
    path = unquote(parts.path) or "/"
    if not any(path.startswith(prefix) for prefix in site["prefixes"]):
        return None
    if path.startswith("/wiki/"):
        title = path[len("/wiki/"):]
        namespace = title.split(":", 1)[0].lower().replace("_", " ") if ":" in title else ""
        if namespace and (namespace.startswith(SKIP_NAMESPACES) or "talk" in namespace):
            return None
        if title.startswith(("Κύρια_Σελίδα", "Pagina_prima")):  # the wiki's own front pages
            return None
    elif "." in path.rsplit("/", 1)[-1] and not path.lower().endswith((".html", ".shtml", ".htm")):
        return None
    return urlunsplit(("https", host, quote(path, safe="/:_(),.'-!~*"), "", ""))


def _headers(host: str) -> dict:
    wikimedia = config.CRAWL_SITES.get(host, {}).get("wikimedia")
    return {"User-Agent": config.wikimedia_user_agent() if wikimedia else config.USER_AGENT}


class Robots:
    def __init__(self, client: httpx.Client):
        self.client, self.parsers = client, {}
        self.problems: dict[str, str] = {}  # hosts whose rules could not be read

    def _parser(self, host: str) -> RobotFileParser:
        if host not in self.parsers:
            parser = RobotFileParser()
            try:
                response = self.client.get(f"https://{host}/robots.txt", follow_redirects=True,
                                           headers=_headers(host))
                if response.status_code == 200:
                    parser.parse(response.text.splitlines())
                elif response.status_code in (404, 410):
                    parser.allow_all = True
                else:  # refused or broken: stay away
                    parser.disallow_all = True
                    self.problems[host] = f"HTTP {response.status_code}"
            except httpx.HTTPError as error:
                parser.disallow_all = True
                self.problems[host] = type(error).__name__
            parser.modified()
            self.parsers[host] = parser
        return self.parsers[host]

    def allowed(self, url: str) -> bool:
        return self._parser(urlsplit(url).hostname).can_fetch(config.USER_AGENT, url)

    def delay(self, host: str) -> float:
        return max(MIN_DELAY, float(self._parser(host).crawl_delay(config.USER_AGENT) or 0))


def extract(html: str | bytes, url: str) -> tuple[str, str, list[str]]:
    """Return (title, main text, outgoing links)."""
    soup = BeautifulSoup(html, "lxml")
    links = [a["href"] for a in soup.find_all("a", href=True)]
    heading = soup.find(id="firstHeading") or soup.title or soup.find("h1")
    title = " ".join(heading.get_text(" ", strip=True).split()) if heading else url
    body = soup.select_one("#mw-content-text .mw-parser-output") or soup.body or soup
    for junk in body.select(
        "script, style, nav, header, footer, form, .noprint, .mw-editsection, sup.reference, "
        ".reference, .references, .navbox, .metadata, .ws-noexport, #toc, .toc, .footer, "
        "table.pagehead, .pagehead, .catlinks"
    ):
        junk.decompose()
    for line_break in body.find_all(["br", "p", "div", "tr", "li"]):
        line_break.insert_after("\n")
    return title, normalize.clean_text(body.get_text()), links


def shingles(text: str, lang: str) -> set[bytes]:
    """A stable sample of the text's overlapping eight-word sequences."""
    found = normalize.bare_words(text, lang)
    sample = set()
    for i in range(len(found) - SHINGLE + 1):
        digest = hashlib.blake2b(" ".join(found[i:i + SHINGLE]).encode(), digest_size=8).digest()
        if digest[0] % SAMPLE == 0:
            sample.add(digest)
    return sample


class Deduplicator:
    def __init__(self, works=()):
        self.seen: set[bytes] = set()
        for work in works:
            self.seen |= shingles(work.text, work.lang)

    def is_duplicate(self, sample: set[bytes]) -> bool:
        return bool(sample) and len(sample & self.seen) / len(sample) >= DUPLICATE_SHARE


class Frontier:
    def __init__(self, path=None):
        path = path or config.CRAWL_DB
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path)
        self.con.execute(
            "CREATE TABLE IF NOT EXISTS frontier(url TEXT PRIMARY KEY, host TEXT, depth INTEGER, "
            "state TEXT NOT NULL DEFAULT 'queued', cut INTEGER NOT NULL DEFAULT 0)"
        )
        # `cut` marks pages whose links were left unfollowed because of the depth limit.
        if "cut" not in {row[1] for row in self.con.execute("PRAGMA table_info(frontier)")}:
            self.con.execute("ALTER TABLE frontier ADD COLUMN cut INTEGER NOT NULL DEFAULT 0")
            # Crawls made before this was recorded stopped at depth 3.
            self.con.execute("UPDATE frontier SET cut=1 WHERE depth >= 3 AND "
                             "state IN ('kept', 'duplicate', 'no text kept', 'redirect')")
            self.con.commit()

    def add(self, url: str, depth: int) -> None:
        self.con.execute(
            "INSERT OR IGNORE INTO frontier(url, host, depth) VALUES (?, ?, ?)",
            (url, urlsplit(url).hostname, depth),
        )

    def next_for(self, host: str):
        return self.con.execute(
            "SELECT url, depth FROM frontier WHERE host=? AND state='queued' ORDER BY depth, rowid LIMIT 1",
            (host,),
        ).fetchone()

    def mark(self, url: str, state: str) -> None:
        self.con.execute("UPDATE frontier SET state=? WHERE url=?", (state, url))
        self.con.commit()

    def cut(self, url: str) -> None:
        self.con.execute("UPDATE frontier SET cut=1 WHERE url=?", (url,))

    def deepen(self, max_depth: int) -> None:
        """Visit again the pages whose links a deeper crawl may now follow."""
        self.con.execute("UPDATE frontier SET state='queued', cut=0 WHERE cut=1 AND depth < ?", (max_depth,))
        self.con.commit()

    def counts(self) -> dict:
        return dict(self.con.execute("SELECT state, COUNT(*) FROM frontier GROUP BY state"))


def crawl(max_pages: int = 200, max_depth: int = 3, client: httpx.Client | None = None,
          frontier: Frontier | None = None, sleep=time.sleep, clock=time.monotonic) -> dict:
    """Visit up to `max_pages` pages, taking turns between sites. Returns a tally of outcomes."""
    config.require_free_space(2)
    client = client or httpx.Client(headers={"User-Agent": config.USER_AGENT}, timeout=30)
    frontier = frontier or Frontier()
    robots = Robots(client)
    for host, site in config.CRAWL_SITES.items():
        for seed in site["seeds"]:
            frontier.add(canonical(seed), 0)
    # Retry earlier failures, and ask robots.txt again about blocked pages in case its rules changed.
    frontier.con.execute(
        "UPDATE frontier SET state='queued' WHERE state IN (?, 'blocked by robots.txt')", (RETRY,))
    frontier.con.commit()
    frontier.deepen(max_depth)

    tally: dict[str, int] = {}
    last_visit: dict[str, float] = {}
    stopped: set[str] = set()
    if not config.contact():
        stopped = {host for host, site in config.CRAWL_SITES.items() if site.get("wikimedia")}
        if stopped:
            print(f"Crawler: skipping {', '.join(sorted(stopped))}. To include them, set "
                  f"{config.CONTACT_VARIABLE} to contact details you are happy to send to Wikimedia.")
    errors: dict[str, int] = {}
    visited = 0
    with corpus.connect() as con:
        print("Crawler: indexing the collections for duplicate detection")
        dedup = Deduplicator(corpus.iterate(con))
        while visited < max_pages:
            progressed = False
            for host, site in config.CRAWL_SITES.items():
                if host in stopped or visited >= max_pages:
                    continue
                item = frontier.next_for(host)
                if not item:
                    continue
                progressed = True
                url, depth = item
                if not robots.allowed(url):
                    if host in robots.problems:
                        # Not a ruling about this page: leave the queue alone and try another run.
                        print(f"  stopping {host}: could not read robots.txt ({robots.problems[host]})")
                        stopped.add(host)
                    else:
                        frontier.mark(url, "blocked by robots.txt")
                    continue
                wait = last_visit.get(host, float("-inf")) + robots.delay(host) - clock()
                if wait > 0:
                    sleep(wait)
                outcome, links, retry_later = _visit(client, url, site, con, dedup)
                last_visit[host] = clock()
                visited += 1
                if outcome == "refused":
                    print(f"  stopping {host}: the site refused the request")
                    stopped.add(host)
                    continue  # stays queued for a later run
                if retry_later:
                    # Set this page aside until the next run; give up on the site after three in a row.
                    frontier.mark(url, RETRY)
                    errors[host] = errors.get(host, 0) + 1
                    if errors[host] >= 3:
                        print(f"  stopping {host}: {outcome} three times in a row")
                        stopped.add(host)
                    else:
                        sleep(10)
                    continue
                errors[host] = 0
                frontier.mark(url, outcome)
                tally[outcome] = tally.get(outcome, 0) + 1
                # A redirect is the same page under another address, so it costs no depth.
                next_depth = depth if outcome == "redirect" else depth + 1
                if next_depth <= max_depth:
                    for link in links:
                        target = canonical(link, url)
                        if target:
                            frontier.add(target, next_depth)
                elif links:
                    frontier.cut(url)
                frontier.con.commit()
                con.commit()
                if visited % 25 == 0:
                    print(f"  {visited} pages: {tally}", flush=True)
            if not progressed:
                break
    print(f"Crawler: visited {visited} pages. This run: {tally}. Queue overall: {frontier.counts()}")
    return tally


def _visit(client, url, site, con, dedup) -> tuple[str, list[str], bool]:
    """Fetch one page. Returns (outcome, links, retry_later)."""
    try:
        headers = _headers(urlsplit(url).hostname)
        with client.stream("GET", url, follow_redirects=False, headers=headers) as response:
            if response.status_code in (401, 403, 429):
                return "refused", [], True
            if response.status_code >= 500:
                return "server error", [], True
            if response.is_redirect:
                # The target goes through the same scope and robots checks as any link.
                return "redirect", [response.headers.get("location", "")], False
            if response.status_code != 200:
                return "missing", [], False
            if "html" not in response.headers.get("content-type", ""):
                return "not html", [], False
            content = bytearray()
            for chunk in response.iter_bytes():
                content += chunk
                if len(content) > MAX_BYTES:
                    return "too large", [], False
            declared = response.charset_encoding
    except httpx.HTTPError:
        return "network error", [], True

    html: str | bytes = bytes(content)
    if declared:
        try:
            html = content.decode(declared, errors="replace")
        except LookupError:
            pass
    title, text, links = extract(html, url)
    lang = normalize.detect_language(text)
    # Category and author pages are for following links, not for keeping.
    path = unquote(urlsplit(url).path)
    is_listing = path.startswith("/wiki/") and ":" in path
    if lang is None or is_listing:
        return "no text kept", links, False
    sample = shingles(text, lang)
    if dedup.is_duplicate(sample):
        return "duplicate", links, False
    dedup.seen |= sample
    corpus.save(con, corpus.Work(
        source_url=url, lang=lang, author="Unknown", author_key=url, title=title, genre="",
        start=None, end=None, date_source="", status="unknown", source=urlsplit(url).hostname,
        license=site["license"], kind="crawl", sections=[["page", text]],
    ))
    return "kept", links, False