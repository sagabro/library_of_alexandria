import pytest

from library import dates
from library.dates import DateRange


@pytest.mark.parametrize("date, century, expected", [
    ("cent. 12 A. D.", "cent. 12 A. D.", (1101, 1200)),
    ("522-526A.D.", "cent. 6 A. D.", (522, 526)),
    ("ca.345-420A.D.", "cent. 4-5 A. D.", (335, 430)),
    ("ca. 205-184 B. C.", "cent. 3-2 B. C.", (-215, -174)),
    ("43 B. C.-17/18 A. D.", "cent. 1 B. C.-1 A. D.", (-43, 18)),
    ("1050-1081/85", "cent. 11 A. D.", (1050, 1085)),
    ("198(TPQ)", "cent. 2 A. D.", (198, 200)),
    ("197(TAQ)", "cent. 2 A. D.", (101, 197)),
    ("Ü66 A. D.", "cent. 1-3 A. D.", (66, 66)),
    ("46 B.C.", "cent. 1 B. C.", (-46, -46)),
    ("01 cent.", "cent. 1 A. D.", (1, 100)),
    ("04-05 cent.", "cent. 4-5 A. D.", (301, 500)),
    ("-01 cent.", "cent. 1 B. C.", (-100, -1)),
    ("cent.12-13A.D.", "cent. 12-13 A. D.", (1101, 1300)),
    ("cent. 1 B. C.-1 A. D.", "cent. 1 B. C.-1 A. D.", (-100, 100)),
    ("1397(postmortem)", "cent. 14 A. D.", (1301, 1400)),
])
def test_latinise_dates(date, century, expected):
    parsed = dates.parse_latinise_date(date, century)
    assert (parsed.start, parsed.end) == expected


def test_empty_date_is_unknown():
    assert dates.parse_latinise_date("", "") is None


@pytest.mark.parametrize("start, end, expected", [
    (-800, -701, "held"), (201, 270, "held"), (270, 270, "held"),
    (201, 300, "possible"), (270, 271, "possible"),
    (271, 300, "excluded"),
])
def test_status_at_the_cutoff(start, end, expected):
    assert dates.status(DateRange(start, end, "test")) == expected


def test_status_without_date():
    assert dates.status(None) == "unknown"


def test_life_dates_are_widened_conservatively():
    born_late = dates.range_from_life({"birth": [(296, 296)], "death": [(373, 373)]})
    assert (born_late.start, born_late.end) == (311, 373)
    only_death = dates.range_from_life({"death": [(300, 300)]})
    assert dates.status(only_death) == "possible"
    floruit = dates.range_from_life({"floruit": [(150, 150)]})
    assert (floruit.start, floruit.end) == (125, 180)


def test_wikidata_precision_and_bc_years():
    def row(prop, time, precision):
        return {"tlg": {"value": "12"}, "prop": {"value": prop},
                "time": {"value": time}, "precision": {"value": str(precision)}}

    ranges = dates.wikidata_ranges([row("birth", "-0428-01-01T00:00:00Z", 9),
                                    row("death", "-0348-01-01T00:00:00Z", 9),
                                    row("floruit", "+1000-01-01T00:00:00Z", 6)])  # too coarse, ignored
    assert (ranges["0012"].start, ranges["0012"].end) == (-413, -348)


def test_lookup_order():
    glaux = {("0001", "001"): {"STARTDATE": "100", "ENDDATE": "150"}}
    wikidata = {"0001": DateRange(300, 400, "wd")}
    overrides = {("0001", "002"): DateRange(10, 20, "mine")}
    dater = dates.GreekDater(glaux, wikidata, overrides)
    assert dater.date("0001", "001").source == "GLAUx"
    assert dater.date("0001", "002").source == "mine"
    assert dater.date("0001", "003").source == "wd"
    assert dater.date("0002", "001") is None
