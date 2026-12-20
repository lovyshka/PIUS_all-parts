"""Локальный MCP-сервер. Путь к БД задает запускающий процесс."""

import sys
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from app.repositories.db import DB, connect

server = FastMCP("OptTrade", log_level="ERROR")
PATH = DB
Code = Annotated[str, Field(pattern=r"^P[0-9]{2}$")]


@server.tool()
def search_products(query: Annotated[str, Field(min_length=1, max_length=64)]) -> dict:
    """Найти товары по части названия."""
    with closing(connect(PATH, True)) as db:
        return {
            "products": [
                dict(r)
                for r in db.execute("SELECT code,name,unit FROM products ORDER BY code")
                if query.casefold() in r["name"].casefold()
            ][:40]
        }


@server.tool()
def get_product_details(code: Code) -> dict:
    """Прочитать карточку товара."""
    with closing(connect(PATH, True)) as db:
        row = db.execute(
            "SELECT code,name,unit,category FROM products WHERE code=?", (code,)
        ).fetchone()
        if not row:
            raise ValueError("Неизвестный товар")
        return dict(row)


@server.tool()
def get_stock(code: Code, warehouse: Literal["А", "Б", "В"]) -> dict:
    """Прочитать свободный остаток на одном складе."""
    with closing(connect(PATH, True)) as db:
        row = db.execute(
            "SELECT free FROM available WHERE product=? AND warehouse=?",
            (code, warehouse),
        ).fetchone()
        if not row:
            raise ValueError("Нет данных")
        return {"code": code, "warehouse": warehouse, "free": row[0]}


if __name__ == "__main__":
    PATH = Path(sys.argv[1])
    server.run(transport="stdio")
