// Paste a passage and ask the trained model when it was written.
import { api } from "./api.js";
import { LANGUAGES, VERDICTS, followLanguage, h, langOf, meter, number, percent, plural } from "./dom.js";

const draft = { text: "", language: "auto" }; // kept while you look at other pages

export function resultBlock(result) {
  const sampled = result.passages_total > result.passages.length
    ? `${result.passages.length} sampled from ${number(result.passages_total)}` : result.passages.length;
  return h("div", { class: "verdict" },
    h("p", { class: "verdict-title" }, VERDICTS[result.estimate]),
    h("p", {}, `Chance of being written after AD 270: ${percent(result.probability_late)}. `
      + `Judged as ${LANGUAGES[result.language]} from ${plural(result.words, "word")}.`),
    meter(result.probability_late),
    result.warnings.map((warning) => h("p", { class: "warning" }, warning)),
    result.passages.length > 1 && h("details", {},
      h("summary", {}, `Passage by passage (${sampled})`),
      h("ol", { class: "passages" }, result.passages.map((passage) => h("li", {},
        h("span", { class: "passage-score" }, percent(passage.probability_late)),
        h("span", { class: "passage-bar", "aria-hidden": "true" },
          h("i", { style: { width: `${passage.probability_late * 100}%` } })),
        h("span", { class: "passage-text", lang: langOf(passage.preview, result.language) },
          `${passage.preview}…`))))));
}

export async function estimateView(page, { signal }) {
  document.title = "Date a passage · Library of Alexandria";
  const counter = h("span", { class: "muted" });
  const area = followLanguage(h("textarea", {
    rows: 14, id: "passage", spellcheck: "false", value: draft.text,
    placeholder: "Paste ancient Greek or Latin here…",
  }));
  const language = h("select", { value: draft.language, onchange: () => { draft.language = language.value; } },
    [["auto", "Detect language"], ["greek", "Greek"], ["latin", "Latin"]]
      .map(([value, label]) => h("option", { value }, label)));
  const submit = h("button", { type: "submit", class: "button primary" }, "Estimate date");
  const output = h("div", { class: "estimate-output", "aria-live": "polite" });

  function count() {
    draft.text = area.value;
    const words = area.value.split(/\s+/).filter((word) => /\p{L}/u.test(word)).length;
    counter.textContent = words ? `${plural(words, "word")}${words < 40 ? " · at least 40 needed" : ""}` : "";
  }
  area.addEventListener("input", count);
  count();

  const form = h("form", { class: "card", onsubmit: async (event) => {
    event.preventDefault();
    if (!area.value.trim()) {
      output.replaceChildren(h("p", { class: "error" }, "Paste some text first."));
      return;
    }
    submit.disabled = true;
    output.replaceChildren(h("p", { class: "muted" },
      "Reading… the first run loads the model and takes a few seconds."));
    try {
      const result = await api("/api/estimate", {
        method: "POST", signal, body: { text: area.value, language: language.value },
      });
      output.replaceChildren(h("section", { class: "card" }, resultBlock(result)));
    } catch (error) {
      if (!signal.aborted) output.replaceChildren(h("p", { class: "error", role: "alert" }, error.message));
    } finally {
      submit.disabled = false;
    }
  } },
  h("label", { class: "field" }, h("span", {}, "Passage"), area),
  h("div", { class: "form-row" }, language, counter, submit));

  page.replaceChildren(
    h("h1", {}, "Date a passage"),
    h("p", { class: "lead" }, "The models judge language and style, and say how likely it is that a text "
      + "was written after AD 270. Nothing you paste is saved or sent anywhere beyond this computer."),
    h("div", { class: "estimate-layout" },
      h("div", {}, form, output),
      h("aside", { class: "card limits" }, h("h2", {}, "What it cannot tell you"), h("ul", {}, [
        "Whether the library of Alexandria ever owned a text.",
        "Who really wrote a forged or misattributed work.",
        "Anything reliable about later writers imitating classical style, or quotations inside later books.",
        "Genre can act as a shortcut: much late writing is Christian, for example.",
        "Passages of 150 words or more work best.",
      ].map((line) => h("li", {}, line))))));
}
