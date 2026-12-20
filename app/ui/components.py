from datetime import datetime
from html import escape

import streamlit as st

from app.services import reports
from app.services.orders import LEVELS


def money(value):
    return f"{value / 100:,.0f} ₽".replace(",", " ")


def stamp(t):
    return datetime.fromtimestamp(t).strftime("%d.%m.%Y  %H:%M")


def title(name, sub=""):
    st.html(
        f'<div class="page-title">{escape(name)}</div><div class="subtle">{escape(sub)}</div>'
    )


def section(name):
    st.html(f'<div class="section">{escape(name)}</div>')


def metrics(*cards):
    body = "".join(
        f'<div class="metric"><div class="subtle">{escape(label)}</div><div class="value">{escape(str(value))}</div><div class="subtle">{escape(sub)}</div></div>'
        for label, value, sub in cards
    )
    st.html(f'<div class="dashboard" style="--count:{len(cards)}">{body}</div>')


def note(text):
    st.html(f'<div class="note">{escape(text)}</div>')


def table(headers, rows):
    styles = {
        "Отгружен": "ok",
        "Готово": "ok",
        "Принято": "ok",
        "В работе": "",
        "Высокий": "bad",
        "Повышенный": "warn",
        "Нет сертификата": "bad",
        "Отказ": "bad",
        "Ожидает приема": "warn",
        "Приняты": "ok",
        "Отгружено": "ok",
        "MCP": "",
        "Разбор": "ok",
        "Ошибка": "bad",
        "Подтверждение": "ok",
        "Документы": "warn",
    }

    def cell(value):
        s = escape(str(value))
        if s in styles:
            return f'<span class="pill {styles[s]}">{s}</span>'
        return s

    head = "".join(f"<th>{escape(v)}</th>" for v in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell(v)}</td>" for v in row) + "</tr>" for row in rows
    )
    if not body:
        st.caption("Нет данных для выбранных условий")
        return
    st.html(
        f'<div class="grid"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'
    )


def orders_table(rows):
    table(
        ["Заказ", "Клиент", "Срок доставки", "Сумма", "Приоритет", "Статус"],
        [
            (
                f"№ {o['id']:04}",
                o["name"],
                stamp(o["due"]),
                money(o["amount"]),
                LEVELS[o["priority"]],
                "Отгружен" if o["done"] else "В работе",
            )
            for o in rows
        ],
    )


def go(page, **values):
    st.session_state.page = page
    st.session_state.update(values)


def overview(db, user, role):
    left, right = st.columns([4, 1], vertical_alignment="center")
    with left:
        title("Обзор", "Оптовые продажи и доставка  /  Все склады")
    if role in ("delivery", "sales"):
        right.button(
            "Новая заявка",
            icon=":material/add:",
            type="primary",
            width="stretch",
            on_click=go,
            args=("Новая заявка",),
            kwargs={"step": "start"},
        )
    data = reports.overview(db)
    metrics(
        ("Продажи", money(data["revenue"]), "По отгрузкам"),
        ("Заявки", data["requests"], "За все время"),
        ("Заказы", data["orders"], "Оформлено"),
        ("Отказы", data["lost"], "Товарных позиций"),
    )
    left, right = st.columns([1.7, 1])
    sales = db.execute("""SELECT date(shipped,'unixepoch','localtime') d,sum(total) v FROM sales
                       GROUP BY d ORDER BY d DESC LIMIT 14""").fetchall()[::-1]
    if sales:
        high = max(r["v"] for r in sales) or 1
        bars = "".join(
            f'<div title="{r["d"]} · {money(r["v"])}" style="height:{100 * r["v"] / high:.2f}%"></div>'
            for r in sales
        )
        first, last = [
            datetime.fromisoformat(r["d"]).strftime("%d.%m")
            for r in (sales[0], sales[-1])
        ]
        left.html(f"""<div class="panel"><div class="detail"><b>Динамика продаж</b><span class="subtle">14 дней с отгрузками</span></div>
        <div class="chart">{bars}</div><div class="legend"><span>{first}</span><span>Максимум {money(high)}</span><span>{last}</span></div></div>""")
    stores = reports.sales_by(db, "Склад", 0, 2**40)
    bars = "".join(
        f'<div class="bar-title"><span>Склад {r["label"]}</span><b>{money(r["value"])}</b></div><div class="bar"><div style="width:{100 * r["value"] / data["revenue"]:.2f}%"></div></div>'
        for r in stores
    )
    right.html(
        f'<div class="panel"><div class="detail"><b>Доля складов</b><span class="subtle">По выручке</span></div>{bars}</div>'
    )
    section("Последние заказы")
    orders_table(reports.queue(db, False)[:6])
