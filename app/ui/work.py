from datetime import date, datetime, timedelta

import streamlit as st
import streamlit.components.v1 as components

from app.repositories.db import require
from app.services import reports
from app.services.orders import LEVELS, progress, raise_level, set_rules
from app.ui.components import (
    metrics,
    money,
    note,
    orders_table,
    section,
    stamp,
    table,
    title,
)


def documents(db, job):
    docs = db.execute("SELECT * FROM documents WHERE job=?", (job,)).fetchall()
    if not docs:
        st.warning(
            "Нет действующего сертификата. Комплект заблокирован, уведомление записано."
        )
    for i, doc in enumerate(docs):
        with st.expander(doc["kind"]):
            components.html(doc["body"], height=330, scrolling=True)
            st.download_button(
                "Скачать HTML",
                doc["body"],
                file_name=f"{job}-{i + 1}.html",
                mime="text/html",
                key=f"doc-{job}-{i}",
            )


def orders(db, user, role):
    state = st.session_state
    queue = reports.queue(db)
    selected = state.get("chosen")
    if not selected:
        title("Заказы", "Сначала активные заказы по приоритету и сроку доставки.")
        lookup = {
            r["id"]: f"№ {r['id']:04}  ·  {r['name']}  ·  {money(r['amount'])}"
            for r in queue
        }
        n = st.selectbox(
            "Открыть заказ",
            lookup.keys(),
            index=None,
            placeholder="Найти по номеру или клиенту",
            format_func=lookup.get,
        )
        if n:
            state.chosen = n
            st.rerun()
        orders_table(queue)
        return
    order = next(r for r in queue if r["id"] == selected)
    if st.button("Все заказы", icon=":material/arrow_back:", type="tertiary"):
        state.chosen = None
        st.rerun()
    title(
        f"Заказ № {selected:04}",
        f"{order['name']}  ·  {order['region']}  ·  Доставка до {stamp(order['due'])}",
    )
    if state.pop("created", None) == selected:
        note(
            "Заявка подтверждена. Товар зарезервирован, задания созданы, ответ клиенту записан в журнал."
        )
    metrics(
        ("Сумма", money(order["amount"]), "По принятым позициям"),
        ("Приоритет", LEVELS[order["priority"]], "Очередь исполнения"),
        ("Задания", order["stores"], "По одному на склад"),
        ("Статус", "Отгружен" if order["done"] else "В работе", "По всем складам"),
    )
    section("Состав и распределение")
    parts = db.execute(
        """SELECT j.id,j.warehouse,p.name,r.qty,p.unit,r.qty*i.price total,j.shipped FROM jobs j
        JOIN reserves r ON r.job=j.id JOIN stock s ON s.lot=r.lot JOIN products p ON p.code=s.product
        JOIN items i ON i.request=j.sale AND i.product=p.code WHERE j.sale=?""",
        (selected,),
    ).fetchall()
    table(
        ["Задание", "Склад", "Товар", "Количество", "Сумма", "Статус"],
        [
            (
                f"№ {r['id']:04}",
                r["warehouse"],
                r["name"],
                f"{r['qty']} {r['unit']}",
                money(r["total"]),
                "Отгружено" if r["shipped"] else "В резерве",
            )
            for r in parts
        ],
    )
    msg = db.execute(
        "SELECT body FROM messages WHERE request=? AND recipient='Клиент'", (selected,)
    ).fetchone()[0]
    st.caption("Итог для клиента · " + msg)
    section("Документы")
    jobs = {r["id"]: r["warehouse"] for r in parts}
    for tab, j in zip(st.tabs(["Склад " + w for w in jobs.values()]), jobs):
        with tab:
            documents(db, j)
    if role in ("delivery", "sales") and order["priority"] < 3 and not order["done"]:
        with st.expander("Повысить приоритет"):
            level = st.selectbox(
                "Новый уровень", range(order["priority"] + 1, 4), format_func=LEVELS.get
            )
            reason = st.text_input("Причина изменения")
            if st.button("Сохранить повышение"):
                raise_level(db, user, selected, level, reason)
                st.rerun()


def warehouse(db, user, role):
    title("Склад", "Свободные остатки, резервирование и исполнение заказов")
    tasks, stock = st.tabs(["Задания на отгрузку", "Остатки"])
    with tasks:
        own = (
            db.execute("SELECT warehouse FROM users WHERE id=?", (user,)).fetchone()[0]
            if role == "store"
            else None
        )
        jobs = db.execute(
            """SELECT j.*,o.priority,a.due,c.name,(SELECT count(*) FROM documents d WHERE d.job=j.id) docs
           FROM jobs j JOIN orders o ON o.id=j.sale JOIN requests a ON a.id=o.id JOIN clients c ON c.id=a.client
           WHERE j.shipped IS NULL AND (? IS NULL OR j.warehouse=?) ORDER BY o.priority DESC,a.due""",
            (own, own),
        ).fetchall()
        section("К исполнению")
        table(
            ["Задание", "Склад", "Заказ", "Клиент", "Срок", "Документы"],
            [
                (
                    f"№ {j['id']:04}",
                    j["warehouse"],
                    f"№ {j['sale']:04}",
                    j["name"],
                    stamp(j["due"]),
                    "Приняты"
                    if j["accepted"]
                    else "Ожидает приема"
                    if j["docs"]
                    else "Нет сертификата",
                )
                for j in jobs
            ],
        )
        if not own:
            st.caption(
                "Для приема документов и отгрузки выберите роль сотрудника нужного склада."
            )
        for j in jobs:
            with st.expander(
                f"Склад {j['warehouse']} · Задание № {j['id']:04} · {LEVELS[j['priority']]}",
                expanded=len(jobs) <= 2,
            ):
                for name, qty, unit, lot in db.execute(
                    """SELECT p.name,r.qty,p.unit,r.lot FROM reserves r JOIN stock s ON r.lot=s.lot
                        JOIN products p ON p.code=s.product WHERE job=?""",
                    (j["id"],),
                ):
                    st.write(f"{name} · {qty} {unit} · партия {lot}")
                if own:
                    documents(db, j["id"])
                    if j["docs"] and st.button(
                        "Отгрузить товар" if j["accepted"] else "Принять документы",
                        key=f"job{j['id']}-{j['accepted']}",
                        type="primary",
                    ):
                        progress(db, user, j["id"], ship=bool(j["accepted"]))
                        st.session_state.flash = (
                            "Отгрузка учтена"
                            if j["accepted"]
                            else "Прием документов подтвержден"
                        )
                        st.rerun()
        section("Последние отгрузки")
        table(
            ["Склад", "Заказ", "Отгрузка", "Клиент"],
            [
                (r[0], r[1], stamp(r[2]), r[3])
                for r in db.execute(
                    """SELECT j.warehouse,j.sale,j.shipped,c.name
        FROM jobs j JOIN requests a ON j.sale=a.id JOIN clients c ON c.id=a.client WHERE shipped IS NOT NULL AND (? IS NULL OR j.warehouse=?) ORDER BY shipped DESC LIMIT 5""",
                    (own, own),
                )
            ],
        )
    with stock:
        wh = st.selectbox("Склад", ["Все", "А", "Б", "В"])
        rows = db.execute(
            """SELECT p.name,a.warehouse,p.unit,a.quantity,a.quantity-a.free,a.free FROM available a JOIN products p ON p.code=a.product
            WHERE ?='Все' OR warehouse=? ORDER BY p.code,warehouse""",
            (wh, wh),
        )
        table(["Товар", "Склад", "Единица", "На складе", "В резерве", "Свободно"], rows)


def analytics(db, user, role):
    title("Аналитика", "Продажи по подтвержденным отгрузкам и спрос по дате решения")
    today = date.today()
    a, b, c = st.columns(3)
    start = a.date_input(
        "Начало периода", today - timedelta(days=29), format="DD.MM.YYYY"
    )
    end = b.date_input("Конец периода", today, format="DD.MM.YYYY")
    dim = c.selectbox("Разрез продаж", list(reports.DIMENSIONS))
    if end < start:
        st.warning("Проверьте даты периода")
        return
    t1 = int(datetime.combine(start, datetime.min.time()).timestamp())
    t2 = int(datetime.combine(end + timedelta(days=1), datetime.min.time()).timestamp())
    ref = int(
        datetime.combine(
            start - (end - start) - timedelta(days=1), datetime.min.time()
        ).timestamp()
    )
    current = dict(reports.sales_by(db, dim, t1, t2))
    prev = dict(reports.sales_by(db, dim, ref, t1))
    demand = reports.demand(db, t1, t2)
    num, den = reports.k06(db)
    metrics(
        ("Продажи", money(sum(current.values())), "За выбранный период"),
        ("Отказы", sum(r["n"] for r in demand), "Товарных позиций"),
        (
            "Помощь других складов",
            f"{num / den:.1%}" if den else "Нет данных",
            "Доля при нехватке · все время",
        ),
    )
    demand_tab, sales, rank, clients = st.tabs(
        ["Спрос и закупки", "Продажи", "Рейтинг клиентов", "Клиенты"]
    )
    with demand_tab:
        section("Проверить перед закупкой")
        if demand:
            names = ", ".join(dict.fromkeys(r["name"] for r in demand))
            note(
                names
                + ". Объем отказов показывает спрос. Количество для закупки определяет руководитель."
            )
        table(
            ["Товар", "Основной склад", "Число отказов", "Неудовлетворенный спрос"],
            [(r["name"], r["main"], r["n"], f"{r['qty']} {r['unit']}") for r in demand],
        )
    with sales:
        st.caption(
            f"Сравнение с предыдущим периодом такой же длины с {stamp(ref)[:10]}"
        )
        table(
            [dim, "Текущий период", "Предыдущий", "Разница"],
            [
                (
                    key,
                    money(current.get(key, 0)),
                    money(prev.get(key, 0)),
                    money(current.get(key, 0) - prev.get(key, 0)),
                )
                for key in dict.fromkeys([*current, *prev])
            ],
        )
    with rank:
        key = dim if dim != "Клиент" else "Регион"
        table(
            [key, "Код", "Клиент", "Продажи"],
            [(r[0], r[1], r[2], money(r[3])) for r in reports.ranking(db, key, t1, t2)],
        )
    with clients:
        table(
            ["Код", "Клиент", "Регион"], db.execute("SELECT * FROM clients ORDER BY id")
        )


def settings(db, user, role):
    require(db, user, "manager")
    title("Настройки", "Правила для новых заказов. Подтвержденные резервы не меняются.")
    hours, amount = db.execute("SELECT hours,amount FROM settings").fetchone()
    h = st.number_input(
        "Высокий приоритет, если до доставки меньше часов", 1, 24, hours
    )
    value = st.number_input(
        "Повышенный приоритет, если сумма превышает порог, руб.",
        1,
        100000000,
        amount // 100,
    )
    if st.button("Сохранить правила", type="primary"):
        set_rules(db, user, h, value)
        st.success("Правила сохранены")


def journal(db, user, role):
    title("Журнал", "Действия сотрудников, разбор заявок и исходящие сообщения")
    what = st.radio(
        "Показать",
        ["Все события", "Разбор и MCP", "Исходящие сообщения"],
        horizontal=True,
    )
    if what == "Исходящие сообщения":
        table(
            ["Заявка", "Получатель", "Сообщение"],
            db.execute("SELECT * FROM messages ORDER BY request DESC LIMIT 50"),
        )
    else:
        entries = db.execute(
            """SELECT at,area,actor,detail FROM events WHERE ? OR area IN ('MCP','Разбор','Ошибка')
            ORDER BY id DESC LIMIT 60""",
            (what == "Все события",),
        )
        table(
            ["Время", "Событие", "Сотрудник", "Действие"],
            [(stamp(t), area, u, msg) for t, area, u, msg in entries],
        )
