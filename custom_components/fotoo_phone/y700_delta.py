"""Stable receipt ordering shared by HA and its tablet client."""
from contextlib import closing
import re

from .inbox import open_db

MAX_LIMIT = 500
_MAX_CURSOR = (1 << 63) - 1
_UINT = re.compile(r"[0-9]{1,19}\Z")


def parse_page(after, limit):
    if not _UINT.fullmatch(after) or not _UINT.fullmatch(limit):
        raise ValueError("invalid page")
    cursor, size = int(after), int(limit)
    if cursor > _MAX_CURSOR or not 1 <= size <= MAX_LIMIT:
        raise ValueError("invalid page")
    return cursor, size


def read_delta(path, after, limit):
    with closing(open_db(path)) as db:
        # Install once without changing existing row keys or upload behavior.
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='trigger' AND name='fotoo_y700_track_insert'").fetchone() is None:
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS fotoo_y700_receipts (receipt INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT UNIQUE NOT NULL)")
                db.execute("""INSERT INTO fotoo_y700_receipts(item)
                              SELECT p.id FROM pending p
                              WHERE NOT EXISTS (SELECT 1 FROM fotoo_y700_receipts r WHERE r.item=p.id)
                              ORDER BY p.taken_utc,p.id""")
                db.execute("""CREATE TRIGGER IF NOT EXISTS fotoo_y700_track_insert
                              AFTER INSERT ON pending BEGIN
                              INSERT INTO fotoo_y700_receipts(item) VALUES (NEW.id);
                              END""")
        rows = db.execute("""SELECT r.receipt,p.taken_utc,p.lat,p.lon
                             FROM fotoo_y700_receipts r JOIN pending p ON p.id=r.item
                             WHERE r.receipt>? ORDER BY r.receipt LIMIT ?""",
                          (after, limit + 1)).fetchall()
    page = rows[:limit]
    return {
        "photos": [dict(receipt=r,taken_utc=t,latitude=a,longitude=b) for r,t,a,b in page],
        "next": page[-1][0] if page else after,
        "more": len(rows) > limit,
    }
