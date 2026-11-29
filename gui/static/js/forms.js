// Dialogs for adding and removing your own books.
import { api, summary } from "./api.js";
import { followLanguage, h, plural, toast } from "./dom.js";
import { refresh, session } from "./nav.js";

const dialog = () => document.getElementById("dialog");

export function closeDialog() {
  if (dialog().open) dialog().close();
}

/** A dialog holding a form. `submit` may throw; its message is shown and the form stays open. */
function ask(title, content, action, submit, style = "primary") {
  const error = h("p", { class: "error", role: "alert" });
  const confirm = h("button", { type: "submit", class: `button ${style}` }, action);
  const form = h("form", { onsubmit: async (event) => {
    event.preventDefault();
    error.textContent = "";
    confirm.disabled = true;
    try {
      await submit(new FormData(form));
      closeDialog();
    } catch (problem) {
      error.textContent = problem.message;
    } finally {
      confirm.disabled = false;
    }
  } },
  h("h2", { id: "dialog-title" }, title), content, error,
  h("div", { class: "dialog-actions" },
    h("button", { type: "button", class: "button", onclick: closeDialog }, "Cancel"), confirm));
  const box = dialog();
  box.replaceChildren(form);
  box.setAttribute("aria-labelledby", "dialog-title");
  box.showModal();
}

const field = (label, control) => h("label", { class: "field" }, h("span", {}, label), control);
const suggestions = (id, values) => h("datalist", { id }, values.map((value) => h("option", { value })));

function needed(data, name, label) {
  const value = data.get(name).trim();
  if (!value) throw new Error(`Please give ${label}.`);
  return value;
}

export async function addBook() {
  const counts = await summary().catch(() => null); // only used for suggestions
  ask("Add a book", [
    field("Title", h("input", { name: "title", required: true, autofocus: true, autocomplete: "off" })),
    field("Author", h("input", { name: "author", required: true, list: "author-names", autocomplete: "off" })),
    suggestions("author-names", (counts?.authors ?? []).map((a) => a.name)),
    h("div", { class: "field-pair" },
      field("Year written (optional)", h("input", { name: "year", type: "number", min: 1, max: 3000, step: 1 })),
      field("Era", h("select", { name: "era", value: "AD" },
        h("option", { value: "BC" }, "BC"), h("option", { value: "AD" }, "AD")))),
    field("Genre (optional)", h("input", { name: "genre", list: "genre-names", autocomplete: "off" })),
    suggestions("genre-names", (counts?.genres ?? []).map((g) => g.value)),
    field("Collection", h("input", { name: "origin", value: "Added by hand" })),
  ], "Add book", async (data) => {
    const title = needed(data, "title", "a title");
    const author = needed(data, "author", "an author");
    const written = data.get("year") ? Number(data.get("year")) : null;
    const saved = await api("/books", { method: "POST", body: {
      title,
      author,
      date: written === null ? null : data.get("era") === "BC" ? -written : written,
      genre: data.get("genre").trim() || null,
      origin: data.get("origin").trim() || null,
    } });
    toast("Book added. Now give it a first chapter.");
    refresh(`#/book/${saved.book_id}`);
  });
}

export function addChapter(book) {
  const next = Math.max(0, ...book.contents.map((chapter) => chapter.number)) + 1;
  ask(`Add a chapter to ${book.title}`, [
    h("div", { class: "field-pair" },
      field("Number", h("input", { name: "number", type: "number", step: 1, required: true, value: next })),
      field("Title (optional)", h("input", { name: "title", autocomplete: "off" }))),
    field("Text", followLanguage(
      h("textarea", { name: "body", rows: 12, required: true, autofocus: true, spellcheck: "false" }))),
  ], "Add chapter", async (data) => {
    const chapter = Number(data.get("number"));
    await api("/chapters", { method: "POST", body: {
      book_id: book.id,
      chapter_number: chapter,
      title: data.get("title").trim() || `Chapter ${chapter}`,
      body: needed(data, "body", "the chapter's text"),
    } });
    toast("Chapter added.");
    refresh(`#/book/${book.id}?ch=${chapter}`);
  });
}

export function deleteBook(book) {
  ask("Delete this book?", h("p", {},
    `“${book.title}” by ${book.author} and its ${plural(book.contents.length, "chapter")} will be removed. `
    + "This cannot be undone."),
  "Delete", async () => {
    await api(`/api/books/${book.id}`, { method: "DELETE" });
    toast("Book deleted.");
    refresh(session.libraryHash);
  }, "danger");
}
