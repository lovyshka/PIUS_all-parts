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


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    import httpx

    for k in ("MODEL", "BASE_URL", "API_KEY", "ALLOWED_HOST"):
        monkeypatch.delenv("LLM_" + k, raising=False)
    monkeypatch.delenv("MCP_MODE", raising=False)

    async def blocked(*a, **kw):
        pytest.fail("HTTP в pytest запрещен")

    monkeypatch.setattr(httpx.AsyncClient, "send", blocked)
