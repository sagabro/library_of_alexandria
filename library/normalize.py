"""Text cleaning and language detection."""
import re
import unicodedata

# Editorial sigla are deleted outright so that 'κα[ὶ]' stays one word.
_SIGLA = str.maketrans("", "", "[](){}<>⟨⟩〈〉⟦⟧⌊⌋⌈⌉†‡*|̣­")
_GREEK_WORD = re.compile(r"(?:[α-ωϝϙϛϟϡ][̀-ͯ]*)+[’]?")
_LATIN_WORD = re.compile(r"[a-z]+")
_APOSTROPHES = str.maketrans({c: "’" for c in "'ʼ᾿᾽᾽"})


def clean_text(text: str) -> str:
    """Readable form kept in the library: NFC, tidy whitespace."""
    text = unicodedata.normalize("NFC", text).replace("­", "")
    text = re.sub(r"[ \t\r\f\v ]+", " ", text)
    return re.sub(r" ?\n[ \n]*", "\n", text).strip()


def words(text: str, lang: str) -> list[str]:
    """Words as the model sees them. The same cleaning applies to early and late texts."""
    if lang == "greek":
        # Apostrophes are mapped before decomposition (U+1FBD would otherwise split apart).
        text = text.translate(_APOSTROPHES).replace("ϲ", "σ").replace("Ϲ", "Σ").lower()
        text = unicodedata.normalize("NFD", text).translate(_SIGLA)
        found = _GREEK_WORD.findall(text)
        found = [w[:-1] + "ς" if w.endswith("σ") else w for w in found]
        return [unicodedata.normalize("NFC", w) for w in found]
    if lang == "latin":
        text = text.lower().replace("æ", "ae").replace("œ", "oe")
        text = unicodedata.normalize("NFD", text).translate(_SIGLA)
        text = re.sub(r"[̀-ͯ]", "", text)
        return _LATIN_WORD.findall(text.replace("v", "u").replace("j", "i"))
    raise ValueError(f"unknown language: {lang}")


def normalize_for_model(text: str, lang: str) -> str:
    return " ".join(words(text, lang))


def bare_words(text: str, lang: str) -> list[str]:
    """Words without any accents, for matching the same passage across editions."""
    found = words(text, lang)
    if lang == "greek":
        found = [re.sub(r"[̀-ͯ’]", "", unicodedata.normalize("NFD", w)) for w in found]
    return found


_LATIN_MARKERS = frozenset(
    "et in non est ad ut cum quod sed si qui quae ex atque enim autem ac nec per etiam esse sunt".split()
)
_ENGLISH_MARKERS = frozenset("the of and is to that was with for this are".split())
_MODERN_GREEK_MARKERS = frozenset("να θα στο στη στην στον στις στους είναι δεν αυτό αυτή ήταν όμως".split())


def detect_language(text: str, min_words: int = 150) -> str | None:
    """'greek' (polytonic, not modern), 'latin', or None."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return None
    greek_share = sum("Ͱ" <= c <= "Ͽ" or "ἀ" <= c <= "῿" for c in letters) / len(letters)
    if greek_share > 0.6:
        found = words(text, "greek")
        if len(found) < min_words:
            return None
        # Breathings and circumflexes occur in polytonic Greek only.
        polytonic = sum(
            bool(re.search(r"[̓̔͂]", unicodedata.normalize("NFD", w))) for w in found
        ) / len(found)
        modern = sum(w in _MODERN_GREEK_MARKERS for w in found) / len(found)
        return "greek" if polytonic >= 0.15 and modern < 0.015 else None
    if greek_share < 0.2:
        # Raw tokens (not `words`) so that English markers are not altered by v->u folding.
        raw = re.findall(r"[a-z]+", text.lower())
        if len(raw) < min_words:
            return None
        latin = sum(w in _LATIN_MARKERS for w in raw) / len(raw)
        english = sum(w in _ENGLISH_MARKERS for w in raw) / len(raw)
        return "latin" if latin >= 0.10 and english < 0.04 else None
    return None
