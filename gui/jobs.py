"""Runs `python -m library discover` for the web interface, one search at a time."""
import os
import signal
import subprocess
import sys

from library import config, discover

_process: subprocess.Popen | None = None


class Busy(RuntimeError):
    pass


def command(max_pages: int) -> list[str]:
    return [sys.executable, "-u", "-m", "library", "discover", "--max-pages", str(max_pages)]


def _collect() -> None:
    """Notice when a search started here has ended (otherwise it would still look alive)."""
    if _process is not None:
        _process.poll()


def status() -> dict:
    _collect()
    log = discover.log_file()
    text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
    return {"running": discover.running() is not None, "log": text[-8000:], "wikisource": bool(config.contact())}


def start(max_pages: int) -> None:
    global _process
    _collect()
    if discover.running():
        raise Busy("A search is already running.")
    log = discover.log_file()
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("Starting…\n", encoding="utf-8")
    # Its own session, so the search carries on if the interface is closed. It writes the log itself.
    _process = subprocess.Popen(command(max_pages), cwd=config.ROOT, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    discover.lock_file().write_text(str(_process.pid))


def stop() -> bool:
    """Ask the search to stop; it keeps everything saved so far."""
    _collect()
    pid = discover.running()
    if pid is None:
        return False
    os.kill(pid, signal.SIGINT)
    return True
