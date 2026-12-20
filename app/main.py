"""Локальная точка входа для Streamlit."""

import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.repositories.db import DB, ROOT, connect, event, restrict_inventory
from app.ui.components import go, note, overview
from app.ui.intake import new_request
from app.ui.work import analytics, journal, orders, settings, warehouse

st.set_page_config(
    page_title="ОптТрейд · Продажи", layout="wide", initial_sidebar_state="expanded"
)
load_dotenv(ROOT / ".env")
st.html(ROOT / "app/ui/theme.css")
state = st.session_state
if not DB.exists():
    st.error("Для подготовки данных выполните python3 scripts/init_db.py")
    st.stop()


def change_role():
    for k in list(state):
        if k not in ("role", "team", "wh"):
            del state[k]


def menu():
    with st.sidebar:
        st.html(
            """<div class="brand"><div class="symbol"><i></i><i></i><i></i></div>ОптТрейд</div>"""
        )
        pages = {
            "Обзор": ("space_dashboard", overview),
            "Новая заявка": ("add_circle", new_request),
            "Заказы": ("receipt_long", orders),
            "Склад": ("warehouse", warehouse),
            "Аналитика": ("bar_chart", analytics),
            "Настройки": ("tune", settings),
            "Журнал": ("history", journal),
        }
        roles = {
            "Диспетчер": "delivery",
            "Руководитель": "manager",
            "Сотрудник склада": "store",
        }
        current = roles[state.get("role", "Диспетчер")]
        state.setdefault("page", "Обзор")
        st.html('<div class="micro">Рабочее место</div>')
        for name, (icon, _) in pages.items():
            if (
                name == "Настройки"
                and current != "manager"
                or name == "Новая заявка"
                and current != "delivery"
            ):
                continue
            st.button(
                name,
                icon=f":material/{icon}:",
                key="nav" + name,
                width="stretch",
                type="primary" if name == state.page else "secondary",
                on_click=go,
                args=(name,),
                kwargs={"chosen": None, "step": "start"},
            )
        st.divider()
        st.html('<div class="micro">Демонстрация</div>')
        role = roles[
            st.selectbox("Роль", list(roles), key="role", on_change=change_role)
        ]
        if role == "delivery":
            team = st.selectbox(
                "Отдел",
                ["Доставка", "Оптовые продажи"],
                key="team",
                on_change=change_role,
            )
            if team == "Оптовые продажи":
                role = "sales"
        user = "Руководитель" if role == "manager" else "Оптовый отдел"
        if role in ("delivery", "store"):
            wh = st.selectbox(
                "Закрепленный склад", list("АБВ"), key="wh", on_change=change_role
            )
            user = ("Склад " if role == "store" else "Доставка ") + wh
        return pages[state.page][1], user, role


page, user, role = menu()
with closing(connect()) as db:
    restrict_inventory(db, user)
    if state.get("flash"):
        note(state.pop("flash"))
    try:
        page(db, user, role)
    except (ValueError, PermissionError, ConnectionError, sqlite3.Error) as exc:
        msg = (
            str(exc)
            if not isinstance(exc, sqlite3.Error)
            else "Не удалось сохранить данные. Повторите операцию."
        )
        with db:
            event(db, user, "Ошибка", msg)
        st.error(msg)
