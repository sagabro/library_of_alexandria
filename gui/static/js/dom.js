// Small helpers for building pages. Anything from the library is only ever inserted as text.

export function h(tag, props, ...children) {
  const node = document.createElement(tag);
  let value;
  for (const [name, setting] of Object.entries(props || {})) {
    if (setting === undefined || setting === null || setting === false) continue;
    if (name === "value") value = setting;
    else if (name === "style") {
      for (const [property, v] of Object.entries(setting)) node.style.setProperty(property, v);
    } else if (name.startsWith("on")) node.addEventListener(name.slice(2), setting);
    else node.setAttribute(name, setting === true ? "" : String(setting));
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false && c !== ""));
  if (value !== undefined) node.value = value; // after the children, so a <select> has its options
  return node;
}

/** Matches when there is room for side panels. The width is repeated in style.css. */
export const WIDE = window.matchMedia("(min-width: 861px)");

export const LANGUAGES = { greek: "Greek", latin: "Latin", other: "Added by hand" };
export const STATUSES = {
  held: "Dated by AD 270", possible: "Straddles AD 270", unknown: "Undated", manual: "Added by hand",
};
export const ESTIMATES = {
  before: "By AD 270", uncertain: "Uncertain", after: "After AD 270",
  short: "Too short to judge", pending: "Not yet estimated",
};
export const VERDICTS = {
  before: "Probably written by AD 270", after: "Probably written after AD 270",
  uncertain: "The model is unsure", short: "Too short to judge",
};

export const number = (n) => n.toLocaleString("en-US");
export const plural = (n, word) => `${number(n)} ${word}${n === 1 ? "" : "s"}`;
export const year = (y) => (y < 0 ? `${-y} BC` : `AD ${y}`);

export function dateText(book) {
  const { start_year: start, end_year: end } = book;
  if (start === null || start === undefined || end === null || end === undefined) {
    return book.date === null ? "Undated" : year(book.date);
  }
  if (start === end) return year(end);
  if (end < 0) return `${-start}–${-end} BC`;
  if (start >= 0) return `AD ${start}–${end}`;
  return `${-start} BC – AD ${end}`;
}

export function ordinal(n) {
  const tail = n % 100 > 10 && n % 100 < 14 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th";
  return `${n}${tail}`;
}
export const centuryName = (c) =>
  c === "none" ? "Undated" : `${ordinal(Math.abs(c))} century ${c < 0 ? "BC" : "AD"}`;

/** The lang attribute for a piece of library text, so Greek gets a font that has all its accents. */
export function langOf(text, language) {
  if (/\p{Script=Greek}/u.test(text)) return "grc";
  return language === "latin" ? "la" : undefined;
}

/** Give a text box the Greek font whenever Greek is typed or pasted into it. */
export function followLanguage(box) {
  const set = () => box.setAttribute("lang", langOf(box.value) || "");
  box.addEventListener("input", set);
  set();
  return box;
}

export function percent(p) {
  if (p > 0.99) return "over 99%";
  if (p < 0.01) return "under 1%";
  return `${Math.round(p * 100)}%`;
}

/** Where a probability falls between "by AD 270" and "after AD 270". The middle band is "unsure". */
export function meter(probability) {
  return h("div", { class: "meter" },
    h("div", { class: "meter-track", role: "img",
      "aria-label": `${percent(probability)} chance of being written after AD 270` },
    h("span", { class: "meter-zone", title: "35% to 65% counts as unsure" }),
    h("span", { class: "meter-mark", style: { left: `${probability * 100}%` } })),
    h("div", { class: "meter-ends" }, h("span", {}, "By AD 270"), h("span", {}, "After AD 270")));
}

export function languageTag(language) {
  const key = language || "other";
  return h("span", { class: "tag" }, h("i", { class: `dot ${key}`, "aria-hidden": "true" }), LANGUAGES[key]);
}

let toastTimer;
export function toast(message) {
  const box = document.getElementById("toast");
  box.textContent = message;
  box.classList.add("visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove("visible"), 4000);
}

export function hideTooltip() {
  document.getElementById("tooltip").hidden = true;
}

/** Show `content()` beside `node` on hover and on keyboard focus. */
export function tooltip(node, content) {
  const show = (x, y) => {
    const box = document.getElementById("tooltip");
    box.replaceChildren(...content());
    box.hidden = false;
    const { width, height } = box.getBoundingClientRect();
    box.style.left = `${Math.max(8, Math.min(x + 14, window.innerWidth - width - 8))}px`;
    box.style.top = `${y - height - 12 < 8 ? y + 18 : y - height - 12}px`;
  };
  node.addEventListener("pointermove", (event) => show(event.clientX, event.clientY));
  node.addEventListener("focus", () => {
    const area = node.getBoundingClientRect();
    show(area.left + area.width / 2, area.top);
  });
  node.addEventListener("pointerleave", hideTooltip);
  node.addEventListener("blur", hideTooltip);
}

export function debounce(action, delay) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => action(...args), delay);
  };
}

// Per-browser conveniences only; the page works the same if storage is unavailable.
export function recall(key) {
  try { return localStorage.getItem(`library.${key}`); } catch { return null; }
}
export function remember(key, value) {
  try { localStorage.setItem(`library.${key}`, value); } catch { /* not essential */ }
}
