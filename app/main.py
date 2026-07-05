"""Showtime application entry point.

Run:  uvicorn app.main:app --reload
The API lives under /api; the single-page UI is served from /.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import db
from .api import router
from .seed import seed

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    """First run: create and seed the sample database so the app is usable
    immediately. A real deployment replaces this with the ingest pipeline."""
    path = db.db_path()
    if not path.exists():
        conn = db.connect(path)
        seed(conn)
        conn.close()
    yield


app = FastAPI(title="Showtime — Prop Probability Lab", version="0.1.0", lifespan=lifespan)
app.include_router(router)


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
