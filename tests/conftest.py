import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

TESTS_ROOT = Path(__file__).resolve().parent
if str(TESTS_ROOT) not in sys.path:
    sys.path.insert(0, str(TESTS_ROOT))


@pytest.fixture(autouse=True)
def _fast_inprocess_sqlite(monkeypatch):
    """Disable per-commit NTFS fsync for in-process tests; child processes keep real FULL mode."""
    from folio.storage.database import Database

    @contextmanager
    def fast_connect(self):
        conn = sqlite3.connect(self.db, timeout=20)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA synchronous=OFF")
            conn.create_function("casefold", 1, str.casefold, deterministic=True)
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    monkeypatch.setattr(Database, "connect", fast_connect)
