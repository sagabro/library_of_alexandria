"""Metrics shared by the baseline and the transformer."""
from collections import defaultdict

import numpy as np
from sklearn.metrics import balanced_accuracy_score, brier_score_loss, f1_score, roc_auc_score

from .dataset import material


def century(year: int) -> str:
    return f"{(-year - 1) // 100 + 1} BC" if year < 0 else f"{(max(year, 1) - 1) // 100 + 1} AD"


def _scores(labels, probabilities) -> dict:
    labels, probabilities = np.asarray(labels), np.asarray(probabilities)
    predicted = (probabilities >= 0.5).astype(int)
    result = {"n": len(labels), "accuracy": float((predicted == labels).mean()) if len(labels) else None}
    if len(set(labels.tolist())) == 2:
        result.update(
            balanced_accuracy=float(balanced_accuracy_score(labels, predicted)),
            f1_early=float(f1_score(labels, predicted, pos_label=0)),
            f1_late=float(f1_score(labels, predicted, pos_label=1)),
            roc_auc=float(roc_auc_score(labels, probabilities)),
            brier=float(brier_score_loss(labels, probabilities)),
        )
    return result


def by_work(rows: list[dict], probabilities) -> tuple[list[dict], list[float]]:
    grouped = defaultdict(list)
    for row, probability in zip(rows, probabilities):
        grouped[row["work"]].append((row, float(probability)))
    return ([g[0][0] for g in grouped.values()],
            [float(np.mean([p for _, p in g])) for g in grouped.values()])


def evaluate(rows: list[dict], probabilities) -> dict:
    """`probabilities` is P(late) for each row."""
    works, work_probabilities = by_work(rows, probabilities)
    breakdown = {"century": defaultdict(list), "genre": defaultdict(list), "boundary": defaultdict(list),
                 "material": defaultdict(list)}
    for row, probability in zip(rows, probabilities):
        correct = (probability >= 0.5) == bool(row["label"])
        middle = (row["start"] + row["end"]) // 2
        breakdown["century"][century(middle)].append((middle, correct))
        breakdown["genre"][row["genre"]].append((0, correct))
        breakdown["material"][material(row)].append((0, correct))
        if 200 <= middle <= 270:
            breakdown["boundary"]["200-270"].append((0, correct))
        elif 270 < middle <= 400:
            breakdown["boundary"]["271-400"].append((0, correct))
    report = {
        "passages": _scores([r["label"] for r in rows], probabilities),
        "works": _scores([r["label"] for r in works], work_probabilities),
    }
    for name, groups in breakdown.items():
        order = sorted(groups, key=lambda k: min(m for m, _ in groups[k]) if name == "century" else k)
        report[name] = {
            key: {"n": len(groups[key]), "accuracy": float(np.mean([c for _, c in groups[key]]))}
            for key in order
        }
    return report


def show(title: str, report: dict) -> None:
    print(f"\n== {title}")
    for level in ("passages", "works"):
        values = ", ".join(f"{k} {v:.3f}" if isinstance(v, float) else f"{k} {v}"
                           for k, v in report[level].items())
        print(f"  {level}: {values}")
    for name in ("boundary", "century", "genre", "material"):
        groups = report.get(name, {})
        if name == "genre":
            groups = dict(sorted(groups.items(), key=lambda item: -item[1]["n"])[:10])
        if groups and (name != "material" or len(groups) > 1):
            print(f"  accuracy by {name}: " + "; ".join(
                f"{k} {v['accuracy']:.2f} (n={v['n']})" for k, v in groups.items()))
