"""The web interface: pages for browsing, on top of the existing library API."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

import data_base

from . import api

STATIC = Path(__file__).resolve().parent / "static"


class CheckedFiles(StaticFiles):
    """The browser asks whether a file changed before reusing it, so an updated page is never stale."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app = FastAPI(title="My Digital Library of Alexandria", docs_url=None, redoc_url=None, openapi_url=None)
# Only answer to this computer's own names, so no other website can reach the library through the browser.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.include_router(api.router)


@app.get("/")
@app.get("/ui")
def home():
    return RedirectResponse("/ui/")


app.mount("/ui", CheckedFiles(directory=STATIC, html=True))
app.mount("/", data_base.app)  # /books, /chapters and /docs work as before
