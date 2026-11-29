// Charts of what the library holds. Every bar links to the matching list of books.
import { summary } from "./api.js";
import { ESTIMATES, LANGUAGES, STATUSES, centuryName, h, number, ordinal, plural, tooltip } from "./dom.js";

const SERIES = ["greek", "latin", "other"];
const ANONYMOUS = /^\[?(unknown|anonym|anonymus|auctor incertus|incertus|uncertain)\b/i;

const to = (key, value) => `#/library?${new URLSearchParams({ [key]: value })}`;
const named = (item, label, href) => ({ ...item, label, href });

export async function overviewView(page) {
  document.title = "Overview · Library of Alexandria";
  const data = await summary();
  const find = (group, value) => data[group].find((item) => item.value === value)
    ?? { value, greek: 0, latin: 0, other: 0, total: 0 };
  const pending = find("estimates", "pending").total;
  const undated = find("centuries", "none").total;

  const dated = data.centuries.filter((item) => item.value !== "none").map((item) => item.value);
  const centuries = [];
  for (let c = Math.min(...dated); c <= Math.max(...dated); c += 1) {
    if (c === 0) continue; // there is no century zero
    centuries.push({ ...named(find("centuries", c), centuryName(c), to("century", c)),
      short: [ordinal(Math.abs(c)), c < 0 ? "BC" : "AD"] });
  }

  const statuses = Object.entries(STATUSES)
    .map(([value, label]) => named(find("statuses", value), label, to("status", value)));
  const estimates = Object.entries(ESTIMATES)
    .map(([value, label]) => named(find("estimates", value), label, to("estimate", value)));
  const sources = data.sources.map((item) => named(item, item.value, to("source", item.value)));
  const genres = data.genres.slice(0, 12).map((item) => named(item, item.value, to("genre", item.value)));
  const authors = data.authors.filter((item) => !ANONYMOUS.test(item.name)).slice(0, 12)
    .map((item) => named(item, item.name, to("author", item.value)));

  const tile = (label, value, href) => h(href ? "a" : "div", { class: "card tile", href },
    h("span", {}, label), h("strong", {}, number(value)));

  page.replaceChildren(
    h("h1", {}, "Overview"),
    h("div", { class: "tiles" },
      tile("Works", data.totals.books, "#/library"),
      tile("Authors", data.totals.authors),
      tile("Chapters", data.totals.chapters),
      tile("Without a scholarly date", find("statuses", "unknown").total, to("status", "unknown"))),
    h("div", { class: "charts" },
      dated.length > 0 && chart("Works by century", "Placed by the latest year each work could have been written.",
        centuries, columns, "wide",
        undated > 0 && h("p", { class: "muted" }, h("a", { href: to("century", "none") },
          `${plural(undated, "undated work")} not shown →`))),
      chart("How firmly works are dated", null, statuses, bars),
      chart("Model estimates", "For works without a firm date.", estimates, bars, "",
        pending > 0 && h("p", { class: "muted" },
          `Run “python -m library score” to estimate the ${plural(pending, "remaining work")}.`)),
      chart("Collections", null, sources, bars),
      chart("Most common genres", "Not every work has a genre recorded.", genres, bars),
      chart("Authors with the most works", "Anonymous works are left out.", authors, bars, "wide")));
}

function chart(title, note, rows, draw, size = "", footer = null) {
  const series = SERIES.filter((key) => rows.some((row) => row[key]));
  const body = h("div", { class: "chart-body" });
  let asTable = false;
  const toggle = h("button", { type: "button", class: "button ghost small",
    onclick: () => { asTable = !asTable; render(); } });
  function render() {
    toggle.textContent = asTable ? "Show chart" : "Show table";
    body.replaceChildren(!rows.length ? h("p", { class: "muted" }, "Nothing to show yet.")
      : asTable ? table(title, rows, series) : draw(rows, series));
  }
  render();
  return h("section", { class: `card chart ${size}` },
    h("div", { class: "chart-head" }, h("h2", {}, title), toggle),
    note && h("p", { class: "muted" }, note),
    series.length > 1 && h("ul", { class: "legend" }, series.map((key) =>
      h("li", {}, h("i", { class: `swatch ${key}` }), LANGUAGES[key]))),
    body, footer);
}

const describe = (row, series) => [
  `${row.label}: ${plural(row.total, "work")}`,
  ...series.filter((key) => row[key]).map((key) => `${LANGUAGES[key]} ${number(row[key])}`),
].join(", ");

function tip(row, series) {
  const present = series.filter((key) => row[key]);
  return [
    h("strong", {}, row.label),
    ...present.map((key) => h("span", {}, h("i", { class: `swatch ${key}` }), h("b", {}, number(row[key])),
      ` ${LANGUAGES[key]}`)),
    present.length !== 1 && h("span", { class: "tip-total" }, h("b", {}, number(row.total)), " in all"),
  ].filter(Boolean);
}

const segments = (row, series) => series.filter((key) => row[key])
  .map((key) => h("span", { class: `segment ${key}`, style: { "flex-grow": String(row[key]) } }));

function scale(largest) {
  const rough = Math.max(largest, 1) / 4;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step = Math.max(1, [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= rough));
  const top = Math.ceil(Math.max(largest, 1) / step) * step;
  return { top, ticks: Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step) };
}

function columns(rows, series) {
  const { top, ticks } = scale(Math.max(...rows.map((row) => row.total)));
  const at = (value) => ({ bottom: `${(value / top) * 100}%` });
  return h("div", { class: "columns" },
    h("div", { class: "y-axis", "aria-hidden": "true" }, ticks.map((t) => h("span", { style: at(t) }, number(t)))),
    h("div", { class: "plot" },
      ticks.map((t) => h("div", { class: t ? "gridline" : "gridline base", style: at(t) })),
      h("div", { class: "bands" }, rows.map((row) => {
        const band = h("a", { class: "band", href: row.href, "aria-label": describe(row, series) },
          row.total > 0 && h("span", { class: "stack", style: { height: `${(row.total / top) * 100}%` } },
            segments(row, series)));
        tooltip(band, () => tip(row, series));
        return band;
      }))),
    h("div", { class: "x-axis", "aria-hidden": "true" },
      rows.map((row) => h("span", {}, h("span", {}, row.short[0]), h("span", {}, row.short[1])))));
}

function bars(rows, series) {
  const largest = Math.max(...rows.map((row) => row.total), 1);
  return h("ul", { class: "bars" }, rows.map((row) => {
    const line = h("a", { class: "bar-row", href: row.href, "aria-label": describe(row, series) },
      h("span", { class: "bar-label", title: row.label }, row.label),
      h("span", { class: "bar-track" },
        row.total > 0 && h("span", { class: "bar", style: { width: `calc((100% - 3.5rem) * ${row.total / largest})` } },
          segments(row, series)),
        h("span", { class: "bar-value" }, number(row.total))));
    tooltip(line, () => tip(row, series));
    return h("li", {}, line);
  }));
}

function table(title, rows, series) {
  return h("div", { class: "table-scroll" }, h("table", {},
    h("caption", { class: "visually-hidden" }, title),
    h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Group"),
      series.map((key) => h("th", { scope: "col" }, LANGUAGES[key])),
      series.length > 1 && h("th", { scope: "col" }, "Total"))),
    h("tbody", {}, rows.map((row) => h("tr", {},
      h("th", { scope: "row" }, h("a", { href: row.href }, row.label)),
      series.map((key) => h("td", {}, number(row[key]))),
      series.length > 1 && h("td", {}, number(row.total)))))));
}
