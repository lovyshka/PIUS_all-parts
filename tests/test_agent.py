import asyncio
import json

import httpx
import pytest

from app.agents import harness as h
from app.repositories.db import connect

D = "Доставка А"


def test_mcp(db):
    path = db.execute("pragma database_list").fetchone()[2]

    async def scenario(tools):
        manifest = json.loads((h.ROOT / "docs/stage2/mcp-manifest.json").read_text())
        exposed = await tools.session.list_tools()
        assert (
            {t.name for t in exposed.tools}
            == {t["name"] for t in manifest["tools"]}
            == h.TOOLS
        )
        assert manifest["limits"]["calls"] == h.LIMIT
        with pytest.raises(ValueError):
            await tools.call("get_stock", code="P01", warehouse="Другой")
        assert (await tools.call("get_stock", code="P01", warehouse="А")).free == 60
        assert (await tools.call("get_product_details", code="P02")).name == "Чай"
        assert (await tools.call("search_products", query="коф")).products[
            0
        ].code == "P01"
        with pytest.raises(PermissionError):
            await tools.call("write_order")
        tools.calls = h.LIMIT
        with pytest.raises(PermissionError):
            await tools.call("get_stock", code="P01", warehouse="А")

    asyncio.run(h.with_tools(path, lambda *_: None, scenario))
    import sqlite3

    ro = connect(path, True)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("update stock set quantity=0")
    ro.close()


def test_offline(db, monkeypatch):
    async def no_http(*args, **kwargs):
        raise AssertionError("Сеть в деморежиме не требуется")

    monkeypatch.setattr(httpx.AsyncClient, "post", no_http)
    draft, err = asyncio.run(h.recognize(db, D, h.DEMO + " и 25 упаковок сахара"))
    assert not err
    assert [r["qty"] for r in draft] == [100, 15, 25]
    assert all(r["quote"] in h.DEMO + " и 25 упаковок сахара" for r in draft)


@pytest.mark.parametrize("mode", ["valid", "timeout", "bad", "offline"])
def test_api(db, monkeypatch, mode):
    for key in ["BASE_URL", "MODEL", "API_KEY"]:
        monkeypatch.setenv("LLM_" + key, "test")

    async def post(self, url, **kwargs):
        assert "Петр" not in kwargs["json"]["messages"][1]["content"]
        if mode == "timeout":
            raise httpx.ReadTimeout("test")
        if mode == "offline":
            raise httpx.ConnectError("test")
        payload = [
            {"code": "P01", "qty": 100, "unit": "кор.", "quote": "100 коробок кофе"}
        ]
        if mode == "bad":
            payload[0]["qty"] = -1
        content = json.dumps({"items": payload})
        return httpx.Response(
            200,
            request=httpx.Request("POST", "https://test.invalid"),
            json={"choices": [{"message": {"content": content}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    rows, error = asyncio.run(h.recognize(db, D, "Петр просит 100 коробок кофе", True))
    assert bool(rows) == (mode == "valid")
    assert bool(error) == (mode != "valid")
