import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "data" / "demo.sqlite3"


def connect(path=DB, readonly=False):
    mode = "ro" if readonly else "rw"
    db = sqlite3.connect(
        f"{Path(path).resolve().as_uri()}?mode={mode}", uri=True, timeout=4
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def now():
    return int(time.time())


def event(db, user, area, detail, at=None):
    db.execute(
        "INSERT INTO events(at,actor,area,detail) VALUES (?,?,?,?)",
        (at or now(), user, area, detail),
    )


def require(db, user, *roles):
    row = db.execute("SELECT * FROM users WHERE id=?", (user,)).fetchone()
    if not row or row["role"] not in roles:
        if row:
            with db:
                event(db, user, "Доступ", "Недостаточно прав для операции")
        raise PermissionError("Недостаточно прав")
    return row


def restrict_inventory(db, user):
    """Соединение интерфейса. Только склад списывает товар при отгрузке."""
    role = require(db, user, "delivery", "sales", "manager", "store")["role"]

    def authorize(action, table, column, database, trigger):
        if table == "stock" and action in (
            sqlite3.SQLITE_UPDATE,
            sqlite3.SQLITE_DELETE,
            sqlite3.SQLITE_INSERT,
        ):
            if role != "store":
                return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    db.set_authorizer(authorize)
