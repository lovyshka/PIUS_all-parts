"""Инициализация изолированной учебной базы."""

import argparse
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.repositories.db import DB, ROOT, connect, now
from app.services.orders import confirm, preview, progress

PRODUCTS = [
    ("Кофе", "Напитки", "кор.", 4800),
    ("Чай", "Напитки", "кор.", 2200),
    ("Сахар", "Бакалея", "уп.", 950),
    ("Какао", "Напитки", "кор.", 3600),
    ("Мука", "Бакалея", "уп.", 680),
    ("Рис", "Крупы", "уп.", 920),
    ("Гречка", "Крупы", "уп.", 820),
    ("Пшено", "Крупы", "уп.", 420),
    ("Овсянка", "Крупы", "уп.", 470),
    ("Соль", "Бакалея", "уп.", 150),
    ("Масло", "Бакалея", "кор.", 2350),
    ("Макароны", "Бакалея", "уп.", 1040),
    ("Вода", "Напитки", "уп.", 340),
    ("Сок", "Напитки", "кор.", 1420),
    ("Печенье", "Сладости", "кор.", 1650),
    ("Вафли", "Сладости", "кор.", 1320),
    ("Шоколад", "Сладости", "кор.", 3850),
    ("Мармелад", "Сладости", "кор.", 950),
    ("Зефир", "Сладости", "кор.", 1120),
    ("Конфеты", "Сладости", "кор.", 2730),
    ("Перловка", "Крупы", "уп.", 360),
    ("Кускус", "Крупы", "уп.", 560),
    ("Булгур", "Крупы", "уп.", 620),
    ("Чечевица", "Крупы", "уп.", 840),
    ("Горох", "Крупы", "уп.", 430),
    ("Фасоль", "Крупы", "уп.", 820),
    ("Крахмал", "Бакалея", "уп.", 180),
    ("Сода", "Бакалея", "уп.", 170),
    ("Уксус", "Бакалея", "кор.", 380),
    ("Кетчуп", "Бакалея", "кор.", 690),
    ("Горчица", "Бакалея", "кор.", 730),
    ("Сухари", "Бакалея", "уп.", 460),
    ("Мед", "Сладости", "кор.", 3100),
    ("Ирис", "Сладости", "кор.", 980),
    ("Джем", "Сладости", "кор.", 1340),
    ("Халва", "Сладости", "кор.", 1780),
    ("Лимонад", "Напитки", "уп.", 650),
    ("Морс", "Напитки", "кор.", 1250),
    ("Компот", "Напитки", "кор.", 1330),
    ("Квас", "Напитки", "уп.", 840),
]
CLIENTS = [
    "Вишневый сад",
    "Лавка у дома",
    "Маяк",
    "Северный рынок",
    "Точка вкуса",
    "Семь зерен",
    "Фермерский двор",
    "Липа",
    "Привоз",
    "Рассвет",
]


def populate(db):
    db.executescript((ROOT / "app/repositories/schema.sql").read_text())
    t = now()
    with db:
        db.execute("INSERT INTO settings VALUES(1,3,50000000)")
        db.executemany(
            "INSERT INTO users VALUES(?,?,NULL)",
            [("Руководитель", "manager"), ("Оптовый отдел", "sales")],
        )
        for i, name in enumerate(CLIENTS):
            db.execute(
                "INSERT INTO clients VALUES(?,?,?)",
                (
                    i + 1,
                    name,
                    ["Москва", "Тульская область", "Московская область"][i % 3],
                ),
            )
        for i, (name, group, unit, price) in enumerate(PRODUCTS, 1):
            db.execute(
                "INSERT INTO products VALUES(?,?,?,?,?)",
                (f"P{i:02}", name, group, unit, price * 100),
            )
        for idx, w in enumerate("АБВ"):
            db.execute("INSERT INTO warehouses VALUES(?,?)", (w, [1, 3, 2][idx]))
            db.execute("INSERT INTO users VALUES(?,?,?)", ("Склад " + w, "store", w))
            db.execute(
                "INSERT INTO users VALUES(?,?,?)", ("Доставка " + w, "delivery", w)
            )
            for i in range(1, len(PRODUCTS) + 1):
                code = f"P{i:02}"
                lot = f"{w}-{i:03}"
                cert = "СК-" + lot
                qty = (
                    [60, 30, 50]
                    if i == 1
                    else [5, 3, 2]
                    if i == 2
                    else [120 + (i * k) % 110 for k in (7, 13, 23)]
                )[idx]
                db.execute(
                    "INSERT INTO certificates VALUES(?,?)", (cert, t + 365 * 86400)
                )
                db.execute(
                    "INSERT INTO stock VALUES(?,?,?,?,?)", (w, code, qty, lot, cert)
                )
    for i in range(36):
        at = t - (36 - i) * 36 * 3600
        wh = "АБВ"[i % 3]
        user = "Доставка " + wh
        lines = [(f"P{3 + i % 17:02}", 12 + i % 26)]
        if i % 5 == 1:
            lines.append(("P20", 900))
        rid = preview(db, user, i % 10 + 1, wh, at + 21600, lines, at)
        confirm(db, user, rid, 1, at + 30)
        for job, store in db.execute(
            "SELECT id,warehouse FROM jobs WHERE sale=?", (rid,)
        ).fetchall():
            progress(db, "Склад " + store, job, at + 120)
            progress(db, "Склад " + store, job, at + 3600, ship=True)


def initialize(path=DB, reset=False):
    path = Path(path)
    if path.exists() and not reset:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        target = Path(tmp) / "demo.sqlite3"
        sqlite3.connect(target).close()
        db = connect(target)
        try:
            populate(db)
        finally:
            db.close()
        os.replace(target, path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--reset", action="store_true", help="Восстановить учебные данные"
    )
    initialize(reset=parser.parse_args().reset)
    print("База ОптТрейд готова")
