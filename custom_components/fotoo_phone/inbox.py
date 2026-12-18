"""Small private inbox for Phone Geopense metadata. No image data or outbound network."""
import math
import re
import sqlite3
import time
from pathlib import Path

MAX_BODY = 12000
MAX_ROWS = 100000
HEX = re.compile(r"[0-9a-f]{64}\Z")
START = 946684800

class Conflict(ValueError):
    pass

def validate(body, now=None):
    now = int(time.time()) if now is None else now
    if not isinstance(body, dict) or set(body) != {"photos"}:
        raise ValueError("invalid request")
    photos = body["photos"]
    if not isinstance(photos, list) or not 1 <= len(photos) <= 50:
        raise ValueError("invalid batch")
    values = []
    for row in photos:
        if not isinstance(row, dict) or set(row) != {"id","taken_utc","latitude","longitude"}:
            raise ValueError("invalid item")
        key, t, a, b = (row[k] for k in ("id","taken_utc","latitude","longitude"))
        if not isinstance(key, str) or not HEX.fullmatch(key) or type(t) is not int or not START <= t <= now + 86400:
            raise ValueError("invalid item")
        if type(a) not in (int, float) or type(b) not in (int, float):
            raise ValueError("invalid coordinates")
        if not -90 <= a <= 90 or not -180 <= b <= 180 or not math.isfinite(a) or not math.isfinite(b) or (a == 0 and b == 0):
            raise ValueError("invalid coordinates")
        values.append((key, t, round(a,5), round(b,5)))
    return values

def open_db(path: Path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    try:
        path.chmod(0o600)
        db.execute("CREATE TABLE IF NOT EXISTS pending (id TEXT PRIMARY KEY, taken_utc INTEGER NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL) WITHOUT ROWID")
        db.execute("CREATE INDEX IF NOT EXISTS pending_by_time ON pending(taken_utc)")
    except BaseException:
        db.close()
        raise
    return db

def ingest(path, values):
    db = open_db(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        total = db.execute("SELECT count(*) FROM pending").fetchone()[0]
        added = 0
        for key,t,a,b in values:
            existing = db.execute("SELECT taken_utc,lat,lon FROM pending WHERE id=?",(key,)).fetchone()
            if existing:
                if existing != (t,a,b):
                    raise Conflict("identifier conflict")
                continue
            if total + added >= MAX_ROWS:
                raise OverflowError("inbox full")
            db.execute("INSERT INTO pending VALUES(?,?,?,?)",(key,t,a,b))
            added += 1
        db.commit()
        return {"accepted":len(values),"new":added}
    finally:
        db.close()

def count(path):
    db = open_db(path)
    try:
        return db.execute("SELECT count(*) FROM pending").fetchone()[0]
    finally:
        db.close()
