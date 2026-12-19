"""Mobile-first Home Assistant Ingress web server & OpenCode WebSocket bridge."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import WSMsgType, web

from notifier import HANotifier
from oc_client import OCClient
from providers import ProviderLogin
from settings_manager import SettingsError, SettingsManager, load_model_restrictions

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("opencode.server")

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
ADMIN_GROUP_ID = "system-admin"
_ADMIN_CACHE_TTL_S = 60.0
_HA_CORE_WS_URL = os.environ.get("HA_CORE_WS_URL", "ws://supervisor/core/websocket")


_STATIC_ASSET_ATTR_RE = re.compile(r'((?:href|src)="\./static/[^"?]+\.(?:css|js))(")')


def _compute_asset_version() -> str:
    h = hashlib.sha256()
    paths = sorted(
        p for p in STATIC_DIR.rglob("*")
        if p.is_file() and p.suffix in (".js", ".css")
    )
    for p in paths:
        h.update(str(p.relative_to(STATIC_DIR)).encode("utf-8"))
        h.update(p.read_bytes())
    return h.hexdigest()[:10]


_INGRESS_ALLOWED_PEERS = frozenset({
    "172.30.32.2",
    "::ffff:172.30.32.2",
    "127.0.0.1",
    "::1",
    "::ffff:127.0.0.1",
})

_INDEX_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "connect-src 'self' blob: ws: wss:; "
    "frame-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'"
)


_ADMIN_ONLY_WS_COMMANDS = frozenset({
    "settings_update",
    "settings_action",
    "restart_acp",
    "start_login",
    "submit_login_code",
    "cancel_login",
    "providers_list",
    "provider_disconnect",
    "automations_list",
    "automation_create",
    "automation_update",
    "automation_delete",
    "automation_pause",
    "automation_resume",
    "set_chat_rules",
})


def _normalize_automation(item: dict[str, Any]) -> dict[str, Any]:
    trigger = item.get("trigger") if isinstance(item.get("trigger"), dict) else {}
    kind = str(trigger.get("type") or "")
    norm_trigger: dict[str, Any] = {"type": kind}
    if kind == "cron":
        norm_trigger["cron"] = str(trigger.get("cron") or "")
    elif kind == "every":
        norm_trigger["every"] = str(trigger.get("every") or "")
    action = item.get("action") if isinstance(item.get("action"), dict) else {}
    target = action.get("to") if isinstance(action.get("to"), dict) else {}
    return {
        "id": str(item.get("id") or ""),
        "name": str(item.get("name") or ""),
        "trigger": norm_trigger,
        "prompt": str(action.get("prompt") or "") if action.get("type") == "prompt" else "",
        "sessionID": str(item.get("sessionID") or target.get("session") or ""),
        "status": str(item.get("status") or ""),
        "nextDueAt": item.get("nextDueAt"),
        "runCount": int(item.get("runCount") or 0),
        "lastRunAt": item.get("lastRunAt"),
        "lastOutcome": item.get("lastOutcome") or "",
    }


def _automation_trigger(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise ValueError("Trigger must be an object")
    kind = str(raw.get("type") or "").strip()
    if kind == "cron":
        cron = str(raw.get("cron") or "").strip()
        if not cron:
            raise ValueError("Cron schedule is required")
        return {"type": "cron", "cron": cron}
    if kind == "every":
        every = str(raw.get("every") or "").strip()
        if not every:
            raise ValueError("Interval is required")
        return {"type": "every", "every": every}
    raise ValueError("Schedule type must be cron or every")


async def _broadcast_automations(client: OCClient, broadcast_all: Any) -> list[dict[str, Any]]:
    raw = await client.list_automations()
    automations = [_normalize_automation(item) for item in raw if isinstance(item, dict)]
    await broadcast_all({"type": "automations_state", "automations": automations})
    return automations


def _is_per_user_chats_enabled(settings_mgr: SettingsManager | None) -> bool:
    """Return True when per-user UI conversation separation is enabled."""
    if settings_mgr is not None:
        addon_opts = settings_mgr.addon_options()
        if "per_user_chats" in addon_opts and addon_opts.get("per_user_chats") is not None:
            return bool(addon_opts.get("per_user_chats"))
    return os.environ.get("OC_PER_USER_CHATS", "false").strip().lower() == "true"


def _allowed_non_admin_entries(settings_mgr: SettingsManager) -> set[str]:
    """Return exact HA usernames / user IDs opted into allowed_non_admin_users."""
    addon_opts = settings_mgr.addon_options()
    raw: Any = addon_opts.get("allowed_non_admin_users")
    if raw is None:
        env_val = os.environ.get("OC_ALLOWED_NON_ADMIN_USERS")
        if env_val:
            try:
                raw = json.loads(env_val)
            except json.JSONDecodeError:
                raw = [part for part in env_val.split(",")]
    if not isinstance(raw, list):
        return set()
    return {item.strip() for item in raw if isinstance(item, str) and item.strip()}


def _user_dict_is_admin(user: dict[str, Any]) -> bool:
    return bool(user.get("is_active", True)) and not bool(user.get("system_generated", False)) and (
        bool(user.get("is_owner")) or ADMIN_GROUP_ID in (user.get("group_ids") or [])
    )


async def _fetch_ha_auth_users(
    http_client: aiohttp.ClientSession,
    supervisor_token: str,
    ws_url: str,
) -> dict[str, dict[str, Any]] | None:
    """Query Home Assistant Core WebSocket `config/auth/list` authoritatively."""
    try:
        async with asyncio.timeout(5):
            async with http_client.ws_connect(ws_url) as ws:
                msg = await ws.receive_json()
                if msg.get("type") != "auth_required":
                    return None
                await ws.send_json({"type": "auth", "access_token": supervisor_token})
                auth_res = await ws.receive_json()
                if auth_res.get("type") != "auth_ok":
                    return None
                await ws.send_json({"id": 1, "type": "config/auth/list"})
                list_res = await ws.receive_json()
                if not list_res.get("success") or not isinstance(list_res.get("result"), list):
                    return None
                users_by_id: dict[str, dict[str, Any]] = {}
                for user in list_res["result"]:
                    if isinstance(user, dict):
                        uid = str(user.get("id") or "").strip()
                        if uid:
                            users_by_id[uid] = user
                return users_by_id
    except Exception as exc:
        logger.debug("Could not query HA Core config/auth/list: %s", exc)
        return None


async def _get_ha_auth_users(
    app: web.Application,
    *,
    force_refresh: bool = False,
) -> dict[str, dict[str, Any]] | None:
    cache: dict[str, Any] = app.setdefault("auth_users_cache", {})
    now = time.monotonic()
    cached_users = cache.get("users")
    expires_at = float(cache.get("expires_at") or 0.0)
    if not force_refresh and isinstance(cached_users, dict) and expires_at > now:
        return cached_users

    settings_mgr: SettingsManager = app["settings_mgr"]
    http_client: aiohttp.ClientSession | None = app.get("http_client")
    token = settings_mgr.supervisor_token or os.environ.get("SUPERVISOR_TOKEN", "").strip()
    if not http_client or http_client.closed or not token:
        return None

    fetched = await _fetch_ha_auth_users(http_client, token, app["ha_core_ws_url"])
    if fetched is not None:
        cache["users"] = fetched
        cache["expires_at"] = now + _ADMIN_CACHE_TTL_S
        return fetched
    return None


async def _resolve_user_by_id(
    user_id: str,
    app: web.Application,
    *,
    force_refresh: bool = False,
) -> dict[str, Any] | None:
    """Resolve authoritative user permissions for an Ingress user_id (fails closed inside HA)."""
    settings_mgr: SettingsManager = app["settings_mgr"]
    token = settings_mgr.supervisor_token or os.environ.get("SUPERVISOR_TOKEN", "").strip()
    if not token:
        # Standalone local runs outside Home Assistant have no Supervisor/Ingress proxy.
        return {"user_id": user_id, "username": "", "is_admin": True, "allowed": True}

    uid = (user_id or "").strip()
    if not uid:
        return None

    users = await _get_ha_auth_users(app, force_refresh=force_refresh)
    if users is None:
        return None

    user = users.get(uid)
    if not user or user.get("is_active") is False or bool(user.get("system_generated", False)):
        return None

    is_admin = _user_dict_is_admin(user)
    if is_admin:
        return {
            "user_id": uid,
            "username": str(user.get("username") or "").strip(),
            "is_admin": True,
            "allowed": True,
        }

    username = str(user.get("username") or "").strip()
    allowed_entries = _allowed_non_admin_entries(settings_mgr)
    allowed = (uid in allowed_entries) or (bool(username) and username in allowed_entries)
    return {
        "user_id": uid,
        "username": username,
        "is_admin": False,
        "allowed": allowed,
    }


async def _resolve_ingress_user(
    request: web.Request,
    app: web.Application,
    *,
    force_refresh: bool = False,
) -> dict[str, Any] | None:
    """Verify Ingress caller strictly via Supervisor-managed X-Remote-User-Id and HA Core auth list."""
    user_id = (request.headers.get("X-Remote-User-Id") or "").strip()
    return await _resolve_user_by_id(user_id, app, force_refresh=force_refresh)


def _forbidden_response(request: web.Request, *, terminal_only: bool = False) -> web.Response:
    if (
        request.path == "/ws"
        or request.headers.get("Upgrade", "").lower() == "websocket"
        or "application/json" in request.headers.get("Accept", "")
    ):
        msg = (
            "Administrator access is required to use the Terminal tab."
            if terminal_only
            else "Administrator approval is required to use OpenCode HA."
        )
        return web.json_response({"error": msg}, status=403)
    if terminal_only:
        return web.Response(
            status=403,
            content_type="text/html",
            text=(
                "<html><body style='font-family:system-ui;background:#0f1419;color:#e6edf3;padding:24px'>"
                "<h3>Administrator access required</h3>"
                "<p>Terminal access is restricted to Home Assistant administrators.</p></body></html>"
            ),
        )
    return web.Response(
        status=403,
        content_type="text/html",
        text=(
            "<html><body style='font-family:system-ui;background:#0f1419;color:#e6edf3;padding:24px'>"
            "<h3>Administrator access required</h3>"
            "<p>Access to OpenCode HA is restricted to Home Assistant administrators "
            "unless your user account is explicitly listed in <code>allowed_non_admin_users</code>.</p>"
            "<p>Ask a Home Assistant administrator to add your exact username or user ID in "
            "Settings → Apps → OpenCode HA → Configuration.</p></body></html>"
        ),
    )


@web.middleware
async def _ingress_access_middleware(
    request: web.Request,
    handler: Any,
) -> web.StreamResponse:
    if request.path in ("/api/health", "/api/ha-event"):
        return await handler(request)
    app = request.app
    auth = await _resolve_ingress_user(request, app)
    user_label = (
        request.headers.get("X-Remote-User-Id")
        or request.headers.get("X-Remote-User-Name")
        or "unknown"
    )
    if not auth or not auth["allowed"]:
        logger.warning("Blocked unauthorized Ingress request %s %s for user=%s", request.method, request.path, user_label)
        return _forbidden_response(request)
    if request.path.startswith("/desktop") and not auth["is_admin"]:
        logger.warning("Blocked non-admin desktop request %s %s", request.method, request.path)
        return _forbidden_response(request, terminal_only=True)
    if (request.path == "/terminal" or request.path.startswith("/terminal/")) and not auth["is_admin"]:
        logger.warning("Blocked non-admin terminal request %s %s for user=%s", request.method, request.path, user_label)
        return _forbidden_response(request, terminal_only=True)
    return await handler(request)


@web.middleware
async def _security_and_cache_middleware(
    request: web.Request,
    handler: Any,
) -> web.StreamResponse:
    if (
        request.path != "/api/ha-event"
        and os.environ.get("SUPERVISOR_TOKEN", "").strip()
        and os.environ.get("OC_ALLOW_NON_INGRESS", "").strip().lower() != "true"
    ):
        remote = (request.remote or "").strip()
        if remote and remote not in _INGRESS_ALLOWED_PEERS:
            logger.warning("Blocked non-Ingress request from %s to %s", remote, request.path)
            raise web.HTTPForbidden(text="Forbidden: Home Assistant Ingress only")

    resp = await handler(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    if request.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


def _model_ref_from_value(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        provider = str(value.get("providerID") or value.get("provider") or "").strip()
        model_id = str(value.get("id") or value.get("modelID") or value.get("model") or "").strip()
        variant = str(value.get("variant") or "").strip()
        if provider and model_id:
            return f"{provider}/{model_id}" + (f"#{variant}" if variant else "")
    return ""


def _current_model_ref(client: Any, user_id: str | None, session_id: str | None) -> str:
    if client is None:
        return ""
    snap: Any = None
    try:
        if session_id and hasattr(client, "snapshot"):
            snap = client.snapshot(session_id=session_id, user_id=user_id, is_admin=False)
        elif hasattr(client, "snapshot"):
            snap = client.snapshot()
    except TypeError:
        try:
            snap = client.snapshot()
        except Exception:
            return ""
    except Exception:
        return ""
    if not isinstance(snap, dict):
        return ""
    for opt in snap.get("configOptions") or []:
        if isinstance(opt, dict) and opt.get("id") == "model":
            ref = _model_ref_from_value(opt.get("currentValue"))
            if ref:
                return ref
    return _model_ref_from_value(snap.get("model"))


def _model_allowed(client: Any, user_id: str | None, is_admin: bool, model_ref: str) -> bool:
    if is_admin:
        return True
    ref = (model_ref or "").strip()
    if not ref:
        return True
    checker = getattr(client, "check_model_allowed", None)
    if not callable(checker):
        return True
    try:
        return bool(checker(user_id or "", False, ref))
    except Exception as exc:
        logger.warning("Model restriction check failed for %s: %s", ref, exc)
        return False


def _model_allowlist_for(client: Any, user_id: str | None, is_admin: bool) -> list[str] | None:
    if is_admin:
        return None
    fn = getattr(client, "allowed_models", None)
    if not callable(fn):
        return None
    try:
        allowed = fn(user_id or "", False)
    except Exception as exc:
        logger.warning("Could not load allowed models for user: %s", exc)
        return []
    if allowed is None:
        return None
    if isinstance(allowed, str):
        return [allowed]
    return [str(item) for item in allowed if str(item).strip()]


def _restriction_denial(
    client: Any,
    data: dict[str, Any],
    user_id: str | None,
    cur_sid: str | None,
) -> str | None:
    cmd = data.get("type")
    if cmd == "set_mode":
        mode_id = str(data.get("modeId") or "default").strip() or "default"
        if not _model_allowed(client, user_id, False, mode_id):
            return f"Mode '{mode_id}' is not allowed for your account."
        return None
    if cmd == "set_config":
        config_id = str(data.get("configId") or "").strip().lower()
        value = str(data.get("value") or "").strip()
        if config_id == "model":
            if not _model_allowed(client, user_id, False, value):
                return f"Model '{value}' is not allowed for your account."
        elif config_id in ("thought_level", "effort", "variant"):
            current = _current_model_ref(client, user_id, cur_sid)
            base = current.split("#", 1)[0]
            candidate = f"{base}#{value}" if base and value else base
            if not candidate or not _model_allowed(client, user_id, False, candidate):
                return f"Model effort '{value}' is not allowed for your account."
        return None
    if cmd == "new_session":
        raw_model = data.get("model") if data.get("model") is not None else data.get("modelId")
        model_ref = _model_ref_from_value(raw_model)
        if model_ref and not _model_allowed(client, user_id, False, model_ref):
            return f"Model '{model_ref}' is not allowed for your account."
        mode_id = str(data.get("modeId") or "").strip()
        if mode_id and not _model_allowed(client, user_id, False, mode_id):
            return f"Mode '{mode_id}' is not allowed for your account."
        return None
    return None


def _attach_connection_state(
    snap: dict[str, Any],
    client: Any,
    login_mgr: Any,
    user_id: str | None,
    is_admin: bool,
) -> dict[str, Any]:
    login_snap = login_mgr.snapshot() if login_mgr is not None and hasattr(login_mgr, "snapshot") else {}
    snap["login"] = login_snap
    snap["providers"] = list(login_snap.get("providers") or [])
    allowlist = _model_allowlist_for(client, user_id, is_admin)
    snap["modelAllowlist"] = allowlist
    snap["allowedModels"] = allowlist
    snap["isAdmin"] = is_admin
    return snap


def create_app(
    acp: OCClient | None = None,
    ttyd_url: str | None = None,
    settings: SettingsManager | None = None,
    *,
    model_restrictions_path: str | Path | None = None,
) -> web.Application:
    work_dir = os.environ.get("OC_WORK_DIR", "/homeassistant")
    default_mode = os.environ.get("OC_DEFAULT_MODE", "default")
    allow_turbo = (
        os.environ.get("OC_ALLOW_FULL_AUTO") or os.environ.get("OC_ALLOW_TURBO") or "false"
    ).strip().lower() == "true"
    client = acp or OCClient(cwd=work_dir, default_mode=default_mode, allow_turbo=allow_turbo)
    login_mgr = ProviderLogin()
    settings_mgr = settings or SettingsManager(oc_client=client)
    restrictions_path = (
        Path(model_restrictions_path)
        if model_restrictions_path is not None
        else Path(
            os.environ.get("MODEL_RESTRICTIONS_PATH")
            or getattr(settings_mgr, "model_restrictions_path", "/data/model_restrictions.json")
        )
    )
    if hasattr(client, "set_model_restrictions"):
        # OCClient expects getter(user_id) -> list["provider/model#variant"], read fresh
        # on every check so admin edits apply live.
        def _restrictions_getter(user_id: str | None) -> list[str]:
            data = load_model_restrictions(restrictions_path)
            record = data.get((user_id or "").strip()) if isinstance(data, dict) else None
            if not isinstance(record, dict):
                return []
            entries = record.get("entries")
            return [str(e) for e in entries] if isinstance(entries, list) else []

        client.set_model_restrictions(_restrictions_getter)
    if ttyd_url is None:
        ttyd_url = os.environ.get("TTYD_UPSTREAM", "http://127.0.0.1:7682")
    terminal_upstream = ttyd_url.rstrip("/")
    # OpenCode's own web UI is proxied under /desktop/ with the server password added.
    desktop_upstream = str(getattr(client, "base_url", "") or os.environ.get("OC_URL", "http://127.0.0.1:4096")).rstrip("/")
    desktop_headers = dict(getattr(getattr(client, "_transport", None), "headers", None) or {})
    if not desktop_headers:
        desktop_password = os.environ.get("OC_PASSWORD") or os.environ.get("OPENCODE_PASSWORD") or ""
        if desktop_password:
            desktop_headers["Authorization"] = "Basic " + base64.b64encode(f"opencode:{desktop_password}".encode()).decode()

    app = web.Application(
        client_max_size=20 * 1024 * 1024,
        middlewares=[_security_and_cache_middleware, _ingress_access_middleware],
    )
    asset_version = _compute_asset_version()
    app["acp"] = client
    app["login_mgr"] = login_mgr
    app["settings_mgr"] = settings_mgr
    app["ttyd_url"] = terminal_upstream
    app["ha_core_ws_url"] = _HA_CORE_WS_URL
    app["auth_users_cache"] = {}
    app["websockets"] = set()
    app["ws_contexts"] = {}
    app["user_active_sessions"] = {}
    app["per_user_state"] = {"active": _is_per_user_chats_enabled(settings_mgr)}
    app["terminal_websockets"] = {}
    app["http_client"] = None

    if hasattr(client, "set_view_checker"):
        if getattr(client, "notifier", None) is None:
            client.notifier = getattr(settings_mgr, "notifier", None) or HANotifier(
                options_path=settings_mgr.options_path,
                supervisor_url=settings_mgr.supervisor_url,
                supervisor_token=settings_mgr.supervisor_token or os.environ.get("SUPERVISOR_TOKEN", "").strip() or None,
            )
        settings_mgr.notifier = client.notifier
        # A session counts as viewed only while some connected client shows it and is visible
        # (a locked/backgrounded phone keeps its WebSocket open but should still get notified).
        def _session_is_viewed(sid: str) -> bool:
            if not sid:
                return False
            ctxs = list(app["ws_contexts"].values())
            if app["per_user_state"]["active"]:
                return any(
                    ctx.get("visible", True) and (ctx.get("view") or {}).get("sid") == sid
                    for ctx in ctxs
                )
            return client.active_session_id == sid and any(ctx.get("visible", True) for ctx in ctxs)

        client.set_view_checker(_session_is_viewed)

    async def _close_terminal_entry(entry: dict[str, Any], *, code: int = 4003, reason: bytes = b"Admin access required") -> None:
        client_ws = entry.get("client_ws")
        if client_ws is not None and not client_ws.closed:
            try:
                await client_ws.close(code=code, message=reason)
            except Exception:
                pass
        upstream_ws = entry.get("upstream_ws")
        if upstream_ws is not None and not upstream_ws.closed:
            try:
                await upstream_ws.close()
            except Exception:
                pass

    async def enforce_access_policy(*, force_refresh: bool = False) -> None:
        if force_refresh:
            await _get_ha_auth_users(app, force_refresh=True)
        prev_per_user = bool(app["per_user_state"]["active"])
        new_per_user = _is_per_user_chats_enabled(settings_mgr)
        per_user_changed = prev_per_user != new_per_user
        app["per_user_state"]["active"] = new_per_user
        for ctx in list(app["ws_contexts"].values()):
            ws_conn = ctx["ws"]
            if ws_conn.closed:
                continue
            resolved = await _resolve_user_by_id(ctx["user_id"], app, force_refresh=False)
            if not resolved or not resolved["allowed"] or resolved["is_admin"] != ctx["is_admin"]:
                await ws_conn.close(code=4003, message=b"Access revoked")
                continue
            if per_user_changed and ctx.get("on_per_user_toggled") is not None:
                await ctx["on_per_user_toggled"](new_per_user)
        for term_entry in list(app["terminal_websockets"].values()):
            c_ws = term_entry["client_ws"]
            if c_ws.closed:
                continue
            resolved = await _resolve_user_by_id(term_entry["user_id"], app, force_refresh=False)
            if not resolved or not resolved["is_admin"]:
                await _close_terminal_entry(term_entry)

    app["enforce_access_policy"] = enforce_access_policy

    async def broadcast_all(payload: dict[str, Any]) -> None:
        for ws_conn in list(app["websockets"]):
            if not ws_conn.closed:
                try:
                    await ws_conn.send_json(payload)
                except Exception:
                    pass

    async def on_startup(app_inst: web.Application) -> None:
        app_inst["http_client"] = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=10)
        )
        if hasattr(login_mgr, "http_client"):
            login_mgr.http_client = app_inst["http_client"]

        # Try initial OpenCode connection in background so UI loads instantly while it starts
        async def _boot_client() -> None:
            try:
                await client.start()
                if not client.active_session_id and not bool(app_inst["per_user_state"]["active"]):
                    await client.new_session()
            except Exception as exc:
                logger.warning("Initial OpenCode boot deferred: %s", exc)
            if hasattr(login_mgr, "refresh_providers"):
                try:
                    await login_mgr.refresh_providers()
                except Exception:
                    pass

        app_inst["boot_task"] = asyncio.create_task(_boot_client(), name="oc-boot")

    async def on_cleanup(app_inst: web.Application) -> None:
        boot_task = app_inst.get("boot_task")
        if boot_task and not boot_task.done():
            boot_task.cancel()
        for ws in list(app_inst["websockets"]):
            await ws.close(code=1001, message=b"Server shutting down")
        for term_entry in list(app_inst["terminal_websockets"].values()):
            await _close_terminal_entry(term_entry, code=1001, reason=b"Server shutting down")
        await login_mgr.cancel()
        await client.stop()
        http_client: aiohttp.ClientSession | None = app_inst.get("http_client")
        if http_client and not http_client.closed:
            await http_client.close()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    # ------------------------------------------------------------------
    # Static UI & Health API
    # ------------------------------------------------------------------

    async def handle_index(_request: web.Request) -> web.StreamResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        html = _STATIC_ASSET_ATTR_RE.sub(rf"\1?v={asset_version}\2", html)
        return web.Response(
            text=html,
            content_type="text/html",
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Content-Security-Policy": _INDEX_CSP,
            },
        )

    async def handle_artifact_file(request: web.Request) -> web.StreamResponse:
        per_user = bool(app["per_user_state"]["active"])
        auth = await _resolve_ingress_user(request, app)
        if not auth or not auth["allowed"]:
            raise web.HTTPForbidden(text="Forbidden")
        user_id = str(auth.get("user_id") or "")
        is_admin = bool(auth["is_admin"])
        raw_sid = (request.query.get("session") or "").strip()
        if per_user:
            sid = raw_sid or str(app["user_active_sessions"].get(user_id) or "").strip()
        else:
            sid = raw_sid or (client.active_session_id or "").strip()
        name = (request.query.get("name") or "").strip()
        as_download = (request.query.get("download") or "").strip().lower() in ("1", "true", "yes")
        if not sid or not name:
            raise web.HTTPBadRequest(text="Missing session or name")
        if per_user and not client.can_access_session(sid, user_id=user_id, is_admin=is_admin):
            raise web.HTTPForbidden(text="Forbidden")
        try:
            if as_download:
                file_path, download_name, mime = client.resolve_artifact_download(sid, name)
            else:
                file_path, mime = client.resolve_artifact_image(sid, name)
                download_name = ""
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc)) from exc
        except FileNotFoundError as exc:
            raise web.HTTPNotFound(text=str(exc)) from exc
        headers = {
            "Content-Type": mime,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }
        if as_download and download_name:
            headers["Content-Disposition"] = f'attachment; filename="{download_name}"'
        return web.FileResponse(path=file_path, headers=headers)

    async def handle_health(_request: web.Request) -> web.Response:
        # Never awaits upstream: the Supervisor watchdog must get a fast 200 even while
        # OpenCode is starting or restarting. `connected` reflects the adapter's readiness.
        return web.json_response(
            {
                "ok": True,
                "connected": bool(getattr(client, "connected", False)),
                "agentInfo": getattr(client, "agent_info", {}) or {},
                "workingDir": getattr(client, "cwd", work_dir),
                "sessionId": getattr(client, "active_session_id", None),
                "terminalEnabled": bool(terminal_upstream),
            }
        )

    async def handle_ha_event(request: web.Request) -> web.Response:
        settings_mgr: SettingsManager = app["settings_mgr"]
        try:
            raw_opts = settings_mgr._read_options_raw()
        except Exception:
            raw_opts = {}
        token_val = raw_opts.get("event_token")
        if token_val is None:
            token_val = settings_mgr.addon_options().get("event_token")
        expected = token_val.strip() if isinstance(token_val, str) else ""
        if not expected:
            return web.json_response({"error": "not found"}, status=404)
        provided = request.headers.get("X-Event-Token") or ""
        if not secrets.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            data = await request.json()
        except Exception:
            return web.json_response({"error": "invalid json"}, status=400)
        if not isinstance(data, dict):
            return web.json_response({"error": "invalid body"}, status=400)
        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return web.json_response({"error": "prompt is required"}, status=400)
        session_id = data.get("session_id")
        if not isinstance(session_id, str) or not session_id.strip():
            session_id = None
        try:
            res = await client.send_prompt(text=prompt, session_id=session_id)
        except Exception as exc:
            logger.warning("HA event prompt failed: %s", type(exc).__name__)
            return web.json_response({"error": "upstream failed"}, status=502)
        sid = res.get("sessionId") if isinstance(res, dict) else None
        return web.json_response({"ok": True, "sessionId": sid}, status=202)

    # ------------------------------------------------------------------
    # Chat WebSocket Endpoint (./ws)
    # ------------------------------------------------------------------

    async def handle_ws(request: web.Request) -> web.WebSocketResponse:
        auth = await _resolve_ingress_user(request, app)
        if not auth or not auth["allowed"]:
            raise web.HTTPForbidden(text="Forbidden")
        is_admin = bool(auth["is_admin"])
        user_id = str(auth.get("user_id") or "")
        ws = web.WebSocketResponse(heartbeat=25.0, max_msg_size=20 * 1024 * 1024)
        await ws.prepare(request)
        app["websockets"].add(ws)

        # Each connection views its own conversation. The user-level map is only the
        # default for the user's next connection (and the artifact HTTP fallback).
        conn_view = {"sid": app["user_active_sessions"].get(user_id) if user_id else None}

        def _get_user_sid() -> str | None:
            if not user_id:
                return None
            return conn_view["sid"]

        def _set_user_sid(sid: str | None) -> None:
            if not user_id:
                return
            prev = conn_view["sid"]
            conn_view["sid"] = sid
            if sid:
                app["user_active_sessions"][user_id] = sid
            elif app["user_active_sessions"].get(user_id) == prev:
                app["user_active_sessions"].pop(user_id, None)

        def _set_visible(visible: bool) -> None:
            ctx = app["ws_contexts"].get(id(ws))
            if ctx is not None:
                ctx["visible"] = bool(visible)

        async def send_json(payload: dict[str, Any]) -> None:
            if not ws.closed:
                try:
                    await ws.send_json(payload)
                except (ConnectionResetError, ConnectionError, RuntimeError):
                    pass

        def _subscribe_for_mode(per_user_enabled: bool) -> Any:
            if per_user_enabled:
                return client.subscribe(
                    send_json,
                    session_getter=_get_user_sid,
                    user_context=(user_id, is_admin),
                )
            return client.subscribe(send_json)

        per_user = bool(app["per_user_state"]["active"])
        unsubscribe: Any = lambda: None

        async def _ensure_user_session_snapshot() -> dict[str, Any]:
            cur = _get_user_sid()
            if cur and not client.can_access_session(cur, user_id=user_id, is_admin=is_admin):
                _set_user_sid(None)
                cur = None
            if client.connected and user_id:
                if cur:
                    if not client.has_session_state(cur):
                        return await client.load_session(cur, user_id=user_id, is_admin=is_admin)
                    return client.snapshot(session_id=cur, user_id=user_id, is_admin=is_admin)
                try:
                    accessible = await client.list_sessions(user_id=user_id, is_admin=is_admin)
                except Exception:
                    accessible = []
                if accessible:
                    picked = str(accessible[0].get("sessionId") or "").strip()
                    if picked:
                        snap_loaded = await client.load_session(
                            picked,
                            title=accessible[0].get("title"),
                            user_id=user_id,
                            is_admin=is_admin,
                        )
                        _set_user_sid(picked)
                        return snap_loaded
                created = await client.new_session(user_id=user_id, is_admin=is_admin)
                _set_user_sid(created.get("sessionId") or created.get("activeSessionId"))
                return created
            return client.snapshot(session_id=cur, user_id=user_id, is_admin=is_admin)

        async def _on_per_user_toggled(new_per_user: bool) -> None:
            nonlocal unsubscribe
            unsubscribe()
            unsubscribe = lambda: None
            if new_per_user:
                try:
                    snap_obj = await _ensure_user_session_snapshot()
                except Exception as exc:
                    logger.warning("Failed initializing per-user session on toggle: %s", exc)
                    snap_obj = client.snapshot(session_id=None, user_id=user_id, is_admin=is_admin)
            else:
                snap_obj = client.snapshot()
            _attach_connection_state(snap_obj, client, login_mgr, user_id, is_admin)
            await send_json({"type": "state_sync", "state": snap_obj})
            unsubscribe = _subscribe_for_mode(new_per_user)
            if client.connected:
                try:
                    if new_per_user:
                        sessions = await client.list_sessions(user_id=user_id, is_admin=is_admin)
                    else:
                        sessions = await client.list_sessions()
                    await send_json({"type": "sessions_list", "sessions": sessions})
                except Exception:
                    pass

        app["ws_contexts"][id(ws)] = {
            "ws": ws,
            "user_id": user_id,
            "is_admin": is_admin,
            "on_per_user_toggled": _on_per_user_toggled,
            "visible": True,
            "view": conn_view,
        }

        try:
            # Ensure OpenCode is connected and has an active session on first connect
            if not client.connected:
                try:
                    await client.start()
                except Exception as exc:
                    await send_json({"type": "error", "error": str(exc)})
            per_user = bool(app["per_user_state"]["active"])
            if per_user:
                try:
                    snap = await _ensure_user_session_snapshot()
                except Exception as exc:
                    await send_json({"type": "error", "error": str(exc)})
                    snap = client.snapshot(session_id=None, user_id=user_id, is_admin=is_admin)
            else:
                if client.connected and not client.active_session_id:
                    try:
                        await client.new_session()
                    except Exception as exc:
                        await send_json({"type": "error", "error": str(exc)})
                snap = client.snapshot()

            _attach_connection_state(snap, client, login_mgr, user_id, is_admin)
            await send_json({"type": "state_sync", "state": snap})
            unsubscribe = _subscribe_for_mode(bool(app["per_user_state"]["active"]))

            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    current_auth = await _resolve_user_by_id(user_id, app)
                    if not current_auth or not current_auth["allowed"]:
                        await ws.close(code=4003, message=b"Access revoked")
                        break
                    is_admin = bool(current_auth["is_admin"])
                    app["ws_contexts"][id(ws)]["is_admin"] = is_admin
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        await send_json({"type": "error", "error": "Invalid JSON message"})
                        continue
                    if not isinstance(data, dict):
                        await send_json({"type": "error", "error": "WebSocket payload must be a JSON object"})
                        continue
                    await _dispatch_ws_command(
                        client,
                        login_mgr,
                        broadcast_all,
                        send_json,
                        data,
                        settings_mgr,
                        on_addon_updated=lambda: enforce_access_policy(force_refresh=True),
                        user_id=user_id,
                        is_admin=is_admin,
                        per_user_state=app["per_user_state"],
                        get_user_sid=_get_user_sid,
                        set_user_sid=_set_user_sid,
                        set_visible=_set_visible,
                        app=app,
                    )
                elif msg.type == WSMsgType.ERROR:
                    logger.warning("WebSocket closed with error: %s", ws.exception())
        finally:
            unsubscribe()
            app["ws_contexts"].pop(id(ws), None)
            app["websockets"].discard(ws)

        return ws

    # ------------------------------------------------------------------
    # Reverse Proxy for Optional Terminal Tab (./terminal -> 127.0.0.1:7682)
    # ------------------------------------------------------------------

    async def handle_desktop_proxy(request: web.Request) -> web.StreamResponse:
        """Serve OpenCode's own web UI under /desktop/ with the server password added."""
        http_client: aiohttp.ClientSession = app["http_client"]
        tail = request.match_info.get("tail", "")
        upstream_path = "/" + (tail.lstrip("/") if tail else "")
        if not upstream_path.endswith("/") and (request.path.endswith("/") or request.path.endswith("/desktop")):
            upstream_path += "/"
        target_url = desktop_upstream + upstream_path
        if request.query_string:
            target_url += f"?{request.query_string}"

        if request.headers.get("Upgrade", "").lower() == "websocket":
            protocols = tuple(
                p.strip() for p in request.headers.get("Sec-WebSocket-Protocol", "").split(",") if p.strip()
            )
            client_ws = web.WebSocketResponse(protocols=protocols, heartbeat=25.0)
            await client_ws.prepare(request)
            ws_url = target_url.replace("http://", "ws://", 1).replace("https://", "wss://", 1)
            try:
                async with http_client.ws_connect(ws_url, protocols=protocols, headers=desktop_headers) as upstream_ws:
                    async def pump(src: Any, dst: Any) -> None:
                        async for m in src:
                            if m.type == WSMsgType.BINARY:
                                await dst.send_bytes(m.data)
                            elif m.type == WSMsgType.TEXT:
                                await dst.send_str(m.data)
                            elif m.type == WSMsgType.CLOSE:
                                break
                    tasks = [
                        asyncio.create_task(pump(client_ws, upstream_ws)),
                        asyncio.create_task(pump(upstream_ws, client_ws)),
                    ]
                    _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in pending:
                        task.cancel()
            except Exception as exc:
                logger.warning("Desktop WebSocket proxy failed: %s", exc)
            finally:
                if not client_ws.closed:
                    await client_ws.close()
            return client_ws

        try:
            async with http_client.request(
                request.method,
                target_url,
                headers=desktop_headers,
                data=await request.read() if request.method != "GET" else None,
                allow_redirects=False,
            ) as upstream:
                resp = web.StreamResponse(
                    status=upstream.status,
                    headers={
                        k: v
                        for k, v in upstream.headers.items()
                        if k.lower() not in ("content-encoding", "transfer-encoding", "content-length", "connection", "location", "content-security-policy", "x-frame-options")
                    },
                )
                location = upstream.headers.get("Location")
                if location:
                    # Keep upstream redirects inside the /desktop/ prefix.
                    resp.headers["Location"] = "/desktop/" + location.lstrip("/")
                resp.headers.setdefault("X-Content-Type-Options", "nosniff")
                await resp.prepare(request)
                async for chunk in upstream.content.iter_any():
                    await resp.write(chunk)
                await resp.write_eof()
                return resp
        except Exception as exc:
            logger.warning("Desktop proxy error: %s", exc)
            return web.Response(status=502, text="OpenCode's web UI is not reachable.")

    async def handle_terminal_proxy(request: web.Request) -> web.StreamResponse:
        if not terminal_upstream:
            return web.Response(
                status=404,
                content_type="text/html",
                text=(
                    "<html><body style='font-family:system-ui;background:#0f1419;color:#e6edf3;padding:24px'>"
                    "<h3>Terminal tab is disabled</h3>"
                    "<p>Enable <code>enable_terminal_tab</code> in the add-on configuration to use it.</p></body></html>"
                ),
            )
        http_client: aiohttp.ClientSession = app["http_client"]
        tail = request.match_info.get("tail", "")
        target_path = f"/{tail}" if tail else "/"
        if request.query_string:
            target_path = f"{target_path}?{request.query_string}"
        target_url = f"{terminal_upstream}{target_path}"

        # WebSocket upgrade (ttyd uses subprotocol "tty")
        if request.headers.get("Upgrade", "").lower() == "websocket":
            requested_protos = [
                p.strip()
                for p in request.headers.get("Sec-WebSocket-Protocol", "").split(",")
                if p.strip()
            ]
            protocols = tuple(requested_protos) if requested_protos else ("tty",)
            term_user_id = (request.headers.get("X-Remote-User-Id") or "").strip()
            client_ws = web.WebSocketResponse(protocols=protocols, heartbeat=25.0)
            await client_ws.prepare(request)

            ws_url = target_url.replace("http://", "ws://", 1).replace("https://", "wss://", 1)
            term_entry: dict[str, Any] = {
                "client_ws": client_ws,
                "upstream_ws": None,
                "user_id": term_user_id,
            }
            app["terminal_websockets"][id(client_ws)] = term_entry
            try:
                async with http_client.ws_connect(ws_url, protocols=protocols) as upstream_ws:
                    term_entry["upstream_ws"] = upstream_ws

                    async def _client_to_upstream() -> None:
                        async for m in client_ws:
                            current_auth = await _resolve_user_by_id(term_user_id, app)
                            if not current_auth or not current_auth["is_admin"]:
                                await _close_terminal_entry(term_entry)
                                break
                            if m.type == WSMsgType.BINARY:
                                await upstream_ws.send_bytes(m.data)
                            elif m.type == WSMsgType.TEXT:
                                await upstream_ws.send_str(m.data)
                            elif m.type == WSMsgType.CLOSE:
                                await upstream_ws.close()
                                break

                    async def _upstream_to_client() -> None:
                        async for m in upstream_ws:
                            if m.type == WSMsgType.BINARY:
                                await client_ws.send_bytes(m.data)
                            elif m.type == WSMsgType.TEXT:
                                await client_ws.send_str(m.data)
                            elif m.type == WSMsgType.CLOSE:
                                await client_ws.close()
                                break

                    t1 = asyncio.create_task(_client_to_upstream())
                    t2 = asyncio.create_task(_upstream_to_client())
                    _, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
                    for task in pending:
                        task.cancel()
            except Exception as exc:
                logger.warning("Terminal WebSocket proxy failed: %s", exc)
                if not client_ws.closed:
                    await client_ws.close(code=1011, message=b"Terminal unavailable")
            finally:
                app["terminal_websockets"].pop(id(client_ws), None)
            return client_ws

        # Standard HTTP request to ttyd
        try:
            body = await request.read()
            fwd_headers = {
                k: v
                for k, v in request.headers.items()
                if k.lower() not in ("host", "connection", "accept-encoding", "content-length")
            }
            async with http_client.request(
                request.method,
                target_url,
                headers=fwd_headers,
                data=body or None,
                allow_redirects=False,
            ) as resp:
                raw = await resp.read()
                resp_headers = {
                    k: v
                    for k, v in resp.headers.items()
                    if k.lower() not in ("content-encoding", "transfer-encoding", "content-length", "connection")
                }
                return web.Response(status=resp.status, body=raw, headers=resp_headers)
        except Exception as exc:
            logger.warning("Terminal HTTP proxy error: %s", exc)
            return web.Response(
                status=503,
                content_type="text/html",
                text=(
                    "<html><body style='font-family:system-ui;background:#0f1419;color:#e6edf3;padding:24px'>"
                    "<h3>Terminal is starting up…</h3>"
                    "<p>Wait a moment and tap Reload Terminal.</p></body></html>"
                ),
            )

    app.router.add_get("/", handle_index)
    app.router.add_get("/api/health", handle_health)
    app.router.add_post("/api/ha-event", handle_ha_event)
    app.router.add_get("/api/artifact-file", handle_artifact_file)
    app.router.add_get("/ws", handle_ws)
    app.router.add_static("/static", STATIC_DIR, show_index=False)
    app.router.add_route("*", "/desktop", handle_desktop_proxy)
    app.router.add_route("*", "/desktop/{tail:.*}", handle_desktop_proxy)
    app.router.add_route("*", "/terminal", handle_terminal_proxy)
    app.router.add_route("*", "/terminal/{tail:.*}", handle_terminal_proxy)

    return app


async def _dispatch_ws_command(
    client: OCClient,
    login_mgr: ProviderLogin,
    broadcast_all: Any,
    send_json: Any,
    data: dict[str, Any],
    settings_mgr: SettingsManager | None = None,
    on_addon_updated: Any = None,
    *,
    user_id: str | None = None,
    is_admin: bool = True,
    per_user_state: dict[str, Any] | None = None,
    get_user_sid: Any = None,
    set_user_sid: Any = None,
    set_visible: Any = None,
    app: web.Application | None = None,
) -> None:
    cmd = data.get("type")
    per_user = bool((per_user_state or {}).get("active"))
    uid_scope: str | None = (user_id or "") if per_user else None
    cur_sid: str | None = get_user_sid() if (per_user and get_user_sid is not None) else None
    try:
        if not is_admin:
            if (
                cmd in _ADMIN_ONLY_WS_COMMANDS
                or (cmd == "set_mode" and str(data.get("modeId") or "").strip().lower() == "turbo")
                or (
                    cmd == "set_config"
                    and str(data.get("configId") or "").strip().lower() == "mode"
                    and str(data.get("value") or "").strip().lower() == "turbo"
                )
            ):
                await send_json({"type": "error", "error": "Administrator access is required for this action."})
                return
            denial = _restriction_denial(client, data, user_id, cur_sid)
            if denial:
                await send_json({"type": "error", "error": denial})
                return
        if cmd in ("settings_get", "settings_update", "settings_action"):
            if settings_mgr is None:
                await send_json({"type": "error", "error": "Settings are not available"})
                return
            await _handle_settings_command(
                settings_mgr,
                send_json,
                cmd,
                data,
                on_addon_updated=on_addon_updated,
                is_admin=is_admin,
                login_mgr=login_mgr,
                client=client,
                app=app,
            )
            return
        if cmd == "set_visible":
            if set_visible is not None:
                set_visible(bool(data.get("visible", True)))
            return
        if cmd == "sync":
            if per_user:
                if cur_sid and not client.can_access_session(cur_sid, user_id=uid_scope, is_admin=is_admin):
                    cur_sid = None
                    if set_user_sid is not None:
                        set_user_sid(None)
                snap = client.snapshot(session_id=cur_sid, user_id=uid_scope, is_admin=is_admin)
            else:
                snap = client.snapshot()
            _attach_connection_state(snap, client, login_mgr, user_id, is_admin)
            await send_json({"type": "state_sync", "state": snap})
        elif cmd == "providers_list":
            error = ""
            providers: list[dict[str, Any]] = []
            if hasattr(login_mgr, "list_providers"):
                try:
                    providers = await login_mgr.list_providers()
                except Exception as exc:
                    error = str(exc)[:300]
            else:
                providers = list((login_mgr.snapshot() or {}).get("providers") or [])
            payload: dict[str, Any] = {"type": "providers_list", "providers": providers}
            if error:
                payload["error"] = error
            await send_json(payload)
        elif cmd == "provider_disconnect":
            pid = str(data.get("providerId") or "").strip()
            error = ""
            providers: list[dict[str, Any]] = []
            if not pid:
                error = "Missing provider"
            elif hasattr(login_mgr, "disconnect_provider"):
                try:
                    providers = await login_mgr.disconnect_provider(pid)
                except Exception as exc:
                    error = str(exc)[:300]
            else:
                error = "Disconnecting providers is not supported"
            if error:
                providers = list((login_mgr.snapshot() or {}).get("providers") or [])
            await send_json(
                {
                    "type": "provider_disconnect_result",
                    "ok": not error,
                    "providerId": pid,
                    "providers": providers,
                    "error": error,
                }
            )
        elif cmd == "automations_list":
            await _broadcast_automations(client, broadcast_all)
        elif cmd == "automation_create":
            name = str(data.get("name") or "").strip()
            prompt = str(data.get("prompt") or "").strip()
            if not name or not prompt:
                await send_json({"type": "error", "error": "Enter a name and a prompt for the scheduled prompt."})
                return
            trigger = _automation_trigger(data.get("trigger"))
            created = await client.new_session()
            sid = str(
                (created or {}).get("sessionId") or (created or {}).get("activeSessionId") or ""
            ).strip()
            if not sid:
                raise RuntimeError("Could not create a chat session for the scheduled prompt")
            await client.create_automation(
                {
                    "name": name,
                    "trigger": trigger,
                    "action": {"type": "prompt", "prompt": prompt, "to": {"session": sid}},
                    "sessionID": sid,
                }
            )
            await _broadcast_automations(client, broadcast_all)
        elif cmd == "automation_update":
            aid = str(data.get("id") or "").strip()
            if not aid:
                await send_json({"type": "error", "error": "Missing automation ID"})
                return
            patch: dict[str, Any] = {}
            if data.get("name") is not None:
                name = str(data.get("name") or "").strip()
                if not name:
                    await send_json({"type": "error", "error": "Name cannot be empty"})
                    return
                patch["name"] = name
            if data.get("trigger") is not None:
                patch["trigger"] = _automation_trigger(data.get("trigger"))
            if data.get("prompt") is not None:
                prompt = str(data.get("prompt") or "").strip()
                if not prompt:
                    await send_json({"type": "error", "error": "Prompt cannot be empty"})
                    return
                current = next(
                    (
                        item
                        for item in await client.list_automations()
                        if isinstance(item, dict) and str(item.get("id") or "") == aid
                    ),
                    None,
                )
                if current is None:
                    raise RuntimeError("Automation not found")
                action = current.get("action") if isinstance(current.get("action"), dict) else {}
                target = action.get("to") if isinstance(action.get("to"), dict) else None
                if not target:
                    sid = str(current.get("sessionID") or "").strip()
                    if sid:
                        target = {"session": sid}
                if not target:
                    raise RuntimeError("Automation has no target session")
                patch["action"] = {"type": "prompt", "prompt": prompt, "to": target}
            if not patch:
                await send_json({"type": "error", "error": "No changes provided"})
                return
            await client.update_automation(aid, patch)
            await _broadcast_automations(client, broadcast_all)
        elif cmd == "automation_delete":
            aid = str(data.get("id") or "").strip()
            if not aid:
                await send_json({"type": "error", "error": "Missing automation ID"})
                return
            await client.delete_automation(aid)
            await _broadcast_automations(client, broadcast_all)
        elif cmd == "automation_pause":
            aid = str(data.get("id") or "").strip()
            if not aid:
                await send_json({"type": "error", "error": "Missing automation ID"})
                return
            await client.pause_automation(aid)
            await _broadcast_automations(client, broadcast_all)
        elif cmd == "automation_resume":
            aid = str(data.get("id") or "").strip()
            if not aid:
                await send_json({"type": "error", "error": "Missing automation ID"})
                return
            await client.resume_automation(aid)
            await _broadcast_automations(client, broadcast_all)
        elif cmd == "start_login":
            async def _on_login_success() -> None:
                if hasattr(client, "auth_required"):
                    client.auth_required = False
                await client.restart()
                if per_user:
                    created = await client.new_session(user_id=uid_scope, is_admin=is_admin)
                    new_sid = created.get("sessionId") or created.get("activeSessionId")
                    if set_user_sid is not None:
                        set_user_sid(new_sid)
                    _attach_connection_state(created, client, login_mgr, user_id, is_admin)
                    await send_json({"type": "state_sync", "state": created})
                else:
                    await client.new_session()

            asyncio.create_task(
                login_mgr.start(
                    broadcast_all,
                    str(data.get("providerId") or ""),
                    str(data.get("methodId") or ""),
                    on_success=_on_login_success,
                ),
                name="ws-start-login",
            )
        elif cmd == "submit_login_code":
            async def _on_login_success() -> None:
                if hasattr(client, "auth_required"):
                    client.auth_required = False
                await client.restart()
                if per_user:
                    created = await client.new_session(user_id=uid_scope, is_admin=is_admin)
                    new_sid = created.get("sessionId") or created.get("activeSessionId")
                    if set_user_sid is not None:
                        set_user_sid(new_sid)
                    _attach_connection_state(created, client, login_mgr, user_id, is_admin)
                    await send_json({"type": "state_sync", "state": created})
                else:
                    await client.new_session()

            asyncio.create_task(
                login_mgr.submit_code(
                    str(data.get("attemptId") or ""),
                    str(data.get("code") or ""),
                    broadcast_all,
                    on_success=_on_login_success,
                ),
                name="ws-submit-login-code",
            )
        elif cmd == "cancel_login":
            await login_mgr.cancel(str(data.get("attemptId") or ""), broadcast_all)
        elif cmd == "list_sessions":
            if per_user:
                sessions = await client.list_sessions(user_id=uid_scope, is_admin=is_admin)
            else:
                sessions = await client.list_sessions()
            await send_json({"type": "sessions_list", "sessions": sessions})
        elif cmd == "new_session":
            model_arg = data.get("model")
            extra_model = {"model": model_arg} if model_arg is not None else {}
            if per_user:
                snap = await client.new_session(
                    mode_id=data.get("modeId"),
                    user_id=uid_scope,
                    is_admin=is_admin,
                    **extra_model,
                )
                new_sid = snap.get("sessionId") or snap.get("activeSessionId")
                if set_user_sid is not None:
                    set_user_sid(new_sid)
                _attach_connection_state(snap, client, login_mgr, user_id, is_admin)
                await send_json({"type": "state_sync", "state": snap})
            else:
                await client.new_session(mode_id=data.get("modeId"), **extra_model)
        elif cmd == "load_session":
            sid = data.get("sessionId")
            if not sid:
                await send_json({"type": "error", "error": "Missing sessionId"})
                return
            if per_user:
                snap = await client.load_session(
                    sid,
                    title=data.get("title"),
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
                if set_user_sid is not None:
                    set_user_sid(sid)
                _attach_connection_state(snap, client, login_mgr, user_id, is_admin)
                await send_json({"type": "state_sync", "state": snap})
            else:
                await client.load_session(sid, title=data.get("title"))
        elif cmd == "delete_session":
            sid = str(data.get("sessionId") or "").strip()
            if not sid:
                await send_json({"type": "error", "error": "Missing sessionId"})
                return
            if per_user:
                sessions = await client.delete_session(sid, user_id=uid_scope, is_admin=is_admin)
                await send_json({"type": "session_deleted", "sessionId": sid, "sessions": sessions})
                if cur_sid == sid:
                    next_sid = str(sessions[0].get("sessionId") or "").strip() or None if sessions else None
                    if next_sid:
                        snap = await client.load_session(
                            next_sid,
                            title=sessions[0].get("title"),
                            user_id=uid_scope,
                            is_admin=is_admin,
                        )
                        if set_user_sid is not None:
                            set_user_sid(next_sid)
                    else:
                        try:
                            snap = await client.new_session(user_id=uid_scope, is_admin=is_admin)
                            if set_user_sid is not None:
                                set_user_sid(snap.get("sessionId") or snap.get("activeSessionId"))
                        except PermissionError:
                            if set_user_sid is not None:
                                set_user_sid(None)
                            snap = client.snapshot(session_id=None, user_id=uid_scope, is_admin=is_admin)
                    _attach_connection_state(snap, client, login_mgr, user_id, is_admin)
                    await send_json({"type": "state_sync", "state": snap})
            else:
                sessions = await client.delete_session(sid)
                await send_json({"type": "session_deleted", "sessionId": sid, "sessions": sessions})
        elif cmd == "pin_session":
            sid = str(data.get("sessionId") or "").strip()
            if not sid:
                await send_json({"type": "error", "error": "Missing sessionId"})
                return
            pinned = bool(data.get("pinned", True))
            if per_user:
                sessions = await client.pin_session(
                    sid,
                    pinned=pinned,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                sessions = await client.pin_session(sid, pinned=pinned)
            await send_json({"type": "session_pinned", "sessionId": sid, "pinned": pinned, "sessions": sessions})
        elif cmd == "rename_session":
            sid = str(data.get("sessionId") or "").strip()
            if not sid:
                await send_json({"type": "error", "error": "Missing sessionId"})
                return
            new_title = str(data.get("title") or "")
            if per_user:
                sessions = await client.rename_session(
                    sid,
                    title=new_title,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                sessions = await client.rename_session(sid, title=new_title)
            await send_json({"type": "session_renamed", "sessionId": sid, "title": new_title.strip(), "sessions": sessions})
        elif cmd == "fork_session":
            raw_sid = str(data.get("sessionId") or "").strip() or None
            message_id = str(data.get("messageId") or "").strip() or None
            title = str(data.get("title") or "").strip() or None
            if per_user:
                res = await client.fork_session(
                    session_id=raw_sid or cur_sid,
                    message_id=message_id,
                    title=title,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
                if set_user_sid is not None:
                    set_user_sid(res["sessionId"])
                snap = res["snapshot"]
                _attach_connection_state(snap, client, login_mgr, user_id, is_admin)
                await send_json({"type": "state_sync", "state": snap})
            else:
                res = await client.fork_session(
                    session_id=raw_sid,
                    message_id=message_id,
                    title=title,
                )
            await send_json({"type": "session_forked", "sessionId": res["sessionId"], "sessions": res["sessions"]})
        elif cmd == "load_older_history":
            before_offset = int(data.get("beforeOffset") or 0)
            if per_user:
                page = await client.get_older_history(
                    before_offset,
                    session_id=cur_sid,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                page = await client.get_older_history(before_offset)
            await send_json({"type": "older_history", **page})
        elif cmd == "run_local_command":
            sub = str(data.get("command") or "").strip().lower()
            if not sub:
                await send_json({"type": "error", "error": "Missing command"})
                return
            if per_user:
                result = await client.run_cli_info(
                    sub,
                    session_id=cur_sid,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                result = await client.run_cli_info(sub)
            await send_json({"type": "local_command_result", **result})
        elif cmd == "list_artifacts":
            raw_sid = str(data.get("sessionId") or "").strip()
            if per_user:
                target_sid = raw_sid or cur_sid
                result = client.list_artifacts(
                    session_id=target_sid,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                result = client.list_artifacts(session_id=raw_sid or None)
            await send_json({"type": "artifacts_list", **result})
        elif cmd == "get_artifact":
            name = str(data.get("name") or "").strip()
            if not name:
                await send_json({"type": "error", "error": "Missing artifact name"})
                return
            raw_sid = str(data.get("sessionId") or "").strip()
            if per_user:
                target_sid = raw_sid or cur_sid
                result = client.read_artifact(
                    name=name,
                    session_id=target_sid,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                result = client.read_artifact(name=name, session_id=raw_sid or None)
            await send_json({"type": "artifact_content", "artifact": result})
        elif cmd == "prompt":
            if per_user:
                target_sid = cur_sid
                explicit_sid = str(data.get("sessionId") or "").strip()
                if explicit_sid:
                    client.require_session_access(explicit_sid, user_id=uid_scope, is_admin=is_admin)
                    target_sid = explicit_sid
                elif not target_sid:
                    created = await client.new_session(user_id=uid_scope, is_admin=is_admin)
                    target_sid = created.get("sessionId") or created.get("activeSessionId")
                    if set_user_sid is not None:
                        set_user_sid(target_sid)
                    _attach_connection_state(created, client, login_mgr, user_id, is_admin)
                    await send_json({"type": "state_sync", "state": created})
                res = await client.send_prompt(
                    text=str(data.get("text") or ""),
                    images=data.get("images") or [],
                    attachments=data.get("attachments") or [],
                    session_id=target_sid,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
                if res.get("sessionId") and set_user_sid is not None and res["sessionId"] != _get_sid_safe(get_user_sid):
                    set_user_sid(res["sessionId"])
            else:
                res = await client.send_prompt(
                    text=str(data.get("text") or ""),
                    images=data.get("images") or [],
                    attachments=data.get("attachments") or [],
                )
            if res.get("queued"):
                await send_json({"type": "prompt_queued", "id": res.get("id")})
        elif cmd == "remove_queued_prompt":
            if per_user:
                await client.remove_queued_prompt(
                    item_id=data.get("id"),
                    session_id=str(data.get("sessionId") or "").strip() or cur_sid,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                await client.remove_queued_prompt(item_id=data.get("id"))
        elif cmd == "cancel":
            if per_user:
                await client.cancel_turn(
                    session_id=str(data.get("sessionId") or "").strip() or cur_sid,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                await client.cancel_turn()
        elif cmd == "btw_ask":
            question = str(data.get("question") or "").strip()
            if not question:
                await send_json({"type": "error", "error": "Usage: /btw <question>"})
                return
            if per_user:
                target_sid = cur_sid
                if not target_sid:
                    created = await client.new_session(user_id=uid_scope, is_admin=is_admin)
                    target_sid = created.get("sessionId") or created.get("activeSessionId")
                    if set_user_sid is not None:
                        set_user_sid(target_sid)
                    _attach_connection_state(created, client, login_mgr, user_id, is_admin)
                    await send_json({"type": "state_sync", "state": created})
                await client.start_btw(
                    question,
                    session_id=target_sid,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                await client.start_btw(question)
        elif cmd == "btw_cancel":
            btw_id = str(data.get("btwId") or "").strip() or None
            if per_user:
                await client.cancel_btw(
                    btw_id,
                    session_id=cur_sid,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                await client.cancel_btw(btw_id)
        elif cmd == "btw_promote":
            btw_id = str(data.get("btwId") or "").strip()
            if not btw_id:
                await send_json({"type": "error", "error": "Missing btwId"})
                return
            if per_user:
                res = await client.promote_btw(btw_id, user_id=uid_scope, is_admin=is_admin)
                if set_user_sid is not None:
                    set_user_sid(res["sessionId"])
                snap = res["snapshot"]
                _attach_connection_state(snap, client, login_mgr, user_id, is_admin)
                await send_json({"type": "state_sync", "state": snap})
            else:
                res = await client.promote_btw(btw_id)
                await broadcast_all({"type": "sessions_list", "sessions": res["sessions"]})
            await send_json({"type": "btw_promoted", "btwId": btw_id, "sessionId": res["sessionId"]})
        elif cmd == "permission_response":
            if per_user:
                ok = await client.respond_permission(
                    request_id=str(data.get("requestId") or ""),
                    option_id=data.get("optionId"),
                    cancelled=bool(data.get("cancelled", False)),
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                ok = await client.respond_permission(
                    request_id=str(data.get("requestId") or ""),
                    option_id=data.get("optionId"),
                    cancelled=bool(data.get("cancelled", False)),
                )
            if not ok:
                await send_json({"type": "error", "error": "Permission request already resolved or expired"})
        elif cmd == "set_mode":
            if per_user:
                await client.set_mode(
                    str(data.get("modeId") or "default"),
                    session_id=cur_sid,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                await client.set_mode(str(data.get("modeId") or "default"))
        elif cmd == "set_chat_rules":
            target_sid = str(data.get("sessionID") or "").strip() or cur_sid
            if not target_sid and not per_user:
                target_sid = getattr(client, "active_session_id", None)
            if not target_sid:
                await send_json({"type": "error", "error": "No active session"})
                return
            client.require_session_access(target_sid, user_id=uid_scope, is_admin=is_admin)
            await client.set_session_permissions(
                target_sid,
                data.get("edits"),
                data.get("shell"),
            )
            if per_user:
                snap = client.snapshot(session_id=target_sid, user_id=uid_scope, is_admin=is_admin)
            else:
                snap = client.snapshot(session_id=target_sid)
            _attach_connection_state(snap, client, login_mgr, user_id, is_admin)
            await send_json({"type": "state_sync", "state": snap})
        elif cmd == "set_config":
            if per_user:
                await client.set_config_option(
                    config_id=str(data.get("configId") or ""),
                    value=str(data.get("value") or ""),
                    session_id=cur_sid,
                    user_id=uid_scope,
                    is_admin=is_admin,
                )
            else:
                await client.set_config_option(
                    config_id=str(data.get("configId") or ""),
                    value=str(data.get("value") or ""),
                )
        elif cmd == "respond_form":
            form_id = str(data.get("formId") or "").strip()
            if not form_id:
                await send_json({"type": "error", "error": "Missing formId"})
                return
            ok = await client.respond_form(
                form_id,
                data.get("answer") or {},
                session_id=str(data.get("sessionId") or "").strip() or cur_sid,
                user_id=uid_scope,
                is_admin=is_admin,
            )
            if not ok:
                await send_json({"type": "error", "error": "Question already answered or expired"})
        elif cmd == "session_diff":
            target_sid = str(data.get("sessionId") or "").strip() or cur_sid
            if target_sid:
                client.require_session_access(target_sid, user_id=uid_scope, is_admin=is_admin)
            files = await client.get_session_diff(
                target_sid,
                data.get("messageId"),
                user_id=uid_scope,
                is_admin=is_admin,
            )
            await send_json({"type": "session_diff_result", "messageId": data.get("messageId"), "files": files})
        elif cmd == "revert_turn":
            target_sid = str(data.get("sessionId") or "").strip() or cur_sid
            message_id = str(data.get("messageId") or "").strip()
            if not target_sid or not message_id:
                await send_json({"type": "error", "error": "Missing sessionId or messageId"})
                return
            # The UI confirms before sending, so stage and commit in one step.
            await client.stage_revert(
                target_sid,
                message_id,
                user_id=uid_scope,
                is_admin=is_admin,
            )
            await send_json({"type": "revert_staged", "messageId": message_id})
            await client.commit_revert(target_sid, user_id=uid_scope, is_admin=is_admin)
            await send_json({"type": "revert_committed", "messageId": message_id})
        elif cmd == "restart_acp":
            await client.restart()
            if per_user:
                created = await client.new_session(user_id=uid_scope, is_admin=is_admin)
                new_sid = created.get("sessionId") or created.get("activeSessionId")
                if set_user_sid is not None:
                    set_user_sid(new_sid)
                _attach_connection_state(created, client, login_mgr, user_id, is_admin)
                await send_json({"type": "state_sync", "state": created})
            else:
                await client.new_session()
        else:
            await send_json({"type": "error", "error": f"Unknown command: {cmd}"})
    except Exception as exc:
        logger.warning("WS command %s error: %s", cmd, exc)
        await send_json({"type": "error", "error": str(exc)})


def _get_sid_safe(get_user_sid: Any) -> str | None:
    if get_user_sid is None:
        return None
    try:
        return get_user_sid()
    except Exception:
        return None


async def _handle_settings_command(
    mgr: SettingsManager,
    send_json: Any,
    cmd: str,
    data: dict[str, Any],
    on_addon_updated: Any = None,
    *,
    is_admin: bool = True,
    login_mgr: Any = None,
    client: Any = None,
    app: web.Application | None = None,
) -> None:
    """Settings screen commands. Results always end with a fresh `settings_state`."""
    message = ""
    ok = True
    try:
        if cmd == "settings_update":
            scope = data.get("scope")
            patch = data.get("patch") or {}
            if scope == "opencode":
                mgr.update_opencode_settings(patch)
                if any(k in patch for k in ("model", "permissions")) and client is not None and hasattr(client, "reload_config"):
                    await client.reload_config()
                message = "Saved OpenCode settings. Changes apply immediately."
            elif scope == "model_restrictions":
                mgr.update_model_restrictions(patch)
                message = "Saved model and effort restrictions."
            elif scope == "custom_providers":
                mgr.update_custom_providers(patch)
                message = "Saved custom providers. New models appear in the picker immediately."
            elif scope == "addon":
                await mgr.update_addon_options(patch)
                if on_addon_updated is not None:
                    await on_addon_updated()
                immediate_keys = {
                    "per_user_chats",
                    "allowed_non_admin_users",
                    "notify_service",
                    "notify_services",
                    "notify_on_finish",
                    "notify_on_failure",
                    "notify_on_attention",
                    "notify_only_when_away",
                    "notify_title",
                }
                if patch and set(patch.keys()).issubset(immediate_keys):
                    message = "Saved and applied."
                else:
                    message = "Saved. Restart the add-on to apply."
            else:
                raise SettingsError(f"Unknown settings scope: {scope}")
        elif cmd == "settings_action":
            message = await mgr.run_action(str(data.get("action") or ""), data.get("args") or {})
    except SettingsError as exc:
        ok = False
        message = str(exc)
    if cmd != "settings_get":
        await send_json(
            {
                "type": "settings_result",
                "ok": ok,
                "message": message,
                "requestId": data.get("requestId"),
                "action": data.get("action") or data.get("scope"),
            }
        )
    settings = await mgr.snapshot()
    if is_admin and app is not None and hasattr(app, "get"):
        try:
            users = await _get_ha_auth_users(app)
        except Exception:
            users = None
        if isinstance(users, dict):
            allowed_entries = _allowed_non_admin_entries(mgr)
            ha_users: list[dict[str, Any]] = []
            for uid, user in users.items():
                if not isinstance(user, dict) or _user_dict_is_admin(user):
                    continue
                if user.get("system_generated") or user.get("is_active") is False:
                    continue
                username = str(user.get("username") or "").strip()
                allowed = uid in allowed_entries or (bool(username) and username in allowed_entries)
                ha_users.append(
                    {
                        "userId": str(uid),
                        "username": username,
                        "name": str(user.get("name") or username or uid),
                        "allowed": bool(allowed),
                    }
                )
            ha_users.sort(key=lambda u: (not u["allowed"], u["name"].lower()))
            settings["ha_users"] = ha_users
    if login_mgr is not None:
        if hasattr(login_mgr, "refresh_providers"):
            settings["providers"] = await login_mgr.refresh_providers()
        elif hasattr(login_mgr, "snapshot"):
            settings["providers"] = list((login_mgr.snapshot() or {}).get("providers") or [])
    if not is_admin:
        settings.pop("model_restrictions", None)
        settings.pop("custom_providers", None)
        settings.pop("backups", None)
        settings.pop("home_status", None)
    await send_json({"type": "settings_state", "settings": settings})


def main() -> None:
    port = int(os.environ.get("PORT", "7681"))
    host = os.environ.get("HOST", "0.0.0.0")
    logger.info("Starting OpenCode Mobile web server on %s:%s", host, port)
    web.run_app(create_app(), host=host, port=port, access_log=None)


if __name__ == "__main__":
    main()
