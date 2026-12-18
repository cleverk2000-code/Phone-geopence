"""Durable, administrator-only Y700 SQLite snapshot store."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import tempfile
import time

MAX_BYTES = 8 * 1024 * 1024
TABLES = {
    "points": ("taken_utc", "lat_e6", "lon_e6"),
    "labels": ("lat_e6", "lon_e6", "name", "radius_m"),
    "photo_labels": ("taken_utc", "lat_e6", "lon_e6", "name"),
    "named_times": ("taken_utc", "name"),
    "minute_labels": ("minute_utc", "name", "distinct_names"),
}


class InvalidSnapshot(ValueError):
    pass


def inspect(payload, directory):
    if not 512 <= len(payload) <= MAX_BYTES or payload[:16] != b"SQLite format 3\0":
        raise InvalidSnapshot("not_sqlite")
    page_size = int.from_bytes(payload[16:18], "big")
    page_size = 65536 if page_size == 1 else page_size
    if not (512 <= page_size <= 65536 and page_size & (page_size - 1) == 0
            and len(payload) % page_size == 0
            and int.from_bytes(payload[28:32], "big") == len(payload) // page_size
            and payload[18:20] == b"\x01\x01"):
        raise InvalidSnapshot("not_standalone")
    try:
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".sqlite") as temp:
            temp.write(payload)
            temp.flush()
            deadline = time.monotonic() + 2
            with closing(sqlite3.connect(Path(temp.name).as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
                conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
                conn.execute("PRAGMA trusted_schema=OFF")
                conn.execute("PRAGMA query_only=ON")
                if conn.execute("PRAGMA user_version").fetchone() != (3,):
                    raise InvalidSnapshot("schema")
                # No triggers, virtual/shadow tables or views in the current migration format.
                objects = {name: kind for _, name, kind, *_ in conn.execute("PRAGMA table_list")
                           if not name.startswith("sqlite_")}
                if set(objects) != TABLES.keys() or any(kind != "table" for kind in objects.values()):
                    raise InvalidSnapshot("schema")
                if conn.execute("SELECT 1 FROM sqlite_schema WHERE type='trigger' LIMIT 1").fetchone():
                    raise InvalidSnapshot("schema")
                for table, cols in TABLES.items():
                    if tuple(r[1] for r in conn.execute("PRAGMA table_info(" + table + ")")) != cols:
                        raise InvalidSnapshot("schema")
                if conn.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
                    raise InvalidSnapshot("integrity")
                names = conn.execute("SELECT count(*) FROM named_times").fetchone()[0]
                points = conn.execute("SELECT count(*) FROM points").fetchone()[0]
                matches, conflicts = conn.execute(
                    "SELECT coalesce(sum(distinct_names=1 AND name IS NOT NULL),0), "
                    "coalesce(sum(distinct_names>1),0) FROM minute_labels").fetchone()
                if names + points == 0:
                    raise InvalidSnapshot("empty")
                return names, points, matches, conflicts
    except sqlite3.DatabaseError as exc:
        raise InvalidSnapshot("integrity") from exc


class Vault:
    def __init__(self, directory):
        self.directory = Path(directory).absolute()
        self.path = self.directory / "vault.sqlite"

    def connect(self):
        return closing(sqlite3.connect(self.path, timeout=6))

    def initialize(self):
        with self.connect() as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS snapshots(
                id INTEGER PRIMARY KEY AUTOINCREMENT, digest TEXT UNIQUE NOT NULL,
                received_utc TEXT NOT NULL, bytes INTEGER NOT NULL,
                names INTEGER NOT NULL, points INTEGER NOT NULL, matches INTEGER NOT NULL,
                conflicts INTEGER NOT NULL, payload BLOB NOT NULL
            )""")

    def save(self, payload):
        names, points, matches, conflicts = inspect(payload, self.directory)
        digest = sha256(payload).hexdigest()
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.connect() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            last = conn.execute("SELECT digest FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
            if last == (digest,):
                return False
            if conn.execute("SELECT 1 FROM snapshots WHERE digest=?", (digest,)).fetchone():
                raise InvalidSnapshot("previous")
            conn.execute("INSERT INTO snapshots (digest,received_utc,bytes,names,points,matches,conflicts,payload)"
                         " VALUES(?,?,?,?,?,?,?,?)",
                         (digest, timestamp, len(payload), names, points, matches, conflicts, payload))
            conn.execute("DELETE FROM snapshots WHERE id NOT IN (SELECT id FROM snapshots ORDER BY id DESC LIMIT 2)")
        return True

    def list(self):
        with self.connect() as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(
                "SELECT received_utc,bytes,names,points,matches,conflicts FROM snapshots ORDER BY id DESC LIMIT 2")]

    def download(self, slot):
        if slot not in (0, 1):
            return None
        with self.connect() as conn:
            found = conn.execute("SELECT digest,payload FROM snapshots ORDER BY id DESC LIMIT 1 OFFSET ?", (slot,)).fetchone()
        if not found:
            return None
        digest, payload = found
        if sha256(payload).hexdigest() != digest:
            raise InvalidSnapshot("integrity")
        return payload


def open_persistent_vault(root=Path("/data")):
    directory = root / "y700-snapshots"
    os.umask(0o077)
    directory.mkdir(mode=0o700, exist_ok=True)
    if os.geteuid() == 0:
        os.chown(directory, 65532, 65532)
        # Allow the service to traverse, but not list, this app-only mount.
        os.chmod(root, (root.stat().st_mode & 0o777) | 0o001)
        os.setgroups([])
        os.setgid(65532)
        os.setuid(65532)
    v = Vault(directory)
    v.initialize()
    return v
