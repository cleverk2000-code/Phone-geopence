from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
import sqlite3
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

import server
from snapshot import InvalidSnapshot, Vault, MAX_BYTES, inspect


def fixture(directory, n, version=3):
    path = Path(directory) / f"sample-{n}-{version}.sqlite"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript(f"""
            PRAGMA user_version={version};
            CREATE TABLE points (taken_utc INTEGER NOT NULL,lat_e6 INTEGER NOT NULL,lon_e6 INTEGER NOT NULL,PRIMARY KEY(taken_utc,lat_e6,lon_e6)) WITHOUT ROWID;
            CREATE TABLE labels (lat_e6 INTEGER NOT NULL,lon_e6 INTEGER NOT NULL,name TEXT NOT NULL,radius_m INTEGER NOT NULL,PRIMARY KEY(lat_e6,lon_e6,name)) WITHOUT ROWID;
            CREATE TABLE photo_labels (taken_utc INTEGER NOT NULL,lat_e6 INTEGER NOT NULL,lon_e6 INTEGER NOT NULL,name TEXT NOT NULL,PRIMARY KEY(taken_utc,lat_e6,lon_e6,name)) WITHOUT ROWID;
            CREATE TABLE named_times (taken_utc INTEGER NOT NULL,name TEXT NOT NULL,PRIMARY KEY(taken_utc,name)) WITHOUT ROWID;
            CREATE TABLE minute_labels (minute_utc INTEGER PRIMARY KEY,name TEXT,distinct_names INTEGER NOT NULL);
        """)
        conn.executemany("INSERT INTO named_times VALUES(?,?)", ((60*i, "synthetic") for i in range(n)))
        conn.execute("INSERT INTO minute_labels VALUES(0,'synthetic',1)")
    return path.read_bytes()


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.vault = Vault(self.dir)
        self.vault.initialize()

    def test_roundtrip_and_persistence(self):
        a = fixture(self.dir, 1)
        b = fixture(self.dir, 2)
        c = fixture(self.dir, 3)
        self.assertEqual(inspect(a,self.dir), (1,0,1,0))
        self.assertTrue(self.vault.save(a))
        self.assertFalse(self.vault.save(a))
        self.assertTrue(self.vault.save(b))
        with self.assertRaises(InvalidSnapshot):
            self.vault.save(a)
        self.assertTrue(self.vault.save(c))
        self.vault = Vault(self.dir)
        self.vault.initialize()
        self.assertEqual([r["names"] for r in self.vault.list()], [3,2])
        self.assertEqual(self.vault.download(0),c)
        self.assertEqual(self.vault.download(1),b)

    def test_reject_invalid_without_losing_latest(self):
        a = fixture(self.dir,1)
        self.vault.save(a)
        wal = bytearray(a)
        wal[18:20] = b"\x02\x02"
        for invalid in (b"not a DB",a[:-1],a[:-4096],bytes(wal),fixture(self.dir,0),
                        fixture(self.dir,2,7), b"x"*(MAX_BYTES+1)):
            with self.assertRaises(InvalidSnapshot):
                self.vault.save(invalid)
        self.assertEqual(self.vault.download(0),a)
        self.assertIsNone(self.vault.download(1))

    def test_http_full_upload_download_and_denial(self):
        web = ThreadingHTTPServer(("127.0.0.1",0),server.Handler)
        self.addCleanup(web.server_close)
        web.vault = self.vault
        worker=Thread(target=web.serve_forever,daemon=True)
        worker.start()
        self.addCleanup(web.shutdown)
        admin={"X-Remote-User-Id":"fixture", "X-Remote-User-Groups":"system-admin"}
        headers=admin | {"Content-Type":server.MEDIA,"X-Fotoo-Snapshot":"3"}
        def req(method,path,body=None,head=None):
            with closing(HTTPConnection("127.0.0.1",web.server_port,timeout=4)) as conn:
                conn.request(method,path,body=body,headers=head or {})
                response=conn.getresponse()
                return response.status,response.read()
        a=fixture(self.dir,1)
        self.assertEqual(req("PUT","/snapshot",a,headers)[0],403)
        with patch.object(server,"INGRESS_PEER","127.0.0.1"), patch.object(server,"count_photos",return_value=1):
            self.assertIn("아직 보관된".encode(),req("GET","/",head=admin)[1])
            self.assertEqual(req("GET","/snapshot/latest",head=admin)[0],404)
            self.assertEqual(req("GET","/snapshot/latest")[0],403)
            self.assertEqual(req("PUT","/snapshot",a,headers | {"Sec-Fetch-Site":"cross-site"})[0],403)
            self.assertEqual(req("PUT","/snapshot",a,headers | {"X-Remote-User-Groups":"system-users"})[0],403)
            self.assertEqual(req("PUT","/snapshot",a,headers),(200,b"stored"))
            self.assertEqual(req("PUT","/snapshot",a,headers),(200,b"unchanged"))
            self.assertEqual(req("GET","/snapshot/latest",head=admin),(200,a))
            self.assertIn("장소명 기록 1건".encode(),req("GET","/",head=admin)[1])
            self.assertNotIn(b"synthetic",req("GET","/",head=admin)[1])


if __name__ == "__main__":
    unittest.main()

class CoreVaultTests(unittest.TestCase):
    def test_locally_held_backups_are_not_clobbered_before_core_update(self):
        legacy=type("Legacy",(),{"list":lambda self:[{"names":11}], "save":lambda self,p:True,
                                  "download":lambda self,slot:b"legacy"})()
        vault=server.CoreVault(legacy)
        with patch.object(vault,"request",return_value=None):
            self.assertEqual(vault.list(),[])
            self.assertEqual(vault.manual_list(),[{"names":11}])
            self.assertEqual(vault.download(0,manual=True),b"legacy")
            self.assertTrue(vault.save(b"fixture"))
        row={"received_utc":"2026-12-13T12:00:00+00:00","bytes":4096,"names":2,"points":1,"matches":2,"conflicts":0}
        with patch.object(vault,"request",return_value=__import__("json").dumps({"backups":[row]}).encode()):
            self.assertEqual(vault.list(),[row])
