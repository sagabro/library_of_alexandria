// Chooses which page to show from the address, e.g. #/library?language=greek or #/book/12?ch=3
import { invalidate } from "./api.js";
import { bookView } from "./book.js";
import { discoverView } from "./discover.js";
import { h, hideTooltip, recall, remember } from "./dom.js";
import { estimateView } from "./estimate.js";
import { addBook, closeDialog } from "./forms.js";
import { libraryView } from "./library.js";
import { overviewView } from "./overview.js";

const VIEWS = {
  library: libraryView, book: bookView, overview: overviewView, estimate: estimateView, find: discoverView,
};
const main = document.getElementById("main");
let current = null;

function parse() {
  const [path, query = ""] = location.hash.replace(/^#\/?/, "").split("?");
  const [name, id = ""] = path.split("/");
  const known = Object.hasOwn(VIEWS, name);
  return { name: known ? name : "library", id, params: new URLSearchParams(query) };
}

async function route() {
  const { name, id, params } = parse();
  const key = `${name}/${id}`;
  hideTooltip();
  if (current?.key === key && current.update) {
    current.update(params); // same page, new filters or chapter
    return;
  }
  current?.controller.abort();
  closeDialog();
  const mine = { key, controller: new AbortController(), update: null };
  current = mine;
  const page = h("div", { class: `page page-${name}` }, h("p", { class: "muted" }, "Loading…"));
  main.replaceChildren(page);
  for (const link of document.querySelectorAll("[data-nav]")) {
    if (link.dataset.nav === name) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  window.scrollTo(0, 0);
  try {
    mine.update = (await VIEWS[name](page, { id, params, signal: mine.controller.signal })) || null;
  } catch (error) {
    if (mine.controller.signal.aborted) return;
    mine.key = null;
    page.replaceChildren(h("div", { class: "empty" },
      h("h1", {}, "That did not work"),
      h("p", {}, error.message),
      h("a", { class: "button", href: "#/library" }, "Back to the library")));
  }
}

const THEMES = ["auto", "light", "dark"];
const themeButton = document.getElementById("theme");

function applyTheme(theme) {
  if (theme === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  const label = theme[0].toUpperCase() + theme.slice(1);
  themeButton.textContent = `Theme: ${label}`;
  themeButton.dataset.theme = theme;
}

themeButton.addEventListener("click", () => {
  const next = THEMES[(THEMES.indexOf(themeButton.dataset.theme) + 1) % THEMES.length];
  remember("theme", next);
  applyTheme(next);
});

document.getElementById("add-book").addEventListener("click", addBook);

document.querySelector(".skip").addEventListener("click", (event) => {
  event.preventDefault(); // the address bar is used for pages
  main.focus();
});

document.addEventListener("keydown", (event) => {
  const typing = event.target.closest?.("input, textarea, select, dialog");
  if (event.key !== "/" || typing || event.metaKey || event.ctrlKey) return;
  const search = document.getElementById("search");
  if (search) {
    event.preventDefault();
    search.focus();
  }
});

window.addEventListener("hashchange", route);
window.addEventListener("scroll", hideTooltip, { capture: true, passive: true });
window.addEventListener("library:refresh", (event) => {
  invalidate();
  if (location.hash !== event.detail) history.pushState(null, "", event.detail);
  current?.controller.abort();
  current = null;
  route();
});

applyTheme(THEMES.includes(recall("theme")) ? recall("theme") : "auto");
route();
