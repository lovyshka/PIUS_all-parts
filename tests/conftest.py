import pytest

from app.repositories.db import connect
from scripts.init_db import initialize


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "test.sqlite3"
    initialize(path)
    conn = connect(path)
    yield conn
    conn.close()
