// Start a search for more books and watch it work.
import { api, invalidate } from "./api.js";
import { h } from "./dom.js";

const SOURCES = [
  ["GLAUx", "Greek texts with scholarly dates that your Greek collections lack."],
  ["Open Greek Corpus", "Open editions and OCR of public-domain Greek books. Later works are kept for "
    + "training the models, not added to the library."],
  ["Perseus Latin and CSEL", "Latin editions that LatinISE does not cover."],
  ["Web crawl", "The Latin Library, plus Greek and Latin Wikisource if contact details are set."],
  ["Your models", "Estimate a date for every new work that scholarship has not dated."],
];

export async function discoverView(page, { signal }) {
  document.title = "Find books · Library of Alexandria";
  const pages = h("input", { type: "number", min: 0, max: 100000, step: 1, value: 1000, required: true });
  const start = h("button", { type: "submit", class: "button primary" }, "Find more books");
  const stop = h("button", { type: "button", class: "button danger", onclick: halt }, "Stop");
  const state = h("p", { class: "search-state", role: "status" });
  const problem = h("p", { class: "error", role: "alert" });
  const wikisource = h("p", { class: "warning" },
    "Wikisource will be skipped. Wikimedia asks automated visitors to say how to reach their operator: "
    + "to include it, restart the interface with LIBRARY_CONTACT set to contact details you are happy to send them.");
  const log = h("pre", { class: "log", tabindex: "0", "aria-label": "Search log" });
  const results = h("a", { class: "button", href: "#/library?sort=added" }, "See the newest books →");
  let timer;
  let wasRunning = false;

  function show(status) {
    start.disabled = status.running;
    pages.disabled = status.running;
    stop.hidden = !status.running;
    wikisource.hidden = status.wikisource;
    state.textContent = status.running ? "Searching… you can leave this page; the search carries on."
      : status.log ? "No search is running. The last one is below." : "No search has run yet.";
    const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 20;
    log.textContent = status.log;
    log.hidden = !status.log;
    if (atEnd) log.scrollTop = log.scrollHeight;
    if (status.running || wasRunning) invalidate(); // the library is changing
    wasRunning = status.running;
    clearTimeout(timer);
    if (status.running) timer = setTimeout(check, 2000);
  }

  async function check() {
    try {
      show(await api("/api/discover", { signal }));
      problem.textContent = "";
    } catch (error) {
      if (signal.aborted) return;
      problem.textContent = error.message;
      timer = setTimeout(check, 5000);
    }
  }

  async function send(options) {
    problem.textContent = "";
    try {
      show(await api("/api/discover", { ...options, signal }));
    } catch (error) {
      if (!signal.aborted) problem.textContent = error.message;
    }
  }

  async function halt() {
    stop.disabled = true;
    await send({ method: "DELETE" });
    stop.disabled = false;
    timer = setTimeout(check, 1000);
  }

  signal.addEventListener("abort", () => clearTimeout(timer));

  page.replaceChildren(
    h("h1", {}, "Find books"),
    h("p", { class: "lead" }, "Searches for Greek and Latin works you do not have yet and adds them to your "
      + "library. Copies of books you already hold are skipped, and works dated after AD 270 are left out."),
    h("div", { class: "estimate-layout" },
      h("div", {},
        h("form", { class: "card", onsubmit: (event) => {
          event.preventDefault();
          send({ method: "POST", body: { max_pages: Number(pages.value) } });
        } },
        h("label", { class: "field" }, h("span", {}, "Web pages to crawl this time"), pages),
        h("p", { class: "muted" }, "One page a second or slower, to be polite to the sites, so 1,000 pages take "
          + "20 minutes or more. Asking the models afterwards uses the GPU."),
        wikisource,
        h("div", { class: "dialog-actions" }, stop, start)),
        h("section", { class: "card search-log" }, state, problem, log, h("p", {}, results))),
      h("aside", { class: "card limits" }, h("h2", {}, "Where it looks"),
        h("ul", {}, SOURCES.map(([name, what]) => h("li", {}, h("strong", {}, name), ". ", what))),
        h("p", { class: "muted" }, "A model estimate judges language and style. It is not a scholarly date."))));

  await check();
}
