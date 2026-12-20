from datetime import datetime
from html import escape

from app.repositories.db import event


def issue(db, user, job, at):
    info = db.execute(
        """SELECT j.*,c.name,c.region,a.due FROM jobs j
        JOIN requests a ON a.id=j.sale JOIN clients c ON c.id=a.client WHERE j.id=?""",
        (job,),
    ).fetchone()
    rows = db.execute(
        """SELECT p.name,p.unit,r.qty,i.price,s.lot,s.certificate,c.valid_until
        FROM reserves r JOIN stock s ON s.lot=r.lot JOIN products p ON p.code=s.product
        JOIN items i ON i.request=? AND i.product=s.product
        LEFT JOIN certificates c ON c.id=s.certificate WHERE r.job=?""",
        (info["sale"], job),
    ).fetchall()
    if any((row["valid_until"] or 0) < info["due"] for row in rows):
        detail = f"Задание №{job}. Нет действующего сертификата. Комплект заблокирован."
        db.execute(
            "INSERT INTO messages VALUES(?,?,?)",
            (info["sale"], f"Ответственный {job}", detail),
        )
        event(db, user, "Документы", detail, at)
        return
    total = sum(r["qty"] * r["price"] for r in rows) / 100
    lines = "".join(
        f"<tr><td>{escape(r['name'])}</td><td>{escape(r['lot'])}</td>"
        f"<td>{r['qty']} {escape(r['unit'])}</td><td>{r['price'] / 100:.2f}</td>"
        f"<td>{r['price'] * r['qty'] / 100:.2f}</td></tr>"
        for r in rows
    )
    certs = "".join(
        f"<li>{escape(r['lot'])} · {escape(r['certificate'])} до "
        f"{datetime.fromtimestamp(r['valid_until']):%d.%m.%Y}</li>"
        for r in rows
    )
    for title in [
        "Товарно-транспортная накладная",
        "Счет-фактура",
        "Сертификаты качества",
    ]:
        body = f"""<!doctype html><html lang="ru"><meta charset="utf-8"><title>{title}</title>
        <style>body{{font:16px sans-serif;color:#17364a;padding:20px}}td,th{{padding:8px;text-align:left;border-bottom:1px solid #ddd}}</style>
        <body>ОПТТРЕЙД · Учебный документ · {datetime.fromtimestamp(at):%d.%m.%Y}
        <h2>{title} №{job}</h2><p>Заказ №{info["sale"]} · Склад {info["warehouse"]} ·
        {escape(info["name"])}, {escape(info["region"])} · Доставка до {datetime.fromtimestamp(info["due"]):%d.%m %H:%M}</p>
        <table><tr><th>Товар</th><th>Партия</th><th>Количество</th><th>Цена, руб.</th><th>Сумма, руб.</th></tr>{lines}</table>
        <p>Итого {total:.2f} руб. · Собственный транспорт</p>
        {("<ul>" + certs + "</ul>") if title.startswith("Сертификаты") else ""}</body></html>"""
        db.execute("INSERT INTO documents VALUES(?,?,?)", (job, title, body))
