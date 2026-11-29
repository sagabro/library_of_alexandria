"""Composition dates: parsing, lookup and library status. BC years are negative."""
import csv
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import config


@dataclass(frozen=True)
class DateRange:
    start: int
    end: int
    source: str


def status(date: DateRange | None, cutoff: int = config.CUTOFF_YEAR) -> str:
    """held: written by the cutoff. excluded: written after it. possible: straddles it."""
    if date is None:
        return "unknown"
    if date.end <= cutoff:
        return "held"
    if date.start > cutoff:
        return "excluded"
    return "possible"


# --- LatinISE ---------------------------------------------------------------

def _signed(year: str, era: str | None) -> int:
    return -int(year) if era == "BC" else int(year)


def _century_bounds(number: int, era: str) -> tuple[int, int]:
    if era == "BC":
        return -number * 100, -(number - 1) * 100 - 1
    return (number - 1) * 100 + 1, number * 100


def _squash(text: str) -> str:
    text = text.replace("Ü", "").replace("B. C.", "BC").replace("B.C.", "BC")
    text = text.replace("A. D.", "AD").replace("A.D.", "AD")
    return re.sub(r"\s+", " ", text).strip()


def parse_century(text: str) -> tuple[int, int] | None:
    """'cent. 1 B. C.-1 A. D.', 'cent.12-13A.D.', '04-05 cent.' -> (first year, last year)."""
    text = _squash(text).split("url=")[0].rstrip(" -")
    match = re.fullmatch(r"(-?)(\d{1,2})(?:-(\d{1,2}))? cent\.", text)
    if match:
        era = "BC" if match[1] else "AD"
        first, last = int(match[2]), int(match[3] or match[2])
    else:
        match = re.fullmatch(r"(?:ca\. *)?cent\. *(\d{1,2}) *(BC|AD)?(?: *- *(\d{1,2}) *(BC|AD)?)?", text)
        if not match:
            return None
        first = int(match[1])
        last = int(match[3] or match[1])
        last_era = match[4] or match[2] or "AD"
        first_era = match[2] or last_era
        return _century_bounds(first, first_era)[0], _century_bounds(last, last_era)[1]
    return _century_bounds(first, era)[0], _century_bounds(last, era)[1]


def _parse_years(text: str) -> tuple[int, int] | None:
    """'ca. 205-184 BC', '43 BC-17/18 AD', '1224AD', '158ca.' -> (first, last)."""
    approximate = "ca." in text
    text = text.replace("ca.", "").replace(" ", "")
    match = re.fullmatch(
        r"(\d{1,4})(?:/\d{1,4})?(BC|AD)?(?:-(\d{1,4})(?:/(\d{1,4}))?(BC|AD)?)?", text
    )
    if not match:
        return None
    first, first_era, second, second_alt, second_era = match.groups()
    if second is None:
        start = end = _signed(first, first_era)
    else:
        end_era = second_era or "AD"
        if second_alt:  # '17/18' or '1081/85': take the later year
            second = second[: len(second) - len(second_alt)] + second_alt
        start = _signed(first, first_era or end_era)
        end = _signed(second, end_era)
    if start > end:
        return None
    pad = 10 if approximate else 0
    return start - pad, end + pad


def parse_latinise_date(date: str, century: str) -> DateRange | None:
    """Prefer the specific `date` attribute; fall back to the coarser century."""
    bounds = parse_century(century) or parse_century(date)
    text = _squash(date)
    if "cent" in text:
        parsed = parse_century(date) or bounds
        return DateRange(*parsed, "LatinISE century") if parsed else None
    if "(TPQ)" in text:  # earliest possible date
        years = _parse_years(text.replace("(TPQ)", ""))
        if years:
            last = max(bounds[1] if bounds else years[1] + 50, years[1])
            return DateRange(years[0], last, "LatinISE terminus post quem")
    elif "(TAQ)" in text:  # latest possible date
        years = _parse_years(text.replace("(TAQ)", ""))
        if years:
            first = min(bounds[0] if bounds else years[0] - 50, years[0])
            return DateRange(first, years[1], "LatinISE terminus ante quem")
    else:
        years = _parse_years(text)
        if years:
            return DateRange(*years, "LatinISE date")
    return DateRange(*bounds, "LatinISE century") if bounds else None


# --- GLAUx ------------------------------------------------------------------

def load_glaux(path: Path) -> dict[tuple[str, str], dict]:
    """GLAUx metadata keyed by (TLG author number, TLG work number)."""
    works = {}
    with open(path, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            match = re.fullmatch(r"(\d{4})-(\w+)", row["TLG"].strip())
            if match:
                works[(match[1], match[2])] = row
    return works


# --- Wikidata author life dates ----------------------------------------------

WIKIDATA_QUERY = """
SELECT ?tlg ?prop ?time ?precision WHERE {
  ?item wdt:P3576 ?tlg .
  VALUES (?prop ?p ?psv) {
    ("birth" p:P569 psv:P569) ("death" p:P570 psv:P570) ("floruit" p:P1317 psv:P1317)
    ("work_start" p:P2031 psv:P2031) ("work_end" p:P2032 psv:P2032) }
  ?item ?p ?statement . ?statement ?psv ?value .
  ?value wikibase:timeValue ?time ; wikibase:timePrecision ?precision .
}
"""


def fetch_wikidata(path: Path) -> list[dict]:
    if not path.exists():
        response = httpx.get(
            "https://query.wikidata.org/sparql",
            params={"query": WIKIDATA_QUERY},
            headers={"Accept": "application/sparql-results+json",
                     "User-Agent": config.wikimedia_user_agent()},
            timeout=120,
        )
        if response.status_code in (403, 429):
            raise SystemExit(
                f"Wikidata refused the date query ({response.status_code}). Its robot policy asks for contact "
                f"details: set {config.CONTACT_VARIABLE} to a web page or email address you are happy to "
                "send to Wikimedia, wait a while, then re-run."
            )
        response.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(response.text, encoding="utf-8")
    return json.loads(path.read_text(encoding="utf-8"))["results"]["bindings"]


def range_from_life(events: dict[str, list[tuple[int, int]]]) -> DateRange | None:
    """Turn an author's life events into a deliberately wide writing period.

    `events` maps birth/death/floruit/work_start/work_end to (earliest, latest) pairs.
    """
    def low(key):
        return min((a for a, _ in events.get(key, [])), default=None)

    def high(key):
        return max((b for _, b in events.get(key, [])), default=None)

    def first(*values):
        return next((v for v in values if v is not None), None)

    def shift(value, by):
        return None if value is None else value + by

    start = first(low("work_start"), shift(low("birth"), 15), shift(low("floruit"), -25), shift(low("death"), -70))
    end = first(high("work_end"), high("death"), shift(high("floruit"), 30), shift(high("birth"), 90))
    if start is None or end is None or start > end:
        return None
    return DateRange(start, end, "Wikidata author dates")


def wikidata_ranges(bindings: list[dict]) -> dict[str, DateRange]:
    authors: dict[str, dict] = defaultdict(lambda: defaultdict(list))
    for row in bindings:
        match = re.match(r"([+-]?)(\d+)-", row["time"]["value"])
        precision = int(row["precision"]["value"])
        if not match or precision < 7:  # coarser than a century is useless here
            continue
        year = int(match[2]) * (-1 if match[1] == "-" else 1)
        spread = (99, 99) if precision == 7 else (0, 9) if precision == 8 else (0, 0)
        tlg = row["tlg"]["value"].zfill(4)
        authors[tlg][row["prop"]["value"]].append((year - spread[0], year + spread[1]))
    ranges = {tlg: range_from_life(events) for tlg, events in authors.items()}
    return {tlg: value for tlg, value in ranges.items() if value}


# --- Manual overrides and lookup ----------------------------------------------

def load_overrides(path: Path) -> dict[tuple[str, str], DateRange]:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8", newline="") as handle:
        return {
            (row["tlg_author"].zfill(4), row["tlg_work"].strip()):
                DateRange(int(row["start"]), int(row["end"]), "override: " + row.get("note", ""))
            for row in csv.DictReader(handle)
            if row.get("tlg_author")
        }


class GreekDater:
    """Date lookup order: override, then GLAUx (work level), then Wikidata (author level)."""

    def __init__(self, glaux: dict, wikidata: dict, overrides: dict):
        self.glaux, self.wikidata, self.overrides = glaux, wikidata, overrides

    def date(self, author: str, work: str) -> DateRange | None:
        override = self.overrides.get((author, work)) or self.overrides.get((author, ""))
        if override:
            return override
        row = self.glaux.get((author, work))
        if row:
            try:
                return DateRange(int(row["STARTDATE"]), int(row["ENDDATE"]), "GLAUx")
            except ValueError:
                pass
        return self.wikidata.get(author)
