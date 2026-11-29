// What pages share about moving between them.

export const session = { libraryHash: "#/library", libraryScroll: 0 };

/** Show `hash` afresh, after the library has changed. main.js listens for this. */
export function refresh(hash) {
  window.dispatchEvent(new CustomEvent("library:refresh", { detail: hash }));
}
