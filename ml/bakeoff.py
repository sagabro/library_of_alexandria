"""Many kinds of classifier, one question: written by AD 270, or after it?

    python -m ml.bakeoff --lang greek

Models are compared by 5-fold cross-validation in which no author is on both sides, using the training
and validation authors. The same models are also fitted on the training file alone and scored on the
validation file, to compare with the transformers. Test authors are never read here.
"""
import argparse
import json
import os
import random
import time
from collections import Counter

import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.feature_extraction.text import CountVectorizer, TfidfVectorizer
from sklearn.linear_model import LogisticRegression, SGDClassifier
from sklearn.naive_bayes import ComplementNB, MultinomialNB
from sklearn.neighbors import KNeighborsClassifier
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.svm import LinearSVC
from xgboost import XGBClassifier

from library import config, corpus

from . import dataset, evaluate, experiments, giveaways

SEED = dataset.SEED
THREADS = 4  # leave cores free for anything training on the GPU
ENSEMBLE = ["logistic regression, letters", "linear SVM, letters", "XGBoost, letters", "neural net (MLP)"]


class Features:
    """Every representation of one fit/evaluate pair, fitted on the fit rows only."""

    def __init__(self, fit: list[dict], held: list[dict], lang: str, works: list, cache: dict):
        text = [[r["text"] for r in rows] for rows in (fit, held)]
        self.labels = np.array([r["label"] for r in fit])
        counts = Counter(r["author"] for r in fit)
        weights = np.array([1 / counts[r["author"]] for r in fit])
        # Every author counts equally, and each class carries the same total weight.
        for label in (0, 1):
            weights[self.labels == label] /= weights[self.labels == label].sum()
        self.author_weights = weights * len(fit) / 2

        letters = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), max_features=100_000,
                                  sublinear_tf=True, lowercase=False)
        self.letters = [letters.fit_transform(text[0]), letters.transform(text[1])]
        words = TfidfVectorizer(ngram_range=(1, 2), max_features=100_000, sublinear_tf=True,
                                lowercase=False, token_pattern=r"\S+", min_df=2)
        self.words = [words.fit_transform(text[0]), words.transform(text[1])]
        counter = CountVectorizer(token_pattern=r"\S+", lowercase=False, min_df=2, max_features=100_000)
        self.counts = [counter.fit_transform(text[0]), counter.transform(text[1])]
        # Trees need fewer columns: the commonest letter patterns, and a compressed summary of all of them.
        top = np.argsort(-np.asarray(self.letters[0].sum(axis=0)).ravel())[:20_000]
        self.top_letters = [m[:, top] for m in self.letters]
        svd = TruncatedSVD(200, random_state=SEED)
        self.summary = [svd.fit_transform(self.letters[0]), svd.transform(self.letters[1])]
        lexicon = giveaways.Lexicon(works, lang, {r["author"] for r in fit if r["label"] == 0},
                                    {r["author"] for r in fit if r["label"] == 1}, cache)
        signs = [giveaways.features(rows, lang, lexicon) for rows in (fit, held)]
        scaler = StandardScaler()
        self.signs = [scaler.fit_transform(signs[0]), scaler.transform(signs[1])]
        compact = StandardScaler()
        joined = [np.hstack([a, b]) for a, b in zip(self.summary, self.signs)]
        self.mixed = [compact.fit_transform(joined[0]), compact.transform(joined[1])]


def boosted(**extra):
    return XGBClassifier(n_estimators=400, max_depth=4, learning_rate=0.05, subsample=0.8,
                         reg_lambda=2.0, tree_method="hist", n_jobs=THREADS, random_state=SEED, **extra)


# name -> (which features, estimator factory, extra fit options)
MODELS = {
    "naive Bayes, words": ("counts", lambda: MultinomialNB(alpha=0.1), None),
    "naive Bayes, letters": ("letters", lambda: ComplementNB(alpha=0.1), None),
    "logistic regression, signs only": ("signs", lambda: LogisticRegression(C=0.1, max_iter=5000), None),
    "logistic regression, words": ("words", lambda: LogisticRegression(C=4.0, max_iter=3000), None),
    "logistic regression, letters": ("letters", lambda: LogisticRegression(C=4.0, max_iter=3000), None),
    "logistic regression, equal authors": (
        "letters", lambda: LogisticRegression(C=4.0, max_iter=3000), "author_weights"),
    "linear SVM, letters": ("letters", lambda: LinearSVC(C=0.5), None),
    "linear SVM, equal authors": ("letters", lambda: LinearSVC(C=0.5), "author_weights"),
    "SGD, letters": ("letters", lambda: SGDClassifier(loss="modified_huber", alpha=1e-5, random_state=SEED),
                     None),
    "nearest neighbours": ("summary", lambda: KNeighborsClassifier(25, metric="cosine", weights="distance"),
                           None),
    "random forest": ("mixed", lambda: RandomForestClassifier(300, min_samples_leaf=5, n_jobs=THREADS,
                                                              random_state=SEED), None),
    "extra trees": ("mixed", lambda: ExtraTreesClassifier(300, min_samples_leaf=5, n_jobs=THREADS,
                                                          random_state=SEED), None),
    "gradient boosting": ("mixed", lambda: HistGradientBoostingClassifier(
        max_iter=300, learning_rate=0.05, max_leaf_nodes=15, l2_regularization=2.0, random_state=SEED), None),
    "XGBoost, summary + signs": ("mixed", boosted, None),
    "XGBoost, letters": ("top_letters", lambda: boosted(colsample_bytree=0.3), None),
    "neural net (MLP)": ("mixed", lambda: MLPClassifier((128,), alpha=1.0, batch_size=128, max_iter=60,
                                                        early_stopping=False, random_state=SEED), None),
}


def probabilities(model, matrix) -> np.ndarray:
    if hasattr(model, "predict_proba"):
        return model.predict_proba(matrix)[:, 1]
    return 1 / (1 + np.exp(-2 * model.decision_function(matrix)))  # SVM margin on a 0-1 scale


def run_pair(fit, held, lang, works, cache) -> dict[str, np.ndarray]:
    features = Features(fit, held, lang, works, cache)
    result = {}
    for name, (kind, build, weighting) in MODELS.items():
        train, test = getattr(features, kind)
        model = build()
        options = {"sample_weight": features.author_weights} if weighting else {}
        started = time.monotonic()
        model.fit(train, features.labels, **options)
        result[name] = probabilities(model, test)
        print(f"    {name}: {time.monotonic() - started:.0f}s", flush=True)
    result["ensemble of four"] = np.mean([result[n] for n in ENSEMBLE], axis=0)
    return result


def summarise(rows, predicted, rng) -> dict:
    report = evaluate.evaluate(rows, predicted)
    guesses = (np.asarray(predicted) >= 0.5).astype(int)
    return {"passages": round(report["passages"]["balanced_accuracy"], 3),
            "range": experiments.interval(rows, guesses, rng),
            "works": round(report["works"]["balanced_accuracy"], 3),
            "200-270": report["boundary"].get("200-270"), "271-400": report["boundary"].get("271-400")}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--lang", choices=["greek", "latin"], required=True)
    lang = parser.parse_args().lang
    os.chdir(config.ROOT)
    train, val = dataset.read(lang, "train"), dataset.read(lang, "val")
    with corpus.connect() as con:
        works = list(corpus.iterate(con, "lang=? AND kind='collection' AND status IN ('held','excluded')",
                                    (lang,)))
    cache: dict = {}
    rows, collected = [], {}
    for number, (fit, held) in enumerate(experiments.folds(train + val), 1):
        print(f"  fold {number}/{experiments.FOLDS}", flush=True)
        fold = run_pair(experiments.balanced(fit, random.Random(SEED + number)), held, lang, works, cache)
        rows += held
        for name, values in fold.items():
            collected.setdefault(name, []).extend(values)
    print("  training file -> validation file", flush=True)
    fixed = run_pair(train, val, lang, works, cache)

    report = {name: {"cross-validation": summarise(rows, values, random.Random(SEED)),
                     "validation": summarise(val, fixed[name], random.Random(SEED))}
              for name, values in collected.items()}
    report = dict(sorted(report.items(), key=lambda item: -item[1]["cross-validation"]["passages"]))
    out = config.MODELS / lang / "bakeoff.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    np.savez_compressed(config.MODELS / lang / "bakeoff_validation.npz", **{
        name: values for name, values in fixed.items()})
    print(f"\n{'model':38} {'cross-val':>9} {'95% range':>15} {'works':>6} {'val file':>9}")
    for name, result in report.items():
        cv = result["cross-validation"]
        print(f"{name:38} {cv['passages']:9.3f} {str(cv['range']):>15} {cv['works']:6.3f} "
              f"{result['validation']['passages']:9.3f}")


if __name__ == "__main__":
    main()
