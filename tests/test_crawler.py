import httpx
import pytest

from library import config, corpus, crawler

LATIN = ("Gallia est omnis diuisa in partes tres, quarum unam incolunt Belgae, aliam Aquitani, tertiam qui "
         "ipsorum lingua Celtae, nostra Galli appellantur. Hi omnes lingua, institutis, legibus inter se "
         "differunt et non sunt similes, sed ad unum finem per terras atque flumina pertinent. ")
LATIN_PAGE = " ".join(LATIN.replace("tres", f"tres {word}") for word in
                      "unus duo quattuor quinque sex septem octo nouem decem".split())
HOST = "www.thelatinlibrary.com"
START = f"https://{HOST}/start.html"


@pytest.fixture(autouse=True)
def one_site(monkeypatch):
    monkeypatch.setattr(config, "CRAWL_SITES", {
        HOST: {"prefixes": ["/"], "license": "test", "seeds": [START]},
        "el.wikisource.org": {"wikimedia": True, "prefixes": ["/wiki/"], "license": "test",
                              "seeds": ["https://el.wikisource.org/wiki/Test"]},
    })


def run(pages, robots="User-agent: *\nDisallow: /private/\n", **options):
    requests, waits, now = [], [], [100.0]

    def handler(request):
        requests.append(request)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        status, body = pages.get(request.url.path, (404, ""))
        headers = {"content-type": "text/html; charset=utf-8"}
        if status in (301, 302):
            headers["location"] = body
        return httpx.Response(status, text=body, headers=headers)

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tally = crawler.crawl(client=client, sleep=sleep, clock=lambda: now[0], **options)
    return tally, requests, waits


def page(text="", *links):
    anchors = "".join(f'<a href="{link}">x</a>' for link in links)
    return 200, f"<html><title>T</title><body><p>{text}</p>{anchors}</body></html>"


def test_scope_and_normalisation():
    assert crawler.canonical("b.html#part", START) == f"https://{HOST}/b.html"
    assert crawler.canonical("http://thelatinlibrary.com/b.html") == f"https://{HOST}/b.html"
    for outside in ["https://example.com/", "mailto:someone@example.com", "/a.pdf", "/b.html?x=1",
                    f"https://{HOST}:8080/b.html",
                    "https://el.wikisource.org/w/index.php", "https://el.wikisource.org/wiki/Special:Random",
                    "https://la.wikisource.org/wiki/Pagina_prima",
                    "https://el.wikisource.org/wiki/%CE%95%CE%B9%CE%B4%CE%B9%CE%BA%CF%8C:X"]:
        assert crawler.canonical(outside, START) is None, outside


def test_obeys_robots_waits_between_requests_and_keeps_text():
    pages = {"/start.html": page("", "text.html", "private/secret.html", "copy.html"),
             "/text.html": page(LATIN_PAGE), "/copy.html": page(LATIN_PAGE),
             "/private/secret.html": page(LATIN_PAGE)}
    tally, requests, waits = run(pages)
    paths = [r.url.path for r in requests]
    assert "/private/secret.html" not in paths
    assert tally["kept"] == 1 and tally["duplicate"] == 1
    assert waits and all(w == pytest.approx(1.0) for w in waits)
    assert {r.headers["user-agent"] for r in requests} == {config.USER_AGENT}
    with corpus.connect() as con:
        [work] = list(corpus.iterate(con))
    assert (work.lang, work.status, work.kind, work.end) == ("latin", "unknown", "crawl", None)


def test_crawl_delay_from_robots_is_honoured():
    _, _, waits = run({"/start.html": page("", "a.html"), "/a.html": page()},
                      robots="User-agent: *\nCrawl-delay: 5\n")
    assert waits == [pytest.approx(5.0)]


def test_unreadable_robots_means_stay_out():
    def handler(request):
        return httpx.Response(500)

    robots = crawler.Robots(httpx.Client(transport=httpx.MockTransport(handler)))
    assert not robots.allowed(START)


def test_unreadable_robots_leaves_pages_queued():
    def handler(request):
        return httpx.Response(503)

    crawler.crawl(client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None)
    assert crawler.Frontier().counts() == {"queued": 2}


def test_redirects_outside_the_allow_list_are_not_followed():
    _, requests, _ = run({"/start.html": (302, "https://example.com/elsewhere")})
    assert {r.url.host for r in requests} == {HOST}


def test_stops_when_refused_and_keeps_the_page_queued():
    _, requests, _ = run({"/start.html": (429, "")})
    assert [r.url.path for r in requests] == ["/robots.txt", "/start.html"]
    assert crawler.Frontier().counts() == {"queued": 2}


def test_one_failing_page_does_not_block_the_site_and_is_retried_next_run():
    pages = {"/start.html": page("", "bad.html", "good.html"), "/bad.html": (500, ""), "/good.html": page()}
    _, requests, _ = run(pages)
    assert [r.url.path for r in requests][1:] == ["/start.html", "/bad.html", "/good.html"]
    _, requests, _ = run(pages)
    assert [r.url.path for r in requests][1:] == ["/bad.html"]


def test_redirects_do_not_use_up_depth():
    pages = {"/start.html": page("", "dir"), "/dir": (301, f"https://{HOST}/dir/"), "/dir/": page()}
    _, requests, _ = run(pages, max_depth=1)
    assert "/dir/" in [r.url.path for r in requests]


def test_a_malformed_link_does_not_end_the_crawl():
    bad = ["http://[broken", f"https://{HOST}:abc/x.html", f"https://{HOST}:99999/"]
    pages = {"/start.html": page(LATIN_PAGE, *bad, "good.html"), "/good.html": page()}
    tally, requests, _ = run(pages)
    assert "/good.html" in [r.url.path for r in requests]
    assert tally["kept"] == 1


def test_resumes_without_revisiting():
    pages = {"/start.html": page("", "a.html"), "/a.html": page()}
    run(pages, max_pages=1)
    _, requests, _ = run(pages)
    assert [r.url.path for r in requests] == ["/robots.txt", "/a.html"]


def test_wikimedia_needs_contact_details_and_only_wikimedia_receives_them(monkeypatch):
    pages = {"/start.html": page(), "/wiki/Test": page()}
    _, requests, _ = run(pages)
    assert "el.wikisource.org" not in {r.url.host for r in requests}
    monkeypatch.setenv(config.CONTACT_VARIABLE, "https://example.org/me")
    config.CRAWL_DB.unlink()
    _, requests, _ = run(pages)
    agents = {r.url.host: r.headers["user-agent"] for r in requests}
    assert "https://example.org/me" in agents["el.wikisource.org"]
    assert agents[HOST] == config.USER_AGENT
