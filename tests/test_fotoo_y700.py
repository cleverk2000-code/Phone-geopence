"""Synthetic Y700 API tests; run with Python 3 and aiohttp, without an HA instance."""
import asyncio
from contextlib import closing
from hashlib import sha256
import importlib
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / "custom_components" / "fotoo_phone"
package = types.ModuleType("fixture_fotoo_phone")
package.__path__ = [str(PACKAGE)]
sys.modules[package.__name__] = package
http = types.SimpleNamespace(HomeAssistantView=object, KEY_HASS_USER="hass_user")
for name, mod in {
    "homeassistant.components.http": http,
    "homeassistant.core": types.SimpleNamespace(SupportsResponse=object),
    "homeassistant.exceptions": types.SimpleNamespace(HomeAssistantError=ValueError),
    "homeassistant.helpers.storage": types.SimpleNamespace(Store=object),
}.items():
    sys.modules[name] = mod
inbox = importlib.import_module(package.__name__ + ".inbox")
delta = importlib.import_module(package.__name__ + ".y700_delta")
api = importlib.import_module(package.__name__ + ".y700_api")

KEY = "f" * 64
STAMP = 1700000000

class Executor:
    async def async_add_executor_job(self, func, *args):
        return await asyncio.to_thread(func, *args)


class Request(dict):
    def __init__(self, headers=None, file=b"", admin=None, query=None):
        super().__init__(hass_user=types.SimpleNamespace(is_admin=admin) if admin is not None else None)
        self.headers = headers or {}
        self.content_length = len(file)
        self.content_type = api.MEDIA
        self.query = query or {}
        self.content = self
        self.file = file

    async def readexactly(self, count):
        if len(self.file) != count:
            raise asyncio.IncompleteReadError(self.file, count)
        return self.file


def sample(path, n):
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript("""PRAGMA user_version=3;
            CREATE TABLE points(taken_utc INTEGER NOT NULL,lat_e6 INTEGER NOT NULL,lon_e6 INTEGER NOT NULL,PRIMARY KEY(taken_utc,lat_e6,lon_e6)) WITHOUT ROWID;
            CREATE TABLE labels(lat_e6 INTEGER NOT NULL,lon_e6 INTEGER NOT NULL,name TEXT NOT NULL,radius_m INTEGER NOT NULL,PRIMARY KEY(lat_e6,lon_e6,name)) WITHOUT ROWID;
            CREATE TABLE photo_labels(taken_utc INTEGER NOT NULL,lat_e6 INTEGER NOT NULL,lon_e6 INTEGER NOT NULL,name TEXT NOT NULL,PRIMARY KEY(taken_utc,lat_e6,lon_e6,name)) WITHOUT ROWID;
            CREATE TABLE named_times(taken_utc INTEGER NOT NULL,name TEXT NOT NULL,PRIMARY KEY(taken_utc,name)) WITHOUT ROWID;
            CREATE TABLE minute_labels(minute_utc INTEGER PRIMARY KEY,name TEXT,distinct_names INTEGER NOT NULL);
        """)
        conn.executemany("INSERT INTO named_times VALUES(?,?)",[(6*i,"synthetic") for i in range(n)])
    return path.read_bytes()


class API(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.db = self.path / "metadata.sqlite"
        self.hass = Executor()
        self.vault = api.Backups(self.hass, self.path / "snapshots")

    def test_receipts_backfill_page_and_no_duplicate(self):
        a = ("a"*64,STAMP,35.0,128.0)
        b = ("b"*64,STAMP+20,-4.0,9.0)
        c = ("c"*64,STAMP-123,51.0,2.0)
        inbox.ingest(self.db, [b,a])
        first = delta.read_delta(self.db, 0, 1)
        self.assertEqual(first["photos"], [dict(receipt=1,taken_utc=STAMP,latitude=35.0,longitude=128.0)])
        self.assertTrue(first["more"])
        self.assertEqual(inbox.ingest(self.db,[a,c]),{"accepted":2,"new":1})
        rest = delta.read_delta(self.db, first["next"], 3)
        self.assertEqual([(x["receipt"],x["taken_utc"]) for x in rest["photos"]],[(2,STAMP+20),(3,STAMP-123)])
        self.assertEqual(delta.read_delta(self.db,3,1),{"photos":[],"next":3,"more":False})
        self.assertEqual(inbox.count(self.db),3)

    def test_invalid_cursors(self):
        for a,b in [("1","0"),("1","501"),("-1","5"),("a","5"),("9223372036854775808","2")]:
            with self.assertRaises(ValueError):
                delta.parse_page(a,b)

    async def test_auth_and_snapshot_roundtrip(self):
        device = api.DeviceBackup(self.vault, KEY)
        admin = api.AdminBackups(self.vault)
        download = api.AdminDownload(self.vault)
        a = sample(self.path/"one.db",1)
        b = sample(self.path/"two.db",2)
        c = sample(self.path/"three.db",3)
        def req(body, *, key=KEY, digest=None, user=None):
            return Request({api.KEY_HEADER:key, api.HASH_HEADER:digest or sha256(body).hexdigest()},body,admin=user)
        self.assertEqual((await device.put(req(a,key="e"*64))).status,401)
        self.assertEqual((await admin.get(Request(admin=False))).status,403)
        self.assertEqual((await admin.put(req(a))).status,403)
        self.assertEqual((await device.put(req(a,digest="0"*64))).status,422)
        self.assertEqual((await device.put(req(b"not sqlite"*100))).status,422)
        self.assertEqual((await download.get(Request(admin=True),"latest")).status,404)
        self.assertEqual((await device.put(req(a))).status,200)
        self.assertIn(b"unchanged",(await device.put(req(a))).body)
        self.assertEqual((await admin.put(req(b,user=True))).status,200)
        self.assertEqual((await device.put(req(c))).status,200)
        self.assertEqual((await download.get(Request(admin=False),"latest")).status,403)
        self.assertEqual((await download.get(Request(admin=True),"latest")).body,c)
        self.assertEqual((await download.get(Request(admin=True),"previous")).body,b)
        self.assertIn(b'"names": 3',(await admin.get(Request(admin=True))).body)
        self.assertEqual((await device.put(req(b))).status,422)


if __name__ == "__main__":
    unittest.main()
