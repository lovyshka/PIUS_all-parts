DIMENSIONS = {
    "Склад": "warehouse",
    "Клиент": "client",
    "Товар": "product",
    "Группа": "category",
    "Регион": "region",
}


def overview(db):
    return db.execute("""SELECT (SELECT COUNT(*) FROM requests) requests,
        (SELECT COUNT(*) FROM orders) orders, (SELECT COALESCE(SUM(total),0) FROM sales) revenue,
        (SELECT COUNT(*) FROM refusals) lost""").fetchone()


def sales_by(db, dimension, start, end):
    field = DIMENSIONS[dimension]
    return db.execute(
        f"""SELECT {field} label,SUM(total) value FROM sales
     WHERE shipped>=? AND shipped<? GROUP BY {field} ORDER BY value DESC,label""",
        (start, end),
    ).fetchall()


def ranking(db, dimension, start, end):
    field = DIMENSIONS[dimension]
    return db.execute(
        f"""SELECT {field} label,client_id,client,SUM(total) value FROM sales
     WHERE shipped>=? AND shipped<? GROUP BY {field},client_id ORDER BY label,value DESC,client_id""",
        (start, end),
    ).fetchall()


def demand(db, start, end):
    return db.execute(
        """SELECT a.main,p.name,p.unit,COUNT(*) n,SUM(r.qty) qty
      FROM refusals r JOIN requests a ON r.request=a.id JOIN products p ON p.code=r.product
      WHERE a.confirmed>=? AND a.confirmed<? GROUP BY a.main,p.code,p.unit
      ORDER BY MAX(a.confirmed) DESC""",
        (start, end),
    ).fetchall()


def queue(db, active_first=True):
    order = "done, priority DESC, due, id" if active_first else "id DESC"
    return db.execute(f"""SELECT o.*,c.name,c.region,a.due,a.created,COUNT(j.id) stores,
         COUNT(j.shipped)=COUNT(j.id) done FROM orders o JOIN requests a ON o.id=a.id
         JOIN clients c ON c.id=a.client JOIN jobs j ON j.sale=o.id
         GROUP BY o.id ORDER BY {order}""").fetchall()


def k06(db):
    import json

    num = den = 0
    for a in db.execute("SELECT * FROM requests WHERE confirmed IS NOT NULL"):
        if not a["shortage"]:
            continue
        plan = json.loads(a["plan"])
        for code in json.loads(a["shortage"]):
            den += 1
            if (
                any(w != a["main"] for w in plan[code])
                and not db.execute(
                    """SELECT 1 FROM jobs j
                 JOIN reserves r ON r.job=j.id JOIN stock s ON s.lot=r.lot
                 WHERE j.sale=? AND s.product=? AND j.shipped IS NULL""",
                    (a["id"], code),
                ).fetchone()
            ):
                num += 1
    return num, den
