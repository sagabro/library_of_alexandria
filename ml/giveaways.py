"""Interpretable signs of a late date, meant to survive a writer imitating an older style.

Three kinds of evidence:
  * little words (particles, prepositions, conjunctions) that writers use without thinking;
  * vocabulary seen in several late authors and in no early work (a text is no older than its newest word);
  * for Greek, accentual prose rhythm (Meyer's law), which late prose writers adopted.
"""
import re
import unicodedata
from collections import defaultdict

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from library import normalize

LITTLE_WORDS = {
    "greek": ("μεν δε γαρ τε γε δη αν τοι ουν αρα καιτοι μεντοι περ ινα οπως ωστε οτι καθως διοτι εις εν εκ "
              "προς μετα συν υπο απο δια κατα περι παρα υπερ επι και αλλα ου μη εαν ει ως τις αυτος ουτος "
              "εκεινος οδε τοινυν ητοι").split(),
    "latin": ("et atque ac sed autem enim nam igitur ergo quod quia quoniam quatenus ut ne cum si non nec neque "
              "quidem uero tamen ipse ille iste hic is idem de ad in per pro apud propter ualde nimis habet "
              "scilicet uidelicet siquidem").split(),
}
LATE_AUTHORS_NEEDED = 3


def bare(words: list[str], lang: str) -> list[str]:
    """Strip accents from already-normalised words."""
    if lang != "greek":
        return words
    return [re.sub(r"[̀-ͯ’]", "", unicodedata.normalize("NFD", w)) for w in words]


class Lexicon:
    """Words that mark a text as late, learned from training authors only."""

    def __init__(self, works, lang: str, early_authors: set[str], late_authors: set[str],
                 cache: dict | None = None):
        cache = {} if cache is None else cache  # each work's vocabulary, reused between folds

        def vocabulary(work) -> set[str]:
            if work.source_url not in cache:
                cache[work.source_url] = set(normalize.bare_words(work.text, lang))
            return cache[work.source_url]

        early: set[str] = set()
        late: dict[str, set[str]] = defaultdict(set)
        for work in works:
            if work.status == "held" and work.author_key in early_authors:
                early.update(vocabulary(work))
            elif work.status == "excluded" and work.author_key in late_authors:
                for word in vocabulary(work):
                    late[word].add(work.author_key)
        self.late = {w: authors for w, authors in late.items() if w not in early and len(w) > 2}

    def rate(self, words: list[str], author: str | None = None) -> float:
        """Share of words found in enough *other* late authors, so no passage vouches for itself."""
        if not words:
            return 0.0
        hits = sum(1 for w in words
                   if len(self.late.get(w, ())) - (author in self.late.get(w, ())) >= LATE_AUTHORS_NEEDED)
        return hits / len(words)


def features(rows: list[dict], lang: str, lexicon: Lexicon) -> np.ndarray:
    names = LITTLE_WORDS[lang]
    table = np.zeros((len(rows), len(names) + 3))
    for i, row in enumerate(rows):
        words = bare(row["text"].split(), lang)
        count = max(1, len(words))
        seen = defaultdict(int)
        for word in words:
            seen[word] += 1
        table[i, :len(names)] = [seen[n] / count for n in names]
        table[i, -3] = lexicon.rate(words, row["author"])
        table[i, -2] = len(set(words)) / count  # vocabulary variety
        table[i, -1] = sum(len(w) for w in words) / count  # word length
    return table


def feature_names(lang: str) -> list[str]:
    return LITTLE_WORDS[lang] + ["[late-only words]", "[vocabulary variety]", "[word length]"]


def model():
    # Few features and strong regularisation: too little room to memorise authors.
    return make_pipeline(StandardScaler(), LogisticRegression(C=0.1, max_iter=5000))


# --- Accentual prose rhythm -----------------------------------------------------

_VOWELS = "αεηιουω"
_ACCENTS = "̀́͂"
_DIPHTHONGS = {"αι", "ει", "οι", "υι", "αυ", "ευ", "ου", "ηυ", "ωυ"}


def syllable_accents(clause: str) -> list[bool]:
    """One entry per syllable: does it carry a written accent?"""
    letters: list[list] = []  # [character, marks]
    for character in unicodedata.normalize("NFD", clause.lower()):
        if unicodedata.combining(character):
            if letters:
                letters[-1][1].add(character)
        else:
            letters.append([character, set()])
    syllables: list[bool] = []
    previous = None
    for character, marks in letters:
        if character not in _VOWELS:
            previous = None
            continue
        accented = any(m in marks for m in _ACCENTS)
        if previous and previous + character in _DIPHTHONGS and "̈" not in marks:
            syllables[-1] = syllables[-1] or accented
            previous = None
        else:
            syllables.append(accented)
            previous = character
    return syllables


def rhythm(text: str, minimum: int = 40) -> float | None:
    """Share of sentence endings with 2 or 4 unaccented syllables between the last two accents."""
    even = total = 0
    for clause in re.split(r"[.;·;·]", text):
        accented = [i for i, flag in enumerate(syllable_accents(clause)) if flag]
        if len(accented) >= 2:
            total += 1
            even += accented[-1] - accented[-2] - 1 in (2, 4)
    return even / total if total >= minimum else None
