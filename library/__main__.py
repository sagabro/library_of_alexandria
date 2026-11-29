"""Command line: python -m library fetch | crawl | discover | documents | dataset | train | score | report | gui
| check | bundle | unbundle"""
import argparse
import os
import sys
from pathlib import Path

from . import config


def report() -> None:
    from . import corpus, documents

    with corpus.connect() as con:
        query = ("SELECT lang, kind, status, COUNT(*), SUM(LENGTH(sections))/1000000.0 FROM works "
                 "GROUP BY lang, kind, status ORDER BY lang, kind, status")
        print(f"{'language':9} {'kind':11} {'status':9} {'works':>6} {'MB':>8}")
        for lang, kind, status, count, size in con.execute(query):
            print(f"{lang:9} {kind:11} {status:9} {count:6} {size:8.1f}")
    rows = documents.summary()
    if rows:
        print(f"\n{'documents (training only)':27} {'date':16} {'count':>7} {'MB':>6}")
        for medium, period, count, size in rows:
            print(f"{medium:27} {period:16} {count:7} {size:6.1f}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m library")
    commands = parser.add_subparsers(dest="command", required=True)

    fetch = commands.add_parser("fetch", help="download the trusted collections")
    fetch.add_argument("--lang", choices=["greek", "latin", "all"], default="all")
    fetch.add_argument("--limit", type=int, help="works per language, for a trial run")
    fetch.add_argument("--holdout", action="store_true", help="also fetch the GLAUx test texts")
    fetch.add_argument("--no-load", action="store_true", help="do not copy into my_library.db")

    crawl = commands.add_parser("crawl", help="crawl the allow-listed sites")
    crawl.add_argument("--max-pages", type=int, default=200)
    crawl.add_argument("--max-depth", type=int, default=3)
    crawl.add_argument("--no-load", action="store_true")

    dataset = commands.add_parser("dataset", help="build the training data")
    dataset.add_argument("--lang", choices=["greek", "latin", "all"], default="all")
    dataset.add_argument("--max-per-class", type=int, default=8000, help="training passages per class")
    dataset.add_argument("--resplit", action="store_true", help="redraw which authors are held out")

    train = commands.add_parser("train", help="train and evaluate")
    train.add_argument("--lang", choices=["greek", "latin"], required=True)
    train.add_argument("--baseline-only", action="store_true")
    train.add_argument("--max-steps", type=int, help="stop early (smoke test; saved separately)")
    train.add_argument("--epochs", type=int, default=3)
    train.add_argument("--batch-size", type=int, default=16)
    train.add_argument("--restart", action="store_true", help="ignore a saved checkpoint")
    train.add_argument("--variant", help="name an experiment; saved separately, judged on validation only")
    train.add_argument("--freeze", type=int, default=0, help="lower layers to keep fixed (0-12)")
    train.add_argument("--weight-decay", type=float, default=0.01)
    train.add_argument("--evals-per-epoch", type=int, default=1)
    train.add_argument("--train-data", default="train", help="dataset file to train on")
    train.add_argument("--fp32", action="store_true", help="no bfloat16 on NVIDIA GPUs (slower)")

    score = commands.add_parser("score", help="estimate dates for undated and crawled works")
    score.add_argument("--lang", choices=["greek", "latin", "all"], default="all")
    score.add_argument("--new", action="store_true", help="only works that have no estimate yet")
    score.add_argument("--variant", help="use models/<language>-<variant> instead of the main model")

    discover = commands.add_parser("discover", help="search every source for more books, then estimate dates")
    discover.add_argument("--max-pages", type=int, default=5000, help="web pages to crawl (0 skips the crawl)")
    discover.add_argument("--max-depth", type=int, default=8, help="links to follow from a starting page")
    discover.add_argument("--no-score", action="store_true", help="do not run the models afterwards")

    papers = commands.add_parser("documents", help="collect dated papyri (and inscriptions) as training data")
    papers.add_argument("--inscriptions", action="store_true",
                        help="also PHI inscriptions; no licence is asserted for them (see README)")
    papers.add_argument("--skip-papyri", action="store_true")
    papers.add_argument("--refresh", action="store_true", help="update the copy of papyri.info first")

    commands.add_parser("report", help="count what has been collected")
    commands.add_parser("check", help="is this computer ready to train? (GPU, PyTorch, data)")
    bundle = commands.add_parser("bundle", help="zip the training data or the trained models")
    bundle.add_argument("kind", choices=["datasets", "models"])
    unbundle = commands.add_parser("unbundle", help="unpack a zip made by `bundle` into this project")
    unbundle.add_argument("file", type=Path)

    gui = commands.add_parser("gui", help="browse the library in your web browser")
    gui.add_argument("--port", type=int, default=8000)
    gui.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    args = parser.parse_args()
    if getattr(args, "file", None):
        args.file = args.file.resolve()  # relative to where you ran it, before the move below
    if sys.platform == "win32":  # Windows consoles default to a code page without Greek
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8", errors="replace")

    os.chdir(config.ROOT)  # data_base.py uses a relative database path
    languages = ["greek", "latin"] if getattr(args, "lang", None) == "all" else [getattr(args, "lang", None)]

    if args.command == "fetch":
        from . import sources, store

        sources.reset_failures()
        if "greek" in languages:
            sources.fetch_greek(args.limit)
            if not args.limit:
                sources.fetch_patristic()
            if args.holdout:
                sources.fetch_holdout()
        if "latin" in languages:
            sources.fetch_latin(args.limit)
        report()
        if not args.no_load:
            store.load_library()
    elif args.command == "crawl":
        from . import crawler, store

        crawler.crawl(args.max_pages, args.max_depth)
        if not args.no_load:
            store.load_library()
    elif args.command == "dataset":
        from ml import dataset as builder

        for lang in languages:
            builder.build(lang, args.max_per_class, args.resplit)
    elif args.command == "train":
        from ml import baseline

        if not args.variant:
            baseline.run(args.lang, args.train_data)
        if not args.baseline_only:
            from ml import train as trainer

            trainer.run(args.lang, epochs=args.epochs, batch_size=args.batch_size,
                        max_steps=args.max_steps, restart=args.restart, variant=args.variant,
                        freeze=args.freeze, weight_decay=args.weight_decay,
                        evals_per_epoch=args.evals_per_epoch, train_data=args.train_data, fp32=args.fp32)
    elif args.command == "score":
        from ml import predict

        for lang in languages:
            predict.score_library(lang, only_new=args.new, variant=args.variant)
    elif args.command == "discover":
        from . import discover as search

        search.run(args.max_pages, args.max_depth, score=not args.no_score)
    elif args.command == "documents":
        from . import documents

        if not args.skip_papyri:
            documents.fetch_papyri(args.refresh)
        if args.inscriptions:
            documents.fetch_inscriptions()
        report()
    elif args.command == "report":
        report()
    elif args.command == "check":
        from ml import check

        sys.exit(0 if check.run() else 1)
    elif args.command in ("bundle", "unbundle"):
        from . import bundle as bundles

        bundles.make(args.kind) if args.command == "bundle" else bundles.unpack(args.file)
    elif args.command == "gui":
        from gui import launch

        launch.run(args.port, not args.no_browser)


if __name__ == "__main__":
    main()