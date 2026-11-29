"""Runs the trained models for the web interface. torch is only loaded when first needed."""
import threading

from library import config, normalize
from ml import dataset

NAMES = {"greek": "Greek", "latin": "Latin"}
RELIABLE_WORDS = 100  # the models learned from passages of about 160 words

_loaded: dict = {}
_lock = threading.Lock()


class TooShort(ValueError):
    pass


class ModelMissing(RuntimeError):
    pass


def guess_language(text: str) -> str:
    """By script: mostly Greek letters means Greek."""
    letters = [c for c in text if c.isalpha()]
    greek = sum("Ͱ" <= c <= "Ͽ" or "ἀ" <= c <= "῿" for c in letters)
    return "greek" if greek > len(letters) / 2 else "latin"


def probabilities(language: str, passages: list[str]) -> list[float]:
    """Probability of 'written after AD 270' for each passage."""
    folder = config.MODELS / language / "best"
    if not folder.exists():
        raise ModelMissing(f"There is no trained {NAMES[language]} model yet. "
                           f"Run: python -m library train --lang {language}")
    with _lock:  # one request at a time, since they share the GPU
        from ml import train

        if folder not in _loaded:
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            tokenizer = AutoTokenizer.from_pretrained(folder)
            model = AutoModelForSequenceClassification.from_pretrained(folder).to(train.device())
            _loaded[folder] = model, tokenizer
        return train.predict(*_loaded[folder], passages).tolist()


def estimate(text: str, language: str | None = None) -> dict:
    """Judge a text the same way `python -m library score` does. Nothing is saved."""
    language = language or guess_language(text)
    words = len(normalize.words(text, language))
    if words < dataset.MIN_WORDS:
        raise TooShort(f"At least {dataset.MIN_WORDS} {NAMES[language]} words are needed; found {words}.")
    from ml import predict

    every = dataset.passages(text, language)
    sample = dataset.evenly(every, predict.PASSAGES)
    scores = probabilities(language, sample)
    overall = sum(scores) / len(scores)
    warnings = []
    if words < RELIABLE_WORDS:
        warnings.append("Short passages give less reliable estimates.")
    if normalize.detect_language(text, min_words=dataset.MIN_WORDS) != language:
        warnings.append(f"This does not look like typical ancient {NAMES[language]} (verse, fragments and "
                        "other languages can all cause this), so treat the result with caution.")
    return {
        "language": language,
        "words": words,
        "probability_late": overall,
        "label": predict.verdict(overall),
        "passages_total": len(every),
        "passages": [{"probability_late": score, "preview": " ".join(passage.split()[:14])}
                     for passage, score in zip(sample, scores)],
        "warnings": warnings,
    }
