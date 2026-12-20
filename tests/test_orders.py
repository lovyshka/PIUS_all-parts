import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.repositories.db import connect, now
from app.services import orders as o

D = "Доставка А"
M = "Руководитель"
MIX = [("P01", 100), ("P02", 15)]


def draft(db, lines=MIX):
    return o.preview(db, D, 1, "Б", now() + 21600, lines)


def get(db, sql, *params):
    return db.execute(sql, params).fetchone()[0]


def test_demo_and_retry(db):
    n = draft(db)
    assert json.loads(get(db, "select plan from requests where id=?", n)) == {
        "P01": {"А": 60, "В": 40},
        "P02": {},
    }
    for _ in range(100):
        assert o.confirm(db, D, n, 1)
    assert get(db, "select amount from orders where id=?", n) == 48000000
    assert get(db, "select count(*) from jobs where sale=?", n) == 2
    assert (
        get(db, "select count(*) from documents join jobs on job=id where sale=?", n)
        == 6
    )
    assert get(db, "select count(*) from messages where request=?", n) == 1
    assert get(db, "select qty from refusals where request=?", n) == 15
    assert get(db, "select sum(free) from available where product='P01'") == 40
    assert not db.execute("pragma foreign_key_check").fetchall()


def test_single(db):
    n = draft(db, [("P01", 60)])
    assert o.confirm(db, D, n, 1)
    job = get(db, "select id from jobs where sale=?", n)
    assert get(db, "select count(*) from jobs where sale=?", n) == 1
    with pytest.raises(PermissionError):
        o.progress(db, D, job)
    with pytest.raises(PermissionError):
        o.progress(db, "Склад Б", job)
    with pytest.raises(ValueError):
        o.progress(db, "Склад А", job, ship=True)
    for _ in range(2):
        o.progress(db, "Склад А", job)
    assert not get(db, "select shipped from jobs where id=?", job)
    for _ in range(2):
        o.progress(db, "Склад А", job, ship=True)
    assert get(db, "select sum(qty) from sales where sale=?", n) == 60
    assert (
        get(db, "select free from available where product='P01' and warehouse='А'") == 0
    )


def test_full_decline(db):
    n = draft(db, [("P02", 15)])
    assert o.confirm(db, D, n, 1)
    for table, key in [("orders", "id"), ("jobs", "sale")]:
        assert not get(db, f"select count(*) from {table} where {key}=?", n)
    assert get(db, "select qty from refusals where request=?", n) == 15
    assert "отказ" in get(db, "select body from messages where request=?", n)


@pytest.mark.parametrize(
    "lines",
    [
        [("P01", 1)] * 41,
        [],
        [("P01", 0)],
        [("P01", -2)],
        [("P01", 1.2)],
        [("P99", 1)],
        [("P01", 3)] * 2,
    ],
)
def test_bad_input(db, lines):
    with pytest.raises(ValueError):
        draft(db, lines)


def test_window(db):
    for seconds in (0, 86401):
        with pytest.raises(ValueError):
            o.validate(db, MIX, 0, seconds)
    o.validate(db, MIX, 0, 86400)
    assert o.allocate(db, MIX, "А", 3600)["P01"] == {}
    with db:
        db.execute("update stock set quantity=50 where warehouse='Б' and product='P01'")
    assert o.allocate(db, MIX, "А", 21600)["P01"] == {"А": 60, "Б": 40}


def test_concurrent(db):
    ids = [draft(db, [("P01", 100)]) for _ in range(2)]
    path = get(db, "select file from pragma_database_list where name='main'")
    ready = Barrier(2)

    def run(n):
        conn = connect(path)
        try:
            ready.wait(timeout=5)
            return o.confirm(conn, D, n, 1)
        finally:
            conn.close()

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, ids)) == [False, True]
    assert get(db, "select sum(free) from available where product='P01'") == 40


def test_replan(db):
    n = draft(db)
    with db:
        db.execute("update stock set quantity=20 where warehouse='В' and product='P01'")
    assert not o.confirm(db, D, n, 1)
    assert get(db, "select count(*) from refusals where request=?", n) == 0
    with pytest.raises(ValueError):
        o.confirm(db, D, n, 1)
    assert o.confirm(db, D, n, 2)
    assert get(db, "select count(*) from jobs where sale=?", n) == 3


def test_no_stock_service(db, monkeypatch):
    n = draft(db)
    calls = []

    def offline(db):
        calls.append(1)
        raise ConnectionError

    monkeypatch.setattr(o, "inventory", offline)
    with pytest.raises(ConnectionError):
        o.confirm(db, D, n, 1)
    assert len(calls) == 4
    assert get(db, "select confirmed from requests where id=?", n) is None


def test_priority_and_access(db):
    assert [
        o.priority(s, a)
        for s, a in [(10800, 50000000), (10800, 50000001), (10799, 50000001)]
    ] == [1, 2, 3]
    for actor in [D, "Оптовый отдел"]:
        with pytest.raises(PermissionError):
            o.set_rules(db, actor, 3, 2000)
    o.set_rules(db, M, 3, 450000)
    n = draft(db)
    o.confirm(db, D, n, 1)
    assert get(db, "select priority from orders where id=?", n) == 2
    for level, reason in [(3, " "), (1, "Ошибка")]:
        with pytest.raises(ValueError):
            o.raise_level(db, D, n, level, reason)
    o.raise_level(db, D, n, 3, "Срочно")
    assert get(db, "select detail from events where area='Приоритет'").endswith(
        "Срочно"
    )
    assert get(db, "select sum(free) from available where product='P01'") == 40


def test_certificate(db):
    with db:
        db.execute(
            "update stock set certificate=NULL where warehouse='В' and product='P01'"
        )
    n = draft(db)
    o.confirm(db, D, n, 1)
    assert (
        get(db, "select count(*) from documents join jobs on job=id where sale=?", n)
        == 3
    )
    job = get(db, "select id from jobs where sale=? and warehouse='В'", n)
    with pytest.raises(ValueError):
        o.progress(db, "Склад В", job)
    assert get(db, "select count(*) from messages where request=?", n) == 2


def test_reports(db):
    from app.services import reports

    before = reports.k06(db)

    n = draft(db)
    o.confirm(db, D, n, 1)
    assert reports.demand(db, 0, now() + 1)[0]["name"] == "Чай"
    for job, wh in db.execute(
        "SELECT id,warehouse FROM jobs WHERE sale=?", (n,)
    ).fetchall():
        o.progress(db, "Склад " + wh, job)
        o.progress(db, "Склад " + wh, job, ship=True)
    assert reports.k06(db) == (before[0] + 1, before[1] + 2)
    for dimension in reports.DIMENSIONS:
        assert (
            sum(r["value"] for r in reports.sales_by(db, dimension, 0, now() + 1))
            == reports.overview(db)["revenue"]
        )
        assert reports.ranking(db, dimension, 0, now() + 1)


@pytest.mark.parametrize("user", [D, "Оптовый отдел"])
def test_stock_read_only(db, user):
    import sqlite3

    from app.repositories.db import restrict_inventory

    restrict_inventory(db, user)
    assert get(db, "SELECT count(DISTINCT warehouse) FROM available") == 3
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("UPDATE stock SET quantity=7")


def test_forty_products_and_missing_data(db):
    codes = [(r[0], 1) for r in db.execute("SELECT code FROM products LIMIT 40")]
    assert len(codes) == 40
    n = draft(db, codes)
    assert get(db, "SELECT COUNT(*) FROM items WHERE request=?", n) == 40
    with db:
        db.execute("DELETE FROM stock WHERE product='P01' AND warehouse='В'")
    with pytest.raises(ConnectionError):
        o.confirm(db, D, n, 1)
    assert not get(db, "SELECT COUNT(*) FROM refusals WHERE request=?", n)


def test_reset_and_repeat(tmp_path):
    from scripts.init_db import initialize

    path = tmp_path / "demo.sqlite3"
    initialize(path)
    conn = connect(path)
    n = draft(conn)
    o.confirm(conn, D, n, 1)
    conn.close()
    initialize(path)
    conn = connect(path)
    assert get(conn, "select count(*) from orders") == 37
    conn.close()
    initialize(path, reset=True)
    conn = connect(path)
    assert get(conn, "select count(*) from orders") == 36
    assert get(conn, "select sum(free) from available where product='P01'") == 140
    assert get(conn, "select sum(free) from available where product='P02'") == 10
    conn.close()
