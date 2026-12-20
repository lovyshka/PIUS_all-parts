import asyncio
import json
import re
from datetime import timedelta
from time import perf_counter
from typing import Literal

import httpx
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.agents.model import ConfigurationError, endpoint, remote_parse
from app.integrations.sandbox import mode, transport
from app.repositories.db import event, require

TOOLS = {"search_products", "get_product_details", "get_stock"}
LIMIT = 42
DEMO = "Добрый день! Нужно 100 коробок кофе и 15 коробок чая."
UNITS = {
    "кор.": r"кор(?:об(?:ок|ки|ка|ку))?\.?",
    "уп.": r"уп(?:аков(?:ок|ки|ка|ку))?\.?",
}
FORMS = {
    "чай": "чая",
    "сахар": "сахара",
    "мука": "муки",
    "рис": "риса",
    "кофе": "кофе",
    "вода": "воды",
    "шоколад": "шоколада",
    "гречка": "гречки",
    "сок": "сока",
}


class Product(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    code: str = Field(pattern=r"^P[0-9]{2}$")
    name: str = Field(min_length=1, max_length=64)
    unit: Literal["кор.", "уп."]


class Details(Product):
    category: str


class Results(BaseModel):
    products: list[Product] = Field(max_length=40)


class Stock(BaseModel):
    code: str = Field(pattern=r"^P[0-9]{2}$")
    warehouse: Literal["А", "Б", "В"]
    free: int = Field(ge=0, strict=True)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    code: str = Field(pattern=r"^P[0-9]{2}$")
    qty: int = Field(gt=0, le=2147483647)
    unit: Literal["кор.", "уп."]
    quote: str = Field(min_length=1, max_length=250)


class Tools:
    def __init__(self, session, log):
        self.session = session
        self.log = log
        self.calls = 0

    async def call(self, name, **args):
        if name not in TOOLS or self.calls >= LIMIT:
            self.log("MCP", "Вызов отклонен политикой доступа")
            raise PermissionError
        self.calls += 1
        self.log("MCP", f"{name} · запрос №{self.calls}")
        result = await self.session.call_tool(
            name, args, read_timeout_seconds=timedelta(seconds=3)
        )
        if result.isError:
            raise ValueError
        schema = {
            "search_products": Results,
            "get_stock": Stock,
            "get_product_details": Details,
        }[name]
        data = schema.model_validate(
            result.structuredContent or json.loads(result.content[0].text)
        )
        self.log("MCP", f"{name} · ответ проверен")
        return data


async def with_tools(path, log, callback, *, selected=None, timeout=18):
    start = perf_counter()
    selected = mode() if selected is None else selected
    with transport(path, selected) as params:
        async with asyncio.timeout(max(0, timeout - (perf_counter() - start))):
            async with stdio_client(params) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    log(
                        "MCP",
                        f"{selected} · запуск {int((perf_counter() - start) * 1000)} мс",
                    )
                    return await callback(Tools(session, log))


def local_parse(text, catalog):
    draft = []
    for p in catalog:
        name = p["name"].lower()
        forms = "|".join(map(re.escape, {name, FORMS.get(name, name)}))
        unit = UNITS[p["unit"]]
        pattern = rf"(?<![\w.,+\-])(\d+)\s*{unit}\s+(?:{forms})\b|\b(?:{forms})\s+(\d+)\s*{unit}(?!\w)"
        for m in re.finditer(pattern, text, re.I):
            draft.append(
                (
                    m.start(),
                    dict(
                        code=p["code"],
                        qty=int(m[1] or m[2]),
                        unit=p["unit"],
                        quote=m[0],
                    ),
                )
            )
    return [item for _, item in sorted(draft)]


def redact(text, catalog):
    # Внешнему сервису передаются только товарные слова, единицы и небольшие количества.
    allowed = {
        "и",
        "нужно",
        "или",
        "пожалуйста",
        "добавьте",
        "закажите",
        "еще",
        "для",
        "нам",
        "кор",
        "уп",
        "коробок",
        "коробки",
        "коробка",
        "упаковок",
        "упаковки",
        "упаковка",
    }
    allowed.update(FORMS.values())
    allowed.update(p["name"].lower() for p in catalog)

    def clean(m):
        word = m[0]
        if word.lower() in allowed or re.fullmatch(r"[0-9]{1,5}", word):
            return word
        return "…"

    return re.sub(r"\w+|[^\w\s.,]", clean, text)


def reason(exc, phase, selected):
    if isinstance(exc, BaseExceptionGroup):
        return reason(exc.exceptions[0], phase, selected)
    if isinstance(exc, ConfigurationError):
        return "Проверьте настройки LLM в .env"
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "Истекло время ожидания: " + phase
    if isinstance(exc, httpx.HTTPError):
        return "LLM недоступна или отклонила запрос"
    if phase == "MCP":
        return (
            "Нет связи с изолированным MCP. Проверьте Docker и образ"
            if selected == "docker"
            else "Нет связи с MCP. Проверьте MCP_MODE и сервер"
        )
    if phase == "уточнение":
        return "Требуется уточнить состав или количество"
    return "Не удалось проверить структуру, единицы или цитаты"


async def recognize(db, user, text, real=False, *, simulated=False):
    require(db, user, "delivery", "sales")
    start = perf_counter()
    selected = mode()
    phase = "настройки"
    calls = 0
    source = "Имитация LLM" if simulated else "LLM" if real else "Демо без LLM"
    response_ms = None

    def log(area, msg):
        with db:
            event(db, user, area, msg)

    def report(status):
        duration = int((perf_counter() - start) * 1000)
        model_time = f" · модель {response_ms} мс" if response_ms is not None else ""
        return f"{source} · {status} · MCP {calls}{model_time} · всего {duration} мс"

    async def run(tools):
        nonlocal phase, calls, response_ms
        if not 1 <= len(text) <= 4000:
            raise ValueError
        catalog = [dict(r) for r in db.execute("SELECT code,name,unit FROM products")]
        if real:
            phase = "LLM"
            t = perf_counter()
            try:
                raw = await asyncio.wait_for(
                    remote_parse(config, redact(text, catalog)), 5
                )
            finally:
                response_ms = int((perf_counter() - t) * 1000)
        else:
            phase = "разбор"
            raw = local_parse(text, catalog)
        if re.search(r"\b(или|примерно|около)\b", text, re.I) or raw == []:
            phase = "уточнение"
            raise ValueError
        phase = "проверка"
        if real:
            if not isinstance(raw, list) or not 1 <= len(raw) <= 40:
                raise ValueError
            names = {}
            for product in catalog:
                name = product["name"].casefold()
                for word in (name, FORMS.get(name, name)):
                    names[word] = product["code"]
            for item in raw:
                if not isinstance(item, dict) or set(item) != {
                    "name",
                    "unit",
                    "qty",
                    "quote",
                }:
                    raise ValueError
                name = item.pop("name")
                if not isinstance(name, str) or name.strip().casefold() not in names:
                    raise ValueError
                item["code"] = names[name.strip().casefold()]
        rows = TypeAdapter(list[Draft]).validate_python(raw)
        if not 1 <= len(rows) <= 40 or len({r.code for r in rows}) != len(rows):
            raise ValueError
        if sorted(re.findall(r"\d+", text)) != sorted(str(r.qty) for r in rows):
            raise ValueError
        for row in rows:
            product = next((p for p in catalog if p["code"] == row.code), None)
            if not product or row.unit != product["unit"]:
                raise ValueError
            # Цитата должна принадлежать исходному тексту и подтверждать все поля.
            name = product["name"].lower()
            words = set(re.findall(r"\w+", row.quote.casefold()))
            if (
                not re.search(
                    r"(?<![\w.,+\-])" + re.escape(row.quote) + r"(?!\w)", text
                )
                or re.findall(r"\d+", row.quote) != [str(row.qty)]
                or not words.intersection({name, FORMS.get(name, name)})
                or not re.search(rf"\b{UNITS[row.unit]}(?!\w)", row.quote, re.I)
            ):
                raise ValueError
            phase = "MCP"
            calls += 1
            result = await tools.call("search_products", query=product["name"])
            phase = "проверка"
            if not any(
                p.code == row.code and p.unit == row.unit for p in result.products
            ):
                raise ValueError
        return [r.model_dump() for r in rows]

    try:
        if real:
            config = endpoint()
            if not simulated:
                source = config.label
        log("Разбор", source + " · начало")
        path = db.execute("PRAGMA database_list").fetchone()[2]
        phase = "MCP"
        rows = await with_tools(path, log, run, selected=selected)
    except Exception as exc:
        why = reason(exc, phase, selected) + " · открыт ручной ввод"
        log("Ошибка", report("отклонено: " + why))
        return [], why
    log(
        "Разбор",
        report("проверено: " + ", ".join(f"{r['code']} × {r['qty']}" for r in rows)),
    )
    return rows, None
