"""Y700 scoped data plane and HA administrator backup controls."""
import asyncio
from hashlib import sha256
import hmac
from pathlib import Path
import secrets
import sqlite3
from urllib.parse import urlsplit

from aiohttp import web
from homeassistant.components.http import HomeAssistantView, KEY_HASS_USER
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .inbox import HEX
from .y700_delta import parse_page, read_delta
from .y700_vault import MAX_BYTES, InvalidSnapshot, Vault

DOMAIN = "fotoo_phone"
BASE = "/api/fotoo_phone/v1"
MEDIA = "application/octet-stream"
HASH_HEADER = "X-Fotoo-Snapshot-Sha256"
KEY_HEADER = "X-Fotoo-Y700-Key"
NO_CACHE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}


def result(data, status=200):
    return web.json_response(data, status=status, headers=NO_CACHE)


def authorized(request, key):
    supplied = request.headers.get(KEY_HEADER, "")
    return bool(HEX.fullmatch(supplied) and hmac.compare_digest(supplied, key))


def administrator(request):
    user = request.get(KEY_HASS_USER)
    return bool(user and user.is_admin)


class DeviceDelta(HomeAssistantView):
    requires_auth = False
    name = "api:fotoo_phone:y700:delta"
    url = BASE + "/y700/delta"

    def __init__(self, hass, inbox, key, intake_lock):
        self.hass, self.inbox, self.key, self.lock = hass, inbox, key, intake_lock

    async def get(self, request):
        if not authorized(request, self.key):
            return result({"error": "unauthorized"}, 401)
        try:
            if set(request.query) - {"after", "limit"} or any(
                    len(request.query.getall(param)) != 1 for param in request.query):
                raise ValueError("duplicate or unknown parameter")
            after, limit = parse_page(request.query.get("after", "0"), request.query.get("limit", "200"))
        except ValueError:
            return result({"error": "invalid page"}, 400)
        try:
            async with self.lock:
                page = await self.hass.async_add_executor_job(read_delta, self.inbox, after, limit)
        except (OSError, sqlite3.Error):
            return result({"error": "storage unavailable"}, 503)
        return result(page)


class Backups:
    def __init__(self, hass, directory):
        self.hass = hass
        self.vault = Vault(directory)
        self.upload = asyncio.Lock()

    async def save(self, request):
        count = request.content_length
        if request.content_type != MEDIA or request.headers.get("Content-Encoding", "identity") != "identity":
            return result({"error": "invalid content type"}, 415)
        if count is None or not 512 <= count <= MAX_BYTES:
            return result({"error": "invalid size"}, 413)
        digest = request.headers.get(HASH_HEADER, "")
        if not HEX.fullmatch(digest):
            return result({"error": "invalid checksum"}, 400)
        if self.upload.locked():
            return result({"error": "backup in progress"}, 429)
        try:
            async with self.upload:
                body = await asyncio.wait_for(request.content.readexactly(count), timeout=30)
                changed = await self.hass.async_add_executor_job(self._save, body, digest)
        except (asyncio.IncompleteReadError, TimeoutError, ConnectionError):
            return result({"error": "incomplete backup"}, 400)
        except InvalidSnapshot as exc:
            return result({"error": str(exc)}, 422)
        except (OSError, sqlite3.Error):
            return result({"error": "storage unavailable"}, 503)
        return result({"status": "stored" if changed else "unchanged"})

    def _save(self, body, digest):
        if not hmac.compare_digest(sha256(body).hexdigest(), digest):
            raise InvalidSnapshot("checksum mismatch")
        self.vault.initialize()
        return self.vault.save(body)

    def current(self):
        self.vault.initialize()
        return self.vault.list()

    def download(self, slot):
        self.vault.initialize()
        return self.vault.download(slot)


class DeviceBackup(HomeAssistantView):
    requires_auth = False
    name = "api:fotoo_phone:y700:snapshot"
    url = BASE + "/y700/snapshot"

    def __init__(self, backups, key):
        self.backups, self.key = backups, key

    async def put(self, request):
        if not authorized(request, self.key):
            return result({"error": "unauthorized"}, 401)
        return await self.backups.save(request)


class AdminBackups(HomeAssistantView):
    requires_auth = True
    name = "api:fotoo_phone:admin:snapshots"
    url = BASE + "/admin/snapshots"

    def __init__(self, backups):
        self.backups = backups

    async def get(self, request):
        if not administrator(request):
            return result({"error": "forbidden"}, 403)
        try:
            backups = await self.backups.hass.async_add_executor_job(self.backups.current)
        except (OSError, sqlite3.Error):
            return result({"error": "storage unavailable"}, 503)
        return result({"backups": backups})

    async def put(self, request):
        if not administrator(request):
            return result({"error": "forbidden"}, 403)
        return await self.backups.save(request)


class AdminDownload(HomeAssistantView):
    requires_auth = True
    name = "api:fotoo_phone:admin:download"
    url = BASE + "/admin/snapshots/{slot}"

    def __init__(self, backups):
        self.backups = backups

    async def get(self, request, slot):
        if not administrator(request):
            return result({"error": "forbidden"}, 403)
        if slot not in ("latest", "previous"):
            return result({"error": "not found"}, 404)
        try:
            body = await self.backups.hass.async_add_executor_job(self.backups.download, int(slot == "previous"))
        except (OSError, InvalidSnapshot, sqlite3.Error):
            return result({"error": "storage unavailable"}, 503)
        if body is None:
            return result({"error": "not found"}, 404)
        return web.Response(body=body, content_type=MEDIA,
                            headers={**NO_CACHE, "Content-Disposition": f'attachment; filename="fotoo-location-{slot}.sqlite"'})


async def async_setup_y700(hass, inbox, intake_lock):
    key_store = Store(hass, 1, DOMAIN + "_y700_pairing", private=True)
    state = await key_store.async_load()
    key = state.get("key") if isinstance(state, dict) else None
    if not isinstance(key, str) or not HEX.fullmatch(key):
        key = secrets.token_hex(32)
        await key_store.async_save({"key": key})

    backups = Backups(hass, Path(hass.config.path(".storage", DOMAIN, "y700")))
    for view in (DeviceDelta(hass, inbox, key, intake_lock), DeviceBackup(backups, key),
                 AdminBackups(backups), AdminDownload(backups)):
        hass.http.register_view(view)

    async def pair(call):
        user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if not user or not user.is_admin:
            raise HomeAssistantError("관리자만 사용할 수 있습니다.")
        base = (hass.config.external_url or hass.config.internal_url or "").rstrip("/")
        url = urlsplit(base)
        if not url.hostname or url.scheme != "https" or url.path or url.username or url.password or url.query or url.fragment:
            raise HomeAssistantError("HA의 HTTPS 외부 URL을 먼저 설정하세요.")
        return {"pairing": base + "|" + key}

    hass.services.async_register(DOMAIN, "y700_pair", pair, supports_response=SupportsResponse.ONLY)
