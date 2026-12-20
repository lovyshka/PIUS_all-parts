import asyncio
import json

import pandas as pd
import streamlit as st

from app.agents.harness import DEMO, recognize
from app.agents.model import ConfigurationError, endpoint
from app.integrations.sandbox import mode
from app.repositories.db import now
from app.services.orders import confirm, preview
from app.ui.components import go, metrics, money, note, section, stamp, table, title


def new_request(db, user, role):
    state = st.session_state
    step = state.get("step", "start")
    names = {
        "start": "01   Ввод заявки",
        "edit": "02   Проверка позиций",
        "plan": "03   Подтверждение",
    }
    st.html(
        '<div class="detail">'
        + "".join(
            f'<span class="pill ok">{v}</span>'
            if k == step
            else f'<span class="subtle">{v}</span>'
            for k, v in names.items()
        )
        + "</div>"
    )
    if step == "plan":
        show_plan(db, user)
        return
    title(
        "Новая заявка" if step == "start" else "Проверка позиций",
        "Проверьте клиента, склад и желаемый срок доставки.",
    )
    clients = dict(db.execute("SELECT id,name FROM clients ORDER BY id"))
    a, b, c = st.columns([1.3, 1, 1])
    client = a.selectbox(
        "Клиент",
        clients.keys(),
        index=state.get("saved_client", 1) - 1,
        format_func=clients.get,
    )
    store = db.execute("SELECT warehouse FROM users WHERE id=?", (user,)).fetchone()[0]
    main = b.selectbox(
        "Основной склад",
        list("АБВ"),
        index="АБВ".index(store or state.get("saved_main", "А")),
        disabled=role == "delivery",
        format_func=lambda w: "Склад " + w,
    )
    hours = c.number_input(
        "Доставка через, ч",
        value=state.get("saved_hours", 6.0),
        min_value=0.25,
        max_value=24.0,
        step=0.25,
    )
    real = (
        st.radio(
            "Способ разбора",
            ["Демо без LLM", "Языковая модель"],
            horizontal=True,
            index=int(state.get("parsed_real", False)) if step == "edit" else 0,
            disabled=step == "edit",
        )
        == "Языковая модель"
    )
    info = {
        "docker": "MCP в Docker · без сети · снимок только для чтения",
        "stdio": "MCP · локальный процесс",
    }.get(mode(), "Проверьте MCP_MODE")
    if real:
        try:
            config = endpoint()
            info = config.label + "   ·   " + info
            if not config.local:
                st.warning(
                    "Удаленный API может тарифицироваться. Используйте только синтетические данные."
                )
        except ConfigurationError:
            st.warning("Проверьте настройки LLM в .env или введите позиции вручную.")
    st.caption(info)
    text = st.text_area(
        "Текст заявки",
        value=state.get("original", DEMO) if step == "edit" else DEMO,
        height=104,
        max_chars=4000,
    )
    if step == "start":
        x, y, _ = st.columns([1, 1, 2])
        parse = x.button("Распознать заявку", type="primary", width="stretch")
        manual = y.button("Ввести вручную", width="stretch")
        if parse or manual:
            with st.spinner("Сверяем товары с каталогом…"):
                rows, err = (
                    asyncio.run(recognize(db, user, text, real))
                    if parse
                    else ([], None)
                )
            state.update(
                step="edit", draft=rows, parsed_real=real, error=err, original=text
            )
            st.rerun()
        section("Как проверить пример")
        note(
            "Пример уже заполнен. Распознайте заявку, сверьте позиции и перейдите к распределению. До подтверждения товар остается свободным."
        )
        return
    if state.error:
        st.warning(state.error)
    if text != state.original:
        st.warning("Текст изменен. Повторите разбор или исправьте строки вручную.")
    products = {
        p["code"]: f"{p['name']} · {p['unit']}"
        for p in db.execute("SELECT * FROM products")
    }
    lookup = {v: k for k, v in products.items()}
    content = [(products[r["code"]], r["qty"], r["quote"]) for r in state.draft] or [
        (None, 1, "")
    ]
    frame = pd.DataFrame(
        content, columns=["Товар и единица", "Количество", "Фрагмент заявки"]
    )
    edited = st.data_editor(
        frame,
        hide_index=True,
        num_rows="dynamic",
        column_config={
            "Товар и единица": st.column_config.SelectboxColumn(
                options=list(lookup), required=True
            ),
            "Количество": st.column_config.NumberColumn(
                min_value=1, step=1, required=True
            ),
            "Фрагмент заявки": st.column_config.TextColumn(disabled=True),
        },
        key="editor",
    )
    x, y, _ = st.columns([1.2, 1, 2])
    if x.button("Рассчитать сводку", type="primary", width="stretch"):
        if edited["Количество"].isna().any() or any(
            not float(q).is_integer() for q in edited["Количество"]
        ):
            raise ValueError("Введите целое количество для каждой позиции")
        lines = [
            (lookup.get(name), int(q))
            for name, q, _ in edited.itertuples(index=False, name=None)
            if not pd.isna(q)
        ]
        at = now()
        rid = preview(db, user, client, main, at + int(hours * 3600), lines, at)
        state.update(
            step="plan",
            rid=rid,
            saved_client=client,
            saved_main=main,
            saved_hours=hours,
            original=text,
            draft=[
                dict(code=code, qty=q, quote=quote or "")
                for (code, q), quote in zip(lines, edited["Фрагмент заявки"])
            ],
        )
        st.rerun()
    y.button(
        "К вводу",
        on_click=go,
        args=("Новая заявка",),
        kwargs={"step": "start"},
        width="stretch",
    )


def show_plan(db, user):
    state = st.session_state
    rid = state.rid
    req = db.execute(
        "SELECT a.*,c.name FROM requests a JOIN clients c ON c.id=a.client WHERE a.id=?",
        (rid,),
    ).fetchone()
    plan = json.loads(req["plan"])
    rows = []
    total = 0
    stores = set()
    for item in db.execute(
        "SELECT i.*,p.name,p.unit FROM items i JOIN products p ON p.code=i.product WHERE request=?",
        (rid,),
    ):
        parts = plan[item["product"]]
        stores.update(parts)
        total += item["qty"] * item["price"] if parts else 0
        rows.append(
            [
                item["name"],
                f"{item['qty']} {item['unit']}",
                *(parts.get(w, "·") for w in "АБВ"),
                "Принято" if parts else "Отказ",
            ]
        )
    title(
        f"Сводка по заявке № {rid:04}",
        f"{req['name']}  ·  Склад {req['main']}  ·  Доставка до {stamp(req['due'])}",
    )
    if req["version"] > 1:
        st.warning("Распределение изменилось. Проверьте новую версию до подтверждения.")
    metrics(
        ("Сумма заказа", money(total), "Только принятые позиции"),
        ("Склады", len(stores), "Заданий на отгрузку"),
        ("Отказы", sum(not p for p in plan.values()), "Позиций целиком"),
    )
    section("Распределение по складам")
    table(["Товар", "Запрос", "Склад А", "Склад Б", "Склад В", "Решение"], rows)
    section("Проект ответа клиенту")
    note(" · ".join(f"{r[0]}: {r[1]} - {r[-1].lower()}" for r in rows))
    x, y, _ = st.columns([1.4, 1, 2])
    if x.button(
        "Подтвердить заявку",
        type="primary",
        width="stretch",
        key=f"confirm-{rid}-{req['version']}",
    ):
        if confirm(db, user, rid, req["version"]):
            state.step = "start"
            if total:
                go("Заказы", chosen=rid, created=rid)
            else:
                go(
                    "Обзор",
                    flash="Заявка закрыта без заказа. Отказы сохранены, ответ записан в журнал.",
                )
        st.rerun()
    y.button(
        "Изменить",
        on_click=go,
        args=("Новая заявка",),
        kwargs={"step": "edit"},
        width="stretch",
    )
