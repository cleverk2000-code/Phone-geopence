"""Authenticated camera-metadata receiver for the private HA instance."""
import asyncio
import hmac
import json
import secrets
from pathlib import Path
import sqlite3

from aiohttp import web
import voluptuous as vol
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from .inbox import MAX_BODY, Conflict, count, ingest, validate
from .y700_api import async_setup_y700

DOMAIN = "fotoo_phone"
CONFIG_SCHEMA = vol.Schema({DOMAIN: vol.Schema({})}, extra=vol.ALLOW_EXTRA)

class PhotoIngest(HomeAssistantView):
    requires_auth = False
    url = "/api/fotoo_phone/v1/ingest"
    name = "api:fotoo_phone:ingest"

    def __init__(self, hass, data, db, lock):
        self.hass, self.data, self.db, self.lock = hass, data, db, lock

    async def post(self, request):
        key = request.headers.get("X-Fotoo-Key", "")
        if len(key) != 64 or not hmac.compare_digest(key, self.data["key"]):
            return web.json_response({"error":"unauthorized"}, status=401)
        if request.content_type != "application/json" or not request.content_length or request.content_length > MAX_BODY:
            return web.json_response({"error":"invalid size"}, status=413)
        try:
            payload = await request.content.readexactly(request.content_length)
            values = validate(json.loads(payload))
        except (ValueError, UnicodeError, asyncio.IncompleteReadError, RecursionError, OverflowError):
            return web.json_response({"error":"invalid metadata"}, status=400)
        try:
            async with self.lock:
                if not hmac.compare_digest(key, self.data["key"]):
                    return web.json_response({"error":"unauthorized"}, status=401)
                result = await self.hass.async_add_executor_job(ingest, self.db, values)
        except Conflict:
            return web.json_response({"error":"identifier conflict"}, status=409)
        except OverflowError:
            return web.json_response({"error":"inbox full"}, status=507)
        except (OSError, sqlite3.Error):
            return web.json_response({"error":"storage unavailable"}, status=503)
        return web.json_response(result)

async def async_setup(hass, config):
    if DOMAIN not in config:
        return True
    state = Store(hass, 1, DOMAIN + "_pairing", private=True)
    data = await state.async_load()
    if not isinstance(data, dict) or not isinstance(data.get("key"), str) or len(data["key"]) != 64:
        data = {"key": secrets.token_hex(32)}
        await state.async_save(data)
    db = Path(hass.config.path(".storage", "fotoo_phone", "metadata.sqlite"))
    lock = asyncio.Lock()
    hass.http.register_view(PhotoIngest(hass,data,db,lock))

    async def admin(call):
        user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if not user or not user.is_admin:
            raise HomeAssistantError("관리자만 사용할 수 있습니다.")

    async def pair(call):
        await admin(call)
        base = (hass.config.external_url or hass.config.internal_url or "").rstrip("/")
        if not base.startswith("https://"):
            raise HomeAssistantError("HA의 HTTPS 외부 URL을 먼저 설정하세요.")
        return {"pairing":base + PhotoIngest.url + "|" + data["key"]}

    async def counts(call):
        await admin(call)
        return {"photos":await hass.async_add_executor_job(count,db)}

    hass.services.async_register(DOMAIN,"pair",pair,supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN,"status",counts,supports_response=SupportsResponse.ONLY)
    await async_setup_y700(hass, db, lock)
    return True
