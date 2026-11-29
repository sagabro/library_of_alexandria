// One book: what is known about it, the model's view, and a reader for its chapters.
import { api } from "./api.js";
import {
  LANGUAGES, STATUSES, VERDICTS, WIDE, dateText, debounce, h, langOf, languageTag, meter, number, percent, plural,
  recall, remember,
} from "./dom.js";
import { resultBlock } from "./estimate.js";
import { addChapter, deleteBook } from "./forms.js";
import { session } from "./nav.js";

export async function bookView(page, { id, params, signal }) {
  const book = await api(`/api/books/${encodeURIComponent(id)}`, { signal });
  document.title = `${book.title} · Library of Alexandria`;
  const manual = book.status === "manual";
  const reader = book.contents.length ? createReader(book, signal) : null;
  const addButton = () =>
    h("button", { type: "button", class: "button", onclick: () => addChapter(book) }, "Add chapter");

  page.replaceChildren(
    h("a", { class: "back", href: session.libraryHash }, "← Back to the library"),
    h("header", { class: "book-header" },
      h("div", {},
        h("h1", { lang: langOf(book.title, book.language) }, book.title),
        h("p", { class: "byline" }, "by ",
          h("a", { href: `#/library?author=${book.author_id}`, lang: langOf(book.author) }, book.author)),
        h("p", { class: "tags" }, languageTag(book.language),
          !manual && h("span", { class: "tag" }, STATUSES[book.status]))),
      manual && h("div", { class: "actions" }, addButton(),
        h("button", { type: "button", class: "button danger", onclick: () => deleteBook(book) }, "Delete book"))),
    h("div", { class: "book-cards" }, aboutCard(book), estimateCard(book, signal)),
    reader ? reader.element : h("div", { class: "card empty" },
      h("p", {}, "This book has no text yet."), manual && addButton()));

  if (!reader) return null;
  const wanted = (query) => Number(query.get("ch")) || book.contents[0].number;
  await reader.show(wanted(params));
  return (next) => reader.show(wanted(next), true);
}

function link(address) {
  if (!/^https?:\/\//i.test(address || "")) return null;
  return h("a", { href: address, target: "_blank", rel: "noopener noreferrer" },
    `${new URL(address).hostname} ↗`);
}

function aboutCard(book) {
  const entries = [
    ["Written", dateText(book)],
    ["Date from", book.date_source],
    ["Language", book.language && LANGUAGES[book.language]],
    ["Genre", book.genre],
    ["Collection", book.origin],
    ["Source", link(book.source_url)],
    ["Licence", link(book.license) || book.license],
  ].filter(([, value]) => value);
  return h("section", { class: "card" }, h("h2", {}, "About"),
    h("dl", { class: "facts" }, entries.map(([name, value]) => [h("dt", {}, name), h("dd", {}, value)])));
}

function estimateCard(book, signal) {
  let stored;
  if (book.model_score !== null) {
    stored = [
      h("p", { class: "verdict-title" }, VERDICTS[book.estimate]),
      h("p", {}, `Chance of being written after AD 270: ${percent(book.model_score)}.`),
      meter(book.model_score),
      h("p", { class: "muted" }, "A saved estimate from language and style. It is not a scholarly date."),
    ];
  } else {
    const why = book.estimate === "short" ? "The text is too short for the model to judge."
      : book.status === "held" ? "Scholarship dates this work, so no estimate is saved. You can still compare."
        : "No estimate has been saved for this work.";
    stored = [h("p", { class: "muted" }, why)];
  }
  const live = h("div", { class: "live" });
  const button = h("button", { type: "button", class: "button", onclick: run }, "Run the model now");

  async function run() {
    button.disabled = true;
    live.replaceChildren(h("p", { class: "muted", role: "status" },
      "Reading the text… the first run loads the model and takes a few seconds."));
    try {
      const result = await api(`/api/books/${book.id}/estimate`, { method: "POST", signal });
      live.replaceChildren(h("h3", {}, "Just now"), resultBlock(result),
        h("p", { class: "muted" }, "This run was not saved to the library."));
    } catch (error) {
      if (!signal.aborted) live.replaceChildren(h("p", { class: "error", role: "alert" }, error.message));
    } finally {
      button.disabled = false;
    }
  }

  return h("section", { class: "card" }, h("h2", {}, "Model estimate"), stored, live,
    book.contents.length > 0 && button);
}

// --- Reader -------------------------------------------------------------------------------------

const MAX_PARAGRAPH = 2400;

/** Cut very long lines into readable pieces, preferably between sentences. */
function paragraphs(body) {
  const pieces = [];
  for (let line of body.split("\n")) {
    while (line.length > MAX_PARAGRAPH) {
      const sentence = line.lastIndexOf(". ", 2000);
      const space = line.lastIndexOf(" ", 2000);
      const cut = sentence > 400 ? sentence + 1 : space > 400 ? space : 2000;
      pieces.push(line.slice(0, cut));
      line = line.slice(cut).trimStart();
    }
    pieces.push(line);
  }
  return pieces;
}

// Searching ignores case, accents, final sigma and the several apostrophes used for Greek elision.
const fold = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase()
  .replace(/ς/g, "σ").replace(/['’ʼ᾽᾿]/g, "'");

/** The stretches of `text` that match, as [start, end] positions in the original. */
function matchesIn(text, wanted) {
  if (!fold(text).includes(wanted)) return [];
  let folded = "";
  const origin = []; // for each folded character, where it came from
  let offset = 0;
  for (const character of text) {
    const plain = fold(character);
    for (let i = 0; i < plain.length; i += 1) origin.push(offset);
    folded += plain;
    offset += character.length;
  }
  origin.push(text.length);
  const ranges = [];
  for (let at = folded.indexOf(wanted); at >= 0; at = folded.indexOf(wanted, at + wanted.length)) {
    ranges.push([origin[at], origin[at + wanted.length]]);
  }
  return ranges;
}

const chapterName = (chapter) => {
  const title = chapter.title?.trim();
  return title ? title[0].toUpperCase() + title.slice(1) : `Chapter ${chapter.number}`;
};

function createReader(book, signal) {
  const chapters = book.contents;
  let index = -1;
  let latest = 0;
  let source = []; // the chapter's paragraphs as plain text
  let marks = [];
  let currentMark = -1;
  let capped = false; // more matches than are highlighted
  let size = Number(recall("reader-size")) || 19;

  const heading = h("h2", { class: "chapter-title" });
  const text = h("div", { class: "text", tabindex: "-1" });
  const position = h("span", { class: "position" });
  const button = (label, name, onclick) =>
    h("button", { type: "button", class: "button icon", "aria-label": name, title: name, onclick }, label);
  const previous = button("‹", "Previous chapter (←)", () => step(-1));
  const next = button("›", "Next chapter (→)", () => step(1));
  const previousBelow = h("button", { type: "button", class: "button", onclick: () => step(-1) }, "‹ Previous chapter");
  const nextBelow = h("button", { type: "button", class: "button", onclick: () => step(1) }, "Next chapter ›");
  const find = h("input", { type: "search", placeholder: "Find in this chapter", "aria-label": "Find in this chapter",
    autocomplete: "off", spellcheck: "false" });
  const found = h("span", { class: "found", role: "status" });
  const earlier = button("↑", "Previous match", () => jump(-1));
  const later = button("↓", "Next match", () => jump(1));

  const resize = (by) => {
    size = Math.min(30, Math.max(14, size + by));
    text.style.setProperty("--reader-size", `${size}px`);
    remember("reader-size", size);
  };
  resize(0);

  const items = chapters.map((chapter) => h("li", {},
    h("a", { href: `#/book/${book.id}?ch=${chapter.number}` },
      h("span", { class: "num" }, chapter.number), h("span", {}, chapterName(chapter)))));
  const list = h("ol", {}, items);
  const narrow = h("input", { type: "search", placeholder: "Filter chapters", "aria-label": "Filter chapters",
    oninput: () => {
      const wanted = fold(narrow.value.trim());
      items.forEach((item) => { item.hidden = !fold(item.textContent).includes(wanted); });
    } });

  const contents = h("details", { class: "contents", open: WIDE.matches },
    h("summary", {}, plural(chapters.length, "chapter")),
    chapters.length > 15 && narrow, list);
  WIDE.addEventListener("change", () => { contents.open = WIDE.matches; }, { signal });
  const main = h("article", { class: "reader-main card" },
    h("div", { class: "reader-bar" },
      h("div", { class: "group" }, previous, position, next),
      h("div", { class: "group find" }, find, found, earlier, later),
      h("div", { class: "group" }, button("A−", "Smaller text", () => resize(-1)),
        button("A+", "Larger text", () => resize(1)))),
    heading, text,
    h("div", { class: "reader-foot" }, previousBelow, nextBelow));
  const element = h("section", { class: "reader", "aria-label": "Text" }, contents, main);

  function highlight() {
    const wanted = fold(find.value.trim());
    marks = [];
    currentMark = -1;
    let total = 0;
    text.childNodes.forEach((paragraph, i) => {
      const line = source[i];
      const ranges = wanted ? matchesIn(line, wanted) : [];
      total += ranges.length;
      if (!ranges.length) {
        if (paragraph.childElementCount) paragraph.textContent = line;
        return;
      }
      const parts = [];
      let done = 0;
      for (const [start, end] of ranges) {
        if (marks.length >= 2000) break; // enough to step through
        const mark = h("mark", {}, line.slice(start, end));
        marks.push(mark);
        parts.push(line.slice(done, start), mark);
        done = end;
      }
      parts.push(line.slice(done));
      paragraph.replaceChildren(...parts);
    });
    capped = total > marks.length;
    found.textContent = !wanted ? "" : !total ? "No matches" : total === 1 ? "1 match" : `${number(total)} matches`;
    earlier.disabled = later.disabled = !marks.length;
  }

  function jump(by) {
    if (!marks.length) return;
    marks[currentMark]?.classList.remove("current");
    currentMark = currentMark < 0 ? (by > 0 ? 0 : marks.length - 1) : (currentMark + by + marks.length) % marks.length;
    marks[currentMark].classList.add("current");
    marks[currentMark].scrollIntoView({ block: "center" });
    found.textContent = `${number(currentMark + 1)} of ${number(marks.length)}${capped ? "+" : ""}`;
  }

  find.addEventListener("input", debounce(highlight, 200));
  find.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    jump(event.shiftKey ? -1 : 1);
  });

  async function show(number, scroll = false) {
    const wanted = Math.max(0, chapters.findIndex((chapter) => chapter.number === number));
    if (wanted === index) return;
    index = wanted;
    const chapter = chapters[index];
    position.textContent = `${index + 1} of ${chapters.length}`;
    previous.disabled = previousBelow.disabled = index === 0;
    next.disabled = nextBelow.disabled = index === chapters.length - 1;
    items.forEach((item, i) => item.firstChild.toggleAttribute("data-current", i === index));
    // Keep the current entry in view without moving the page itself.
    const entry = items[index];
    if (entry.offsetTop < list.scrollTop || entry.offsetTop > list.scrollTop + list.clientHeight - 40) {
      list.scrollTop = entry.offsetTop - list.clientHeight / 3;
    }
    const mine = ++latest;
    text.classList.add("stale");
    try {
      const data = await api(`/api/books/${book.id}/chapters/${chapter.number}`, { signal });
      if (mine !== latest) return;
      heading.textContent = chapterName(data);
      source = paragraphs(data.body);
      text.setAttribute("lang", langOf(data.body.slice(0, 2000), book.language) || "en");
      text.replaceChildren(...source.map((line) => h("p", {}, line)));
      if (!data.body) text.replaceChildren();
      highlight();
    } catch (error) {
      if (signal.aborted || mine !== latest) return;
      index = -1; // allow another try
      source = [];
      text.replaceChildren(h("p", { class: "error" }, error.message));
    }
    text.classList.remove("stale");
    if (scroll && main.getBoundingClientRect().top < 0) main.scrollIntoView();
  }

  function step(by) {
    const chapter = chapters[index + by];
    if (!chapter) return;
    history.replaceState(null, "", `#/book/${book.id}?ch=${chapter.number}`);
    show(chapter.number, true);
  }

  document.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (event.target.closest?.("input, textarea, select, dialog")) return;
    if (event.key === "ArrowLeft") step(-1);
    if (event.key === "ArrowRight") step(1);
  }, { signal });

  return { element, show };
}
