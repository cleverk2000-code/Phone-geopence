"""Ingress-only count view for the already installed Phone Geopense receiver."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import threading
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from snapshot import InvalidSnapshot, MAX_BYTES, open_persistent_vault

INGRESS_PEER = "172.30.32.2"
PORT = 8099
STATUS_ENDPOINT = "http://supervisor/core/api/services/fotoo_phone/status?return_response"
SIZE_LIMIT = 4096
VERSION = "0.2.2"
CORE_BACKUPS = "http://supervisor/core/api/fotoo_phone/v1/admin/snapshots"
KST = timezone(timedelta(hours=9), "KST")
UPLOAD = threading.BoundedSemaphore(1)
MEDIA = "application/octet-stream"

ERRORS = {
    "missing_token": "이 앱에 Supervisor 인증 토큰이 전달되지 않았습니다. 앱을 다시 시작한 뒤 확인하세요.",
    "unauthorized": "Home Assistant가 앱 인증을 거부했습니다. 앱의 Home Assistant API 권한을 확인하세요.",
    "not_installed": "기존 Geopense 수신기가 응답하지 않습니다. 개발자 도구의 fotoo_phone.status 작업이 등록되어 있는지 확인하세요.",
    "storage": "기존 수신기의 저장 상태를 읽지 못했습니다. Home Assistant의 통합 로그를 확인하세요.",
    "unreachable": "Home Assistant Core에 연결할 수 없습니다. 잠시 뒤 다시 확인하세요.",
    "unexpected": "기존 수신기의 응답 형식이 예상과 다릅니다.",
}


class StatusError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def count_photos(token: str | None, opener=None) -> int:
    if not token:
        raise StatusError("missing_token")
    client = opener if opener is not None else build_opener(ProxyHandler({}), NoRedirect())
    request = Request(
        STATUS_ENDPOINT,
        data=b"{}",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with client.open(request, timeout=4) as response:
            data = response.read(SIZE_LIMIT + 1)
    except HTTPError as exc:
        # Never print the upstream exception, URL-derived headers or response body.
        code = exc.code
        exc.close()
        if code in (401, 403):
            raise StatusError("unauthorized") from None
        if code == 404:
            raise StatusError("not_installed") from None
        if code == 400 or code >= 500:
            raise StatusError("storage") from None
        raise StatusError("unexpected") from None
    except (URLError, OSError):
        raise StatusError("unreachable") from None
    if len(data) > SIZE_LIMIT:
        raise StatusError("unexpected")
    try:
        decoded = json.loads(data)
        count = decoded["service_response"]["photos"]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise StatusError("unexpected") from None
    if type(count) is not int or count < 0:
        raise StatusError("unexpected")
    return count


def make_page(number: int | None, error: str = "", backups=None, admin=False, manual=None) -> bytes:
    good = number is not None
    status = "수신기 정상" if good else "상태 확인 필요"
    message = (
        "기존 Home Assistant 저장소에 수신된 전체 건수입니다."
        if good else ERRORS.get(error, ERRORS["unexpected"])
    )
    checked = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    snapshot_card = backup_panel(backups, admin, manual)
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Phone Geopense</title>
<style>
:root{{color-scheme:light dark;--bg:#f3f8f7;--card:#fff;--text:#162822;--muted:#415b54;--line:#c8dfd8;--accent:#105e4c;--badge:#d9f3e9}}
@media(prefers-color-scheme:dark){{:root{{--bg:#101a17;--card:#182923;--text:#e8f6f0;--muted:#b2cbc1;--line:#34574c;--accent:#a9e9d2;--badge:#254d3f}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,sans-serif;line-height:1.55}}
main{{max-width:39rem;margin:auto;padding:clamp(1.25rem,5vw,3rem)}}.top{{display:flex;gap:.85rem;align-items:center;margin-bottom:.9rem}}
.logo{{display:grid;place-items:center;width:3rem;height:3rem;flex:none;background:var(--badge);color:var(--accent);border-radius:1rem;font-weight:800}}
h1{{font-size:clamp(1.55rem,6vw,2rem);line-height:1.2;margin:0}}.kicker{{font-size:.78rem;color:var(--muted);font-weight:700;letter-spacing:.08em}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:1.35rem;padding:1.35rem;margin:1.2rem 0}}
.badge{{display:inline-block;padding:.28rem .65rem;border-radius:2rem;font-size:.8rem;background:var(--badge);color:var(--accent);font-weight:700}}
.count{{display:block;font-size:3.25rem;line-height:1.2;margin:.35rem 0;font-weight:800;font-variant-numeric:tabular-nums}}
.label{{display:block;margin-top:.9rem;color:var(--muted);font-weight:650}}
p,footer{{color:var(--muted)}}a{{display:inline-block;padding:.65rem .95rem;border:1px solid var(--line);border-radius:.75rem;color:var(--accent);font-weight:700;text-decoration:none}}a:focus-visible{{outline:3px solid var(--accent);outline-offset:3px}}
footer{{font-size:.83rem}}.sr{{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}}
</style></head><body>
<main><header class="top"><div class="logo" aria-hidden="true">G</div><div><div class="kicker">HOME ASSISTANT · 로컬 백업</div><h1>Phone Geopense</h1></div></header>
<p>폰에서 보낸 사진 메타데이터의 수신 상태를 확인합니다.</p>
<section class="card" aria-labelledby="received"><div class="badge">{escape(status)}</div>
<h2 class="label" id="received">수신 기록</h2><strong class="count">{number if good else "—"}<span class="sr">{'건' if good else ''}</span></strong>
<p>{escape(message)}</p><a href="./">다시 확인</a></section>
{snapshot_card}
<footer>확인 시각 {escape(checked)} · v{escape(VERSION)}<br>이 앱을 중지해도 기존 수신기와 저장 데이터는 그대로입니다. 사진, 좌표와 연결 코드는 표시하지 않습니다.</footer></main>
</body></html>""".encode("utf-8")



def backup_panel(backups, admin, manual=None):
    if backups is None:
        detail = "<p>백업 저장소 상태를 확인할 수 없습니다.</p>"
    elif not backups:
        detail = "<p>아직 보관된 Y700 전체 DB가 없습니다.</p>"
    else:
        blocks = []
        for slot, saved in zip(("latest", "previous"), backups):
            title = "최신" if slot == "latest" else "직전"
            stamp = escape(datetime.fromisoformat(saved["received_utc"]).astimezone(KST).strftime("%Y-%m-%d %H:%M:%S KST"))
            mib = saved["bytes"] / (1024 * 1024)
            download = f'<a href="./snapshot/{slot}">{title} 복원 파일 다운로드</a>' if admin else ""
            blocks.append(f'<p><strong>{title} · {stamp}</strong><br>'
                f'장소명 기록 {saved["names"]:,}건 · 좌표 기록 {saved["points"]:,}건<br>'
                f'표시 가능한 촬영 분 {saved["matches"]:,}개 · 위치 충돌 {saved["conflicts"]:,}개 · {mib:.2f} MiB</p>{download}')
        detail = "".join(blocks)
    controls = ("""
<details><summary>전체 DB 파일 직접 보관</summary>
<p>Y700에서 내보낸 단일 SQLite 스냅샷만 선택하세요. 사진 원본은 받지 않습니다.</p>
<input type="file" id="snapshot-file" accept=".sqlite,.db,.sqlite3,application/octet-stream" aria-label="Y700 SQLite 파일">
<button type="button" id="snapshot-save">검사 후 보관</button>
<p role="status" id="snapshot-result"></p></details><script src="./snapshot.js" defer></script>""" if admin else "")
    if admin and manual:
        left=[]
        for slot, saved in zip(("latest","previous"),manual):
            stamp=escape(datetime.fromisoformat(saved["received_utc"]).astimezone(KST).strftime("%Y-%m-%d %H:%M:%S KST"))
            title="최신" if slot=="latest" else "직전"
            left.append(f'<p>{title} 수동 사본 · {stamp} · 장소명 {saved["names"]:,}건</p><a href="./snapshot/manual-{slot}">수동 사본 다운로드</a>')
        controls += '<h3>수동 보관</h3>'+"".join(left)
    return ('<section class="card" aria-labelledby="backup"><h2 id="backup">Y700 전체 DB 백업</h2>'
            + detail + '<p>휴대전화 수신 기록과 별도입니다. 자동 백업은 Y700에서 위치 DB 동기화 후 전송됩니다. '
            '이 앱은 복원용으로 최신·직전 두 파일만 보관합니다.</p>' + controls + '</section>')


def can_manage(headers):
    return bool(headers.get("X-Remote-User-Id")) and "system-admin" in {
        g.strip() for g in headers.get("X-Remote-User-Groups", "").split(",")
    }



class CoreVault:
    """Serve both automated and manual archives without exposing the Supervisor token."""
    def __init__(self, legacy):
        self.legacy = legacy

    @staticmethod
    def request(suffix="", cap=8192):
        token = os.environ.get("SUPERVISOR_TOKEN")
        if not token:
            raise OSError("Core token missing")
        headers = {"Authorization":"Bearer " + token}
        client = build_opener(ProxyHandler({}), NoRedirect())
        req = Request(CORE_BACKUPS+suffix,headers=headers,method="GET")
        try:
            with client.open(req,timeout=20) as resp:
                body = resp.read(cap+1)
        except HTTPError as err:
            code = err.code
            err.close()
            if code == 404:
                return None
            if code in (400,413,415,422):
                raise InvalidSnapshot("rejected") from None
            raise OSError("Core backup unavailable") from None
        if len(body) > cap:
            raise OSError("Core result too large")
        return body

    def list(self):
        raw = self.request()
        if raw is None:
            return []
        try:
            backup = json.loads(raw)["backups"]
            if not isinstance(backup,list) or len(backup)>2:
                raise ValueError()
            for row in backup:
                if not isinstance(row,dict) or not isinstance(row["received_utc"],str):
                    raise ValueError()
                datetime.fromisoformat(row["received_utc"])
                if any(type(row[k]) is not int or row[k]<0 for k in ("bytes","names","points","matches","conflicts")):
                    raise ValueError()
            return backup
        except (ValueError,TypeError,KeyError,OverflowError,RecursionError):
            raise OSError("Invalid Core backup status") from None

    def save(self, data):
        # Supervisor only proxies GET, POST, and DELETE, not PUT. The tablet
        # uses its own scoped direct Core endpoint; manual UI storage stays local.
        return self.legacy.save(data)

    def manual_list(self):
        return self.legacy.list()

    def download(self, slot, manual=False):
        if slot not in (0,1):
            return None
        if manual:
            return self.legacy.download(slot)
        return self.request("/previous" if slot else "/latest",cap=MAX_BYTES)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        # Ingress URL, headers and upstream credentials are never logged.
        pass

    def ingress(self):
        if self.client_address[0] != INGRESS_PEER:
            self.respond(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain; charset=utf-8")
            return False
        return True

    def path_only(self):
        try:
            url = urlsplit(self.path)
            return url.path if not url.query else ""
        except ValueError:
            return ""

    def do_GET(self):
        if not self.ingress():
            return
        path = self.path_only()
        admin = can_manage(self.headers)
        if path == "/snapshot.js" and admin:
            script = Path(__file__).with_name("snapshot.js").read_bytes()
            return self.respond(HTTPStatus.OK, script, "text/javascript; charset=utf-8")
        if path in ("/snapshot/latest", "/snapshot/previous", "/snapshot/manual-latest", "/snapshot/manual-previous"):
            if not admin:
                return self.respond(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain")
            try:
                slot = 0 if path.endswith("latest") else 1
                legacy = "/manual-" in path
                vault = self.server.vault
                payload = vault.download(slot, manual=legacy) if isinstance(vault,CoreVault) else vault.download(slot)
            except (InvalidSnapshot, OSError, sqlite3.Error):
                return self.respond(HTTPStatus.SERVICE_UNAVAILABLE, b"Unavailable", "text/plain")
            if payload is None:
                return self.respond(HTTPStatus.NOT_FOUND, b"Not found", "text/plain")
            suffix = path.rsplit("/",1)[-1]
            return self.respond(HTTPStatus.OK, payload, MEDIA,
                                {"Content-Disposition": f'attachment; filename="fotoo-location-{suffix}.sqlite"'})
        if path != "/":
            return self.respond(HTTPStatus.NOT_FOUND, b"Not found", "text/plain")
        try:
            backups = self.server.vault.list()
        except (OSError, sqlite3.Error):
            backups = None
        try:
            manual = self.server.vault.manual_list() if admin and isinstance(self.server.vault,CoreVault) else None
        except (OSError, sqlite3.Error):
            manual = None
        try:
            page = make_page(count_photos(os.environ.get("SUPERVISOR_TOKEN")), backups=backups, admin=admin, manual=manual)
        except StatusError as err:
            page = make_page(None, err.code, backups=backups, admin=admin, manual=manual)
        self.respond(HTTPStatus.OK, page, "text/html; charset=utf-8")

    def do_PUT(self):
        if not self.ingress():
            return
        if (not can_manage(self.headers) or self.headers.get("X-Fotoo-Snapshot") != "3"
                or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
            return self.respond(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain")
        if self.path_only() != "/snapshot":
            return self.respond(HTTPStatus.NOT_FOUND, b"Not found", "text/plain")
        if self.headers.get("Content-Type") != MEDIA or self.headers.get("Transfer-Encoding"):
            return self.respond(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, b"Unsupported", "text/plain")
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if not 512 <= size <= MAX_BYTES:
            return self.respond(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"Invalid size", "text/plain")
        if not UPLOAD.acquire(blocking=False):
            return self.respond(HTTPStatus.TOO_MANY_REQUESTS, b"Busy", "text/plain")
        try:
            data = self.rfile.read(size)
            if len(data) != size:
                raise InvalidSnapshot("incomplete")
            changed = self.server.vault.save(data)
        except InvalidSnapshot as err:
            return self.respond(HTTPStatus.UNPROCESSABLE_ENTITY, str(err).encode(), "text/plain")
        except (OSError, sqlite3.Error):
            return self.respond(HTTPStatus.SERVICE_UNAVAILABLE, b"Unavailable", "text/plain")
        finally:
            UPLOAD.release()
        self.respond(HTTPStatus.OK, b"stored" if changed else b"unchanged", "text/plain")

    def respond(self, status: HTTPStatus, payload: bytes, content_type: str, headers=None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'; form-action 'none'; base-uri 'none'")
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass


if __name__ == "__main__":
    # Drop bootstrap privileges before serving or accepting snapshots.
    vault = open_persistent_vault()
    class Server(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 8

        def get_request(self):
            sock, addr = super().get_request()
            sock.settimeout(7)
            return sock, addr

        def handle_error(self, request, client_address):
            print("Geopense ingress request could not be served", file=sys.stderr, flush=True)

    print("Phone Geopense snapshot ingress started", flush=True)
    with Server(("0.0.0.0", PORT), Handler) as httpd:
        httpd.vault = CoreVault(vault)
        httpd.serve_forever()
