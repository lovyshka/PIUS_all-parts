"""Явный запуск реального запроса. Заказы создаются только во временной БД."""

import argparse
import asyncio
import json
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agents.harness import DEMO, recognize
from app.agents.model import ConfigurationError, endpoint
from app.repositories.db import ROOT, connect, now
from app.services.orders import confirm, preview
from scripts.init_db import initialize

USER = "Доставка А"
CASES = [
    (DEMO, [("P01", 100), ("P02", 15)]),
    (
        "Добавьте, пожалуйста, 25 упаковок сахара и 3 коробки кофе.",
        [("P03", 25), ("P01", 3)],
    ),
    ("кофе или чай", []),
]


def verify_order(db, lines, interactive):
    rid = preview(db, USER, 1, "А", now() + 21600, lines)

    def count(query):
        return db.execute(query, (rid,)).fetchone()[0]

    plan = json.loads(count("SELECT plan FROM requests WHERE id=?"))
    print("План до подтверждения:", plan)
    if (
        plan != {"P01": {"А": 60, "В": 40}, "P02": {}}
        or db.execute("SELECT count(*) FROM jobs WHERE shipped IS NULL").fetchone()[0]
    ):
        raise RuntimeError("План или начальное состояние не совпали")
    print("До подтверждения активных резервов нет")
    if not interactive:
        return
    if (
        input("Проверили план? Введите ДА для подтверждения в тестовой базе: ").strip()
        != "ДА"
    ):
        raise SystemExit("Заказ не подтвержден")
    if not confirm(db, USER, rid, 1):
        raise RuntimeError("План изменился")
    actual = [
        count(q)
        for q in (
            "SELECT count(*) FROM orders WHERE id=?",
            "SELECT amount/100 FROM orders WHERE id=?",
            "SELECT qty FROM refusals WHERE request=? AND product='P02'",
            "SELECT count(*) FROM jobs WHERE sale=?",
            "SELECT count(*) FROM (SELECT job FROM documents JOIN jobs ON id=job WHERE sale=? GROUP BY job HAVING count(*)=3)",
            "SELECT count(*) FROM messages WHERE request=? AND recipient='Клиент'",
        )
    ]
    parts = dict(
        db.execute(
            "SELECT warehouse,qty FROM reserves JOIN jobs ON jobs.id=job WHERE sale=?",
            (rid,),
        )
    )
    print(
        "Заказов, руб., отказ по чаю, заданий, комплектов, ответов:",
        actual,
        "резервы:",
        parts,
    )
    if actual != [1, 480000, 15, 2, 2, 1] or parts != {"А": 60, "В": 40}:
        raise RuntimeError("Итог не совпал")


def run(db, interactive):
    passed = True
    standard = None
    for i, (text, expected) in enumerate(CASES):
        rows, error = asyncio.run(recognize(db, USER, text, True))
        actual = [(r["code"], r["qty"]) for r in rows]
        detail = db.execute(
            "SELECT detail FROM events ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
        ok = sorted(actual) == sorted(expected) and (
            bool(rows) or "уточнить" in (error or "")
        )
        passed &= ok
        print(
            text,
            "\nОжидалось:",
            expected or "уточнение",
            "Получено:",
            actual or error,
            "\n",
            detail,
            flush=True,
        )
        if i == 0 and ok:
            standard = actual
    if standard:
        verify_order(db, standard, interactive)
    return passed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Явно разрешить возможные расходы удаленного API",
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Предложить вручную подтвердить заказ во временной БД",
    )
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    try:
        config = endpoint()
    except ConfigurationError:
        sys.exit("Проверьте настройки LLM в .env")
    if not config.local and not args.allow_remote:
        sys.exit("Для удаленного API требуется явное разрешение --allow-remote")
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "test.sqlite3"
        initialize(path)
        with closing(connect(path)) as db:
            sys.exit(0 if run(db, args.confirm) else 1)
