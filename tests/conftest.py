import sqlite3
from datetime import date

import pytest

from app import db
from app.seed import seed


@pytest.fixture(scope="session")
def conn() -> sqlite3.Connection:
    """One seeded in-memory database shared across the test session."""
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    seed(c, today=date(2026, 7, 5))
    return c
