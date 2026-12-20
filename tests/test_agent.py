import asyncio
import json

import httpx
import pytest

from app.agents import harness as h
from app.repositories.db import ROOT, connect

D = "Доставка А"


def test_mcp(db):
    path = db.execute("pragma database_list").fetchone()[2]

    async def scenario(tools):
        manifest = json.loads((ROOT / "docs/stage2/mcp-manifest.json").read_text())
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
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setenv("LLM_MODEL", "mock")

    async def post(self, url, **kwargs):
        assert "Петр" not in kwargs["json"]["messages"][-1]["content"]
        assert not kwargs["headers"] and url.endswith("/v1/chat/completions")
        if mode == "timeout":
            raise httpx.ReadTimeout("test")
        if mode == "offline":
            raise httpx.ConnectError("test")
        payload = [
            {"name": "кофе", "qty": 100, "unit": "кор.", "quote": "100 коробок кофе"}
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
    rows, error = asyncio.run(
        h.recognize(db, D, "Петр просит 100 коробок кофе", True, simulated=True)
    )
    assert bool(rows) == (mode == "valid")
    assert bool(error) == (mode != "valid")
    log = db.execute("select detail from events order by id desc limit 1").fetchone()[0]
    assert "Имитация LLM" in log and "Петр" not in log and "мс" in log
    assert ("MCP 1" if rows else "MCP 0") in log


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "https://example.org",
        "http://key@localhost",
        "http://localhost/v1?t=x",
        "http://localhost.evil",
        "http://localhost/v1/chat/completions",
        "http://127.0.0.1:99999",
    ],
)
def test_bad_endpoint(monkeypatch, url):
    monkeypatch.setenv("LLM_BASE_URL", url)
    monkeypatch.setenv("LLM_MODEL", "synthetic")
    with pytest.raises(h.ConfigurationError):
        h.endpoint()


def test_remote(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.org/v1")
    monkeypatch.setenv("LLM_MODEL", "synthetic")
    monkeypatch.setenv("LLM_ALLOWED_HOST", "api.example.org")
    with pytest.raises(h.ConfigurationError):
        h.endpoint()
    monkeypatch.setenv("LLM_API_KEY", "fake-token")
    c = h.endpoint()
    assert not c.local and "fake-token" not in repr(c) and "synthetic" not in c.label


def test_snapshot(db):
    from app.integrations.sandbox import snapshot

    path = db.execute("pragma database_list").fetchone()[2]
    with pytest.raises(RuntimeError):
        with snapshot(path) as file:
            ro = connect(file, True)
            assert [r[0] for r in ro.execute("select name from sqlite_master")] == [
                "products",
                "available",
            ]
            assert ro.execute("select * from available").fetchone().keys() == [
                "product",
                "warehouse",
                "free",
            ]
            ro.close()
            raise RuntimeError
    assert not file.exists()


def test_no_fallback(db, monkeypatch):
    monkeypatch.setenv("MCP_MODE", "docker")
    monkeypatch.setenv("PATH", "")
    rows, error = asyncio.run(h.recognize(db, D, h.DEMO))
    assert not rows and "Docker" in error and "ручной" in error


def test_child_timeout(db, monkeypatch):
    import mcp.client.stdio as stdio

    processes = []
    create = stdio._create_platform_compatible_process

    async def record(*args, **kwargs):
        process = await create(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(stdio, "_create_platform_compatible_process", record)
    path = db.execute("pragma database_list").fetchone()[2]
    with pytest.raises(TimeoutError):
        asyncio.run(
            h.with_tools(path, lambda *_: None, lambda _: asyncio.sleep(9), timeout=2)
        )
    assert processes and processes[0].returncode is not None


def test_offline_order(db, monkeypatch):
    from scripts.smoke_llm import verify_order

    monkeypatch.setenv("PATH", "")
    rows, error = asyncio.run(h.recognize(db, D, h.DEMO))
    assert not error
    monkeypatch.setattr("builtins.input", lambda _: "ДА")
    verify_order(db, [(r["code"], r["qty"]) for r in rows], True)


@pytest.mark.parametrize(
    "bad",
    [
        {"qty": 10, "quote": "10 коробок кофе"},
        {"name": "чай"},
        {"unit": "уп."},
        {"quote": "100 коробки кофе"},
        {"confirm": True},
    ],
)
def test_untrusted_draft(db, monkeypatch, bad):
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:9000/v1")
    monkeypatch.setenv("LLM_MODEL", "fake")
    monkeypatch.setenv("LLM_API_KEY", "test-secret")

    async def fake(*args):
        return [dict(name="кофе", qty=100, unit="кор.", quote="100 коробок кофе") | bad]

    monkeypatch.setattr(h, "remote_parse", fake)
    rows, error = asyncio.run(
        h.recognize(db, D, "100 коробок кофе", True, simulated=True)
    )
    assert not rows and "ручной" in error
    for (detail,) in db.execute(
        "select detail from events where area in ('Разбор','Ошибка')"
    ):
        assert not any(
            token in detail
            for token in ("test-secret", "localhost", "100 коробок кофе")
        )
