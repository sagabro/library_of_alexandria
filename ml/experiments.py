"""Tests of why the models fail. Test authors are never touched here.

    python -m ml.experiments --lang greek
"""
import argparse
import json
import os
import random
from collections import defaultdict

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, roc_auc_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import make_pipeline

from library import config, corpus

from . import dataset, giveaways

FOLDS = 5


def ngrams():
    return make_pipeline(
        TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), max_features=100_000, sublinear_tf=True,
                        lowercase=False),
        LogisticRegression(max_iter=2000, C=4.0))


def balanced(rows: list[dict], rng: random.Random, size: int | None = None) -> list[dict]:
    groups = [[r for r in rows if r["label"] == label] for label in (0, 1)]
    size = min([len(g) for g in groups] + ([size] if size else []))
    return [r for g in groups for r in rng.sample(g, size)]


def interval(rows: list[dict], predicted, rng: random.Random, repeats: int = 500) -> list[float]:
    """95% range of balanced accuracy when whole authors are resampled."""
    by_author = defaultdict(list)
    for row, guess in zip(rows, predicted):
        by_author[row["author"]].append((row["label"], guess))
    authors = list(by_author)
    scores = []
    for _ in range(repeats):
        pairs = [p for a in rng.choices(authors, k=len(authors)) for p in by_author[a]]
        labels, guesses = zip(*pairs)
        if len(set(labels)) == 2:
            scores.append(balanced_accuracy_score(labels, guesses))
    return [round(float(q), 3) for q in np.percentile(scores, [2.5, 97.5])]


def score(rows, probabilities) -> dict:
    labels = [r["label"] for r in rows]
    guesses = (np.asarray(probabilities) >= 0.5).astype(int)
    return {"balanced_accuracy": round(float(balanced_accuracy_score(labels, guesses)), 3),
            "roc_auc": round(float(roc_auc_score(labels, probabilities)), 3), "n": len(rows)}


def folds(rows: list[dict]):
    labels = [r["label"] for r in rows]
    groups = [r["author"] for r in rows]
    splitter = StratifiedGroupKFold(FOLDS, shuffle=True, random_state=dataset.SEED)
    for fit, held in splitter.split(rows, labels, groups):
        yield [rows[i] for i in fit], [rows[i] for i in held]


def seen_versus_unseen(rows, rng) -> dict:
    """Does the model do much better on authors it has met? Then it is learning authors, not dates."""
    seen_rows, seen_p, new_rows, new_p = [], [], [], []
    for fit, unseen in folds(rows):
        # Keep one work in five aside from every author who has several works.
        works = defaultdict(set)
        for r in fit:
            works[r["author"]].add(r["work"])
        aside = {w for names in works.values() if len(names) > 1
                 for w in rng.sample(sorted(names), max(1, len(names) // 5))}
        model = ngrams()
        train = balanced([r for r in fit if r["work"] not in aside], rng)
        model.fit([r["text"] for r in train], [r["label"] for r in train])
        for target, collected, probabilities in (
                ([r for r in fit if r["work"] in aside], seen_rows, seen_p), (unseen, new_rows, new_p)):
            collected += target
            probabilities += list(model.predict_proba([r["text"] for r in target])[:, 1])
    return {"new works by authors seen in training": score(seen_rows, seen_p),
            "authors never seen": score(new_rows, new_p)}


def author_curve(rows, rng, per_class: int = 1500) -> dict:
    """Same number of passages, different number of late authors to learn from."""
    result = {}
    for count in (4, 8, 16, None):
        collected, probabilities, sizes = [], [], []
        for repeat in range(1 if count is None else 2):
            for fit, held in folds(rows):
                late = sorted({r["author"] for r in fit if r["label"] == 1})
                keep = set(late if count is None else rng.sample(late, min(count, len(late))))
                train = balanced([r for r in fit if r["label"] == 0 or r["author"] in keep], rng, per_class)
                sizes.append((len(keep), len(train) // 2))
                model = ngrams()
                model.fit([r["text"] for r in train], [r["label"] for r in train])
                collected += held
                probabilities += list(model.predict_proba([r["text"] for r in held])[:, 1])
        name = "all" if count is None else str(count)
        result[name] = score(collected, probabilities) | {
            "late_authors": round(float(np.mean([s[0] for s in sizes])), 1),
            "passages_per_class": int(np.mean([s[1] for s in sizes]))}
    return result


def imitation(rows, lang, works, rng) -> dict:
    """Do the giveaway features catch dates that raw letter patterns miss?"""
    held_rows, letters, signs = [], [], []
    weights, cache = [], {}
    for fit, held in folds(rows):
        train = balanced(fit, rng)
        early = {r["author"] for r in fit if r["label"] == 0}
        late = {r["author"] for r in fit if r["label"] == 1}
        lexicon = giveaways.Lexicon(works, lang, early, late, cache)
        a = ngrams()
        a.fit([r["text"] for r in train], [r["label"] for r in train])
        b = giveaways.model()
        b.fit(giveaways.features(train, lang, lexicon), [r["label"] for r in train])
        held_rows += held
        letters += list(a.predict_proba([r["text"] for r in held])[:, 1])
        signs += list(b.predict_proba(giveaways.features(held, lang, lexicon))[:, 1])
        weights.append(b[-1].coef_[0])
    combined = (np.asarray(letters) + np.asarray(signs)) / 2
    mean = np.mean(weights, axis=0)
    stable = np.all(np.sign(weights) == np.sign(mean), axis=0)
    ranked = sorted(((n, round(float(w), 2)) for n, w, s in zip(giveaways.feature_names(lang), mean, stable) if s),
                    key=lambda item: item[1])
    result = {}
    for name, probabilities in (("letter patterns", letters), ("giveaway signs", signs), ("both", combined)):
        guesses = (np.asarray(probabilities) >= 0.5).astype(int)
        result[name] = score(held_rows, probabilities) | {
            "95% range": interval(held_rows, guesses, rng)}
    result["signs of a late date"] = ranked[::-1][:12]
    result["signs of an early date"] = ranked[:12]
    # Late authors who pass for early: the likely imitators.
    by_author = defaultdict(lambda: [[], [], ""])
    for row, a, b in zip(held_rows, letters, signs):
        if row["label"] == 1:
            by_author[row["author"]][0].append(a)
            by_author[row["author"]][1].append(b)
            by_author[row["author"]][2] = row["title"].split(",")[0]
    result["late authors that pass for early"] = [
        {"author": v[2], "passages": len(v[0]), "letters P(late)": round(float(np.mean(v[0])), 2),
         "signs P(late)": round(float(np.mean(v[1])), 2)}
        for v in sorted(by_author.values(), key=lambda v: np.mean(v[0]))
        if np.mean(v[0]) < 0.5]
    return result


def prose_rhythm(rows, works) -> dict:
    wanted = {r["work"] for r in rows}
    measured = []
    for work in works:
        if work.source_url in wanted:
            value = giveaways.rhythm(work.text)
            if value is not None:
                measured.append((work.author_key, (work.start + work.end) // 2,
                                 int(work.status == "excluded"), value))
    by_author = defaultdict(list)
    for author, year, label, value in measured:
        by_author[(author, label)].append((year, value))
    periods = {"before 1 BC": (-9999, 0), "AD 1-270": (1, 270), "AD 271-400": (271, 400),
               "AD 401-600": (401, 600), "after 600": (601, 9999)}
    table = {}
    for name, (low, high) in periods.items():
        # One vote per author, so a prolific writer cannot dominate a period.
        values = [np.mean([v for y, v in group if low <= y <= high])
                  for group in by_author.values() if any(low <= y <= high for y, _ in group)]
        if values:
            table[name] = {"authors": len(values), "median": round(float(np.median(values)), 3),
                           "share of authors above 0.65": round(float(np.mean(np.array(values) > 0.65)), 2)}
    labels = [key[1] for key in by_author]
    values = [np.mean([v for _, v in group]) for group in by_author.values()]
    return {"works measured": len(measured), "by period": table,
            "roc_auc early vs late (per author)": round(float(roc_auc_score(labels, values)), 3)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--lang", choices=["greek", "latin"], required=True)
    lang = parser.parse_args().lang
    os.chdir(config.ROOT)
    rng = random.Random(dataset.SEED)
    rows = dataset.read(lang, "train") + dataset.read(lang, "val")
    with corpus.connect() as con:
        works = list(corpus.iterate(con, "lang=? AND kind='collection' AND status IN ('held','excluded')",
                                    (lang,)))
    report = {}

    def record(name, value):
        report[name] = value
        print(f"\n== {name}\n{json.dumps(value, ensure_ascii=False, indent=1)}", flush=True)
        out = config.MODELS / lang / "experiments.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    record("1. more late authors", author_curve(rows, rng))
    record("2. memorising authors", seen_versus_unseen(rows, rng))
    record("3a. imitation: giveaway signs", imitation(rows, lang, works, rng))
    if lang == "greek":
        record("3b. imitation: prose rhythm", prose_rhythm(rows, works))


if __name__ == "__main__":
    main()
