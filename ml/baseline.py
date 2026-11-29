"""Character n-grams plus logistic regression: the bar the transformer has to clear."""
import json

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline

from library import config

from . import dataset, evaluate


def run(lang: str, train_data: str = "train") -> dict:
    """Training on another file (such as train_plus) is an experiment, so it is judged on validation only."""
    train = dataset.read(lang, train_data)
    model = make_pipeline(
        TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), max_features=200_000, sublinear_tf=True,
                        lowercase=False),
        LogisticRegression(max_iter=2000, C=4.0),
    )
    print(f"Baseline ({lang}): fitting on {len(train)} passages from {train_data}")
    model.fit([r["text"] for r in train], [r["label"] for r in train])
    reports = {}
    names = ["val", "plus_val"] + (["test", "holdout"] if train_data == "train" else [])
    for name in [n for n in names if (config.DATASETS / lang / f"{n}.jsonl").exists()]:
        rows = dataset.read(lang, name)
        probabilities = model.predict_proba([r["text"] for r in rows])[:, 1]
        reports[name] = evaluate.evaluate(rows, probabilities)
        evaluate.show(f"baseline trained on {train_data}, {lang}, {name}", reports[name])
    suffix = "" if train_data == "train" else f"_{train_data}"
    out = config.MODELS / lang / f"baseline_metrics{suffix}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(reports, indent=2, ensure_ascii=False), encoding="utf-8")
    return reports
