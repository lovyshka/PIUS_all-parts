import json
import sqlite3

from app.repositories.db import event, now, require
from app.services.documents import issue

LEVELS = {1: "Обычный", 2: "Повышенный", 3: "Высокий"}


def priority(seconds, amount, hours=3, threshold=50000000):
    return 3 if seconds < hours * 3600 else 2 if amount > threshold else 1


def validate(db, lines, created, due):
    if not 0 < due - created <= 86400:
        raise ValueError("Укажите срок в пределах следующих 24 часов")
    if not 1 <= len(lines) <= 40:
        raise ValueError("Укажите от 1 до 40 позиций")
    catalog = {p["code"]: p["price"] for p in db.execute("SELECT * FROM products")}
    seen = set()
    for product, qty in lines:
        if product not in catalog or product in seen:
            raise ValueError("Проверьте неизвестные или повторяющиеся товары")
        if type(qty) is not int or qty <= 0 or qty > 2**31 - 1:
            raise ValueError("Укажите положительное целое количество")
        seen.add(product)
    return catalog


def inventory(db):
    return db.execute("""SELECT a.*,w.hours FROM available a
                         JOIN warehouses w ON w.code=a.warehouse""").fetchall()


def allocate(db, lines, main, seconds):
    for attempt in range(4):
        try:
            rows = inventory(db)
            known = {(r["product"], r["warehouse"]) for r in rows}
            warehouses = [r[0] for r in db.execute("SELECT code FROM warehouses")]
            if not rows or any(
                (code, w) not in known for code, _ in lines for w in warehouses
            ):
                raise ConnectionError
            break
        except (sqlite3.OperationalError, ConnectionError):
            if attempt == 3:
                raise ConnectionError(
                    "Склад недоступен. Повторите расчет позже."
                ) from None
    plan = {}
    for code, qty in lines:
        stocks = [
            r for r in rows if r["product"] == code and r["hours"] * 3600 <= seconds
        ]
        stocks.sort(key=lambda r: (r["warehouse"] != main, -r["free"], r["warehouse"]))
        left = qty
        parts = {}
        for row in stocks:
            take = min(left, row["free"])
            if take > 0:
                parts[row["warehouse"]] = take
                left -= take
            if left == 0:
                break
        plan[code] = {} if left else parts
    return plan


def preview(db, user, client, main, due, lines, at=None):
    actor = require(db, user, "delivery", "sales")
    at = at or now()
    if actor["role"] == "delivery":
        main = actor["warehouse"]
    if not db.execute("SELECT 1 FROM warehouses WHERE code=?", (main,)).fetchone():
        raise ValueError("Укажите основной склад")
    prices = validate(db, lines, at, due)
    plan = allocate(db, lines, main, due - at)
    with db:
        rid = db.execute(
            """INSERT INTO requests(client,author,main,created,due,plan)
          VALUES(?,?,?,?,?,?)""",
            (client, user, main, at, due, json.dumps(plan)),
        ).lastrowid
        db.executemany(
            "INSERT INTO items VALUES(?,?,?,?)",
            [(rid, c, q, prices[c]) for c, q in lines],
        )
        event(db, user, "Заявка", f"№{rid} · Сводка подготовлена", at)
    return rid


def confirm(db, user, rid, version, at=None):
    require(db, user, "delivery", "sales")
    at = at or now()
    with db:
        db.execute("BEGIN IMMEDIATE")
        req = db.execute(
            "SELECT * FROM requests WHERE id=? AND author=?", (rid, user)
        ).fetchone()
        if not req:
            raise PermissionError("Заявка другого диспетчера")
        if req["version"] != version:
            raise ValueError("Версия устарела. Обновите сводку.")
        if req["confirmed"]:
            return True
        items = db.execute(
            """SELECT i.*,p.name,p.unit FROM items i JOIN products p
                             ON p.code=i.product WHERE request=?""",
            (rid,),
        ).fetchall()
        lines = [(r["product"], r["qty"]) for r in items]
        if req["due"] <= at:
            raise ValueError("Срок истек. Создайте заявку с новым сроком.")
        plan = allocate(db, lines, req["main"], req["due"] - at)
        if plan != json.loads(req["plan"]):
            db.execute(
                "UPDATE requests SET version=version+1,plan=? WHERE id=?",
                (json.dumps(plan), rid),
            )
            event(
                db,
                user,
                "Сверка",
                f"№{rid} · План изменен, требуется подтверждение",
                at,
            )
            return False
        total = 0
        by_store = {}
        message = []
        for item in items:
            code = item["product"]
            parts = plan[code]
            if parts:
                total += item["price"] * item["qty"]
                for wh, q in parts.items():
                    by_store.setdefault(wh, []).append((code, q))
            else:
                db.execute(
                    "INSERT INTO refusals VALUES(?,?,?)", (rid, code, item["qty"])
                )
            status = "принято" if parts else "отказ"
            message.append(f"{item['name']} · {item['qty']} {item['unit']} - {status}")
        if by_store:
            h, limit = db.execute("SELECT hours,amount FROM settings").fetchone()
            level = priority(req["due"] - at, total, h, limit)
            db.execute("INSERT INTO orders VALUES(?,?,?)", (rid, total, level))
            for wh, parts in by_store.items():
                job = db.execute(
                    "INSERT INTO jobs(sale,warehouse) VALUES(?,?)", (rid, wh)
                ).lastrowid
                for code, q in parts:
                    row = db.execute(
                        """SELECT lot FROM available WHERE product=?
                        AND warehouse=? AND free>=?""",
                        (code, wh, q),
                    ).fetchone()
                    if not row:
                        raise ValueError("Конфликт резерва. Повторите сверку.")
                    db.execute("INSERT INTO reserves VALUES(?,?,?)", (job, row[0], q))
                issue(db, user, job, at)
        # При расчете K06 исключаем резерв текущей заявки из уже занятых единиц.
        shortage = []
        for code, q in lines:
            free = db.execute(
                "SELECT free FROM available WHERE product=? AND warehouse=?",
                (code, req["main"]),
            ).fetchone()[0]
            if free + plan[code].get(req["main"], 0) < q:
                shortage.append(code)
        db.execute(
            "UPDATE requests SET confirmed=?,shortage=? WHERE id=?",
            (at, json.dumps(shortage), rid),
        )
        db.execute(
            "INSERT INTO messages VALUES(?,?,?)", (rid, "Клиент", " · ".join(message))
        )
        event(
            db,
            user,
            "Подтверждение",
            f"№{rid} · Версия {version} · Заданий {len(by_store)}",
            at,
        )
        return True


def set_rules(db, user, hours, rubles):
    require(db, user, "manager")
    if hours <= 0 or rubles <= 0:
        raise ValueError("Нужны положительные пороги")
    with db:
        db.execute("UPDATE settings SET hours=?,amount=?", (hours, rubles * 100))
        event(db, user, "Правила", f"{hours} ч · {rubles} руб.")


def raise_level(db, user, sale, level, reason):
    require(db, user, "delivery", "sales")
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT priority FROM orders WHERE id=? AND
           EXISTS(SELECT 1 FROM jobs WHERE sale=? AND shipped IS NULL)""",
            (sale, sale),
        ).fetchone()
        if not row or level not in LEVELS or level <= row[0] or not reason.strip():
            raise ValueError("Выберите более высокий приоритет и укажите причину")
        db.execute("UPDATE orders SET priority=? WHERE id=?", (level, sale))
        event(
            db,
            user,
            "Приоритет",
            f"№{sale} · {LEVELS[row[0]]} → {LEVELS[level]} · {reason.strip()}",
        )


def progress(db, user, job, at=None, *, ship=False):
    actor = require(db, user, "store")
    at = at or now()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM jobs WHERE id=? AND warehouse=?", (job, actor["warehouse"])
        ).fetchone()
        if not row:
            raise PermissionError("Задание другого склада")
        if row["shipped"] or (row["accepted"] and not ship):
            return
        if ship and not row["accepted"]:
            raise ValueError("Сначала примите документы")
        if not ship:
            if (
                db.execute(
                    "SELECT COUNT(*) FROM documents WHERE job=?", (job,)
                ).fetchone()[0]
                != 3
            ):
                raise ValueError("Нет полного комплекта документов")
            db.execute("UPDATE jobs SET accepted=? WHERE id=?", (at, job))
            status = "Документы приняты"
        else:
            for lot, qty in db.execute(
                "SELECT lot,qty FROM reserves WHERE job=?", (job,)
            ):
                db.execute(
                    "UPDATE stock SET quantity=quantity-? WHERE lot=?", (qty, lot)
                )
            db.execute("UPDATE jobs SET shipped=? WHERE id=?", (at, job))
            status = "Отгружено"
        event(db, user, "Склад", f"Задание №{job} · {status}", at)
