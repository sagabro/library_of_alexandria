"""Estimate dates for library works that have no firm scholarly date."""
import numpy as np
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from library import config, store

from . import dataset, train

PASSAGES = 40  # per work, evenly spaced


def verdict(probability_late: float) -> str:
    if probability_late <= 0.35:
        return "estimate: written by AD 270"
    if probability_late >= 0.65:
        return "estimate: written after AD 270"
    return "estimate: uncertain"


def score_library(lang: str, only_new: bool = False, variant: str | None = None) -> None:
    """`only_new` leaves earlier estimates alone and judges the works that have none.
    `variant` scores with an experiment's model, such as models/greek-plus."""
    folder = config.MODELS / (f"{lang}-{variant}" if variant else lang) / "best"
    if not folder.exists():
        raise SystemExit(f"No trained model in {folder}. Train it first, or unbundle it from the computer "
                         "that trained it.")
    database = store._database()
    # Works with a firm date ('held') keep it; the model only speaks where scholarship is silent or unsure.
    with database.get_db_cursor() as cursor:
        cursor.execute(
            """SELECT p.book_id, a.name, b.title, p.status, p.kind FROM provenance p
            JOIN books b ON b.id = p.book_id JOIN authors a ON a.id = b.author_id
            WHERE p.language = ? AND p.status IN ('unknown', 'possible')"""
            + (" AND p.model_label IS NULL" if only_new else ""), (lang,))
        targets = cursor.fetchall()
    print(f"Scoring {len(targets)} {lang} works", flush=True)
    if not targets:
        return
    tokenizer = AutoTokenizer.from_pretrained(folder)
    model = AutoModelForSequenceClassification.from_pretrained(folder).to(train.device())
    tally: dict[str, int] = {}
    for done, (book_id, author, title, status, kind) in enumerate(targets, 1):
        if done % 50 == 0:
            print(f"  {done}/{len(targets)}", flush=True)
        with database.get_db_cursor() as cursor:
            cursor.execute("SELECT body FROM chapters WHERE book_id=? ORDER BY chapter_number", (book_id,))
            text = "\n".join(row[0] for row in cursor.fetchall())
        passages = dataset.evenly(dataset.passages(text, lang), PASSAGES)
        if passages:
            probability = float(np.mean(train.predict(model, tokenizer, passages)))
            label = verdict(probability)
        else:
            probability, label = None, "estimate: too short to judge"
        with database.get_db_cursor() as cursor:
            cursor.execute("UPDATE provenance SET model_score=?, model_label=? WHERE book_id=?",
                           (probability, label, book_id))
        tally[label] = tally.get(label, 0) + 1
    for label, count in sorted(tally.items()):
        print(f"  {label}: {count}")
    print("model_score in the provenance table is the model's probability of 'after AD 270'.")
