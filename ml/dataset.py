"""Turn dated works into balanced passage datasets, split by author. Labels: 0 by AD 270, 1 after it.

The standard files (train, val, test, holdout) come from the trusted collections. The plus files add the
works and documents gathered later: train_plus to train on, plus_val and plus_test to judge that material.
"""
import json
import random
from collections import Counter, defaultdict

from library import config, corpus, normalize

WINDOW = {"greek": 155, "latin": 175}  # words; measured at about 1.4 and 1.25 model tokens per word
MIN_WORDS = 40
PER_WORK = 60
PER_AUTHOR = 600  # also per group of documents (a publication volume, a region)
SPLITS = {"train": 0.8, "val": 0.1, "test": 0.1}
PLUS = {"train": "train_plus", "val": "plus_val", "test": "plus_test"}
SEED = 270


def passages(text: str, lang: str) -> list[str]:
    found = normalize.words(text, lang)
    size = WINDOW[lang]
    windows = (found[i:i + size] for i in range(0, len(found), size))
    return [" ".join(w) for w in windows if len(w) >= MIN_WORDS]


def evenly(items: list, count: int) -> list:
    if len(items) <= count:
        return items
    return [items[i * len(items) // count] for i in range(count)]


def label_of(work: corpus.Work) -> int | None:
    if work.status == "held":
        return 0
    if work.status == "excluded":
        limit = config.LATE_LATIN_LIMIT if work.lang == "latin" else config.LATE_GREEK_LIMIT
        return None if work.start > limit else 1
    return None


def _cap(groups: dict[str, list[dict]], rng: random.Random) -> dict[str, list[dict]]:
    for rows in groups.values():
        if len(rows) > PER_AUTHOR:
            rng.shuffle(rows)
            del rows[PER_AUTHOR:]
    return groups


def collect(works, lang: str, rng: random.Random) -> dict[str, list[dict]]:
    """Passages grouped by author, capped per work and per author."""
    by_author: dict[str, list[dict]] = defaultdict(list)
    for work in works:
        label = label_of(work)
        if label is None:
            continue
        for text in evenly(passages(work.text, lang), PER_WORK):
            by_author[work.author_key].append({
                "text": text, "label": label, "work": work.source_url, "author": work.author_key,
                "title": f"{work.author}, {work.title}", "genre": work.genre or "unspecified",
                "start": work.start, "end": work.end, "source": work.source,
            })
    return _cap(by_author, rng)


def collect_documents(lang: str, rng: random.Random) -> dict[str, list[dict]]:
    """Passages from dated papyri and inscriptions, grouped as they were published or found."""
    from library import documents

    groups: dict[str, list[dict]] = defaultdict(list)
    if not config.DOCUMENTS_DB.exists():
        return groups
    with documents.connect() as con:
        for doc in documents.iterate(con, lang):
            label = documents.label(doc["start"], doc["end"])
            if label is None:
                continue
            start = doc["start"] if doc["start"] is not None else doc["end"]  # an open bound takes the other
            end = doc["end"] if doc["end"] is not None else doc["start"]
            for text in evenly(passages(doc["text"], lang), PER_WORK):
                groups[doc["group_key"]].append({
                    "text": text, "label": label, "work": doc["id"], "author": doc["group_key"],
                    "title": doc["title"], "genre": doc["medium"], "start": start, "end": end,
                    "source": doc["source"], "medium": doc["medium"],
                })
    return _cap(groups, rng)


def material(row: dict) -> str:
    """Literature, literature from OCR, papyrus or inscription."""
    kind = row.get("medium", "literature")
    return f"{kind}, OCR" if "OCR" in row.get("source", "") else kind


def split_authors(by_author: dict[str, list[dict]], rng: random.Random) -> dict[str, str]:
    """Assign every author to exactly one split, aiming at 80/10/10 passages in each class."""
    assignment = {}
    for label in (0, 1):
        # An author with works on both sides of the cutoff is placed by the majority class.
        authors = sorted(
            a for a, rows in by_author.items()
            if (sum(r["label"] for r in rows) * 2 > len(rows)) == bool(label)
        )
        rng.shuffle(authors)
        authors.sort(key=lambda a: -len(by_author[a]))  # place large authors first
        total = sum(len(by_author[a]) for a in authors)
        filled = Counter()
        for author in authors:
            # The split that is furthest below its target takes the next author.
            name = max(SPLITS, key=lambda s: SPLITS[s] * total - filled[s])
            assignment[author] = name
            filled[name] += len(by_author[author])
    return assignment


def balance(rows: list[dict], cap: int | None, rng: random.Random) -> list[dict]:
    groups = {label: [r for r in rows if r["label"] == label] for label in (0, 1)}
    size = min(len(g) for g in groups.values())
    if cap:
        size = min(size, cap)
    picked = [r for g in groups.values() for r in rng.sample(g, size)]
    rng.shuffle(picked)
    return picked


def balance_materials(rows: list[dict], cap: int | None, rng: random.Random) -> list[dict]:
    """Equal early and late passages within each material, so the kind of text cannot stand in for its
    date (most late Greek here is OCR, for example). Documents get at most half of `cap`."""
    by_material = defaultdict(list)
    for row in rows:
        by_material[material(row)].append(row)
    picked = []
    for name in sorted(by_material):
        picked += balance(by_material[name], cap if cap is None or name.startswith("literature") else cap // 2,
                          rng)
    rng.shuffle(picked)
    return picked


def write(path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def read(lang: str, name: str) -> list[dict]:
    path = config.DATASETS / lang / f"{name}.jsonl"
    if not path.exists():
        raise SystemExit(f"{path} is missing. Run `python -m library dataset --lang {lang}` first.")
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


def describe(name: str, rows: list[dict]) -> None:
    for label, word in ((0, "early"), (1, "late")):
        group = [r for r in rows if r["label"] == label]
        print(f"  {name:6} {word:5} {len(group):6} passages, {len({r['work'] for r in group}):4} works, "
              f"{len({r['author'] for r in group}):4} authors")


def describe_materials(name: str, rows: list[dict]) -> None:
    for kind in sorted({material(r) for r in rows}):
        group = [r for r in rows if material(r) == kind]
        print(f"  {name:10} {kind:16} {len(group) // 2:6} passages per class, {len({r['work'] for r in group}):5} "
              f"texts, {len({r['author'] for r in group}):4} authors or groups")


def build_plus(lang: str, by_author: dict, holdout_authors: set, assignment: dict, rng: random.Random,
               max_per_class: int) -> None:
    """Write train_plus, plus_val and plus_test.

    Extra works keep their author's split. New authors and document groups are split 80/10/10 and pinned
    with the rest, except that authors of the holdout texts are never trained on. plus_val and plus_test
    hold only the new material, because val and test hold the rest.
    """
    with corpus.connect() as con:
        # Uncorrected OCR is in the library to read, but too noisy to learn from.
        extra = collect(corpus.iterate(
            con, "lang=? AND kind='extra' AND source NOT LIKE '%uncorrected OCR%'", (lang,)), lang, rng)
    documents = collect_documents(lang, rng)
    if not extra and not documents:
        return
    standard = {row["work"] for rows in by_author.values() for row in rows}
    groups = {author: list(rows) for author, rows in by_author.items()}
    for group, rows in [*extra.items(), *documents.items()]:
        groups.setdefault(group, []).extend(rows)
    _cap(groups, rng)
    newcomers = {group: rows for group, rows in groups.items() if group not in assignment}
    assignment.update({group: "test" for group in newcomers if group in holdout_authors})
    assignment.update(split_authors({g: r for g, r in newcomers.items() if g not in holdout_authors}, rng))
    chosen = defaultdict(list)
    for group, rows in groups.items():
        split = assignment[group]
        chosen[split] += [row for row in rows if split == "train" or row["work"] not in standard]
    caps = {"train": max_per_class, "val": max(1, max_per_class // 8), "test": None}
    print(f"{lang} dataset with extra works and documents")
    for split, name in PLUS.items():
        rows = balance_materials(chosen[split], caps[split], rng)
        path = config.DATASETS / lang / f"{name}.jsonl"
        if rows:
            write(path, rows)
            describe_materials(name, rows)
        else:
            path.unlink(missing_ok=True)


def build(lang: str, max_per_class: int = 8000, resplit: bool = False) -> None:
    rng = random.Random(SEED)
    with corpus.connect() as con:
        by_author = collect(corpus.iterate(con, "lang=? AND kind='collection'", (lang,)), lang, rng)
        # Test texts from other digitisation sources, never used for training.
        holdout = collect(corpus.iterate(con, "lang=? AND kind='holdout'", (lang,)), lang, rng)
    if not by_author:
        raise SystemExit(f"No dated {lang} works. Run `python -m library fetch --lang {lang}` first.")
    # Once made, the split is pinned: authors keep their place and newcomers only join the training data.
    # That keeps validation and test results comparable between experiments.
    saved = config.DATASETS / lang / "splits.json"
    pinned = saved.exists() and not resplit
    if pinned:
        assignment = json.loads(saved.read_text(encoding="utf-8"))
        assignment.update({a: "train" for a in by_author if a not in assignment})
        caps = {"train": max_per_class}
    else:
        assignment = split_authors(by_author, rng)
        caps = {"train": max_per_class, "val": max(1, max_per_class // 8), "test": None}
    print(f"{lang} dataset" + (" (validation and test unchanged)" if pinned else ""))
    for name, cap in caps.items():
        rows = [r for a, group in by_author.items() if assignment[a] == name for r in group]
        rows = balance(rows, cap, rng)
        if not rows:
            raise SystemExit(f"The {name} split lacks one of the two classes; fetch more works.")
        write(config.DATASETS / lang / f"{name}.jsonl", rows)
        describe(name, rows)
    if not pinned:
        # The holdout deliberately keeps authors the model has not trained on.
        seen = {a for a, split in assignment.items() if split != "test"}
        rows = [r for a, group in holdout.items() if a not in seen for r in group]
        path = config.DATASETS / lang / "holdout.jsonl"
        if rows:
            write(path, rows)
            describe("other", rows)
        elif path.exists():
            path.unlink()
    build_plus(lang, by_author, set(holdout), assignment, rng, max_per_class)
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(json.dumps(assignment, ensure_ascii=False, indent=0), encoding="utf-8")
