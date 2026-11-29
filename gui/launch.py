"""Start the web interface on this computer and open it in the browser."""
import socket
import threading
import time
import webbrowser

import uvicorn


def _listening(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _open_when_ready(url: str, port: int) -> None:
    for _ in range(100):
        if _listening(port):
            webbrowser.open(url)
            return
        time.sleep(0.1)


def run(port: int = 8000, open_browser: bool = True) -> None:
    if _listening(port):
        raise SystemExit(f"Port {port} is already in use. Try: python -m library gui --port {port + 1}")
    url = f"http://127.0.0.1:{port}/ui/"
    print(f"Library: {url}  (press Ctrl+C to stop)", flush=True)
    if open_browser:
        threading.Thread(target=_open_when_ready, args=(url, port), daemon=True).start()
    uvicorn.run("gui.app:app", host="127.0.0.1", port=port, log_level="warning")
