"""Find more books: every source in turn, then the models judge what scholarship has not dated."""
import io
import os
import signal
import sys
import traceback
from contextlib import contextmanager, redirect_stdout

import httpx

from . import config, store


def lock_file():
    return config.DATA / "discover.pid"


def log_file():
    return config.DATA / "discover.log"


def alive(pid: int) -> bool:
    if sys.platform == "win32":  # os.kill would end the process on Windows, not just look for it
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # permission to query only
        if not handle:
            return False
        code = ctypes.c_ulong()
        found = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return bool(found) and code.value == 259  # still running
    try:
        os.kill(pid, 0)  # sends nothing; fails if there is no such process
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def running() -> int | None:
    """The process number of a search that is under way, if any."""
    try:
        pid = int(lock_file().read_text())
    except (OSError, ValueError):
        return None
    return pid if alive(pid) else None


def _interrupt(*_):
    raise KeyboardInterrupt


class _Copy(io.TextIOBase):
    """Writes to the screen and to the log the web interface shows."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, text: str) -> int:
        for stream in self.streams:
            stream.write(text)
            stream.flush()
        return len(text)


@contextmanager
def only_one():
    other = running()
    if other and other != os.getpid():
        raise SystemExit(f"A search is already running (process {other}).")
    lock_file().parent.mkdir(parents=True, exist_ok=True)
    lock_file().write_text(str(os.getpid()))
    if hasattr(signal, "SIGBREAK"):  # how the web interface asks a search to stop on Windows
        signal.signal(signal.SIGBREAK, _interrupt)
    try:
        with open(log_file(), "w", encoding="utf-8") as log, redirect_stdout(_Copy(sys.stdout, log)):
            try:
                yield
            except KeyboardInterrupt:
                print("\nStopped. Everything saved so far is kept; the next search carries on from here.")
                raise SystemExit(130)
            except BaseException:
                print(traceback.format_exc())
                raise
    finally:
        lock_file().unlink(missing_ok=True)


def _last_book() -> int:
    with store._database().get_db_cursor() as cursor:
        return cursor.execute("SELECT COALESCE(MAX(book_id), 0) FROM provenance").fetchone()[0]


def summarise(after: int) -> dict:
    """Count the books added since book number `after`."""
    with store._database().get_db_cursor() as cursor:
        rows = cursor.execute(
            "SELECT language, status, model_label FROM provenance WHERE book_id > ?", (after,)).fetchall()
    counts = {"books": len(rows), "greek": 0, "latin": 0, "held": 0, "possible": 0, "unknown": 0,
              "model: by AD 270": 0, "model: after AD 270": 0, "model: unsure": 0, "no estimate": 0}
    labels = {"estimate: written by AD 270": "model: by AD 270",
              "estimate: written after AD 270": "model: after AD 270",
              "estimate: uncertain": "model: unsure"}
    for language, status, label in rows:
        counts[language] += 1
        counts[status] += 1
        if status == "unknown":
            counts[labels.get(label, "no estimate")] += 1
    return counts


def _report(counts: dict) -> None:
    print(f"\nFound {counts['books']} new books: {counts['greek']} Greek, {counts['latin']} Latin.")
    print(f"  {counts['held']} dated by scholarship to AD 270 or earlier")
    print(f"  {counts['possible']} with a scholarly date range that straddles AD 270")
    print(f"  {counts['unknown']} without a scholarly date, of which the model says: "
          f"{counts['model: by AD 270']} by AD 270, {counts['model: after AD 270']} after, "
          f"{counts['model: unsure']} unsure, {counts['no estimate']} not estimated")


def _estimate() -> None:
    for lang in ("greek", "latin"):
        if not (config.MODELS / lang / "best").exists():
            print(f"No trained {lang} model, so no estimates. Train one with: python -m library train --lang {lang}")
            continue
        from ml import predict

        predict.score_library(lang, only_new=True)


def run(max_pages: int = 5000, max_depth: int = 8, score: bool = True) -> dict:
    from . import crawler, sources

    with only_one():
        sources.reset_failures()
        before = _last_book()
        steps = [("Greek texts listed by GLAUx", sources.fetch_glaux_extra),
                 ("Open Greek Corpus", sources.fetch_open_greek),
                 ("Latin editions", sources.fetch_latin_editions),
                 ("Web crawl", lambda: crawler.crawl(max_pages, max_depth) if max_pages else None)]
        total = len(steps) + 2
        for number, (name, step) in enumerate(steps, 1):
            print(f"\n== {number} of {total}: {name}", flush=True)
            try:
                step()
            except (httpx.HTTPError, OSError) as error:  # one source failing should not stop the others
                print(f"  {name} did not finish: {error}")
        print(f"\n== {total - 1} of {total}: adding to the library", flush=True)
        store.load_library()
        print(f"\n== {total} of {total}: asking the models about undated works", flush=True)
        if score:
            _estimate()
        else:
            print("Skipped.")
        counts = summarise(before)
        _report(counts)
    return counts
