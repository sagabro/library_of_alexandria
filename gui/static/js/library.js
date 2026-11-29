// The list of books, with search and filters. The filters live in the address, so pages can link to them.
import { api, summary } from "./api.js";
import {
  ESTIMATES, STATUSES, WIDE, centuryName, dateText, debounce, h, langOf, languageTag, number, plural,
} from "./dom.js";
import { session } from "./nav.js";

const KEYS = ["q", "language", "status", "estimate", "century", "source", "genre", "author", "sort", "page"];
const SORTS = [
  ["author", "Author A–Z"], ["title", "Title A–Z"], ["oldest", "Oldest first"], ["newest", "Newest first"],
  ["late", "Model: latest first"], ["early", "Model: earliest first"], ["added", "Recently added"],
];

const lowerFirst = (text) => text[0].toLowerCase() + text.slice(1); // keeps "AD" in capitals

function read(params) {
  return Object.fromEntries(KEYS.filter((key) => params.get(key)).map((key) => [key, params.get(key)]));
}

function hashFor(state) {
  const query = new URLSearchParams(state).toString();
  return `#/library${query ? `?${query}` : ""}`;
}

export async function libraryView(page, { params, signal }) {
  document.title = "Library · Library of Alexandria";
  const counts = await summary();
  let state = read(params);
  let latest = 0;

  const search = h("input", {
    type: "search", id: "search", class: "search", placeholder: "Search titles and authors  (press /)",
    "aria-label": "Search titles and authors", autocomplete: "off", spellcheck: "false",
  });
  const sort = h("select", { "aria-label": "Sort by", onchange: () => change({ sort: sort.value }) },
    SORTS.map(([value, label]) => h("option", { value }, label)));
  const filters = filterPanel(counts, change);
  WIDE.addEventListener("change", () => { filters.element.open = WIDE.matches; }, { signal });
  const chips = h("div", { class: "chips" });
  const total = h("p", { class: "result-count", role: "status" });
  const list = h("ul", { class: "books" });
  const pager = h("nav", { class: "pager", "aria-label": "Pages of results" });

  search.addEventListener("input", debounce(() => {
    if (search.value.trim() !== (state.q || "")) change({ q: search.value.trim() });
  }, 220));
  list.addEventListener("click", (event) => {
    if (event.target.closest("a")) session.libraryScroll = window.scrollY;
  });

  page.replaceChildren(
    h("h1", { class: "visually-hidden" }, "Library"),
    h("div", { class: "library" }, filters.element,
      h("section", { class: "results", "aria-label": "Results" },
        h("div", { class: "toolbar" }, search, sort), chips, total, list, pager)));

  function change(patch) {
    state = { ...state, ...patch };
    if (!("page" in patch)) delete state.page; // new filters start at the first page
    for (const key of Object.keys(state)) if (!state[key] || state[key] === "author" && key === "sort") delete state[key];
    session.libraryHash = hashFor(state);
    history.replaceState(null, "", session.libraryHash);
    sync();
    return load();
  }

  function chipLabel(key, value) {
    if (key === "language") return `Language: ${value === "greek" ? "Greek" : "Latin"}`;
    if (key === "status") return `Dating: ${STATUSES[value] ?? value}`;
    if (key === "estimate") return `Model: ${ESTIMATES[value] ?? value}`;
    if (key === "century") return centuryName(value === "none" ? value : Number(value));
    if (key === "source") return `Collection: ${value}`;
    if (key === "genre") return `Genre: ${value}`;
    return `Author: ${counts.authors.find((a) => String(a.value) === value)?.name ?? value}`;
  }

  function sync() {
    if (document.activeElement !== search) search.value = state.q || "";
    sort.value = state.sort || "author";
    filters.sync(state);
    const active = Object.keys(state).filter((key) => !["q", "sort", "page"].includes(key));
    chips.replaceChildren(...active.map((key) =>
      h("button", { type: "button", class: "chip", title: "Remove this filter", onclick: () => change({ [key]: "" }) },
        chipLabel(key, state[key]), h("span", { "aria-hidden": "true" }, "✕"))));
  }

  function row(book) {
    const details = [book.genre, book.chapters ? plural(book.chapters, "chapter") : "no text yet"]
      .filter(Boolean).join(" · ");
    return h("li", {}, h("a", { class: "book", href: `#/book/${book.id}` },
      h("span", { class: "book-main" },
        h("span", { class: "book-title", lang: langOf(book.title, book.language) }, book.title),
        h("span", { class: "book-details" },
          h("span", { class: "book-author", lang: langOf(book.author) }, book.author), ` · ${details}`)),
      h("span", { class: "book-side" },
        h("span", { class: "book-date" }, dateText(book)),
        h("span", { class: "tags" },
          languageTag(book.language),
          book.status === "possible" && h("span", { class: "tag" }, STATUSES.possible),
          book.estimate && h("span", { class: "tag model" }, `Model: ${lowerFirst(ESTIMATES[book.estimate])}`)))));
  }

  function draw(result) {
    total.textContent = plural(result.total, "work");
    list.hidden = !result.total;
    list.replaceChildren(...result.books.map(row));
    const go = (target) => change({ page: String(target) }).then(() => window.scrollTo(0, 0));
    pager.replaceChildren();
    if (!result.total) {
      pager.append(h("div", { class: "empty" }, h("p", {}, "No works match."),
        h("button", { type: "button", class: "button", onclick: () => filters.clear() }, "Clear search and filters")));
    } else if (result.pages > 1) {
      const step = (label, target, enabled) => h("button", {
        type: "button", class: "button", disabled: !enabled, onclick: () => go(target),
      }, label);
      pager.append(
        step("« First", 1, result.page > 1),
        step("‹ Previous", result.page - 1, result.page > 1),
        h("span", { class: "muted" }, `Page ${number(result.page)} of ${number(result.pages)}`),
        step("Next ›", result.page + 1, result.page < result.pages),
        step("Last »", result.pages, result.page < result.pages));
    }
  }

  async function load() {
    const mine = ++latest;
    list.classList.add("stale");
    try {
      const result = await api(`/api/books?${new URLSearchParams(state)}`, { signal });
      if (mine === latest) draw(result);
    } catch (error) {
      if (signal.aborted || mine !== latest) return;
      total.textContent = error.message;
      list.replaceChildren();
      pager.replaceChildren();
    } finally {
      if (mine === latest) list.classList.remove("stale");
    }
  }

  const returning = session.libraryHash === location.hash ? session.libraryScroll : 0;
  session.libraryScroll = 0;
  session.libraryHash = hashFor(state);
  sync();
  await load();
  if (returning) window.scrollTo(0, returning);

  return (next) => {
    state = read(next);
    session.libraryHash = hashFor(state);
    search.value = state.q || "";
    sync();
    load();
  };
}

function filterPanel(counts, change) {
  const total = (group, value) => counts[group].find((item) => item.value === value)?.total ?? 0;
  const controls = {};

  function radios(key, title, options, style) {
    const inputs = options.map(([value, label, count]) => {
      const input = h("input", { type: "radio", name: key, value, onchange: () => change({ [key]: value }) });
      return { input, label: h("label", {}, input, h("span", {}, label),
        count !== undefined && h("small", {}, number(count))) };
    });
    controls[key] = (value) => inputs.forEach(({ input }) => { input.checked = input.value === (value || ""); });
    return h("fieldset", { class: style }, h("legend", {}, title), h("div", {}, inputs.map((i) => i.label)));
  }

  function select(key, title, options) {
    const input = h("select", { onchange: () => change({ [key]: input.value }) },
      h("option", { value: "" }, "Any"), options.map(([value, label]) => h("option", { value }, label)));
    controls[key] = (value) => { input.value = value || ""; };
    return h("label", { class: "field" }, h("span", {}, title), input);
  }

  const listed = (group, name = (value) => value) =>
    counts[group].map((item) => [String(item.value), `${name(item.value)} (${number(item.total)})`]);

  const clear = () => change(Object.fromEntries(KEYS.filter((key) => key !== "sort").map((key) => [key, ""])))
    .then(() => { document.getElementById("search").value = ""; });

  const element = h("details", { class: "filters", open: WIDE.matches },
    h("summary", {}, "Filters"),
    radios("language", "Language", [["", "All"], ["greek", "Greek"], ["latin", "Latin"]], "segmented"),
    radios("status", "Dating", [["", "Any", counts.totals.books],
      ...Object.entries(STATUSES).map(([value, label]) => [value, label, total("statuses", value)])], "choices"),
    select("estimate", "Model estimate", Object.entries(ESTIMATES)
      .map(([value, label]) => [value, `${label} (${number(total("estimates", value))})`])),
    select("century", "Century of latest date", listed("centuries", centuryName)),
    select("source", "Collection", listed("sources")),
    select("genre", "Genre", listed("genres").sort((a, b) => a[1].localeCompare(b[1]))),
    h("button", { type: "button", class: "button small", onclick: clear }, "Clear all"));

  return { element, clear, sync: (state) => Object.entries(controls).forEach(([key, set]) => set(state[key])) };
}
