"""Async HTTP/SSE client for the OpenCode server (`opencode serve`).

Replaces the old ACP stdio adapter while keeping the UI-facing event and snapshot
contract used by ``server.py`` and the web front end.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote

import aiohttp

logger = logging.getLogger("opencode.oc")

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,127}$")
_BEARER_TOKEN_RE = re.compile(r"(?i)(Bearer\s+)[^\s\"']+")

# Bounds to prevent oversized WebSocket frames (HA Ingress ~4 MiB proxy limit)
# and mobile WebView freezes when resuming large conversations.
MAX_FIELD_CHARS = 8_000
MAX_TEXT_ITEM_CHARS = 64_000
MAX_TIMELINE_ITEMS = 600
INITIAL_SYNC_MAX_ITEMS = 80
INITIAL_SYNC_MAX_BYTES = 900_000
HISTORY_PAGE_MAX_ITEMS = 60
HISTORY_PAGE_MAX_BYTES = 500_000
HISTORY_FETCH_LIMIT = 100
MAX_BTW_PER_SESSION = 5
MAX_PROMPT_ATTACHMENTS = 4
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024  # OpenCode limit: 20 MiB decoded per attachment
MAX_ATTACHMENT_BASE64_CHARS = ((MAX_ATTACHMENT_BYTES + 2) // 3) * 4
MAX_TEXT_ATTACHMENT_CHARS = 512_000
MAX_ARTIFACT_TEXT_BYTES = 256 * 1024
MAX_ARTIFACT_DOWNLOAD_BYTES = 50 * 1024 * 1024
MAX_CACHED_IDLE_SESSIONS = 5

_SAFE_ATT_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_ARTIFACT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
_TEXT_ATTACHMENT_MIMES = frozenset(
    {
        "application/json",
        "application/xml",
        "application/yaml",
        "application/x-yaml",
        "application/javascript",
        "application/x-sh",
        "application/toml",
    }
)
_TEXT_ATTACHMENT_EXTS = frozenset(
    {
        ".txt", ".md", ".yaml", ".yml", ".json", ".csv", ".log",
        ".py", ".js", ".ts", ".css", ".html", ".xml", ".toml",
        ".ini", ".conf", ".cfg", ".sh", ".env",
    }
)
_ARTIFACT_IMAGE_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
_ARTIFACT_TEXT_EXTS: set[str] = {
    ".md", ".markdown", ".txt", ".json", ".jsonl", ".yaml", ".yml", ".log", ".csv",
    ".py", ".js", ".ts", ".sh", ".css", ".html", ".xml", ".toml", ".ini",
    ".sql", ".ics", ".vcf", ".diff", ".patch",
}
_ARTIFACT_BINARY_EXTS: set[str] = {
    ".pdf", ".zip", ".tar", ".gz", ".tgz", ".svg",
    ".xlsx", ".xls", ".docx", ".pptx", ".odt", ".ods", ".epub",
    ".mp3", ".wav", ".ogg", ".m4a", ".mp4", ".webm", ".mov",
    ".ico", ".woff2", ".ttf", ".otf", ".parquet", ".sqlite", ".db", ".bin",
}

_BTW_PROMPT_PREFIX = (
    "[Side question (/btw) — stay read-only: answer concisely using this conversation and "
    "read-only inspection only. Do not edit files, run mutating commands, start subagents, "
    "or schedule background tasks unless explicitly asked.]\n\n"
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ms_to_iso(ms: Any) -> str:
    try:
        value = float(ms) / 1000.0
        return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return _utc_now_iso()


def _truncate_str(text: str, limit: int = MAX_FIELD_CHARS) -> str:
    if len(text) <= limit:
        return text
    omitted = len(text) - limit
    return f"{text[:limit]}\n… (truncated {omitted:,} chars)"


def _compact_value(val: Any, limit: int = MAX_FIELD_CHARS, depth: int = 0) -> Any:
    if val is None or isinstance(val, (bool, int, float)):
        return val
    if isinstance(val, str):
        return _truncate_str(val, limit)
    if depth >= 4:
        return _truncate_str(str(val), limit)
    if isinstance(val, list):
        max_len = 50
        items = [_compact_value(v, limit, depth + 1) for v in val[:max_len]]
        if len(val) > max_len:
            items.append(f"… ({len(val) - max_len} more items omitted)")
        return items
    if isinstance(val, dict):
        out: dict[str, Any] = {}
        for idx, (k, v) in enumerate(val.items()):
            if idx >= 40:
                out["_truncated"] = f"{len(val) - 40} more keys omitted"
                break
            out[str(k)] = _compact_value(v, limit, depth + 1)
        return out
    return _truncate_str(str(val), limit)


def _to_epoch_ms(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        n = int(value)
        return n if n > 0 else None
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if text.isdigit():
            return int(text)
        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        try:
            return int(float(text))
        except ValueError:
            return None


def _go_meters_from_response(body: Any) -> dict[str, dict[str, Any]] | None:
    """Normalize OpenCode Go's `/zen/go/v1/usage` response to the limits.go shape."""
    if not isinstance(body, dict):
        return None
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else body
    meters = usage.get("go") if isinstance(usage.get("go"), dict) else usage
    if not isinstance(meters, dict):
        return None
    out: dict[str, dict[str, Any]] = {}
    for name in ("rolling", "weekly", "monthly"):
        meter = meters.get(name)
        if not isinstance(meter, dict):
            continue
        try:
            pct = float(meter.get("percent") or 0)
        except (TypeError, ValueError):
            pct = 0.0
        normalized: dict[str, Any] = {
            "percent": pct,
            "limited": str(meter.get("status") or "").lower() == "rate-limited",
        }
        resets = meter.get("resetsAt") if meter.get("resetsAt") is not None else meter.get("resets_at")
        ms = _to_epoch_ms(resets)
        if ms:
            normalized["resetsAt"] = ms
        out[name] = normalized
    return out or None


def _opencode_go_tokens() -> list[dict[str, str]]:
    """Find OpenCode Go credentials the server can use for the usage endpoint.

    OpenCode exposes plan usage only for an OpenCode Console connection; Go keys
    configured as a provider are stored in OpenCode's credential DB and accept
    the same `/zen/go/v1/usage` endpoint with a plain Bearer header.
    """
    tokens: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(token: Any, org_id: Any = "") -> None:
        value = str(token or "").strip()
        if not value or value == "public" or value in seen:
            return
        seen.add(value)
        tokens.append({"token": value, "orgID": str(org_id or "").strip()})

    add(os.environ.get("OPENCODE_API_KEY"))
    cfg_dirs: list[Path] = []
    if os.environ.get("OPENCODE_CONFIG_DIR"):
        cfg_dirs.append(Path(os.environ["OPENCODE_CONFIG_DIR"]))
    if os.environ.get("XDG_CONFIG_HOME"):
        cfg_dirs.append(Path(os.environ["XDG_CONFIG_HOME"]) / "opencode")
    if os.environ.get("HOME"):
        cfg_dirs.append(Path(os.environ["HOME"]) / ".config/opencode")
    cfg_dirs.append(Path("/data/.config/opencode"))
    for cfg_dir in cfg_dirs:
        cfg_file = cfg_dir / "opencode.json"
        try:
            present = cfg_file.is_file()
        except OSError:
            present = False
        if not present:
            continue
        try:
            cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        providers = cfg.get("providers") if isinstance(cfg, dict) else None
        provider = providers.get("opencode-go") if isinstance(providers, dict) else None
        if not isinstance(provider, dict):
            continue
        for settings_key in ("settings", "options"):
            settings = provider.get(settings_key)
            if isinstance(settings, dict):
                add(settings.get("apiKey"))

    db_paths: list[Path] = []
    db_env = (os.environ.get("OPENCODE_DB") or "").strip()
    if db_env and db_env != ":memory:":
        db_paths.append(Path(db_env))
    for base in (
        Path(os.environ["XDG_DATA_HOME"]) / "opencode" if os.environ.get("XDG_DATA_HOME") else None,
        Path(os.environ.get("HOME", "")) / ".local/share/opencode" if os.environ.get("HOME") else None,
        Path("/data/.local/share/opencode"),
        Path("/root/.local/share/opencode"),
    ):
        if base is not None:
            db_paths.append(base / "opencode.db")
    seen_dbs: set[str] = set()
    for db_path in db_paths:
        try:
            key = str(db_path.resolve())
        except Exception:
            key = str(db_path)
        try:
            present = db_path.is_file()
        except OSError:
            present = False
        if key in seen_dbs or not present:
            continue
        seen_dbs.add(key)
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
            try:
                rows = con.execute(
                    "SELECT integration_id, value FROM credential WHERE active = 1 "
                    "AND integration_id IN ('opencode-go', 'opencode') "
                    "ORDER BY CASE integration_id WHEN 'opencode-go' THEN 0 ELSE 1 END, time_updated DESC"
                ).fetchall()
            finally:
                con.close()
        except Exception:
            continue
        for _integration_id, raw in rows:
            try:
                value = json.loads(raw) if isinstance(raw, str) else {}
            except (TypeError, ValueError):
                continue
            if not isinstance(value, dict):
                continue
            meta = value.get("metadata") if isinstance(value.get("metadata"), dict) else {}
            org_id = meta.get("orgID") or meta.get("orgId") or meta.get("org_id") or ""
            add(value.get("key") or value.get("access") or value.get("token"), org_id)
    return tokens


def _context_usage_dict(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    try:
        used = int(raw.get("used") or 0)
        size = int(raw.get("size") or 0)
    except (TypeError, ValueError):
        return None
    if size <= 0:
        return None
    pct = max(0, min(100, int(round((used / size) * 100))))
    return {"context_used": max(0, used), "context_size": size, "context_percent": pct}


def _sanitize_attachment_name(raw_name: Any, default: str = "attachment") -> str:
    leaf = Path(str(raw_name or "")).name.strip()
    cleaned = _SAFE_ATT_NAME_RE.sub("_", leaf).strip("._")
    if not cleaned:
        return default
    return cleaned[:120]


def _normalize_prompt_attachments(
    images: list[dict[str, Any]] | None = None,
    attachments: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Normalize legacy `images` and general `attachments` from the UI."""
    raw_items: list[dict[str, Any]] = []
    for item in attachments or []:
        if isinstance(item, dict):
            raw_items.append(item)
    for item in images or []:
        if isinstance(item, dict):
            raw_items.append(item)

    normalized: list[dict[str, Any]] = []
    for raw in raw_items:
        if len(normalized) >= MAX_PROMPT_ATTACHMENTS:
            break
        name = _sanitize_attachment_name(raw.get("name"), default="attachment")
        mime = str(raw.get("mimeType") or raw.get("mime") or "").strip().lower()
        text_val = raw.get("text")
        data_val = raw.get("data")
        ext = Path(name).suffix.lower()

        if isinstance(text_val, str) and text_val:
            if len(text_val) > MAX_TEXT_ATTACHMENT_CHARS:
                raise ValueError(f"Attachment '{name}' exceeds maximum text size (512 KB)")
            resolved_mime = mime or "text/plain"
            normalized.append({"kind": "text", "name": name, "mimeType": resolved_mime, "text": text_val})
            continue

        if not isinstance(data_val, str) or not data_val.strip():
            continue
        b64 = data_val.strip()
        if len(b64) > MAX_ATTACHMENT_BASE64_CHARS:
            raise ValueError(f"Attachment '{name}' exceeds maximum file size (20 MB)")

        if not mime:
            if ext == ".pdf":
                mime = "application/pdf"
            elif ext in _TEXT_ATTACHMENT_EXTS:
                mime = "text/plain"
            elif ext in (".mp3", ".wav", ".m4a", ".ogg", ".webm", ".flac", ".aac"):
                mime = "audio/mpeg"
            else:
                mime = "image/jpeg"

        if mime.startswith("image/"):
            normalized.append({"kind": "image", "name": name, "mimeType": mime, "data": b64})
        elif mime.startswith("audio/"):
            normalized.append({"kind": "audio", "name": name, "mimeType": mime, "data": b64})
        elif mime == "application/pdf":
            normalized.append({"kind": "pdf", "name": name, "mimeType": "application/pdf", "data": b64})
        elif mime.startswith("text/") or mime in _TEXT_ATTACHMENT_MIMES or ext in _TEXT_ATTACHMENT_EXTS:
            try:
                decoded = base64.b64decode(b64).decode("utf-8", errors="replace")
            except Exception as exc:
                raise ValueError(f"Could not decode text attachment '{name}'") from exc
            if len(decoded) > MAX_TEXT_ATTACHMENT_CHARS:
                raise ValueError(f"Attachment '{name}' exceeds maximum text size (512 KB)")
            normalized.append({"kind": "text", "name": name, "mimeType": mime, "text": decoded})
        else:
            raise ValueError(f"Unsupported attachment type '{mime}' for '{name}'")
    return normalized


def _attachment_to_oc_file(att: dict[str, Any]) -> dict[str, Any] | None:
    name = _sanitize_attachment_name(att.get("name"), default="attachment")
    kind = att.get("kind")
    if kind == "text" and isinstance(att.get("text"), str):
        mime = att.get("mimeType") or "text/plain"
        b64 = base64.b64encode(att["text"].encode("utf-8")).decode("ascii")
    elif att.get("data"):
        mime = att.get("mimeType") or "application/octet-stream"
        b64 = str(att["data"])
    else:
        return None
    return {"uri": f"data:{mime};base64,{b64}", "name": name}


def _attachment_meta_from_file(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"kind": "file", "mimeType": "", "name": "attachment"}
    mime = str(raw.get("mime") or raw.get("mimeType") or "").strip().lower()
    name = _sanitize_attachment_name(raw.get("name"), default="attachment")
    source = raw.get("source")
    if not mime and isinstance(source, dict) and isinstance(source.get("uri"), str):
        uri = source["uri"]
        if uri.startswith("data:") and ";" in uri:
            mime = uri[5:].split(";", 1)[0].strip().lower()
    if not mime and isinstance(raw.get("uri"), str) and raw["uri"].startswith("data:") and ";" in raw["uri"]:
        mime = raw["uri"][5:].split(";", 1)[0].strip().lower()
    if not mime:
        ext = Path(name).suffix.lower()
        if ext == ".pdf":
            mime = "application/pdf"
        elif ext in _TEXT_ATTACHMENT_EXTS:
            mime = "text/plain"
        else:
            mime = "image/jpeg"
    if mime.startswith("image/"):
        kind = "image"
    elif mime.startswith("audio/"):
        kind = "audio"
    elif mime == "application/pdf":
        kind = "pdf"
    elif mime.startswith("text/") or mime in _TEXT_ATTACHMENT_MIMES:
        kind = "text"
    else:
        kind = "file"
    return {"kind": kind, "mimeType": mime, "name": name}


def _content_text(content: Any) -> str:
    parts: list[str] = []
    if isinstance(content, str):
        return content
    for blk in content or []:
        if not isinstance(blk, dict):
            continue
        if isinstance(blk.get("text"), str):
            parts.append(blk["text"])
        inner = blk.get("content")
        if isinstance(inner, dict) and isinstance(inner.get("text"), str):
            parts.append(inner["text"])
    return "\n".join(parts)


def _classify_artifact_ext(ext: str) -> str | None:
    if ext in _ARTIFACT_IMAGE_TYPES:
        return "image"
    if ext in (".md", ".markdown"):
        return "markdown"
    if ext in _ARTIFACT_TEXT_EXTS:
        return "text"
    if ext in _ARTIFACT_BINARY_EXTS:
        return "file"
    return None


@dataclass
class PendingPermission:
    request_id: str
    rpc_id: Any
    session_id: str
    params: dict[str, Any]
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "requestId": self.request_id,
            "sessionId": self.session_id,
            "toolCall": self.params.get("toolCall") or {},
            "options": self.params.get("options") or [],
            "createdAt": self.created_at,
        }


@dataclass
class BtwItem:
    btw_id: str
    parent_session_id: str
    fork_session_id: str
    question: str
    answer: str = ""
    tools: list[dict[str, Any]] = field(default_factory=list)
    denied_tools: list[str] = field(default_factory=list)
    status: str = "running"  # running | done | cancelled | error
    error: str = ""
    promoted: bool = False
    created_at: str = field(default_factory=_utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "btwId": self.btw_id,
            "parentSessionId": self.parent_session_id,
            "forkSessionId": self.fork_session_id,
            "question": self.question,
            "answer": self.answer,
            "tools": list(self.tools),
            "deniedTools": list(self.denied_tools),
            "status": self.status,
            "error": self.error,
            "promoted": self.promoted,
            "createdAt": self.created_at,
        }


@dataclass
class SessionState:
    session_id: str
    title: str = "New Chat"
    owner_user_id: str = ""
    timeline: list[dict[str, Any]] = field(default_factory=list)
    tool_call_index: dict[str, dict[str, Any]] = field(default_factory=dict)
    steps_tool_call_ids: set[str] = field(default_factory=set)
    answered_ask_ids: set[str] = field(default_factory=set)
    queued_prompts: list[dict[str, Any]] = field(default_factory=list)
    background_activities: dict[str, dict[str, Any]] = field(default_factory=dict)
    usage: dict[str, Any] = field(default_factory=dict)
    modes: dict[str, Any] = field(default_factory=dict)
    models: dict[str, Any] = field(default_factory=dict)
    config_options: list[dict[str, Any]] = field(default_factory=list)
    last_accessed: float = field(default_factory=time.time)
    current_agent: str = ""
    model: dict[str, Any] | None = None
    permissions: list[dict[str, Any]] = field(default_factory=list)
    older_cursor: str | None = None
    loaded_message_ids: set[str] = field(default_factory=set)


@dataclass(eq=False)
class _SubscriberEntry:
    callback: EventCallback
    session_getter: Callable[[], str | None] | None = None
    user_context: tuple[str, bool] | None = None


class _HistoryPage(dict):
    """Dict payload that is also awaitable so legacy sync callers do not crash."""

    def __init__(self, data: dict[str, Any], fetch: Callable[[], Awaitable[dict[str, Any]]] | None = None):
        super().__init__(data)
        self._fetch = fetch

    def __await__(self):
        async def _run() -> "_HistoryPage":
            if self._fetch is not None:
                result = await self._fetch()
                self.clear()
                self.update(result)
            return self

        return _run().__await__()


class _AiohttpTransport:
    """Thin aiohttp wrapper; tests inject a fake with the same two methods."""

    def __init__(self, base_url: str, password: str) -> None:
        self.base_url = base_url.rstrip("/")
        token = base64.b64encode(f"opencode:{password}".encode("utf-8")).decode("ascii")
        self.headers = {"Authorization": f"Basic {token}"}
        self._session: aiohttp.ClientSession | None = None

    async def start(self) -> None:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=None, sock_connect=10)
            )

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        timeout: float | None = 60.0,
    ) -> tuple[int, Any]:
        await self.start()
        assert self._session is not None
        url = f"{self.base_url}{path}"
        timeout_obj = aiohttp.ClientTimeout(total=timeout, sock_connect=10) if timeout else aiohttp.ClientTimeout(total=None, sock_connect=10)
        kwargs: dict[str, Any] = {"headers": self.headers, "params": params, "timeout": timeout_obj}
        if json_body is not None:
            kwargs["json"] = json_body
        async with self._session.request(method, url, **kwargs) as resp:
            text = await resp.text()
            if not text:
                return resp.status, None
            try:
                return resp.status, json.loads(text)
            except json.JSONDecodeError:
                return resp.status, text

    @asynccontextmanager
    async def event_stream(self, path: str):
        await self.start()
        assert self._session is not None
        headers = {**self.headers, "Accept": "text/event-stream", "Cache-Control": "no-cache"}
        timeout_obj = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)
        async with self._session.get(f"{self.base_url}{path}", headers=headers, timeout=timeout_obj) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise ConnectionError(f"Event stream HTTP {resp.status}: {text[:200]}")

            async def _lines():
                async for raw in resp.content:
                    yield raw.decode("utf-8", errors="replace").rstrip("\r\n")

            yield _lines()


def _usable_providers(providers: Any, integrations: Any) -> set[str]:
    """Providers the user can actually use: configured custom ones and providers with a sign-in.

    OpenCode lists every catalogue model as enabled, with or without credentials.
    """
    connected: set[str] = set()
    if isinstance(integrations, list):
        connected = {
            str(item.get("id") or "")
            for item in integrations
            if isinstance(item, dict) and item.get("connections")
        }
    usable: set[str] = set()
    if isinstance(providers, list):
        for prov in providers:
            if not isinstance(prov, dict):
                continue
            pid = str(prov.get("id") or "")
            if pid and (
                str(prov.get("activation") or "") == "enabled"
                or str(prov.get("integrationID") or pid) in connected
            ):
                usable.add(pid)
    return usable


class OCClient:
    """OpenCode HTTP API adapter that emits the same UI events as the old ACP client."""

    def __init__(
        self,
        cwd: str | None = None,
        command: list[str] | None = None,
        env: dict[str, str] | None = None,
        default_mode: str = "default",
        clean_command: list[str] | None = None,
        meta_path: str | Path | None = None,
        allow_turbo: bool = False,
        settings_path: str | Path | None = None,
        notifier: Any = None,
        *,
        url: str | None = None,
        password: str | None = None,
        transport: Any = None,
    ) -> None:
        self.cwd = cwd or os.environ.get("OC_WORK_DIR", "/homeassistant").strip() or "/homeassistant"
        self.base_url = (url or os.environ.get("OC_URL", "http://127.0.0.1:4096")).rstrip("/")
        if password is None:
            password = os.environ.get("OC_PASSWORD") or os.environ.get("OPENCODE_PASSWORD") or ""
        self.password = password
        self.env = env
        # Legacy attributes kept because server.py/settings code still reads them.
        self.command = ["opencode", "serve"]
        self.clean_command = clean_command
        self.meta_path = Path(meta_path) if meta_path else None
        self.settings_path = Path(settings_path) if settings_path else None
        self.default_mode = default_mode or "default"
        self.allow_turbo = bool(allow_turbo)
        self.notifier = notifier
        self._view_checker: Callable[[str], bool] | None = None
        self._notify_tasks: set[asyncio.Task[Any]] = set()
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._transport = transport or _AiohttpTransport(self.base_url, self.password)
        self._start_lock = asyncio.Lock()
        self._session_lock = asyncio.Lock()
        self._catalog_lock = asyncio.Lock()

        self._event_task: asyncio.Task[None] | None = None
        self._stopping = False
        self._reconnect_min = 0.5
        self._reconnect_max = 10.0

        self.connected = False
        self.agent_info: dict[str, Any] = {}
        self.agent_capabilities: dict[str, Any] = {}
        self.auth_methods: list[dict[str, Any]] = []
        self.account_tier: dict[str, str] | None = None
        self.active_session_id: str | None = None
        self.session_title: str = ""
        self.modes: dict[str, Any] = {}
        self.models: Any = []
        self.config_options: list[dict[str, Any]] = []
        self.available_commands: list[dict[str, Any]] = []
        self.usage: dict[str, Any] = {}
        self.auth_required = False
        self.last_error: str | None = None

        self._agents: list[dict[str, Any]] = []
        self._models: list[dict[str, Any]] = []
        self._models_index: dict[str, dict[str, Any]] = {}
        self._default_model_info: dict[str, Any] | None = None
        self._providers: dict[str, str] = {}

        self._default_state = SessionState(session_id="")
        self._session_states: dict[str, SessionState] = {}
        self._session_info_cache: dict[str, dict[str, Any]] = {}
        self._session_parents: dict[str, str] = {}
        self._pending_permissions: dict[str, PendingPermission] = {}
        self._pending_forms: dict[str, dict[str, Any]] = {}
        self._running_sessions: set[str] = set()
        self._turn_open: set[str] = set()
        self._unread_sessions: set[str] = set()
        self._awaiting_input_sessions: set[str] = set()
        self._loading_session_id: str | None = None
        self._subscribers: set[_SubscriberEntry] = set()
        self._session_files: dict[str, set[str]] = {}
        self._assistant_user_map: dict[str, dict[str, str]] = {}
        self._pending_user_items: dict[str, dict[str, Any]] = {}
        self._pending_user_inbox: dict[str, str] = {}
        self._current_user_msg_id: dict[str, str] = {}
        self._inbox_payloads: dict[str, dict[str, Any]] = {}
        self._inbox_handled: dict[str, str] = {}
        self._text_seen: set[tuple[str, str, Any]] = set()
        self._reasoning_seen: set[tuple[str, str, Any]] = set()
        self._tool_input_text: dict[tuple[str, str], str] = {}
        self._todo_tool_ids: set[tuple[str, str]] = set()
        self._model_restrictions_getter: Callable[[str], list[str] | None] | None = None

        self._btw_history: dict[str, list[BtwItem]] = {}
        self._btw_by_fork: dict[str, BtwItem] = {}
        self._btw_tasks: dict[str, asyncio.Task[None]] = {}

    # ------------------------------------------------------------------
    # Legacy compatibility helpers
    # ------------------------------------------------------------------

    def _agy_binary(self) -> str:
        return "opencode"

    def _default_clean_command(self) -> list[str]:
        return []

    # ------------------------------------------------------------------
    # Per-user access helpers (unchanged contract)
    # ------------------------------------------------------------------

    def has_session_state(self, session_id: str | None) -> bool:
        return bool(session_id and session_id in self._session_states)

    def session_owner(self, session_id: str | None) -> str:
        if not session_id:
            return ""
        st = self._session_states.get(session_id)
        if st and st.owner_user_id:
            return st.owner_user_id
        info = self._session_info_cache.get(session_id) or {}
        meta = info.get("metadata") if isinstance(info.get("metadata"), dict) else {}
        return str(meta.get("ownerUserId") or "").strip()

    def can_access_session(
        self,
        session_id: str | None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> bool:
        if user_id is None:
            return True
        uid = user_id.strip()
        if not uid or not session_id:
            return False
        owner = self.session_owner(session_id)
        if not owner:
            return bool(is_admin)
        return owner == uid

    def require_session_access(
        self,
        session_id: str | None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> None:
        if not self.can_access_session(session_id, user_id=user_id, is_admin=is_admin):
            raise PermissionError("You do not have access to this conversation")

    def _is_session_viewed(self, session_id: str | None) -> bool:
        if not session_id:
            return False
        if self._view_checker is not None:
            try:
                return bool(self._view_checker(session_id))
            except Exception:
                return False
        has_legacy = any(sub.user_context is None for sub in self._subscribers)
        if (has_legacy or not self._subscribers) and session_id == self.active_session_id:
            return True
        for sub in self._subscribers:
            if sub.session_getter is not None:
                try:
                    if sub.session_getter() == session_id:
                        return True
                except Exception:
                    pass
        return False

    def _state_for(self, session_id: str | None) -> SessionState:
        if session_id and session_id in self._session_states:
            return self._session_states[session_id]
        return self._active_state()

    def _ensure_state(self, session_id: str) -> SessionState:
        st = self._session_states.get(session_id)
        if st is not None:
            return st
        info = self._session_info_cache.get(session_id) or {}
        meta = info.get("metadata") if isinstance(info.get("metadata"), dict) else {}
        st = SessionState(
            session_id=session_id,
            title=str(info.get("title") or "New Chat"),
            owner_user_id=str(meta.get("ownerUserId") or "").strip(),
            current_agent=str(info.get("agent") or ""),
            model=copy.deepcopy(info.get("model")) if isinstance(info.get("model"), dict) else None,
            permissions=self._permissions_from_info(info),
        )
        self._session_states[session_id] = st
        return st

    def _waiting_session_ids(
        self,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> list[str]:
        ids: list[str] = []
        for p in self._pending_permissions.values():
            sid = p.session_id
            if sid and sid not in ids and self.can_access_session(sid, user_id=user_id, is_admin=is_admin):
                ids.append(sid)
        for form in self._pending_forms.values():
            sid = str(form.get("session_id") or "")
            if sid and sid not in ids and self.can_access_session(sid, user_id=user_id, is_admin=is_admin):
                ids.append(sid)
        for sid in self._awaiting_input_sessions:
            if sid and sid not in ids and self.can_access_session(sid, user_id=user_id, is_admin=is_admin):
                ids.append(sid)
        return ids

    def _session_status_payload(
        self,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        return {
            "runningSessionIds": [
                sid
                for sid in self._running_sessions
                if self.can_access_session(sid, user_id=user_id, is_admin=is_admin)
            ],
            "waitingSessionIds": self._waiting_session_ids(user_id=user_id, is_admin=is_admin),
            "unreadSessionIds": [
                sid
                for sid in self._unread_sessions
                if self.can_access_session(sid, user_id=user_id, is_admin=is_admin)
            ],
        }

    def _active_state(self) -> SessionState:
        if self.active_session_id and self.active_session_id in self._session_states:
            return self._session_states[self.active_session_id]
        return self._default_state

    @property
    def timeline(self) -> list[dict[str, Any]]:
        return self._active_state().timeline

    @property
    def is_running(self) -> bool:
        return bool(self.active_session_id and self.active_session_id in self._running_sessions)

    @property
    def has_any_running(self) -> bool:
        return bool(self._running_sessions)

    def _prune_session_states(self) -> None:
        protected = set(self._running_sessions)
        if self.active_session_id:
            protected.add(self.active_session_id)
        for sub in self._subscribers:
            if sub.session_getter is not None:
                try:
                    sid = sub.session_getter()
                    if sid:
                        protected.add(sid)
                except Exception:
                    pass
        idle = [
            (st.last_accessed, sid)
            for sid, st in self._session_states.items()
            if sid not in protected
        ]
        if len(idle) <= MAX_CACHED_IDLE_SESSIONS:
            return
        idle.sort()
        for _, old_sid in idle[: len(idle) - MAX_CACHED_IDLE_SESSIONS]:
            self._session_states.pop(old_sid, None)

    # ------------------------------------------------------------------
    # Notifications and broadcast plumbing
    # ------------------------------------------------------------------

    def subscribe(
        self,
        callback: EventCallback,
        *,
        session_getter: Callable[[], str | None] | None = None,
        user_context: tuple[str, bool] | None = None,
    ) -> Callable[[], None]:
        entry = _SubscriberEntry(callback=callback, session_getter=session_getter, user_context=user_context)
        self._subscribers.add(entry)

        def unsubscribe() -> None:
            self._subscribers.discard(entry)

        return unsubscribe

    def set_view_checker(self, checker: Callable[[str], bool] | None) -> None:
        """Register a callback telling whether a visible client is viewing a session."""
        self._view_checker = checker

    def _session_label(self, session_id: str) -> str:
        st = self._session_states.get(session_id)
        title = (st.title if st else "") or (self.session_title if session_id == self.active_session_id else "")
        return " ".join(str(title or "").split())[:80] or "New Chat"

    def _notify_attention(self, message: str, session_id: str, event: str = "attention") -> None:
        """Fire-and-forget Home Assistant notification when the user's preferences match."""
        notifier = self.notifier
        if notifier is None:
            return
        viewed = self._is_session_viewed(session_id)
        should_notify = getattr(notifier, "should_notify", None)
        if callable(should_notify):
            try:
                if not should_notify(event, viewed):
                    return
            except Exception as exc:
                logger.debug("Notification preference check failed: %s", exc)
                return
        elif viewed:
            return
        title = "OpenCode"
        title_getter = getattr(notifier, "title", None)
        if callable(title_getter):
            try:
                title = str(title_getter() or title)
            except Exception:
                pass
        text = f"{message}: {self._session_label(session_id)}"

        async def _send() -> None:
            try:
                await notifier.notify(title, text)
            except Exception as exc:
                logger.warning("Notification failed: %s", exc)

        task = asyncio.create_task(_send(), name="oc-notify")
        self._notify_tasks.add(task)
        task.add_done_callback(self._notify_tasks.discard)

    def _track_bg_task(self, task: asyncio.Task[Any]) -> None:
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _broadcast(
        self,
        event: dict[str, Any],
        *,
        legacy_only: bool = False,
        target_user_id: str | None = None,
    ) -> None:
        if not self._subscribers:
            return
        dead: list[_SubscriberEntry] = []
        for sub in list(self._subscribers):
            if legacy_only and sub.user_context is not None:
                continue
            if target_user_id is not None and sub.user_context is not None:
                if sub.user_context[0] != target_user_id:
                    continue
            try:
                await sub.callback(event)
            except Exception:
                logger.exception("Subscriber callback failed")
                dead.append(sub)
        for sub in dead:
            self._subscribers.discard(sub)

    async def _emit_session_event(self, session_id: str | None, event: dict[str, Any]) -> None:
        if not self._subscribers:
            return
        if session_id and self._loading_session_id == session_id:
            return
        payload = event if "sessionId" in event or not session_id else {**event, "sessionId": session_id}
        dead: list[_SubscriberEntry] = []
        for sub in list(self._subscribers):
            if sub.user_context is None:
                if session_id and self.active_session_id and session_id != self.active_session_id:
                    continue
            else:
                uid, is_admin = sub.user_context
                if session_id and not self.can_access_session(session_id, user_id=uid, is_admin=is_admin):
                    continue
                if sub.session_getter is not None:
                    try:
                        viewed_sid = sub.session_getter()
                    except Exception:
                        viewed_sid = None
                    if session_id and viewed_sid != session_id:
                        continue
            try:
                await sub.callback(payload)
            except Exception:
                logger.exception("Subscriber callback failed")
                dead.append(sub)
        for sub in dead:
            self._subscribers.discard(sub)

    async def _broadcast_session_statuses(self) -> None:
        if not self._subscribers:
            return
        dead: list[_SubscriberEntry] = []
        for sub in list(self._subscribers):
            if sub.user_context is None:
                payload = {"type": "running_sessions", **self._session_status_payload()}
            else:
                uid, is_admin = sub.user_context
                payload = {
                    "type": "running_sessions",
                    **self._session_status_payload(user_id=uid, is_admin=is_admin),
                }
            try:
                await sub.callback(payload)
            except Exception:
                logger.exception("Subscriber callback failed")
                dead.append(sub)
        for sub in dead:
            self._subscribers.discard(sub)

    async def _broadcast_sessions_list(
        self,
        raw_sessions: list[dict[str, Any]],
        *,
        target_user_id: str | None = None,
    ) -> None:
        if not self._subscribers:
            return
        dead: list[_SubscriberEntry] = []
        for sub in list(self._subscribers):
            if sub.user_context is None:
                uid, is_admin = None, True
            else:
                uid, is_admin = sub.user_context
                if target_user_id is not None and uid != target_user_id:
                    continue
            payload = {
                "type": "sessions_list",
                "sessions": self._enrich_sessions(raw_sessions, user_id=uid, is_admin=is_admin),
            }
            try:
                await sub.callback(payload)
            except Exception:
                logger.exception("Subscriber callback failed")
                dead.append(sub)
        for sub in dead:
            self._subscribers.discard(sub)

    async def _broadcast_commands_update(self) -> None:
        if not self._subscribers:
            return
        payload = {"type": "commands_update", "commands": copy.deepcopy(self.available_commands)}
        dead: list[_SubscriberEntry] = []
        for sub in list(self._subscribers):
            try:
                await sub.callback(payload)
            except Exception:
                logger.exception("Subscriber callback failed")
                dead.append(sub)
        for sub in dead:
            self._subscribers.discard(sub)

    def _config_payload_for(
        self,
        *,
        session_id: str | None,
        state: SessionState,
        user_id: str | None,
        is_admin: bool,
        kind: str,
    ) -> dict[str, Any]:
        visible_models = self._visible_models(user_id, is_admin)
        allowed_models = None if (is_admin or user_id is None) else self.allowed_models(user_id, False)
        modes = self._modes_dict(state, user_id=user_id, is_admin=is_admin)
        payload: dict[str, Any] = {
            "type": kind,
            "models": visible_models,
            "allowedModels": allowed_models,
            "modes": modes,
            "currentModeId": modes.get("currentModeId"),
            "configOptions": self._build_config_options(state, visible_models, modes),
        }
        if session_id:
            payload["sessionId"] = session_id
        return payload

    async def _emit_session_config(self, session_id: str, kind: str) -> None:
        if not self._subscribers:
            return
        st = self._ensure_state(session_id)
        dead: list[_SubscriberEntry] = []
        for sub in list(self._subscribers):
            if sub.user_context is None:
                if self.active_session_id and session_id != self.active_session_id:
                    continue
                uid, is_admin = None, True
            else:
                uid, is_admin = sub.user_context
                if not self.can_access_session(session_id, user_id=uid, is_admin=is_admin):
                    continue
                if sub.session_getter is not None:
                    try:
                        if sub.session_getter() != session_id:
                            continue
                    except Exception:
                        pass
            payload = self._config_payload_for(
                session_id=session_id, state=st, user_id=uid, is_admin=is_admin, kind=kind
            )
            try:
                await sub.callback(payload)
            except Exception:
                logger.exception("Subscriber callback failed")
                dead.append(sub)
        for sub in dead:
            self._subscribers.discard(sub)

    async def _broadcast_config_update(self) -> None:
        if not self._subscribers:
            return
        dead: list[_SubscriberEntry] = []
        for sub in list(self._subscribers):
            if sub.user_context is None:
                uid, is_admin = None, True
                sid = self.active_session_id
            else:
                uid, is_admin = sub.user_context
                sid = None
                if sub.session_getter is not None:
                    try:
                        sid = sub.session_getter()
                    except Exception:
                        sid = None
            st = self._state_for(sid) if sid else self._default_state
            payload = self._config_payload_for(
                session_id=sid, state=st, user_id=uid, is_admin=is_admin, kind="config_update"
            )
            try:
                await sub.callback(payload)
            except Exception:
                logger.exception("Subscriber callback failed")
                dead.append(sub)
        for sub in dead:
            self._subscribers.discard(sub)

    async def _broadcast_state_sync_for_session(self, session_id: str) -> None:
        if not self._subscribers:
            return
        dead: list[_SubscriberEntry] = []
        for sub in list(self._subscribers):
            if sub.user_context is None:
                if self.active_session_id and session_id != self.active_session_id:
                    continue
                uid, is_admin = None, True
            else:
                uid, is_admin = sub.user_context
                if not self.can_access_session(session_id, user_id=uid, is_admin=is_admin):
                    continue
                if sub.session_getter is not None:
                    try:
                        if sub.session_getter() != session_id:
                            continue
                    except Exception:
                        pass
            snap = self.snapshot(session_id=session_id, user_id=uid, is_admin=is_admin)
            try:
                await sub.callback({"type": "state_sync", "state": snap})
            except Exception:
                logger.exception("Subscriber callback failed")
                dead.append(sub)
        for sub in dead:
            self._subscribers.discard(sub)

    # ------------------------------------------------------------------
    # HTTP helpers
    # ------------------------------------------------------------------

    async def _request_raw(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        timeout: float | None = 60.0,
    ) -> tuple[int, Any]:
        return await self._transport.request(
            method, path, params=params, json_body=json_body, timeout=timeout
        )

    async def _api(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        timeout: float | None = 60.0,
    ) -> Any:
        status, body = await self._request_raw(
            method, path, params=params, json_body=json_body, timeout=timeout
        )
        if status >= 400:
            if isinstance(body, dict):
                msg = body.get("message") or body.get("error") or json.dumps(body)
            else:
                msg = str(body or "")
            raise RuntimeError(msg or f"OpenCode API HTTP {status}")
        return body

    async def _get_data(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        timeout: float | None = 30.0,
    ) -> Any:
        body = await self._api("GET", path, params=params, timeout=timeout)
        if isinstance(body, dict) and "data" in body:
            return body.get("data")
        return body

    async def _get_list(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        timeout: float | None = 30.0,
    ) -> list[Any]:
        data = await self._get_data(path, params=params, timeout=timeout)
        return data if isinstance(data, list) else []

    # ------------------------------------------------------------------
    # Catalog / models / agents / commands
    # ------------------------------------------------------------------

    async def _refresh_catalog(self) -> None:
        async with self._catalog_lock:
            async def _safe(path: str) -> Any:
                try:
                    return await self._get_data(path)
                except Exception as exc:
                    logger.debug("Catalog fetch %s failed: %s", path, exc)
                    return None

            agents, models, commands, skills, default_model, providers, integrations = await asyncio.gather(
                _safe("/api/agent"),
                _safe("/api/model"),
                _safe("/api/command"),
                _safe("/api/skill"),
                _safe("/api/model/default"),
                _safe("/api/provider"),
                _safe("/api/integration"),
            )
            if isinstance(agents, list):
                self._agents = [a for a in agents if isinstance(a, dict)]
            usable = _usable_providers(providers, integrations)
            if isinstance(models, list):
                self._models = [
                    m for m in models
                    if isinstance(m, dict)
                    and m.get("enabled") is not False
                    and str(m.get("providerID") or "") in usable
                ]
                self._models_index = {}
                for m in self._models:
                    pid = str(m.get("providerID") or "")
                    mid = str(m.get("modelID") or m.get("id") or "")
                    if pid and mid:
                        self._models_index[f"{pid}/{mid}"] = m
            if isinstance(default_model, dict):
                self._default_model_info = default_model
            if isinstance(providers, list):
                self._providers = {
                    str(p.get("id")): str(p.get("name") or p.get("id"))
                    for p in providers
                    if isinstance(p, dict) and p.get("id")
                }
            cmds: list[dict[str, Any]] = []
            seen: set[str] = set()
            for c in commands if isinstance(commands, list) else []:
                if isinstance(c, dict) and c.get("name"):
                    name = str(c["name"])
                    if name not in seen:
                        seen.add(name)
                        cmds.append({"name": name, "description": str(c.get("description") or "")})
            for s in skills if isinstance(skills, list) else []:
                if isinstance(s, dict) and s.get("name"):
                    name = str(s["name"])
                    if name not in seen:
                        seen.add(name)
                        cmds.append(
                            {"name": name, "description": str(s.get("description") or "Skill")}
                        )
            self.available_commands = cmds
            self.modes = self._modes_dict(None, user_id=None, is_admin=True)
            self.models = self._visible_models(None, True)
            self.config_options = self._build_config_options(self._default_state, self.models, self.modes)

    async def _refresh_catalog_and_broadcast(self, *, commands: bool = False) -> None:
        try:
            await self._refresh_catalog()
            await self._broadcast_config_update()
            if commands:
                await self._broadcast_commands_update()
        except Exception:
            logger.exception("Catalog refresh failed")

    def _visible_agents(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for a in self._agents:
            if a.get("hidden") is True:
                continue
            if str(a.get("mode") or "") == "subagent":
                continue
            aid = str(a.get("id") or "").strip()
            if not aid:
                continue
            out.append(
                {
                    "id": aid,
                    "name": str(a.get("name") or aid),
                    "description": str(a.get("description") or ""),
                }
            )
        return out

    def _default_agent_id(self) -> str:
        agents = self._visible_agents()
        for a in agents:
            if a["id"] == self.default_mode:
                return a["id"]
        for a in agents:
            if a["id"] == "build":
                return a["id"]
        return agents[0]["id"] if agents else (self.default_mode or "build")

    def _modes_dict(
        self,
        st: SessionState | None,
        *,
        user_id: str | None,
        is_admin: bool,
    ) -> dict[str, Any]:
        agents = self._visible_agents()
        current = (st.current_agent if st else "") or self.default_mode or self._default_agent_id()
        if agents and current not in {a["id"] for a in agents}:
            current = self._default_agent_id()
        return {
            "currentModeId": current,
            "availableModes": [
                {"id": a["id"], "name": a["name"], "description": a["description"]}
                for a in agents
            ],
        }

    def _model_base_id(self, provider_id: str, model_id: str) -> str:
        return f"{provider_id}/{model_id}"

    def _model_variants(self, model_info: dict[str, Any] | None) -> list[str]:
        if not isinstance(model_info, dict):
            return []
        out: list[str] = []
        for v in model_info.get("variants") or []:
            if isinstance(v, dict) and v.get("id"):
                out.append(str(v["id"]))
        return out

    def _parse_model_entry(self, raw: str) -> tuple[str, str, str | None]:
        text = str(raw or "").strip()
        variant: str | None = None
        if "#" in text:
            text, variant = text.split("#", 1)
            variant = variant.strip() or None
        text = text.strip()
        if "/" in text:
            provider, model = text.split("/", 1)
            return provider.strip(), model.strip(), variant
        # Plain model id: resolve against known catalog if possible.
        for key, info in self._models_index.items():
            if str(info.get("modelID") or info.get("id") or "") == text:
                prov = str(info.get("providerID") or "")
                return prov, text, variant
        default_ref = self._default_model_ref()
        if default_ref:
            return str(default_ref.get("providerID") or ""), text, variant
        return "", text, variant

    def _model_value_from_ref(self, ref: dict[str, Any] | None) -> str:
        if not isinstance(ref, dict):
            return ""
        pid = str(ref.get("providerID") or "")
        mid = str(ref.get("id") or ref.get("modelID") or "")
        if not pid or not mid:
            return ""
        base = f"{pid}/{mid}"
        variant = ref.get("variant")
        return f"{base}#{variant}" if variant else base

    def _normalize_model_ref(self, ref: dict[str, Any] | str | None) -> dict[str, Any] | None:
        if ref is None:
            return None
        if isinstance(ref, str):
            provider, model, variant = self._parse_model_entry(ref)
            if not provider or not model:
                return None
            out: dict[str, Any] = {"providerID": provider, "id": model}
            if variant:
                out["variant"] = variant
            return out
        if isinstance(ref, dict):
            pid = str(ref.get("providerID") or ref.get("provider") or "").strip()
            mid = str(ref.get("id") or ref.get("modelID") or "").strip()
            if not pid or not mid:
                return None
            out = {"providerID": pid, "id": mid}
            if ref.get("variant"):
                out["variant"] = str(ref["variant"])
            return out
        return None

    def _default_model_ref(self) -> dict[str, Any] | None:
        info = self._default_model_info
        if not isinstance(info, dict):
            if self._models:
                info = self._models[0]
            else:
                return None
        pid = str(info.get("providerID") or "")
        mid = str(info.get("modelID") or info.get("id") or "")
        if not pid or not mid:
            return None
        exp = info.get("experimental") if isinstance(info.get("experimental"), dict) else {}
        variant = str(exp.get("defaultVariant") or "default")
        return {"providerID": pid, "id": mid, "variant": variant}

    def _context_limit(self, ref: dict[str, Any] | None) -> int:
        if not isinstance(ref, dict):
            return 0
        pid = str(ref.get("providerID") or "")
        mid = str(ref.get("id") or ref.get("modelID") or "")
        info = self._models_index.get(f"{pid}/{mid}")
        if not info:
            return 0
        limit = info.get("limit") if isinstance(info.get("limit"), dict) else {}
        try:
            return max(0, int(limit.get("context") or 0))
        except (TypeError, ValueError):
            return 0

    # ------------------------------------------------------------------
    # Model restrictions (PLAN section 11.1)
    # ------------------------------------------------------------------

    def set_model_restrictions(
        self,
        getter: Callable[[str], list[str] | None] | None,
    ) -> None:
        """Register `getter(user_id) -> list["provider/model#variant"] | None`."""
        self._model_restrictions_getter = getter

    def _raw_allowed_entries(self, user_id: str) -> list[str]:
        getter = self._model_restrictions_getter
        if getter is None:
            return []
        try:
            raw = getter(user_id)
        except Exception as exc:
            logger.warning("Model restriction lookup failed for %s: %s", user_id, exc)
            return []
        if not isinstance(raw, (list, tuple)):
            return []
        catalog_known = bool(self._models_index)
        out: list[str] = []
        for item in raw:
            text = str(item or "").strip()
            if not text:
                continue
            pid, mid, variant = self._parse_model_entry(text)
            if not pid or not mid:
                continue
            base = f"{pid}/{mid}"
            info = self._models_index.get(base)
            if catalog_known and info is None:
                continue
            if variant and info is not None:
                variants = self._model_variants(info)
                if variants and variant not in variants and variant != "default":
                    continue
            out.append(f"{base}#{variant}" if variant else base)
        return out

    def _default_allowed_entry(self) -> str | None:
        ref = self._default_model_ref()
        if not ref:
            return None
        base = f"{ref['providerID']}/{ref['id']}"
        variant = ref.get("variant")
        return f"{base}#{variant}" if variant else base

    def allowed_models(self, user_id: str | None, is_admin: bool = False) -> list[str] | None:
        """Return allowed `provider/model#variant` entries for a user.

        Admins are unrestricted (None); unassigned non-admin users get only the
        add-on's default model and effort.
        """
        if is_admin:
            return None
        uid = (user_id or "").strip()
        entries = self._raw_allowed_entries(uid) if uid else []
        if entries:
            return entries
        default_entry = self._default_allowed_entry()
        return [default_entry] if default_entry else []

    # Built-in safe agents are always selectable for restricted users; full-auto
    # and custom agents must be explicitly allowed via the same entry list.
    _BUILTIN_ALLOWED_AGENTS = frozenset(
        {"default", "build", "plan", "ha-safe", "ha-accept-edits", "accept-edits"}
    )

    def check_model_allowed(
        self,
        user_id: str | None,
        is_admin: bool,
        model_ref: str | dict[str, Any] | None,
    ) -> bool:
        if is_admin:
            return True
        if isinstance(model_ref, str) and model_ref.strip().lower() in self._BUILTIN_ALLOWED_AGENTS:
            return True
        ref = self._normalize_model_ref(model_ref)
        if not ref:
            return False
        uid = (user_id or "").strip()
        allowed = self.allowed_models(uid or None, False) or []
        if not allowed:
            return False
        base = f"{ref['providerID']}/{ref['id']}"
        ref_variant = ref.get("variant")
        for entry in allowed:
            ep, em, ev = self._parse_model_entry(entry)
            if f"{ep}/{em}" != base:
                continue
            if ev is None:
                return True
            if not ref_variant:
                return True
            if str(ref_variant) == ev:
                return True
        return False

    def _allowed_variant_for_base(
        self, user_id: str | None, is_admin: bool, provider_id: str, model_id: str
    ) -> str | None:
        if is_admin or user_id is None:
            return None
        base = f"{provider_id}/{model_id}"
        for entry in self.allowed_models(user_id, is_admin) or []:
            pid, mid, variant = self._parse_model_entry(entry)
            if f"{pid}/{mid}" == base and variant and variant != "default":
                return variant
        return None

    def _allowed_map(self, user_id: str | None, is_admin: bool) -> dict[str, set[str] | None] | None:
        if is_admin or user_id is None:
            return None
        entries = self.allowed_models(user_id, False)
        out: dict[str, set[str] | None] = {}
        for entry in entries:
            pid, mid, variant = self._parse_model_entry(entry)
            base = f"{pid}/{mid}"
            if variant is None:
                out[base] = None
                continue
            if base in out and out[base] is None:
                continue
            cur = out.get(base)
            if cur is None:
                out[base] = {variant}
            else:
                cur.add(variant)
        return out

    def _visible_models(self, user_id: str | None, is_admin: bool) -> list[dict[str, Any]]:
        allowed = self._allowed_map(user_id, is_admin)
        out: list[dict[str, Any]] = []
        for m in self._models:
            pid = str(m.get("providerID") or "")
            mid = str(m.get("modelID") or m.get("id") or "")
            if not pid or not mid:
                continue
            base = f"{pid}/{mid}"
            variants = self._model_variants(m)
            if allowed is not None:
                if base not in allowed:
                    continue
                rule = allowed[base]
                if rule is not None:
                    filtered = [v for v in variants if v in rule]
                    if filtered:
                        variants = filtered
                    elif variants:
                        if "default" in rule:
                            variants = ["default"]
                        else:
                            continue
                    else:
                        variants = ["default"] if "default" in rule else sorted(rule)
            out.append(
                {
                    "id": base,
                    "name": str(m.get("name") or mid),
                    "providerName": self._providers.get(pid) or pid,
                    "provider": pid,
                    "variants": variants,
                }
            )
        return out

    def _build_config_options(
        self,
        st: SessionState,
        visible_models: list[dict[str, Any]],
        modes: dict[str, Any],
    ) -> list[dict[str, Any]]:
        ref = st.model if isinstance(st.model, dict) else None
        current_model = (
            f"{ref.get('providerID')}/{ref.get('id') or ref.get('modelID')}"
            if isinstance(ref, dict) and ref.get("providerID") and (ref.get("id") or ref.get("modelID"))
            else ""
        )
        if not current_model:
            default_ref = self._default_model_ref()
            if default_ref:
                current_model = f"{default_ref.get('providerID')}/{default_ref.get('id')}"
        if not current_model and visible_models:
            current_model = visible_models[0]["id"]
        model_opts = [
            {
                "value": m["id"],
                "name": m["name"],
                "description": m["providerName"],
                "providerName": m["providerName"],
            }
            for m in visible_models
        ]
        variants: list[str] = []
        choice = next((m for m in visible_models if m["id"] == current_model), None)
        if choice:
            variants = list(choice.get("variants") or [])
        current_variant = str(ref.get("variant") or "") if ref else ""
        if not current_variant:
            current_variant = variants[0] if len(variants) == 1 else ("default" if not variants else variants[0])
        if not variants:
            variants = [current_variant] if current_variant else []
        if current_variant and current_variant not in variants:
            variants.append(current_variant)
        thought_opts = [
            {"value": v, "name": str(v).capitalize()} for v in variants if v
        ]
        mode_opts = [
            {
                "value": m["id"],
                "name": m["name"],
                "description": m.get("description", ""),
            }
            for m in modes.get("availableModes") or []
        ]
        current_mode = modes.get("currentModeId") or self._default_agent_id()
        return [
            {
                "id": "model",
                "name": "Model",
                "currentValue": current_model,
                "options": model_opts,
            },
            {
                "id": "thought_level",
                "name": "Thinking Level",
                "currentValue": current_variant or "default",
                "options": thought_opts,
            },
            {
                "id": "mode",
                "name": "Mode",
                "currentValue": current_mode,
                "options": mode_opts,
            },
        ]

    # ------------------------------------------------------------------
    # Timeline helpers
    # ------------------------------------------------------------------

    def _trim_timeline(self, state: SessionState | None = None) -> None:
        st = state or self._active_state()
        if len(st.timeline) <= MAX_TIMELINE_ITEMS:
            return
        del st.timeline[:-MAX_TIMELINE_ITEMS]
        st.tool_call_index = {
            item["toolCallId"]: item
            for item in st.timeline
            if item.get("type") == "tool_call" and item.get("toolCallId")
        }

    def _append_text_item(
        self,
        role: str,
        text: str,
        state: SessionState | None = None,
        timestamp: str | None = None,
        message_id: str | None = None,
        return_meta: bool = False,
    ) -> Any:
        st = state or self._active_state()
        if st.timeline and st.timeline[-1].get("type") == role:
            last = st.timeline[-1]
            if not (message_id and last.get("messageId") and last.get("messageId") != message_id):
                combined = last["text"] + text
                if len(combined) > MAX_TEXT_ITEM_CHARS:
                    combined = _truncate_str(combined, MAX_TEXT_ITEM_CHARS)
                last["text"] = combined
                if timestamp and role in ("user", "assistant") and not last.get("timestamp"):
                    last["timestamp"] = timestamp
                if message_id and role == "assistant" and not last.get("messageId"):
                    last["messageId"] = message_id
                if return_meta:
                    return last.get("timestamp"), last.get("messageId")
                return last.get("timestamp")
        item: dict[str, Any] = {"type": role, "text": _truncate_str(text, MAX_TEXT_ITEM_CHARS)}
        if timestamp and role in ("user", "assistant"):
            item["timestamp"] = timestamp
        if message_id and role == "assistant":
            item["messageId"] = message_id
        st.timeline.append(item)
        self._trim_timeline(st)
        if return_meta:
            return item.get("timestamp"), item.get("messageId")
        return item.get("timestamp")

    def _append_timeline_item(self, st: SessionState, item: dict[str, Any]) -> None:
        st.timeline.append(item)
        self._trim_timeline(st)

    def _upsert_plan(
        self,
        entries: list[dict[str, Any]],
        state: SessionState | None = None,
    ) -> list[dict[str, Any]]:
        st = state or self._active_state()
        compacted = _compact_value(entries, limit=2_000)
        for item in reversed(st.timeline):
            if item.get("type") == "user":
                break
            if item.get("type") == "plan":
                item["entries"] = compacted
                return compacted
        st.timeline.append({"type": "plan", "entries": compacted})
        self._trim_timeline(st)
        return compacted

    def _tool_title(self, name: str, args: Any) -> str:
        if isinstance(args, str):
            try:
                parsed = json.loads(args)
                if isinstance(parsed, dict):
                    args = parsed
            except json.JSONDecodeError:
                pass
        if isinstance(args, dict):
            for key in ("description", "title", "command", "CommandLine", "path", "filePath", "file_path", "query", "url"):
                val = args.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()[:500]
        return (name or "Tool call")[:500]

    def _upsert_tool_call(
        self,
        update: dict[str, Any],
        state: SessionState | None = None,
    ) -> dict[str, Any]:
        st = state or self._active_state()
        tc_id = str(update.get("toolCallId") or uuid.uuid4())
        existing = st.tool_call_index.get(tc_id)

        if existing is None:
            existing = {
                "type": "tool_call",
                "toolCallId": tc_id,
                "name": update.get("name") or "",
                "title": _truncate_str(str(update.get("title") or update.get("name") or "Tool call"), 500),
                "kind": update.get("kind") or "other",
                "status": update.get("status") or "in_progress",
                "args": _compact_value(update.get("args") if update.get("args") is not None else {}),
                "content": _compact_value(update.get("content") or []),
                "locations": _compact_value(update.get("locations") or [], limit=500),
                "rawOutput": _compact_value(update.get("rawOutput")),
            }
            if "metadata" in update and update.get("metadata") is not None:
                existing["metadata"] = _compact_value(update["metadata"])
            if "progress" in update and update.get("progress") is not None:
                existing["progress"] = _compact_value(update["progress"])
            if "executed" in update:
                existing["executed"] = bool(update.get("executed"))
            st.timeline.append(existing)
            st.tool_call_index[tc_id] = existing
            self._trim_timeline(st)
        else:
            for field_name in ("name", "kind", "status"):
                if update.get(field_name):
                    existing[field_name] = update[field_name]
            if update.get("title"):
                existing["title"] = _truncate_str(str(update["title"]), 500)
            if update.get("args") is not None:
                existing["args"] = _compact_value(update["args"])
            if update.get("content") is not None and update.get("content"):
                existing["content"] = _compact_value(update["content"])
            if update.get("locations"):
                existing["locations"] = _compact_value(update["locations"], limit=500)
            if "rawOutput" in update and update["rawOutput"] is not None:
                existing["rawOutput"] = _compact_value(update["rawOutput"])
            if "metadata" in update and update["metadata"] is not None:
                existing["metadata"] = _compact_value(update["metadata"])
            if "progress" in update and update["progress"] is not None:
                existing["progress"] = _compact_value(update["progress"])
            if "executed" in update:
                existing["executed"] = bool(update.get("executed"))
        return existing

    def _extract_todo_entries(self, name: str, args: Any) -> list[dict[str, Any]] | None:
        lname = (name or "").lower()
        if lname not in ("todowrite", "todo", "update_steps", "updatesteps"):
            return None
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                return None
        raw_list: Any = None
        if isinstance(args, dict):
            raw_list = args.get("todos") or args.get("steps") or args.get("items")
        elif isinstance(args, list):
            raw_list = args
        if not isinstance(raw_list, list) or not raw_list:
            return None
        status_map = {
            "done": "completed",
            "completed": "completed",
            "in_progress": "in_progress",
            "running": "in_progress",
            "pending": "pending",
            "skipped": "skipped",
            "cancelled": "skipped",
            "failed": "failed",
            "error": "failed",
        }
        entries: list[dict[str, Any]] = []
        for raw in raw_list:
            if not isinstance(raw, dict):
                continue
            content = raw.get("content") or raw.get("title") or raw.get("text")
            if not content:
                continue
            raw_status = str(raw.get("status") or "pending").lower()
            entries.append(
                {"content": str(content), "status": status_map.get(raw_status, "pending")}
            )
        return entries or None

    def _extract_tool_file_paths(self, name: str, args: Any) -> list[str]:
        lname = (name or "").lower()
        if not any(k in lname for k in ("edit", "write", "patch", "create", "delete", "move", "rename")):
            return []
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                return []
        if not isinstance(args, dict):
            return []
        paths: list[str] = []
        for key in ("filePath", "file_path", "path", "filename", "target", "source"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                paths.append(val.strip())
        for key in ("edits", "files", "operations"):
            items = args.get(key)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict):
                        for sub in ("filePath", "file_path", "path", "filename"):
                            val = item.get(sub)
                            if isinstance(val, str) and val.strip():
                                paths.append(val.strip())
        return paths

    def _remember_file_paths(self, session_id: str, name: str, args: Any) -> None:
        paths = self._extract_tool_file_paths(name, args)
        if not paths:
            return
        bucket = self._session_files.setdefault(session_id, set())
        for p in paths:
            bucket.add(p)

    # ------------------------------------------------------------------
    # Session info cache / session list metadata
    # ------------------------------------------------------------------

    def _cache_session_info(self, info: dict[str, Any]) -> None:
        if not isinstance(info, dict):
            return
        sid = str(info.get("id") or "").strip()
        if not sid:
            return
        prev = self._session_info_cache.get(sid) or {}
        merged = dict(prev)
        for key, val in info.items():
            if key == "metadata" and isinstance(val, dict) and isinstance(prev.get("metadata"), dict):
                meta = dict(prev["metadata"])
                meta.update(val)
                merged["metadata"] = meta
            else:
                merged[key] = val
        self._session_info_cache[sid] = merged
        st = self._session_states.get(sid)
        if st is not None:
            if info.get("title"):
                st.title = str(info["title"])
            meta = merged.get("metadata") if isinstance(merged.get("metadata"), dict) else {}
            owner = str(meta.get("ownerUserId") or "").strip()
            if owner:
                st.owner_user_id = owner
            if isinstance(info.get("model"), dict):
                st.model = copy.deepcopy(info["model"])
            if info.get("agent"):
                st.current_agent = str(info["agent"])
        parent = info.get("parentID")
        if parent:
            self._session_parents[sid] = str(parent)
        elif "parentID" in info and not parent:
            self._session_parents.pop(sid, None)

    def _cache_session_from_event(self, data: dict[str, Any]) -> None:
        sid = str(data.get("sessionID") or "").strip()
        if not sid:
            return
        created = data.get("time") if isinstance(data.get("time"), dict) else {}
        now_ms = int(time.time() * 1000)
        info: dict[str, Any] = {
            "id": sid,
            "title": data.get("title") or "New Chat",
            "metadata": data.get("metadata") if isinstance(data.get("metadata"), dict) else {},
            "time": {
                "created": int(created.get("created") or now_ms),
                "updated": int(created.get("updated") or created.get("created") or now_ms),
            },
        }
        for key in ("parentID", "model", "agent", "location", "projectID"):
            if data.get(key) is not None:
                info[key] = data[key]
        prev = self._session_info_cache.get(sid) or {}
        if prev:
            # Keep richer fields from REST when the event is only a summary.
            merged = dict(info)
            merged.update({k: v for k, v in prev.items() if k not in ("title", "metadata") or v})
            if data.get("title"):
                merged["title"] = data["title"]
            if isinstance(data.get("metadata"), dict):
                meta = dict(prev.get("metadata") or {}) if isinstance(prev.get("metadata"), dict) else {}
                meta.update(data["metadata"])
                merged["metadata"] = meta
            info = merged
        self._cache_session_info(info)

    def _session_metadata(self, session_id: str | None) -> dict[str, Any]:
        if not session_id:
            return {}
        info = self._session_info_cache.get(session_id) or {}
        meta = info.get("metadata")
        return dict(meta) if isinstance(meta, dict) else {}

    async def pin_session(
        self,
        session_id: str,
        pinned: bool,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> list[dict[str, Any]]:
        sid = (session_id or "").strip()
        if not _SESSION_ID_RE.match(sid):
            raise ValueError("Invalid session ID")
        self.require_session_access(sid, user_id=user_id, is_admin=is_admin)
        await self.ensure_connected()
        info = await self._get_data(f"/api/session/{sid}")
        if isinstance(info, dict):
            self._cache_session_info(info)
        meta = self._session_metadata(sid)
        if pinned:
            meta["pinned"] = True
        else:
            meta.pop("pinned", None)
        await self._api("PATCH", f"/api/session/{sid}", json_body={"metadata": meta})
        cached = self._session_info_cache.get(sid) or {}
        cached["metadata"] = meta
        self._session_info_cache[sid] = cached
        raw_sessions = await self._fetch_root_sessions()
        await self._broadcast_sessions_list(raw_sessions, target_user_id=user_id)
        return self._enrich_sessions(raw_sessions, user_id=user_id, is_admin=is_admin)

    async def rename_session(
        self,
        session_id: str,
        title: str,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> list[dict[str, Any]]:
        sid = (session_id or "").strip()
        if not _SESSION_ID_RE.match(sid):
            raise ValueError("Invalid session ID")
        self.require_session_access(sid, user_id=user_id, is_admin=is_admin)
        await self.ensure_connected()
        clean_title = " ".join((title or "").split())[:120]
        await self._api("PATCH", f"/api/session/{sid}", json_body={"title": clean_title or None})
        info = await self._get_data(f"/api/session/{sid}")
        if isinstance(info, dict):
            info = dict(info)
            if clean_title:
                info["title"] = clean_title
            self._cache_session_info(info)
        raw_sessions = await self._fetch_root_sessions()
        sessions = self._enrich_sessions(raw_sessions, user_id=user_id, is_admin=is_admin)
        effective_title = clean_title
        if not effective_title:
            for s in sessions:
                if s.get("sessionId") == sid and s.get("title"):
                    effective_title = str(s["title"])
                    break
        if sid in self._session_states and effective_title:
            self._session_states[sid].title = effective_title
        if sid == self.active_session_id and effective_title:
            self.session_title = effective_title
        if effective_title:
            await self._emit_session_event(
                sid, {"type": "session_info", "title": effective_title, "sessionId": sid}
            )
        await self._broadcast_sessions_list(raw_sessions, target_user_id=user_id)
        return sessions

    async def _fetch_root_sessions(
        self,
        *,
        search: str | None = None,
        archived: bool | None = None,
        limit: int = 100,
        cursor: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"parentID": "null", "limit": str(max(1, int(limit or 100)))}
        if search:
            params["search"] = search
        if archived is not None:
            params["archived"] = "true" if archived else "false"
        if cursor:
            params["cursor"] = cursor
        body = await self._api("GET", "/api/session", params=params, timeout=30.0)
        data = body.get("data") if isinstance(body, dict) else body
        return [s for s in data if isinstance(s, dict)] if isinstance(data, list) else []

    def _enrich_sessions(
        self,
        sessions: list[dict[str, Any]],
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> list[dict[str, Any]]:
        enriched: list[dict[str, Any]] = []
        for raw in sessions:
            if not isinstance(raw, dict):
                continue
            sid = str(raw.get("id") or raw.get("sessionId") or "").strip()
            if not sid:
                continue
            self._cache_session_info(raw)
            if not self.can_access_session(sid, user_id=user_id, is_admin=is_admin):
                continue
            meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else self._session_metadata(sid)
            time_obj = raw.get("time") if isinstance(raw.get("time"), dict) else {}
            updated_ms = time_obj.get("updated") or time_obj.get("created")
            item: dict[str, Any] = {
                "sessionId": sid,
                "title": str(raw.get("title") or "New Chat"),
                "updatedAt": _ms_to_iso(updated_ms) if updated_ms else _utc_now_iso(),
                "pinned": bool(meta.get("pinned", False)),
            }
            owner = str(meta.get("ownerUserId") or "").strip()
            if owner:
                item["ownerUserId"] = owner
            if raw.get("parentID"):
                item["parentId"] = str(raw.get("parentID"))
            if time_obj.get("archived"):
                item["archived"] = True
            enriched.append(item)
        enriched.sort(key=lambda s: 0 if s.get("pinned") else 1)
        return enriched

    async def list_sessions(
        self,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
        search: str | None = None,
        archived: bool | None = None,
        limit: int = 100,
        cursor: str | None = None,
    ) -> list[dict[str, Any]]:
        await self.ensure_connected()
        raw_sessions = await self._fetch_root_sessions(
            search=search, archived=archived, limit=limit, cursor=cursor
        )
        return self._enrich_sessions(raw_sessions, user_id=user_id, is_admin=is_admin)

    # ------------------------------------------------------------------
    # Model restriction enforcement helpers
    # ------------------------------------------------------------------

    def _model_ref_from_value(self, value: str, *, fallback: dict[str, Any] | None = None) -> dict[str, Any]:
        text = str(value or "").strip()
        if "#" in text:
            base, variant = text.split("#", 1)
            provider, model, _ = self._parse_model_entry(base)
            return {"providerID": provider, "id": model, "variant": variant.strip()}
        provider, model, variant = self._parse_model_entry(text)
        ref: dict[str, Any] = {"providerID": provider, "id": model}
        if variant:
            ref["variant"] = variant
        elif fallback and fallback.get("providerID") == provider and fallback.get("id") == model:
            if fallback.get("variant"):
                ref["variant"] = fallback["variant"]
        return ref

    async def _apply_model_ref(self, sid: str, ref: dict[str, Any]) -> None:
        body_ref: dict[str, Any] = {"id": ref["id"], "providerID": ref["providerID"]}
        if ref.get("variant"):
            body_ref["variant"] = str(ref["variant"])
        await self._api("POST", f"/api/session/{sid}/model", json_body={"model": body_ref})
        st = self._ensure_state(sid)
        st.model = dict(body_ref)
        if self.active_session_id == sid:
            self.config_options = self._build_config_options(
                st,
                self._visible_models(None, True),
                self._modes_dict(st, user_id=None, is_admin=True),
            )

    async def _enforce_model_for_user(
        self,
        sid: str,
        *,
        user_id: str | None,
        is_admin: bool,
    ) -> None:
        if user_id is None or is_admin:
            return
        st = self._ensure_state(sid)
        ref = self._normalize_model_ref(st.model)
        if ref and self.check_model_allowed(user_id, is_admin, ref):
            return
        allowed = self.allowed_models(user_id, is_admin) or []
        if not allowed:
            raise PermissionError("No model is available for your account")
        target = self._normalize_model_ref(allowed[0])
        if not target:
            raise PermissionError("No model is available for your account")
        await self._apply_model_ref(sid, target)
        await self._emit_session_config(sid, "config_update")

    # ------------------------------------------------------------------
    # Scheduled prompts (experimental automations API)
    # ------------------------------------------------------------------

    async def list_automations(self) -> list[dict[str, Any]]:
        items = await self._get_list("/api/experimental/automation")
        return [item for item in items if isinstance(item, dict)]

    @staticmethod
    def _automation_path(automation_id: str, suffix: str = "") -> str:
        aid = str(automation_id or "").strip()
        if not aid:
            raise ValueError("Missing automation ID")
        return f"/api/experimental/automation/{quote(aid, safe='')}{suffix}"

    async def _automation_from(self, method: str, path: str, json_body: Any = None) -> dict[str, Any]:
        body = await self._api(method, path, json_body=json_body, timeout=30.0)
        if isinstance(body, dict) and "data" in body:
            body = body.get("data")
        if not isinstance(body, dict):
            raise RuntimeError("OpenCode did not return the automation")
        return body

    async def create_automation(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._automation_from("POST", "/api/experimental/automation", payload)

    async def update_automation(self, automation_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        return await self._automation_from("PATCH", self._automation_path(automation_id), patch)

    async def delete_automation(self, automation_id: str) -> None:
        await self._api("DELETE", self._automation_path(automation_id))

    async def pause_automation(self, automation_id: str) -> dict[str, Any]:
        return await self._automation_from("POST", self._automation_path(automation_id, "/pause"))

    async def resume_automation(self, automation_id: str) -> dict[str, Any]:
        return await self._automation_from("POST", self._automation_path(automation_id, "/resume"))

    # ------------------------------------------------------------------
    # Session operations
    # ------------------------------------------------------------------

    async def new_session(
        self,
        mode_id: str | None = None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
        model: str | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with self._session_lock:
            return await self._new_session_locked(
                mode_id=mode_id, user_id=user_id, is_admin=is_admin, model=model
            )

    async def _new_session_locked(
        self,
        mode_id: str | None = None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
        model: str | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        uid = ""
        if user_id is not None:
            uid = user_id.strip()
            if not uid:
                raise PermissionError("User identity is required")
        await self.ensure_connected()
        if not self._agents:
            await self._refresh_catalog()

        agents = {a["id"] for a in self._visible_agents()}
        desired_agent = mode_id or self.default_mode
        agent_id: str | None = None
        if desired_agent and desired_agent in agents:
            agent_id = desired_agent
        elif agents:
            agent_id = self._default_agent_id()

        if model is None:
            try:
                default_now = await self._get_data("/api/model/default")
            except Exception:
                default_now = None
            if isinstance(default_now, dict):
                self._default_model_info = default_now
            elif default_now is None:
                self._default_model_info = None

        model_ref: dict[str, Any] | None = None
        if model is not None:
            model_ref = self._normalize_model_ref(model)
            if not model_ref:
                raise ValueError("Invalid model")
            if user_id is not None and not self.check_model_allowed(user_id, is_admin, model_ref):
                raise PermissionError("This model or effort is not allowed for your account")
            if user_id is not None and not is_admin and not model_ref.get("variant"):
                allowed_variant = self._allowed_variant_for_base(
                    user_id, is_admin, model_ref["providerID"], model_ref["id"]
                )
                if allowed_variant:
                    model_ref["variant"] = allowed_variant
        elif user_id is not None and not is_admin:
            allowed = self.allowed_models(user_id, is_admin) or []
            if allowed:
                model_ref = self._normalize_model_ref(allowed[0])
            else:
                model_ref = self._default_model_ref()
        else:
            model_ref = self._default_model_ref()

        body: dict[str, Any] = {"location": {"directory": self.cwd}}
        if agent_id:
            body["agent"] = agent_id
        if model_ref:
            ref_out: dict[str, Any] = {"id": model_ref["id"], "providerID": model_ref["providerID"]}
            if model_ref.get("variant") and model_ref["variant"] != "default":
                ref_out["variant"] = model_ref["variant"]
            body["model"] = ref_out
        if uid:
            body["metadata"] = {"ownerUserId": uid}

        try:
            resp = await self._api("POST", "/api/session", json_body=body, timeout=30.0)
        except RuntimeError:
            # Retry without model/agent if the server rejected a restricted/default choice.
            fallback = {"location": body["location"]}
            if uid:
                fallback["metadata"] = {"ownerUserId": uid}
            resp = await self._api("POST", "/api/session", json_body=fallback, timeout=30.0)
        info = resp.get("data") if isinstance(resp, dict) else resp
        if not isinstance(info, dict):
            raise RuntimeError("OpenCode did not return the new session")
        self._cache_session_info(info)
        new_sid = str(info.get("id") or "")
        update_active = user_id is None
        if new_sid:
            st = SessionState(
                session_id=new_sid,
                title=str(info.get("title") or "New Chat"),
                owner_user_id=uid,
                current_agent=str(info.get("agent") or agent_id or ""),
                model=copy.deepcopy(info.get("model")) if isinstance(info.get("model"), dict) else copy.deepcopy(model_ref),
                permissions=self._permissions_from_info(info),
            )
            self._session_states[new_sid] = st
            if update_active:
                self.active_session_id = new_sid
        if update_active:
            self.usage = {}
            self.session_title = str(info.get("title") or "New Chat")
        self._prune_session_states()
        snap = self.snapshot(session_id=new_sid or None, user_id=user_id, is_admin=is_admin)
        await self._broadcast({"type": "state_sync", "state": snap}, legacy_only=bool(uid))
        return snap

    async def delete_session(
        self,
        session_id: str,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> list[dict[str, Any]]:
        sid = (session_id or "").strip()
        if not _SESSION_ID_RE.match(sid):
            raise ValueError("Invalid session ID")
        self.require_session_access(sid, user_id=user_id, is_admin=is_admin)
        async with self._session_lock:
            await self.ensure_connected()
            deleting_active = sid == self.active_session_id
            if sid in self._running_sessions:
                try:
                    await self.cancel_turn(session_id=sid)
                except Exception:
                    pass
            await self._api("DELETE", f"/api/session/{sid}")
            self._session_states.pop(sid, None)
            self._session_info_cache.pop(sid, None)
            self._session_parents.pop(sid, None)
            self._session_files.pop(sid, None)
            self._running_sessions.discard(sid)
            self._turn_open.discard(sid)
            self._unread_sessions.discard(sid)
            self._awaiting_input_sessions.discard(sid)
            for req_id, perm in list(self._pending_permissions.items()):
                if perm.session_id == sid:
                    self._pending_permissions.pop(req_id, None)
            for fid, form in list(self._pending_forms.items()):
                if form.get("session_id") == sid:
                    self._pending_forms.pop(fid, None)
            if deleting_active:
                self.active_session_id = None
                self.usage = {}
                self.session_title = "New Chat"
            parent_btws = self._btw_history.pop(sid, [])
            for btw in parent_btws:
                task = self._btw_tasks.pop(btw.btw_id, None)
                if task and not task.done():
                    task.cancel()

        if deleting_active and not self.active_session_id and user_id is None:
            await self._new_session_locked()
        raw_sessions = await self._fetch_root_sessions()
        await self._broadcast_sessions_list(raw_sessions, target_user_id=user_id)
        return self._enrich_sessions(raw_sessions, user_id=user_id, is_admin=is_admin)

    async def load_session(
        self,
        session_id: str,
        title: str | None = None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        sid = (session_id or "").strip()
        if not _SESSION_ID_RE.match(sid):
            raise ValueError("Invalid session ID")
        self.require_session_access(sid, user_id=user_id, is_admin=is_admin)
        update_active = user_id is None
        async with self._session_lock:
            await self.ensure_connected()
            self._unread_sessions.discard(sid)
            existing = self._session_states.get(sid)
            if existing is not None:
                existing.last_accessed = time.time()
                info = self._session_info_cache.get(sid) or {}
                custom = str(info.get("title") or "").strip()
                if custom:
                    existing.title = custom
                elif title and existing.title in ("", "New Chat", "Conversation"):
                    existing.title = title
                owner_uid = self.session_owner(sid)
                if owner_uid and not existing.owner_user_id:
                    existing.owner_user_id = owner_uid
                if update_active:
                    self.active_session_id = sid
                    self.session_title = existing.title or title or "Conversation"
                    self.usage = existing.usage
                self._prune_session_states()
                snap = self.snapshot(session_id=sid, user_id=user_id, is_admin=is_admin)
                await self._broadcast({"type": "state_sync", "state": snap}, legacy_only=(user_id is not None))
                return snap

            if not self._agents:
                await self._refresh_catalog()

            info = await self._get_data(f"/api/session/{sid}", timeout=30.0)
            if not isinstance(info, dict):
                raise RuntimeError("Session not found")
            self._cache_session_info(info)
            owner_uid = self.session_owner(sid)
            st = SessionState(
                session_id=sid,
                title=str(info.get("title") or title or "Conversation"),
                owner_user_id=owner_uid,
                current_agent=str(info.get("agent") or ""),
                model=copy.deepcopy(info.get("model")) if isinstance(info.get("model"), dict) else None,
                permissions=self._permissions_from_info(info),
            )
            self._session_states[sid] = st
            if update_active:
                self.active_session_id = sid
                self.session_title = st.title
                self.usage = {}
            self._loading_session_id = sid
            try:
                msg_params = {"order": "desc", "limit": str(HISTORY_FETCH_LIMIT)}
                msg_resp, perm_res, form_res, inbox_res, diff_res = await asyncio.gather(
                    self._api("GET", f"/api/session/{sid}/message", params=msg_params, timeout=60.0),
                    self._request_raw("GET", f"/api/session/{sid}/permission", timeout=20.0),
                    self._request_raw("GET", f"/api/session/{sid}/form", timeout=20.0),
                    self._request_raw("GET", f"/api/session/{sid}/inbox", timeout=20.0),
                    self._request_raw("GET", f"/api/session/{sid}/diff", timeout=30.0),
                    return_exceptions=True,
                )
                if isinstance(msg_resp, Exception):
                    raise msg_resp
                messages = msg_resp.get("data") if isinstance(msg_resp, dict) else []
                cursor = msg_resp.get("cursor") if isinstance(msg_resp, dict) else {}
                ordered = self._messages_asc(messages if isinstance(messages, list) else [])
                self._build_timeline_from_messages(sid, st, ordered, clear=True)
                st.older_cursor = None
                # The server returns a next cursor even on the final short page;
                # only a full page means there may be older messages.
                if (
                    isinstance(cursor, dict)
                    and cursor.get("next")
                    and len(messages if isinstance(messages, list) else []) >= HISTORY_FETCH_LIMIT
                ):
                    st.older_cursor = str(cursor["next"])

                if isinstance(perm_res, tuple) and perm_res[0] == 200 and isinstance(perm_res[1], dict):
                    data = perm_res[1].get("data")
                    if isinstance(data, list):
                        self._apply_pending_permissions(sid, data, emit=False)
                elif not isinstance(perm_res, Exception) and not (isinstance(perm_res, tuple) and perm_res[0] >= 400):
                    self._apply_pending_permissions(sid, [], emit=False)

                if isinstance(form_res, tuple) and form_res[0] == 200 and isinstance(form_res[1], dict):
                    data = form_res[1].get("data")
                    if isinstance(data, list):
                        self._apply_pending_forms(sid, data, emit=False)
                elif not isinstance(form_res, Exception) and not (isinstance(form_res, tuple) and form_res[0] >= 400):
                    self._apply_pending_forms(sid, [], emit=False)

                if isinstance(inbox_res, tuple) and inbox_res[0] == 200 and isinstance(inbox_res[1], dict):
                    data = inbox_res[1].get("data")
                    if isinstance(data, list):
                        self._apply_inbox(sid, data, emit=False)

                if isinstance(diff_res, tuple) and diff_res[0] == 200 and isinstance(diff_res[1], dict):
                    data = diff_res[1].get("data")
                    if isinstance(data, list):
                        self._register_diff_files(sid, data)

                await self._hydrate_usage(sid, st, info)
            except Exception:
                self._session_states.pop(sid, None)
                raise
            finally:
                self._loading_session_id = None

            self._prune_session_states()
            snap = self.snapshot(session_id=sid, user_id=user_id, is_admin=is_admin)
            await self._broadcast({"type": "state_sync", "state": snap}, legacy_only=(user_id is not None))
            return snap

    # ------------------------------------------------------------------
    # Message / history conversion
    # ------------------------------------------------------------------

    @staticmethod
    def _messages_asc(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        def key(m: dict[str, Any]) -> tuple[Any, str]:
            if not isinstance(m, dict):
                return (0, "")
            t = m.get("time") if isinstance(m.get("time"), dict) else {}
            return (t.get("created") or 0, str(m.get("id") or ""))

        return sorted([m for m in messages if isinstance(m, dict)], key=key)

    def _build_timeline_from_messages(
        self,
        sid: str,
        st: SessionState,
        messages: list[dict[str, Any]],
        *,
        clear: bool,
    ) -> list[dict[str, Any]]:
        if clear:
            st.timeline = []
            st.tool_call_index = {}
            st.steps_tool_call_ids.clear()
            st.loaded_message_ids = set()
            target = st
        else:
            target = SessionState(session_id=sid)
        last_user_id: str | None = None
        map_for_sid = self._assistant_user_map.setdefault(sid, {})
        files_bucket = self._session_files.setdefault(sid, set())

        for msg in messages:
            mtype = str(msg.get("type") or "")
            msg_id = str(msg.get("id") or "")
            if msg_id and msg_id in st.loaded_message_ids and not clear:
                continue
            if msg_id:
                st.loaded_message_ids.add(msg_id)
            time_obj = msg.get("time") if isinstance(msg.get("time"), dict) else {}
            ts = _ms_to_iso(time_obj.get("created")) if time_obj.get("created") else None
            if mtype == "user":
                if msg_id:
                    last_user_id = msg_id
                text = str(msg.get("text") or "")
                item: dict[str, Any] = {
                    "type": "user",
                    "text": _truncate_str(text, MAX_TEXT_ITEM_CHARS),
                }
                if ts:
                    item["timestamp"] = ts
                files = msg.get("files") if isinstance(msg.get("files"), list) else []
                if files:
                    atts = [_attachment_meta_from_file(f) for f in files if isinstance(f, dict)]
                    images = [a for a in atts if a.get("kind") == "image"]
                    if images:
                        item["images"] = [{"mimeType": a.get("mimeType"), "name": a.get("name")} for a in images]
                    if atts:
                        item["attachments"] = [
                            {"kind": a.get("kind", "file"), "mimeType": a.get("mimeType", ""), "name": a.get("name", "attachment")}
                            for a in atts
                        ]
                target.timeline.append(item)
                self._trim_timeline(target)
            elif mtype == "assistant":
                if msg_id and last_user_id:
                    map_for_sid[msg_id] = last_user_id
                retry = msg.get("retry")
                if isinstance(retry, dict):
                    err = retry.get("error") if isinstance(retry.get("error"), dict) else {}
                    target.timeline.append(
                        {
                            "type": "retry",
                            "attempt": retry.get("attempt"),
                            "at": retry.get("at"),
                            "message": err.get("message") or "",
                            "state": "scheduled",
                        }
                    )
                for part in msg.get("content") or []:
                    if not isinstance(part, dict):
                        continue
                    ptype = str(part.get("type") or "")
                    if ptype == "reasoning":
                        text = str(part.get("text") or "")
                        if text:
                            self._append_text_item("thought", text, state=target)
                    elif ptype == "text":
                        text = str(part.get("text") or "")
                        if text:
                            self._append_text_item(
                                "assistant", text, state=target, timestamp=ts, message_id=msg_id or None
                            )
                    elif ptype == "tool":
                        name = str(part.get("name") or "tool")
                        state = part.get("state") if isinstance(part.get("state"), dict) else {}
                        raw_status = str(state.get("status") or "completed").lower()
                        status_map = {
                            "streaming": "in_progress",
                            "running": "in_progress",
                            "pending": "pending",
                            "completed": "completed",
                            "error": "failed",
                            "failed": "failed",
                        }
                        status = status_map.get(raw_status, "in_progress")
                        args = state.get("input")
                        if isinstance(args, str):
                            try:
                                parsed = json.loads(args)
                                if isinstance(parsed, dict):
                                    args = parsed
                            except json.JSONDecodeError:
                                pass
                        if args is None:
                            args = {}
                        content = state.get("content") if isinstance(state.get("content"), list) else []
                        raw_output: Any = _content_text(content) if content else None
                        if raw_status in ("error", "failed"):
                            err = state.get("error") if isinstance(state.get("error"), dict) else {}
                            raw_output = err.get("message") or raw_output or "Tool failed"
                        metadata = state.get("metadata")
                        tool_id = str(part.get("id") or "")
                        todo_entries = self._extract_todo_entries(name, args)
                        if todo_entries:
                            self._upsert_plan(todo_entries, state=target)
                            continue
                        update: dict[str, Any] = {
                            "toolCallId": tool_id,
                            "name": name,
                            "title": self._tool_title(name, args),
                            "kind": "question" if name == "question" else "other",
                            "status": status,
                            "args": args,
                            "content": content,
                            "locations": [],
                            "rawOutput": raw_output,
                        }
                        if isinstance(metadata, dict):
                            update["metadata"] = metadata
                        self._upsert_tool_call(update, state=target)
                        for p in self._extract_tool_file_paths(name, args):
                            files_bucket.add(p)
            elif mtype == "compaction":
                status = str(msg.get("status") or "completed")
                state_str = {"running": "in_progress", "completed": "completed", "failed": "failed"}.get(status, status)
                err = msg.get("error") if isinstance(msg.get("error"), dict) else {}
                message = msg.get("summary") or msg.get("text") or err.get("message") or ""
                target.timeline.append(
                    {
                        "type": "compaction",
                        "status": status,
                        "state": state_str,
                        "message": _truncate_str(str(message), MAX_FIELD_CHARS),
                    }
                )
            elif mtype == "shell":
                # Shell history message -> a completed tool card.
                status_raw = str(msg.get("status") or "exited")
                output = msg.get("output") if isinstance(msg.get("output"), dict) else {}
                text = str(output.get("output") or "") if output else ""
                self._upsert_tool_call(
                    {
                        "toolCallId": str(msg.get("shellID") or msg_id or uuid.uuid4()),
                        "name": "shell",
                        "title": self._tool_title("shell", {"command": msg.get("command")}),
                        "kind": "other",
                        "status": "completed" if status_raw == "exited" else "failed",
                        "args": {"command": msg.get("command")},
                        "content": [],
                        "locations": [],
                        "rawOutput": text or None,
                    },
                    state=target,
                )
            elif mtype == "idle":
                # Turn-end record; no timeline item.
                continue

        return list(target.timeline)

    def _register_diff_files(self, sid: str, diffs: list[Any]) -> None:
        bucket = self._session_files.setdefault(sid, set())
        for item in diffs:
            if isinstance(item, dict) and item.get("file"):
                bucket.add(str(item["file"]))

    async def _fetch_older_page(self, st: SessionState, sid: str) -> list[dict[str, Any]]:
        cursor = st.older_cursor
        if not cursor:
            return []
        body = await self._api(
            "GET",
            f"/api/session/{sid}/message",
            params={"cursor": cursor, "limit": str(HISTORY_FETCH_LIMIT)},
            timeout=60.0,
        )
        messages = body.get("data") if isinstance(body, dict) else []
        cursor_obj = body.get("cursor") if isinstance(body, dict) else {}
        page_len = len(messages) if isinstance(messages, list) else 0
        st.older_cursor = (
            str(cursor_obj["next"])
            if isinstance(cursor_obj, dict) and cursor_obj.get("next") and page_len >= HISTORY_FETCH_LIMIT
            else None
        )
        ordered = self._messages_asc(messages if isinstance(messages, list) else [])
        fresh = [
            m for m in ordered
            if not (m.get("id") and str(m.get("id")) in st.loaded_message_ids)
        ]
        new_items = self._build_timeline_from_messages(sid, st, fresh, clear=False)
        if new_items:
            st.timeline = new_items + st.timeline
            st.tool_call_index = {
                item["toolCallId"]: item
                for item in st.timeline
                if item.get("type") == "tool_call" and item.get("toolCallId")
            }
        return new_items

    async def _older_history_cursor_page(self, st: SessionState, sid: str) -> dict[str, Any]:
        try:
            new_items = await self._fetch_older_page(st, sid)
        except Exception as exc:
            logger.warning("Loading older history failed for %s: %s", sid, exc)
            return {"items": [], "timelineOffset": 0, "timelineTotal": len(st.timeline)}
        return {
            "items": new_items,
            "timelineOffset": 1 if st.older_cursor else 0,
            "timelineTotal": len(st.timeline),
        }

    def get_older_history(
        self,
        before_offset: int,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> _HistoryPage:
        target_sid = session_id if user_id is not None else (session_id or self.active_session_id)
        if target_sid:
            self.require_session_access(target_sid, user_id=user_id, is_admin=is_admin)
            st = self._state_for(target_sid)
        elif user_id is not None:
            return _HistoryPage({"items": [], "timelineOffset": 0, "timelineTotal": 0})
        else:
            st = self._active_state()
        cursor_active = bool(st.older_cursor)
        local_end = max(0, int(before_offset or 0) - (1 if cursor_active else 0))
        if local_end > 0:
            items, new_start = self._window_timeline(
                end_index=local_end,
                max_items=HISTORY_PAGE_MAX_ITEMS,
                max_bytes=HISTORY_PAGE_MAX_BYTES,
                state=st,
            )
            return _HistoryPage(
                {
                    "items": items,
                    "timelineOffset": new_start + (1 if cursor_active else 0),
                    "timelineTotal": len(st.timeline),
                }
            )
        if cursor_active and target_sid:
            # Legacy sync callers (no await) get the local fallback; awaited callers
            # fetch the older page using the opaque cursor.
            return _HistoryPage(
                {"items": [], "timelineOffset": 0, "timelineTotal": len(st.timeline)},
                fetch=lambda: self._older_history_cursor_page(st, target_sid),
            )
        items, new_offset = self._window_timeline(
            end_index=int(before_offset or 0),
            max_items=HISTORY_PAGE_MAX_ITEMS,
            max_bytes=HISTORY_PAGE_MAX_BYTES,
            state=st,
        )
        return _HistoryPage(
            {
                "items": items,
                "timelineOffset": new_offset,
                "timelineTotal": len(st.timeline),
            }
        )

    # ------------------------------------------------------------------
    # Session diff / revert helpers
    # ------------------------------------------------------------------

    async def get_session_diff(
        self,
        session_id: str | None = None,
        message_id: str | None = None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> list[dict[str, Any]]:
        target_sid = session_id if user_id is not None else (session_id or self.active_session_id)
        if not target_sid:
            return []
        self.require_session_access(target_sid, user_id=user_id, is_admin=is_admin)
        await self.ensure_connected()
        params: dict[str, Any] = {}
        clean_mid = (message_id or "").strip()
        if clean_mid:
            mapped = self._assistant_user_map.get(target_sid, {}).get(clean_mid, clean_mid)
            params["from"] = mapped
        body = await self._api("GET", f"/api/session/{target_sid}/diff", params=params or None, timeout=30.0)
        data = body.get("data") if isinstance(body, dict) else body
        diffs = [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []
        self._register_diff_files(target_sid, diffs)
        return diffs

    # Alias matching the WS command name.
    session_diff = get_session_diff

    async def stage_revert(
        self,
        session_id: str,
        message_id: str,
        *,
        files: bool = True,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> Any:
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        mapped = self._assistant_user_map.get(session_id, {}).get(message_id, message_id)
        body = await self._api(
            "POST",
            f"/api/session/{session_id}/revert/stage",
            json_body={"messageID": mapped, "files": bool(files)},
        )
        return body.get("data") if isinstance(body, dict) else body

    async def commit_revert(
        self, session_id: str, *, user_id: str | None = None, is_admin: bool = True
    ) -> None:
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        await self._api("POST", f"/api/session/{session_id}/revert/commit")

    async def clear_revert(
        self, session_id: str, *, user_id: str | None = None, is_admin: bool = True
    ) -> None:
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        await self._api("DELETE", f"/api/session/{session_id}/revert")

    # ------------------------------------------------------------------
    # Fork
    # ------------------------------------------------------------------

    async def fork_session(
        self,
        session_id: str | None = None,
        *,
        message_id: str | None = None,
        title: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        await self.ensure_connected()
        target_sid = session_id if user_id is not None else (session_id or self.active_session_id)
        if not target_sid:
            raise ValueError("No conversation selected to fork")
        self.require_session_access(target_sid, user_id=user_id, is_admin=is_admin)
        body: dict[str, Any] = {}
        clean_mid = (message_id or "").strip()
        if clean_mid:
            body["before"] = clean_mid
        try:
            resp = await self._api("POST", f"/api/session/{target_sid}/fork", json_body=body, timeout=20.0)
        except Exception as exc:
            raise RuntimeError(f"Could not fork conversation: {exc}") from exc
        info = resp.get("data") if isinstance(resp, dict) else resp
        if not isinstance(info, dict):
            raise RuntimeError("OpenCode fork did not return a session")
        fork_sid = str(info.get("id") or "").strip()
        if not fork_sid:
            raise RuntimeError("OpenCode fork did not return a session id")
        parent_info = self._session_info_cache.get(target_sid) or {}
        parent_title = str(
            parent_info.get("title")
            or (self._session_title(target_sid))
            or self.session_title
            or "Conversation"
        ).strip()
        fork_title = (title or "").strip() or (
            parent_title if parent_title.endswith("(fork)") else f"{parent_title[:56]} (fork)"
        )
        owner_uid = self.session_owner(target_sid) or (user_id.strip() if user_id is not None else "")
        meta = dict(info.get("metadata") or {}) if isinstance(info.get("metadata"), dict) else {}
        meta.pop("btwHidden", None)
        if owner_uid:
            meta["ownerUserId"] = owner_uid
        await self._api(
            "PATCH",
            f"/api/session/{fork_sid}",
            json_body={"title": fork_title, "metadata": meta},
        )
        info = dict(info)
        info["title"] = fork_title
        info["metadata"] = meta
        self._cache_session_info(info)
        snap = await self.load_session(
            fork_sid, title=fork_title, user_id=user_id, is_admin=is_admin
        )
        raw_sessions = await self._fetch_root_sessions()
        await self._broadcast_sessions_list(raw_sessions, target_user_id=user_id)
        sessions = self._enrich_sessions(raw_sessions, user_id=user_id, is_admin=is_admin)
        return {"sessionId": fork_sid, "snapshot": snap, "sessions": sessions}

    def _session_title(self, session_id: str | None) -> str:
        if not session_id:
            return ""
        st = self._session_states.get(session_id)
        if st and st.title:
            return st.title
        info = self._session_info_cache.get(session_id) or {}
        return str(info.get("title") or "")

    # ------------------------------------------------------------------
    # Mode / config switching
    # ------------------------------------------------------------------

    @staticmethod
    def _permissions_from_info(info: Any) -> list[dict[str, Any]]:
        perms = info.get("permissions") if isinstance(info, dict) else None
        return copy.deepcopy(perms) if isinstance(perms, list) else []

    def _chat_rules(self, permissions: list[dict[str, Any]]) -> dict[str, Any]:
        rules = {"edits": None, "shell": None}
        if not isinstance(permissions, list):
            return rules
        for rule in permissions:
            if not isinstance(rule, dict) or rule.get("resource") != "*":
                continue
            action = rule.get("action")
            effect = rule.get("effect")
            if action not in ("edit", "shell") or effect not in ("allow", "ask", "deny"):
                continue
            rules["edits" if action == "edit" else "shell"] = effect
        return rules

    async def set_session_permissions(
        self,
        session_id: str,
        edits: str | None,
        shell: str | None,
    ) -> dict[str, Any]:
        for value in (edits, shell):
            if value not in (None, "allow", "ask", "deny"):
                raise ValueError("Permission effect must be allow, ask, deny, or null")
        sid = (session_id or "").strip()
        if not _SESSION_ID_RE.match(sid):
            raise ValueError("Invalid session ID")
        await self.ensure_connected()
        info = await self._get_data(f"/api/session/{sid}")
        current = info.get("permissions") if isinstance(info, dict) else None
        rules = [
            rule
            for rule in (current if isinstance(current, list) else [])
            if not (
                isinstance(rule, dict)
                and rule.get("resource") == "*"
                and rule.get("action") in ("edit", "shell")
            )
        ]
        if edits is not None:
            rules.append({"action": "edit", "resource": "*", "effect": edits})
        if shell is not None:
            rules.append({"action": "shell", "resource": "*", "effect": shell})
        await self._api("PATCH", f"/api/session/{sid}", json_body={"permissions": rules})
        st = self._session_states.get(sid)
        if st is not None:
            st.permissions = copy.deepcopy(rules)
        cached = self._session_info_cache.get(sid)
        if isinstance(cached, dict):
            cached["permissions"] = copy.deepcopy(rules)
        return self._chat_rules(rules)

    async def set_mode(
        self,
        mode_id: str,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        await self.ensure_connected()
        target_sid = session_id if user_id is not None else (session_id or self.active_session_id)
        if not target_sid:
            raise RuntimeError("No active session")
        self.require_session_access(target_sid, user_id=user_id, is_admin=is_admin)
        st = self._ensure_state(target_sid)
        agent_id = (mode_id or "").strip()
        if agent_id == "turbo":
            # Turbo is an ACP concept; map it to the full-auto agent when configured.
            if not self.allow_turbo:
                raise RuntimeError(
                    "Auto mode is disabled. Enable allow_full_auto in the Home Assistant app configuration."
                )
            agent_ids = {a["id"] for a in self._visible_agents()}
            agent_id = "ha-full-auto" if "ha-full-auto" in agent_ids else self._default_agent_id()
        if not agent_id:
            raise ValueError("Missing agent")
        if user_id is not None and not is_admin and not self.check_model_allowed(user_id, is_admin, agent_id):
            raise PermissionError("This agent is not allowed for your account")
        await self._api("POST", f"/api/session/{target_sid}/agent", json_body={"agent": agent_id})
        st.current_agent = agent_id
        if target_sid == self.active_session_id:
            self.modes = self._modes_dict(st, user_id=None, is_admin=True)
        await self._emit_session_config(target_sid, "mode_update")
        return {"agent": agent_id}

    async def set_config_option(
        self,
        config_id: str,
        value: str,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        await self.ensure_connected()
        target_sid = session_id if user_id is not None else (session_id or self.active_session_id)
        if not target_sid:
            raise RuntimeError("No active session")
        self.require_session_access(target_sid, user_id=user_id, is_admin=is_admin)
        cfg = (config_id or "").strip().lower()
        if cfg == "mode":
            return await self.set_mode(
                value, session_id=target_sid, user_id=user_id, is_admin=is_admin
            )
        if cfg not in ("model", "thought_level"):
            raise ValueError(f"Unsupported config option: {config_id}")

        st = self._ensure_state(target_sid)
        current = self._normalize_model_ref(st.model) if st.model else None
        if current is None:
            current = self._default_model_ref()

        if cfg == "model":
            ref = self._model_ref_from_value(value, fallback=current)
            if not ref.get("providerID") or not ref.get("id"):
                raise ValueError("Invalid model choice")
            if user_id is not None and not self.check_model_allowed(user_id, is_admin, ref):
                raise PermissionError("This model or effort is not allowed for your account")
            if user_id is not None and not is_admin and not ref.get("variant"):
                allowed_variant = self._allowed_variant_for_base(
                    user_id, is_admin, ref["providerID"], ref["id"]
                )
                if allowed_variant:
                    ref["variant"] = allowed_variant
            await self._apply_model_ref(target_sid, ref)
        else:
            if current is None:
                raise RuntimeError("No model selected for this session")
            ref = dict(current)
            ref["variant"] = str(value or "").strip()
            if user_id is not None and not self.check_model_allowed(user_id, is_admin, ref):
                raise PermissionError("This model or effort is not allowed for your account")
            await self._apply_model_ref(target_sid, ref)
        await self._emit_session_config(target_sid, "config_update")
        return {}

    # ------------------------------------------------------------------
    # Prompts, queue and cancel
    # ------------------------------------------------------------------

    async def send_prompt(
        self,
        text: str,
        images: list[dict[str, str]] | None = None,
        *,
        attachments: list[dict[str, Any]] | None = None,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        await self.ensure_connected()
        if user_id is not None:
            if session_id:
                self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
                sid = session_id
            else:
                created = await self.new_session(user_id=user_id, is_admin=is_admin)
                sid = str(created.get("sessionId") or "")
        else:
            if session_id:
                sid = session_id
            else:
                if not self.active_session_id:
                    await self.new_session()
                sid = self.active_session_id or ""
        if not sid:
            raise RuntimeError("No active session")
        clean_attachments = _normalize_prompt_attachments(images=images, attachments=attachments)
        if not text and not clean_attachments:
            return {"queued": False, "sessionId": sid}

        st = self._ensure_state(sid)
        st.last_accessed = time.time()
        await self._enforce_model_for_user(sid, user_id=user_id, is_admin=is_admin)
        self._mark_asks_answered(st)
        self._unread_sessions.discard(sid)
        self._awaiting_input_sessions.discard(sid)

        files: list[dict[str, Any]] = []
        for att in clean_attachments:
            file_obj = _attachment_to_oc_file(att)
            if file_obj is not None:
                files.append(file_obj)
        body: dict[str, Any] = {"text": text}
        if files:
            body["files"] = files
        running = sid in self._running_sessions
        delivery = "queue" if running else "steer"
        if running:
            body["delivery"] = "queue"

        resp = await self._api("POST", f"/api/session/{sid}/prompt", json_body=body, timeout=60.0)
        data = resp.get("data") if isinstance(resp, dict) else resp
        if not isinstance(data, dict):
            data = {}
        inbox_id = str(data.get("id") or "")
        item_delivery = str(data.get("delivery") or delivery)
        payload = data.get("payload") if isinstance(data.get("payload"), dict) else {"text": text}
        item = {"type": "user", "payload": payload, "delivery": item_delivery}
        timestamp = _utc_now_iso()
        if isinstance(data.get("time"), dict) and data["time"].get("created"):
            timestamp = _ms_to_iso(data["time"]["created"])
        if inbox_id:
            await self._handle_inbox_enqueued(
                sid, inbox_id, item, item_delivery, timestamp
            )
        queued = item_delivery == "queue" or running
        if queued:
            serialized = self._serialize_queue(st)
            return {
                "queued": True,
                "id": inbox_id,
                "queuedPrompts": serialized,
                "sessionId": sid,
            }
        return {"queued": False, "sessionId": sid}

    async def remove_queued_prompt(
        self,
        item_id: str | None = None,
        session_id: str | None = None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> list[dict[str, Any]]:
        target_sid = session_id if user_id is not None else (session_id or self.active_session_id)
        if not target_sid:
            return []
        self.require_session_access(target_sid, user_id=user_id, is_admin=is_admin)
        st = self._session_states.get(target_sid)
        if st is None:
            return []
        if item_id:
            status, _body = await self._request_raw(
                "DELETE", f"/api/session/{target_sid}/inbox/{item_id}"
            )
            if status >= 400 and status != 404:
                raise RuntimeError(f"Could not remove queued message (HTTP {status})")
            st.queued_prompts = [q for q in st.queued_prompts if q.get("id") != item_id]
        else:
            ids = [str(q.get("id") or "") for q in st.queued_prompts if q.get("id")]
            for qid in ids:
                status, _body = await self._request_raw(
                    "DELETE", f"/api/session/{target_sid}/inbox/{qid}"
                )
                if status >= 400 and status != 404:
                    raise RuntimeError(f"Could not remove queued message (HTTP {status})")
            st.queued_prompts.clear()
        serialized = self._serialize_queue(st)
        await self._emit_session_event(
            target_sid,
            {"type": "queue_update", "sessionId": target_sid, "queuedPrompts": serialized},
        )
        return serialized

    async def cancel_turn(
        self,
        session_id: str | None = None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> None:
        target_sid = session_id if user_id is not None else (session_id or self.active_session_id)
        if not target_sid or not self.connected:
            return
        self.require_session_access(target_sid, user_id=user_id, is_admin=is_admin)
        for req_id, perm in list(self._pending_permissions.items()):
            if perm.session_id == target_sid or (not perm.session_id and user_id is None):
                try:
                    await self.respond_permission(
                        req_id,
                        "reject",
                        cancelled=True,
                        user_id=user_id if perm.session_id else None,
                        is_admin=is_admin,
                    )
                except Exception:
                    pass
        try:
            await self._api("POST", f"/api/session/{target_sid}/interrupt", timeout=20.0)
        except Exception:
            logger.exception("Failed to interrupt session %s", target_sid)

    # ------------------------------------------------------------------
    # Permissions and forms
    # ------------------------------------------------------------------

    def _mark_asks_answered(self, st: SessionState) -> None:
        for item in st.timeline:
            if (
                item.get("type") == "tool_call"
                and "ask_question" in str(item.get("name") or "").lower()
                and item.get("toolCallId")
            ):
                st.answered_ask_ids.add(str(item["toolCallId"]))

    def _permission_from_request(self, data: dict[str, Any]) -> PendingPermission:
        action = str(data.get("action") or "tool")
        resources = data.get("resources") if isinstance(data.get("resources"), list) else []
        res_text = ", ".join(str(r) for r in resources[:3])
        source = data.get("source") if isinstance(data.get("source"), dict) else {}
        tool_call_id = str(source.get("id") or data.get("id") or "")
        title = f"{action}: {res_text}" if res_text else action
        if data.get("message"):
            title = f"{title} — {data['message']}"
        args = {"action": action, "resources": resources}
        if data.get("message"):
            args["message"] = data["message"]
        tool_call = {
            "toolCallId": tool_call_id,
            "name": action,
            "title": _truncate_str(title, 500),
            "args": args,
            "rawInput": args,
        }
        options = [
            {"optionId": "once", "name": "Allow once", "kind": "allow_once"},
            {"optionId": "always", "name": "Always allow", "kind": "allow_always"},
            {"optionId": "reject", "name": "Reject", "kind": "reject_once"},
        ]
        return PendingPermission(
            request_id=str(data.get("id") or ""),
            rpc_id=None,
            session_id=str(data.get("sessionID") or ""),
            params={"toolCall": tool_call, "options": options},
        )

    async def respond_permission(
        self,
        request_id: str,
        option_id: str | None = None,
        cancelled: bool = False,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
        message: str | None = None,
    ) -> bool:
        perm = self._pending_permissions.get(request_id)
        if not perm:
            return False
        if perm.session_id:
            self.require_session_access(perm.session_id, user_id=user_id, is_admin=is_admin)
        decision = self._permission_decision(option_id, cancelled)
        payload: dict[str, Any] = {"decision": decision}
        if message:
            payload["message"] = message
        status, body = await self._request_raw(
            "POST",
            f"/api/session/{perm.session_id}/permission/{request_id}/reply",
            json_body=payload,
        )
        if status in (404, 409):
            self._pending_permissions.pop(request_id, None)
            return False
        if status >= 400:
            msg = body.get("message") if isinstance(body, dict) else str(body or "")
            raise RuntimeError(msg or f"Permission reply failed (HTTP {status})")
        self._pending_permissions.pop(request_id, None)
        await self._emit_session_event(
            perm.session_id or self.active_session_id,
            {
                "type": "permission_resolved",
                "requestId": request_id,
                "optionId": decision,
                "cancelled": bool(cancelled),
            },
        )
        await self._broadcast_session_statuses()
        return True

    @staticmethod
    def _permission_decision(option_id: str | None, cancelled: bool) -> str:
        if cancelled or not option_id:
            return "reject"
        val = str(option_id).strip().lower()
        if val in ("always", "allow_always", "always_allow"):
            return "always"
        if val in ("reject", "reject_once", "deny", "deny_once", "deny_always"):
            return "reject"
        return "once"

    def _question_from_field(self, field: dict[str, Any]) -> dict[str, Any]:
        options: list[str] = []
        for opt in field.get("options") or []:
            if isinstance(opt, dict):
                label = opt.get("label") or opt.get("value")
            else:
                label = opt
            if label is not None:
                options.append(str(label))
        out: dict[str, Any] = {
            "question": str(field.get("description") or field.get("title") or field.get("key") or ""),
            "header": str(field.get("title") or ""),
            "options": options,
        }
        key = str(field.get("key") or "").strip()
        if key:
            out["key"] = key
        if str(field.get("type") or "") == "multiselect":
            out["is_multi_select"] = True
        return out

    def _upsert_ask_form(self, sid: str, st: SessionState, form: dict[str, Any]) -> dict[str, Any]:
        fid = str(form.get("id") or "")
        meta = form.get("metadata") if isinstance(form.get("metadata"), dict) else {}
        tool = meta.get("tool") if isinstance(meta.get("tool"), dict) else {}
        tool_id = str(tool.get("id") or fid)
        fields = form.get("fields") if isinstance(form.get("fields"), list) else []
        questions = [self._question_from_field(f) for f in fields if isinstance(f, dict)]
        title = str(form.get("title") or "Questions")
        update = {
            "toolCallId": tool_id,
            "name": "ask_question",
            "title": title,
            "kind": "question",
            "status": "in_progress",
            "args": {"questions": questions, "formId": fid},
            "content": [],
            "locations": [],
            "rawOutput": None,
        }
        item = self._upsert_tool_call(update, state=st)
        item["formId"] = fid
        st.answered_ask_ids.discard(tool_id)
        return item

    @staticmethod
    def _normalize_form_answer(form: dict[str, Any], answer: Any) -> dict[str, Any]:
        raw_fields = form.get("fields")
        fields = [f for f in raw_fields if isinstance(f, dict)] if isinstance(raw_fields, list) else []
        field_by_key = {
            str(f["key"]): f for f in fields if f.get("key") is not None and str(f["key"]) != ""
        }

        def _map_option(field: dict[str, Any] | None, val: Any) -> Any:
            if not field:
                return val
            opts = field.get("options")
            if not isinstance(opts, list) or not opts:
                return val
            dict_opts = [opt for opt in opts if isinstance(opt, dict) and "value" in opt]
            if not dict_opts:
                return val

            def _map_one(item: Any) -> Any:
                for opt in dict_opts:
                    opt_val = opt["value"]
                    if type(opt_val) is type(item) and opt_val == item:
                        return item
                item_str = str(item)
                for opt in dict_opts:
                    lbl = opt.get("label")
                    if lbl is not None and str(lbl) == item_str:
                        return opt["value"]
                return item

            if isinstance(val, list):
                return [_map_one(item) for item in val]
            return _map_one(val)

        if not isinstance(answer, dict):
            key = str(fields[0].get("key") or "q0") if fields else "q0"
            field = field_by_key.get(key) or (fields[0] if fields else None)
            return {key: _map_option(field, answer)}

        raw_answer = {str(k): v for k, v in answer.items()}
        if not fields:
            return raw_answer

        normalized: dict[str, Any] = {}
        for k, v in raw_answer.items():
            target_key = k
            if k not in field_by_key and k.startswith("q") and k[1:].isdigit():
                idx = int(k[1:])
                if 0 <= idx < len(fields):
                    fkey = str(fields[idx].get("key") or "")
                    if fkey and fkey not in raw_answer:
                        target_key = fkey
            normalized[target_key] = _map_option(field_by_key.get(target_key), v)
        return normalized

    async def respond_form(
        self,
        form_id: str,
        answer: Any,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> bool:
        entry = self._pending_forms.get(form_id)
        if entry is None:
            return False
        sid = str(entry.get("session_id") or session_id or "")
        if not sid:
            return False
        if user_id is not None:
            self.require_session_access(sid, user_id=user_id, is_admin=is_admin)
        form = entry.get("form") if isinstance(entry.get("form"), dict) else {}
        answer_obj = self._normalize_form_answer(form, answer)
        status, body = await self._request_raw(
            "POST",
            f"/api/session/{sid}/form/{form_id}/reply",
            json_body={"answer": answer_obj},
        )
        if status in (404, 409):
            self._pending_forms.pop(form_id, None)
            return False
        if status >= 400:
            msg = body.get("message") if isinstance(body, dict) else str(body or "")
            raise RuntimeError(msg or f"Form reply failed (HTTP {status})")
        self._finish_pending_form(form_id)
        st = self._ensure_state(sid)
        item = st.tool_call_index.get(str(entry.get("tool_call_id") or ""))
        if item is not None:
            item["status"] = "completed"
            item["rawOutput"] = json.dumps(answer_obj, ensure_ascii=False)
            await self._emit_session_event(sid, {"type": "tool_call", "toolCall": copy.deepcopy(item)})
        await self._broadcast_session_statuses()
        return True

    def _finish_pending_form(self, form_id: str, *, failed: bool = False) -> None:
        entry = self._pending_forms.pop(form_id, None)
        if not entry:
            return
        sid = str(entry.get("session_id") or "")
        st = self._session_states.get(sid)
        item = st.tool_call_index.get(str(entry.get("tool_call_id") or "")) if st else None
        if item is not None:
            item["status"] = "failed" if failed else "completed"
        if sid and not any(str(f.get("session_id")) == sid for f in self._pending_forms.values()):
            self._awaiting_input_sessions.discard(sid)

    def _apply_pending_permissions(
        self, sid: str, requests: list[Any], *, emit: bool
    ) -> list[PendingPermission]:
        server_map: dict[str, PendingPermission] = {}
        for raw in requests:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            perm = self._permission_from_request(raw)
            if not perm.session_id:
                perm.session_id = sid
            server_map[perm.request_id] = perm

        existing_ids = [
            rid for rid, p in self._pending_permissions.items() if p.session_id == sid
        ]
        removed = [rid for rid in existing_ids if rid not in server_map]
        added: list[PendingPermission] = []
        for rid in existing_ids:
            if rid in server_map:
                # Refresh details in place.
                self._pending_permissions[rid] = server_map[rid]
        for rid, perm in server_map.items():
            if rid not in self._pending_permissions:
                self._pending_permissions[rid] = perm
                added.append(perm)
        for rid in removed:
            self._pending_permissions.pop(rid, None)
            if emit:
                # Async emit handled by caller helper if needed.
                pass
        return added

    def _apply_pending_forms(self, sid: str, forms: list[Any], *, emit: bool) -> list[dict[str, Any]]:
        server_ids: set[str] = set()
        st = self._ensure_state(sid)
        added: list[dict[str, Any]] = []
        for raw in forms:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            fid = str(raw["id"])
            server_ids.add(fid)
            prev = self._pending_forms.get(fid)
            if prev is not None:
                prev["form"] = raw
                continue
            meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
            tool = meta.get("tool") if isinstance(meta.get("tool"), dict) else {}
            tool_id = str(tool.get("id") or fid)
            entry = {"form_id": fid, "session_id": sid, "tool_call_id": tool_id, "form": raw}
            self._pending_forms[fid] = entry
            added.append(entry)
            self._awaiting_input_sessions.add(sid)
            item = self._upsert_ask_form(sid, st, raw)
            if emit:
                pass  # emitted asynchronously by callers that need it
        for fid, entry in list(self._pending_forms.items()):
            if entry.get("session_id") == sid and fid not in server_ids:
                self._pending_forms.pop(fid, None)
        if not any(str(f.get("session_id")) == sid for f in self._pending_forms.values()):
            self._awaiting_input_sessions.discard(sid)
        return added

    def _apply_inbox(self, sid: str, items: list[Any], *, emit: bool) -> bool:
        st = self._ensure_state(sid)
        new_queue: list[dict[str, Any]] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            if str(raw.get("type") or "user") != "user":
                continue
            qid = str(raw.get("id") or raw.get("inboxID") or "")
            if not qid:
                continue
            payload = raw.get("payload") if isinstance(raw.get("payload"), dict) else {}
            self._inbox_payloads[qid] = {
                "item": {"type": "user", "payload": payload, "delivery": raw.get("delivery") or "queue"},
                "timestamp": _utc_now_iso(),
            }
            new_queue.append(
                {
                    "id": qid,
                    "text": str(payload.get("text") or ""),
                    "images": [
                        _attachment_meta_from_file(f)
                        for f in (payload.get("files") or [])
                        if isinstance(f, dict) and _attachment_meta_from_file(f).get("kind") == "image"
                    ],
                    "attachments": [
                        _attachment_meta_from_file(f)
                        for f in (payload.get("files") or [])
                        if isinstance(f, dict)
                    ],
                }
            )
        changed = [q.get("id") for q in st.queued_prompts] != [q.get("id") for q in new_queue]
        st.queued_prompts = new_queue
        for q in new_queue:
            self._inbox_handled.setdefault(str(q["id"]), "queued")
        return changed

    @staticmethod
    def _serialize_queue(st: SessionState) -> list[dict[str, Any]]:
        return [
            {
                "id": q["id"],
                "text": q.get("text") or "",
                "imageCount": len(q.get("images") or []),
                "attachmentCount": len(q.get("attachments") or q.get("images") or []),
            }
            for q in st.queued_prompts
        ]

    # ------------------------------------------------------------------
    # Side questions (/btw) via POST /generate
    # ------------------------------------------------------------------

    def _find_btw(self, btw_id: str) -> BtwItem | None:
        target = (btw_id or "").strip()
        if not target:
            return None
        for items in self._btw_history.values():
            for item in items:
                if item.btw_id == target:
                    return item
        return None

    async def start_btw(
        self,
        question: str,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        clean_q = (question or "").strip()
        if not clean_q:
            raise ValueError("Please include a question after /btw (e.g. /btw where is X defined?)")
        await self.ensure_connected()
        if user_id is not None:
            if session_id:
                self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
                parent_sid = session_id
            else:
                created = await self.new_session(user_id=user_id, is_admin=is_admin)
                parent_sid = str(created.get("sessionId") or "")
        else:
            if session_id:
                parent_sid = session_id
            else:
                if not self.active_session_id:
                    await self.new_session()
                parent_sid = self.active_session_id or ""
        if not parent_sid:
            raise RuntimeError("No active session")
        existing_items = self._btw_history.setdefault(parent_sid, [])
        if any(b.status == "running" for b in existing_items):
            raise RuntimeError("A /btw side question is already running. Stop it or wait for it to finish.")

        item = BtwItem(
            btw_id=str(uuid.uuid4()),
            parent_session_id=parent_sid,
            fork_session_id="",
            question=clean_q,
        )
        existing_items.append(item)
        while len(existing_items) > MAX_BTW_PER_SESSION:
            existing_items.pop(0)

        async def _run_btw() -> None:
            try:
                resp = await self._api(
                    "POST",
                    f"/api/session/{parent_sid}/generate",
                    json_body={"prompt": _BTW_PROMPT_PREFIX + clean_q},
                    timeout=None,
                )
                data = resp.get("data") if isinstance(resp, dict) else resp
                text = str((data or {}).get("text") or "") if isinstance(data, dict) else ""
                if item.status == "running":
                    item.answer = _truncate_str(text, MAX_TEXT_ITEM_CHARS)
                    item.status = "done"
                    if item.answer:
                        await self._emit_session_event(
                            parent_sid,
                            {
                                "type": "btw_chunk",
                                "btwId": item.btw_id,
                                "parentSessionId": parent_sid,
                                "text": item.answer,
                            },
                        )
            except asyncio.CancelledError:
                if item.status == "running":
                    item.status = "cancelled"
            except Exception as exc:
                logger.warning("/btw %s failed: %s", item.btw_id[:8], exc)
                if item.status == "running":
                    item.status = "error"
                    item.error = str(exc)
            finally:
                self._btw_tasks.pop(item.btw_id, None)
                await self._emit_session_event(
                    parent_sid,
                    {
                        "type": "btw_end",
                        "parentSessionId": parent_sid,
                        "item": item.to_dict(),
                    },
                )

        task = asyncio.create_task(_run_btw(), name=f"oc-btw-{item.btw_id[:8]}")
        self._btw_tasks[item.btw_id] = task
        await self._emit_session_event(
            parent_sid,
            {"type": "btw_start", "parentSessionId": parent_sid, "item": item.to_dict()},
        )
        return item.to_dict()

    async def cancel_btw(
        self,
        btw_id: str | None = None,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> bool:
        target: BtwItem | None = None
        if btw_id:
            target = self._find_btw(btw_id)
            if target is not None:
                self.require_session_access(
                    target.parent_session_id, user_id=user_id, is_admin=is_admin
                )
        else:
            lookup_sid = session_id if user_id is not None else (session_id or self.active_session_id)
            if lookup_sid:
                self.require_session_access(lookup_sid, user_id=user_id, is_admin=is_admin)
                for b in reversed(self._btw_history.get(lookup_sid, [])):
                    if b.status == "running":
                        target = b
                        break
        if target is None or target.status != "running":
            return False
        target.status = "cancelled"
        task = self._btw_tasks.get(target.btw_id)
        if task and not task.done():
            task.cancel()
        else:
            await self._emit_session_event(
                target.parent_session_id,
                {
                    "type": "btw_end",
                    "parentSessionId": target.parent_session_id,
                    "item": target.to_dict(),
                },
            )
        return True

    async def promote_btw(
        self,
        btw_id: str,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        item = self._find_btw(btw_id)
        if item is None:
            raise ValueError("Side question not found")
        self.require_session_access(item.parent_session_id, user_id=user_id, is_admin=is_admin)
        if item.status == "running":
            raise RuntimeError("Wait for /btw to finish (or stop it) before continuing as a chat.")
        await self.ensure_connected()
        resp = await self._api(
            "POST", f"/api/session/{item.parent_session_id}/fork", json_body={}, timeout=20.0
        )
        info = resp.get("data") if isinstance(resp, dict) else resp
        if not isinstance(info, dict) or not info.get("id"):
            raise RuntimeError("Could not fork conversation")
        fork_sid = str(info["id"])
        title = item.question.splitlines()[0].strip()[:64] or "Side Question"
        owner_uid = self.session_owner(item.parent_session_id) or (
            user_id.strip() if user_id is not None else ""
        )
        meta = dict(info.get("metadata") or {}) if isinstance(info.get("metadata"), dict) else {}
        if owner_uid:
            meta["ownerUserId"] = owner_uid
        await self._api(
            "PATCH",
            f"/api/session/{fork_sid}",
            json_body={"title": title, "metadata": meta},
        )
        info = dict(info)
        info["title"] = title
        info["metadata"] = meta
        self._cache_session_info(info)
        item.promoted = True
        item.fork_session_id = fork_sid
        snap = await self.load_session(fork_sid, title=title, user_id=user_id, is_admin=is_admin)
        await self.send_prompt(item.question, session_id=fork_sid, user_id=user_id, is_admin=is_admin)
        snap = self.snapshot(session_id=fork_sid, user_id=user_id, is_admin=is_admin)
        raw_sessions = await self._fetch_root_sessions()
        await self._broadcast_sessions_list(raw_sessions, target_user_id=user_id)
        sessions = self._enrich_sessions(raw_sessions, user_id=user_id, is_admin=is_admin)
        return {"sessionId": fork_sid, "snapshot": snap, "sessions": sessions}

    # ------------------------------------------------------------------
    # Session files (replaces ACP artifacts/brain files)
    # ------------------------------------------------------------------

    def _session_root(self, session_id: str) -> Path:
        info = self._session_info_cache.get(session_id) or {}
        loc = info.get("location") if isinstance(info.get("location"), dict) else {}
        root = loc.get("directory") or self.cwd
        return Path(str(root))

    def _safe_session_file(self, session_id: str, name: str) -> tuple[Path, str]:
        clean = (name or "").strip()
        if not clean or "\x00" in clean or "\\" in clean:
            raise ValueError("Invalid artifact filename")
        raw_path = Path(clean)
        if any(part == ".." for part in raw_path.parts):
            raise ValueError("Invalid artifact path")
        root = self._session_root(session_id)
        try:
            root_resolved = root.resolve()
        except OSError as exc:
            raise FileNotFoundError("Session workspace not found") from exc
        candidate = raw_path if raw_path.is_absolute() else root / raw_path
        try:
            resolved = candidate.resolve()
        except OSError as exc:
            raise FileNotFoundError(f"Artifact not found: {clean}") from exc
        if resolved != root_resolved and root_resolved not in resolved.parents:
            raise ValueError("Invalid artifact path")
        if candidate.is_symlink() or not resolved.is_file():
            raise FileNotFoundError(f"Artifact not found: {clean}")
        if any(part.startswith(".") for part in resolved.relative_to(root_resolved).parts):
            raise ValueError("Invalid artifact filename")
        rel = resolved.relative_to(root_resolved).as_posix()
        leaf = resolved.name
        if (
            not _ARTIFACT_NAME_RE.match(leaf)
            or leaf.endswith(".metadata.json")
            or ".resolved" in leaf
        ):
            raise ValueError("Invalid artifact filename")
        return resolved, rel

    def _known_session_files(self, session_id: str) -> list[tuple[Path, str]]:
        out: dict[str, tuple[Path, str]] = {}
        for raw in self._session_files.get(session_id, set()):
            try:
                path, rel = self._safe_session_file(session_id, raw)
            except (ValueError, FileNotFoundError, OSError):
                continue
            out[rel] = (path, rel)
        return list(out.values())

    def list_artifacts(
        self,
        session_id: str | None = None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        if user_id is not None:
            sid = (session_id or "").strip()
            if not sid:
                return {"sessionId": None, "artifacts": []}
            self.require_session_access(sid, user_id=user_id, is_admin=is_admin)
        else:
            sid = session_id.strip() if session_id is not None else (self.active_session_id or "").strip()
        if not sid:
            return {"sessionId": "", "artifacts": []}
        items: list[dict[str, Any]] = []
        for path, rel in self._known_session_files(sid):
            ext = path.suffix.lower()
            kind = _classify_artifact_ext(ext)
            if not kind:
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            items.append(
                {
                    "name": rel,
                    "displayName": path.name,
                    "scope": "artifact",
                    "kind": kind,
                    "size": st.st_size,
                    "downloadable": st.st_size <= MAX_ARTIFACT_DOWNLOAD_BYTES,
                    "mtime": st.st_mtime,
                    "updatedAt": "",
                    "summary": "",
                    "requestFeedback": False,
                    "userFacing": True,
                }
            )
        items.sort(key=lambda x: (-float(x.get("mtime") or 0), x["name"]))
        return {"sessionId": sid, "artifacts": items}

    def read_artifact(
        self,
        name: str,
        session_id: str | None = None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        if user_id is not None:
            sid = (session_id or "").strip()
            if not sid:
                raise RuntimeError("No active conversation selected")
            self.require_session_access(sid, user_id=user_id, is_admin=is_admin)
        else:
            sid = session_id.strip() if session_id is not None else (self.active_session_id or "").strip()
        if not sid:
            raise RuntimeError("No active conversation selected")
        path, rel = self._safe_session_file(sid, name)
        known = {r: p for p, r in self._known_session_files(sid)}
        if rel not in known:
            # Also accept an absolute path that resolves inside the workspace if known raw.
            known_paths = {str(p.resolve()): p for p, _ in self._known_session_files(sid)}
            if str(path.resolve()) not in known_paths:
                raise FileNotFoundError(f"Artifact not found: {name}")
        st = path.stat()
        ext = path.suffix.lower()
        kind = _classify_artifact_ext(ext)
        if not kind:
            raise ValueError(f"Unsupported artifact file type: {ext or '(none)'}")
        base_info: dict[str, Any] = {
            "sessionId": sid,
            "name": rel,
            "displayName": path.name,
            "scope": "artifact",
            "size": st.st_size,
            "downloadable": st.st_size <= MAX_ARTIFACT_DOWNLOAD_BYTES,
            "mtime": st.st_mtime,
            "updatedAt": "",
            "summary": "",
            "requestFeedback": False,
            "path": str(path),
        }
        if kind == "image":
            return {**base_info, "kind": "image", "mimeType": _ARTIFACT_IMAGE_TYPES[ext]}
        if kind in ("markdown", "text"):
            with path.open("rb") as f:
                raw = f.read(MAX_ARTIFACT_TEXT_BYTES + 1)
            truncated = len(raw) > MAX_ARTIFACT_TEXT_BYTES
            text = raw[:MAX_ARTIFACT_TEXT_BYTES].decode("utf-8", errors="replace")
            return {**base_info, "kind": kind, "content": text, "truncated": truncated}
        return {**base_info, "kind": "file"}

    def resolve_artifact_image(self, session_id: str, name: str) -> tuple[Path, str]:
        path, _rel = self._safe_session_file(session_id, name)
        ext = path.suffix.lower()
        mime = _ARTIFACT_IMAGE_TYPES.get(ext)
        if not mime:
            raise ValueError("Only raster image artifacts can be served inline")
        return path.resolve(), mime

    def resolve_artifact_download(self, session_id: str, name: str) -> tuple[Path, str, str]:
        path, _rel = self._safe_session_file(session_id, name)
        ext = path.suffix.lower()
        if not _classify_artifact_ext(ext):
            raise ValueError(f"Unsupported artifact file type: {ext or '(none)'}")
        st = path.stat()
        if st.st_size > MAX_ARTIFACT_DOWNLOAD_BYTES:
            raise ValueError("Artifact exceeds 50 MB download limit")
        return path.resolve(), path.name, "application/octet-stream"

    # ------------------------------------------------------------------
    # CLI-style info commands reimplemented over REST
    # ------------------------------------------------------------------

    async def run_cli_info(
        self,
        command_name: str,
        *,
        cli_prefix: list[str] | None = None,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        cmd_key = (command_name or "").strip().lower()
        allowed = {
            "usage", "mcp", "plugins", "changelog",
            "status", "skills", "commands", "stats", "debug",
            "models", "agents", "providers",
        }
        if cmd_key not in allowed:
            raise ValueError(f"Unsupported CLI info command: {command_name}")
        await self.ensure_connected()
        data: Any = None
        text = ""
        if cmd_key == "changelog":
            # OpenCode has no local changelog command; reduced to a pointer.
            text = "OpenCode changelog: https://opencode.ai/changelog"
            return {"command": cmd_key, "data": None, "text": text}
        if cmd_key == "status":
            info = self.agent_info or {}
            active_map = await self._safe_active()
            data = {
                "version": info.get("version"),
                "pid": info.get("pid"),
                "urls": info.get("urls"),
                "connected": self.connected,
                "workingDir": self.cwd,
                "activeSessionId": self.active_session_id,
                "runningSessionIds": sorted(set(active_map) | self._running_sessions),
            }
            lines = [
                f"OpenCode {data.get('version') or ''}",
                f"Connected: {'yes' if self.connected else 'no'}",
                f"Working directory: {self.cwd}",
                f"Active session: {self.active_session_id or '-'}",
                f"Running sessions: {len(data['runningSessionIds'])}",
            ]
            text = "\n".join(lines)
        elif cmd_key == "mcp":
            data = await self._get_list("/api/mcp")
            text = _format_info(data, "MCP servers")
        elif cmd_key == "plugins":
            data = await self._get_list("/api/plugin")
            text = _format_info(data, "Plugins")
        elif cmd_key == "skills":
            data = await self._get_list("/api/skill")
            text = _format_info(data, "Skills")
        elif cmd_key == "commands":
            data = await self._get_list("/api/command")
            text = _format_info(data, "Commands")
        elif cmd_key == "models":
            data = await self._get_list("/api/model")
            text = _format_info(data, "Models")
        elif cmd_key == "agents":
            data = await self._get_list("/api/agent")
            text = _format_info(data, "Agents")
        elif cmd_key == "providers":
            data = await self._get_list("/api/provider")
            text = _format_info(data, "Providers")
        elif cmd_key == "debug":
            info = self.agent_info or {}
            try:
                locations = await self._get_list("/api/debug/location")
            except Exception:
                locations = []
            data = {
                "version": info.get("version"),
                "pid": info.get("pid"),
                "paths": info.get("paths"),
                "locations": locations,
                "workingDir": self.cwd,
                "sessionsCached": len(self._session_states),
                "subscribers": len(self._subscribers),
            }
            text = json.dumps(data, indent=2, ensure_ascii=False, default=str)
        elif cmd_key == "stats":
            stats = await self._experimental_session_stats()
            data = stats
            text = json.dumps(stats, indent=2, ensure_ascii=False, default=str) if stats is not None else "No statistics available."
        elif cmd_key == "usage":
            target_sid = session_id if user_id is not None else (session_id or self.active_session_id)
            if target_sid and user_id is not None:
                self.require_session_access(target_sid, user_id=user_id, is_admin=is_admin)
            session_info: dict[str, Any] = {}
            if target_sid:
                ctx = await self._experimental_context_usage(target_sid)
                st = self._session_states.get(target_sid)
                model_ref = st.model if st and isinstance(st.model, dict) else None
                if model_ref and model_ref.get("providerID"):
                    session_info["providerID"] = str(model_ref["providerID"])
                if isinstance(ctx, dict):
                    window = ctx.get("window") if isinstance(ctx.get("window"), dict) else {}
                    try:
                        used = int(window.get("measured") or 0)
                        size = int(window.get("limit") or 0)
                    except (TypeError, ValueError):
                        used, size = 0, 0
                    if size > 0:
                        session_info.update(
                            {
                                "context_used": max(0, used),
                                "context_size": size,
                                "context_percent": max(0, min(100, int(round(used / size * 100)))),
                            }
                        )
                if "context_size" not in session_info:
                    usage_obj = st.usage if st else {}
                    ctx_dict = _context_usage_dict(usage_obj)
                    if ctx_dict:
                        session_info.update(ctx_dict)
                if st and st.usage:
                    toks = st.usage.get("tokens") if isinstance(st.usage.get("tokens"), dict) else {}
                    total = sum(int(toks.get(k) or 0) for k in ("input", "output", "reasoning"))
                    if total:
                        session_info["total_tokens"] = total
                        session_info["total_tokens_detail"] = (
                            f"input {int(toks.get('input') or 0):,}, "
                            f"output {int(toks.get('output') or 0):,}, "
                            f"reasoning {int(toks.get('reasoning') or 0):,}"
                        )
                    details = []
                    if st.usage.get("cost") is not None:
                        details.append({"label": "Cost", "value": f"${float(st.usage.get('cost') or 0):.4f}"})
                    if st.model:
                        details.append({"label": "Model", "value": self._model_value_from_ref(st.model)})
                    if details:
                        session_info["details"] = details
            groups: list[dict[str, Any]] = []
            limits = await self._experimental_usage_limits()
            go = limits.get("go") if isinstance(limits, dict) and isinstance(limits.get("go"), dict) else None
            if not go:
                go = await self._direct_go_usage()
            if go:
                buckets = []
                for name in ("rolling", "weekly", "monthly"):
                    meter = go.get(name)
                    if not isinstance(meter, dict):
                        continue
                    try:
                        pct = float(meter.get("percent") or 0)
                    except (TypeError, ValueError):
                        pct = 0.0
                    bucket: dict[str, Any] = {
                        "name": name.capitalize(),
                        "remaining_fraction": round(max(0.0, min(1.0, 1.0 - pct / 100.0)), 4),
                    }
                    resets = meter.get("resetsAt")
                    if resets:
                        bucket["description"] = f"Resets {_ms_to_iso(resets)}"
                    buckets.append(bucket)
                if buckets:
                    groups.append({"name": "OpenCode Go", "buckets": buckets})
            if isinstance(limits, dict):
                budgets = limits.get("budgets") if isinstance(limits.get("budgets"), list) else []
                if budgets:
                    buckets = []
                    for b in budgets:
                        if not isinstance(b, dict):
                            continue
                        try:
                            limit = float(b.get("limit") or 0)
                            spent = float(b.get("spent") or 0)
                        except (TypeError, ValueError):
                            limit, spent = 0.0, 0.0
                        frac = 1.0 if limit <= 0 else max(0.0, min(1.0, 1.0 - spent / limit))
                        bucket = {
                            "name": str(b.get("id") or "Budget"),
                            "remaining_fraction": round(frac, 4),
                            "description": f"${spent:.2f} / ${limit:.2f}",
                        }
                        if b.get("resetsAt"):
                            bucket["description"] += f" · resets {_ms_to_iso(b['resetsAt'])}"
                        buckets.append(bucket)
                    if buckets:
                        groups.append({"name": "Budgets", "buckets": buckets})
            provider_names: dict[str, str] = {}
            providers: dict[str, dict[str, Any]] = {}

            def ensure_provider(pid: str, name: str = "") -> dict[str, Any]:
                key = pid or "unknown"
                entry = providers.get(key)
                if entry is None:
                    entry = {
                        "id": key,
                        "name": name or provider_names.get(key) or key,
                        "groups": [],
                        "models": [],
                        "totals": {
                            "steps": 0,
                            "input": 0,
                            "output": 0,
                            "reasoning": 0,
                            "cacheRead": 0,
                            "cacheWrite": 0,
                            "cost": 0.0,
                        },
                    }
                    providers[key] = entry
                elif name and (not entry["name"] or entry["name"] == key):
                    entry["name"] = name
                return entry

            try:
                provider_items = await self._get_list("/api/provider")
            except Exception:
                provider_items = []
            for item in provider_items:
                if isinstance(item, dict) and item.get("id"):
                    pid = str(item["id"])
                    name = str(item.get("name") or pid)
                    provider_names[pid] = name
                    ensure_provider(pid, name)

            stats = await self._experimental_session_stats()
            model_stats = stats.get("models") if isinstance(stats, dict) and isinstance(stats.get("models"), list) else []
            for m in model_stats:
                if not isinstance(m, dict):
                    continue
                ref = m.get("model") if isinstance(m.get("model"), dict) else {}
                pid = str(ref.get("providerID") or "").strip()
                mid = str(ref.get("id") or "").strip()
                if not pid or not mid:
                    continue
                entry = ensure_provider(pid)
                toks = m.get("tokens") if isinstance(m.get("tokens"), dict) else {}
                cache = toks.get("cache") if isinstance(toks.get("cache"), dict) else {}
                counts = {
                    "input": int(toks.get("input") or 0),
                    "output": int(toks.get("output") or 0),
                    "reasoning": int(toks.get("reasoning") or 0),
                    "cacheRead": int(cache.get("read") or 0),
                    "cacheWrite": int(cache.get("write") or 0),
                }
                try:
                    steps = int(m.get("steps") or 0)
                    cost = float(m.get("cost") or 0)
                except (TypeError, ValueError):
                    steps, cost = 0, 0.0
                entry["models"].append(
                    {
                        "id": mid,
                        "steps": steps,
                        "tokens": counts,
                        "cost": round(cost, 6),
                    }
                )
                total = entry["totals"]
                total["steps"] += steps
                total["cost"] = round(float(total["cost"]) + cost, 6)
                for key, val in counts.items():
                    total[key] += val

            if groups:
                go_entry = ensure_provider("opencode-go", "OpenCode Go")
                go_entry["groups"] = [dict(g) for g in groups]

            data: dict[str, Any] = {
                "source": "opencode",
                "groups": groups,
                "providers": list(providers.values()),
            }
            info = self.agent_info or {}
            if info.get("version"):
                data["opencode"] = {"version": info.get("version")}
            if session_info:
                data["session"] = session_info
            parts = []
            if session_info:
                parts.append(
                    f"Context: {session_info.get('context_used', 0)} / {session_info.get('context_size', 0)} tokens"
                )
                if session_info.get("total_tokens") is not None:
                    parts.append(f"Total tokens: {session_info['total_tokens']}")
            for d in session_info.get("details") or []:
                parts.append(f"{d.get('label')}: {d.get('value')}")
            for g in groups:
                parts.append(str(g.get("name") or ""))
                for b in g.get("buckets") or []:
                    parts.append(
                        f"  {b.get('name')}: {round(float(b.get('remaining_fraction') or 0) * 100)}%"
                    )
            text = "\n".join(p for p in parts if p) or "No usage data available."
        if isinstance(text, str):
            text = _BEARER_TOKEN_RE.sub(r"\1[REDACTED]", text)
            if len(text) > 12_000:
                text = _truncate_str(text, 12_000)
        return {"command": cmd_key, "data": data, "text": text}

    # ------------------------------------------------------------------
    # SSE stream handling and event mapping
    # ------------------------------------------------------------------

    async def start(self) -> dict[str, Any]:
        """Connect to the OpenCode server and start consuming the event stream."""
        async with self._start_lock:
            if self.connected and self._event_task and not self._event_task.done():
                return {"agentInfo": self.agent_info, "connected": True}
            self._stopping = False
            self.last_error = None
            await self._transport.start()
            try:
                info = await self._get_data("/api/info", timeout=10.0)
            except Exception as exc:
                self.connected = False
                self.last_error = f"OpenCode server is not reachable: {exc}"
                await self._broadcast(
                    {"type": "status", "connected": False, "error": self.last_error}
                )
                raise RuntimeError(self.last_error) from exc
            if not isinstance(info, dict):
                info = {}
            self.agent_info = {"name": "OpenCode", **info}
            self.connected = True
            self.auth_required = False
            await self._refresh_catalog()
            if not self._agents:
                await asyncio.sleep(0.3)
                await self._refresh_catalog()
            await self._broadcast(
                {"type": "status", "connected": True, "agentInfo": self.agent_info}
            )
            if not self._event_task or self._event_task.done():
                self._event_task = asyncio.create_task(self._event_loop(), name="oc-events")
            return {"agentInfo": self.agent_info, "connected": True}

    async def ensure_connected(self) -> None:
        if not self.connected or not self._event_task or self._event_task.done():
            await self.start()

    async def stop(self) -> None:
        self._stopping = True
        self.connected = False
        task = self._event_task
        self._event_task = None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        for task in list(self._running_tasks_for_cleanup()):
            if not task.done():
                task.cancel()
        for task in list(self._notify_tasks) + list(self._bg_tasks):
            if not task.done():
                task.cancel()
        self._notify_tasks.clear()
        self._bg_tasks.clear()
        for btw in list(self._btw_by_fork.values()):
            if btw.status == "running":
                btw.status = "cancelled"
        for items in self._btw_history.values():
            for btw in items:
                if btw.status == "running":
                    btw.status = "cancelled"
        try:
            await self._transport.close()
        except Exception:
            pass

    def _running_tasks_for_cleanup(self) -> list[asyncio.Task[Any]]:
        # Includes btw tasks; per-turn state is server-side in OpenCode.
        return list(self._btw_tasks.values())

    async def reload_config(self) -> None:
        """Reload OpenCode's location config after settings edits and refresh the catalog."""
        try:
            await self._request_raw("POST", "/api/location/reload", timeout=10.0)
        except Exception as exc:
            logger.debug("Location reload failed: %s", exc)
        try:
            await self._refresh_catalog_and_broadcast()
        except Exception:
            logger.exception("Catalog refresh after reload failed")

    async def restart(self) -> dict[str, Any]:
        try:
            await self._request_raw("POST", "/api/location/reload", timeout=10.0)
        except Exception as exc:
            logger.debug("Location reload failed: %s", exc)
        await self.stop()
        self.active_session_id = None
        self.account_tier = None
        self._session_states.clear()
        self._session_info_cache.clear()
        self._session_parents.clear()
        self._pending_permissions.clear()
        self._pending_forms.clear()
        self._running_sessions.clear()
        self._turn_open.clear()
        self._unread_sessions.clear()
        self._awaiting_input_sessions.clear()
        self._btw_history.clear()
        self._btw_by_fork.clear()
        self._btw_tasks.clear()
        self._session_files.clear()
        self._inbox_payloads.clear()
        self._inbox_handled.clear()
        self._default_state = SessionState(session_id="")
        last_exc: Exception | None = None
        for attempt in range(5):
            try:
                return await self.start()
            except Exception as exc:
                last_exc = exc
                await asyncio.sleep(0.3 * (attempt + 1))
        if last_exc is not None:
            raise last_exc
        return {"connected": False}

    async def _event_loop(self) -> None:
        backoff = self._reconnect_min
        while not self._stopping:
            try:
                async with self._transport.event_stream("/api/event") as lines:
                    was_connected = self.connected
                    self.connected = True
                    self.last_error = None
                    backoff = self._reconnect_min
                    if not was_connected:
                        await self._broadcast(
                            {"type": "status", "connected": True, "agentInfo": self.agent_info}
                        )
                    try:
                        await self._rehydrate_after_connect()
                    except Exception:
                        logger.exception("Reconnect hydration failed")
                    data_buf: list[str] = []
                    async for line in lines:
                        if self._stopping:
                            break
                        if line == "":
                            if data_buf:
                                raw = "\n".join(data_buf)
                                data_buf = []
                                try:
                                    event = json.loads(raw)
                                except json.JSONDecodeError:
                                    logger.warning("Invalid SSE JSON: %s", raw[:200])
                                    continue
                                if isinstance(event, dict):
                                    try:
                                        await self._handle_event(event)
                                    except Exception:
                                        logger.exception("Failed handling event %s", event.get("type"))
                            continue
                        if line.startswith(":"):
                            continue
                        if line.startswith("data:"):
                            data_buf.append(line[5:].lstrip())
                    if self._stopping:
                        return
                    raise ConnectionError("Event stream closed")
            except asyncio.CancelledError:
                return
            except Exception as exc:
                if self._stopping:
                    return
                logger.warning("OpenCode event stream disconnected: %s", exc)
                if self.connected:
                    self.connected = False
                    self.last_error = "OpenCode event stream disconnected. Reconnecting…"
                    await self._broadcast(
                        {"type": "status", "connected": False, "error": self.last_error}
                    )
                await asyncio.sleep(backoff)
                backoff = min(self._reconnect_max, backoff * 2)

    async def _rehydrate_after_connect(self) -> None:
        await self._refresh_catalog()
        active = await self._safe_active()
        sids: set[str] = set(self._session_states)
        sids.update(active)
        # Include sessions with pending global permissions even if not cached yet.
        for perm in self._pending_permissions.values():
            if perm.session_id:
                sids.add(perm.session_id)
        previous_running = set(self._running_sessions)
        self._running_sessions = set(active)

        for sid in sids:
            if sid in self._session_parents:
                continue
            if sid not in self._session_states and sid not in active:
                continue
            st = self._ensure_state(sid)
            perm_res, form_res, inbox_res = await asyncio.gather(
                self._request_raw("GET", f"/api/session/{sid}/permission", timeout=15.0),
                self._request_raw("GET", f"/api/session/{sid}/form", timeout=15.0),
                self._request_raw("GET", f"/api/session/{sid}/inbox", timeout=15.0),
                return_exceptions=True,
            )
            if isinstance(perm_res, tuple) and perm_res[0] == 200 and isinstance(perm_res[1], dict):
                requests = perm_res[1].get("data")
                if isinstance(requests, list):
                    previous_ids = {
                        rid for rid, p in self._pending_permissions.items() if p.session_id == sid
                    }
                    fresh = self._apply_pending_permissions(sid, requests, emit=True)
                    for perm in fresh:
                        await self._emit_session_event(
                            sid, {"type": "permission_request", "permission": perm.to_dict()}
                        )
                    remaining_ids = {
                        rid for rid, p in self._pending_permissions.items() if p.session_id == sid
                    }
                    for rid in previous_ids - remaining_ids:
                        await self._emit_session_event(
                            sid,
                            {
                                "type": "permission_resolved",
                                "requestId": rid,
                                "optionId": None,
                                "cancelled": False,
                            },
                        )
                    if fresh:
                        self._notify_attention("Needs approval", sid, "attention")
            if isinstance(form_res, tuple) and form_res[0] == 200 and isinstance(form_res[1], dict):
                forms = form_res[1].get("data")
                if isinstance(forms, list):
                    fresh_forms = self._apply_pending_forms(sid, forms, emit=True)
                    for entry in fresh_forms:
                        item = st.tool_call_index.get(str(entry.get("tool_call_id") or ""))
                        if item is not None:
                            await self._emit_session_event(
                                sid, {"type": "tool_call", "toolCall": copy.deepcopy(item)}
                            )
                        self._notify_attention("Needs your answer", sid, "attention")
            if isinstance(inbox_res, tuple) and inbox_res[0] == 200 and isinstance(inbox_res[1], dict):
                items = inbox_res[1].get("data")
                if isinstance(items, list):
                    changed = self._apply_inbox(sid, items, emit=True)
                    if changed or items:
                        await self._emit_session_event(
                            sid,
                            {
                                "type": "queue_update",
                                "sessionId": sid,
                                "queuedPrompts": self._serialize_queue(st),
                            },
                        )
            if sid in active:
                try:
                    resp = await self._api(
                        "GET",
                        f"/api/session/{sid}/message",
                        params={"order": "desc", "limit": str(HISTORY_FETCH_LIMIT)},
                        timeout=30.0,
                    )
                    messages = resp.get("data") if isinstance(resp, dict) else []
                    cursor = resp.get("cursor") if isinstance(resp, dict) else {}
                    ordered = self._messages_asc(messages if isinstance(messages, list) else [])
                    self._build_timeline_from_messages(sid, st, ordered, clear=True)
                    st.older_cursor = (
                        str(cursor["next"])
                        if isinstance(cursor, dict) and cursor.get("next") and ordered
                        else None
                    )
                    # Re-apply pending forms after rebuilding from messages so the ask card survives.
                    for fid, entry in list(self._pending_forms.items()):
                        if str(entry.get("session_id") or "") == sid and isinstance(entry.get("form"), dict):
                            self._upsert_ask_form(sid, st, entry["form"])
                    await self._hydrate_usage(sid, st, self._session_info_cache.get(sid) or {})
                    await self._broadcast_state_sync_for_session(sid)
                except Exception as exc:
                    logger.debug("Hydrating messages for %s failed: %s", sid, exc)

        for sid in previous_running - self._running_sessions:
            if sid in self._session_states:
                st = self._session_states[sid]
                st.background_activities.clear()
                self._turn_open.discard(sid)
                await self._emit_session_event(
                    sid, {"type": "background_update", "sessionId": sid, "backgroundActivities": []}
                )
                await self._emit_session_event(
                    sid, {"type": "turn_end", "sessionId": sid, "stopReason": "end_turn"}
                )
        await self._broadcast_session_statuses()

    async def _safe_active(self) -> dict[str, Any]:
        try:
            data = await self._get_data("/api/session/active", timeout=15.0)
            if isinstance(data, dict):
                return {str(k): v for k, v in data.items() if isinstance(v, dict)}
        except Exception as exc:
            logger.debug("Active session probe failed: %s", exc)
        return {}

    # ------------------------------------------------------------------
    # Event dispatch
    # ------------------------------------------------------------------

    async def _handle_event(self, event: dict[str, Any]) -> None:
        etype = str(event.get("type") or "")
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        if etype == "server.connected":
            return
        top_created = event.get("created")

        # Global config refresh signals
        if etype in ("model.updated", "agent.updated"):
            self._track_bg_task(
                asyncio.create_task(self._refresh_catalog_and_broadcast(), name="oc-refresh")
            )
            return
        if etype in ("command.updated", "skill.updated"):
            self._track_bg_task(
                asyncio.create_task(
                    self._refresh_catalog_and_broadcast(commands=True), name="oc-refresh-cmd"
                )
            )
            return
        if etype in ("provider.updated", "integration.updated", "credential.updated"):
            self._track_bg_task(
                asyncio.create_task(self._refresh_catalog_and_broadcast(), name="oc-refresh-prov")
            )
            return

        if etype == "permission.asked":
            await self._on_permission_asked(data)
            return
        if etype == "permission.replied":
            await self._on_permission_replied(data)
            return
        if etype == "form.created":
            await self._on_form_created(data)
            return
        if etype == "form.replied":
            await self._on_form_replied(data)
            return
        if etype == "form.cancelled":
            await self._on_form_cancelled(data)
            return

        if etype == "session.created":
            self._cache_session_from_event(data)
            sid = str(data.get("sessionID") or "")
            if sid and data.get("parentID"):
                self._session_parents[sid] = str(data["parentID"])
            self._track_bg_task(
                asyncio.create_task(self._broadcast_sessions_refresh(), name="oc-sessions")
            )
            return
        if etype == "session.renamed":
            sid = str(data.get("sessionID") or "")
            title = str(data.get("title") or "")
            if sid:
                info = dict(self._session_info_cache.get(sid) or {})
                info["id"] = sid
                info["title"] = title
                self._cache_session_info(info)
                st = self._session_states.get(sid)
                if st is not None:
                    st.title = title
                if sid == self.active_session_id:
                    self.session_title = title
                await self._emit_session_event(
                    sid, {"type": "session_info", "title": title, "sessionId": sid}
                )
            self._track_bg_task(
                asyncio.create_task(self._broadcast_sessions_refresh(), name="oc-sessions")
            )
            return
        if etype == "session.deleted":
            sid = str(data.get("sessionID") or "")
            if sid:
                self._session_states.pop(sid, None)
                self._session_info_cache.pop(sid, None)
                self._session_parents.pop(sid, None)
                self._session_files.pop(sid, None)
                self._running_sessions.discard(sid)
                self._turn_open.discard(sid)
                self._unread_sessions.discard(sid)
                if sid == self.active_session_id:
                    self.active_session_id = None
                    self.session_title = "New Chat"
            self._track_bg_task(
                asyncio.create_task(self._broadcast_sessions_refresh(), name="oc-sessions")
            )
            return
        if etype in ("session.forked", "session.archived", "session.unarchived", "session.moved"):
            self._track_bg_task(
                asyncio.create_task(self._broadcast_sessions_refresh(), name="oc-sessions")
            )
            return
        if etype == "session.metadata.updated":
            sid = str(data.get("sessionID") or "")
            if sid:
                info = dict(self._session_info_cache.get(sid) or {})
                info["id"] = sid
                info["metadata"] = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
                self._cache_session_info(info)
                st = self._session_states.get(sid)
                meta = info["metadata"]
                if st is not None:
                    st.owner_user_id = str(meta.get("ownerUserId") or st.owner_user_id)
            self._track_bg_task(
                asyncio.create_task(self._broadcast_sessions_refresh(), name="oc-sessions")
            )
            return
        if etype == "session.agent.selected":
            sid = str(data.get("sessionID") or "")
            if not sid:
                return
            st = self._ensure_state(sid)
            st.current_agent = str(data.get("agent") or st.current_agent)
            await self._emit_session_config(sid, "mode_update")
            return
        if etype == "session.model.selected":
            sid = str(data.get("sessionID") or "")
            if not sid:
                return
            st = self._ensure_state(sid)
            if isinstance(data.get("model"), dict):
                st.model = copy.deepcopy(data["model"])
            await self._emit_session_config(sid, "config_update")
            return

        if etype.startswith("session."):
            sid = str(data.get("sessionID") or "")
            if not sid:
                return
            if sid in self._session_parents:
                await self._handle_child_event(etype, sid, data)
                return
            await self._handle_session_event(etype, sid, data, event)

    async def _broadcast_sessions_refresh(self) -> None:
        try:
            raw_sessions = await self._fetch_root_sessions()
            await self._broadcast_sessions_list(raw_sessions)
        except Exception as exc:
            logger.debug("Sessions list refresh failed: %s", exc)

    async def _handle_child_event(self, etype: str, sid: str, data: dict[str, Any]) -> None:
        parent = self._session_parents.get(sid)
        if not parent:
            return
        pst = self._ensure_state(parent)
        if etype == "session.execution.started":
            child_title = self._session_title(sid) or sid[:12]
            entry = {
                "id": sid,
                "kind": "subagent",
                "label": f"Subagent: {child_title}",
                "startedAt": time.time(),
                "fireAt": None,
            }
            if pst.background_activities.get(sid) != entry:
                pst.background_activities[sid] = entry
                await self._emit_session_event(
                    parent,
                    {
                        "type": "background_update",
                        "sessionId": parent,
                        "backgroundActivities": list(pst.background_activities.values()),
                    },
                )
        elif etype in (
            "session.execution.succeeded",
            "session.execution.failed",
            "session.execution.interrupted",
            "session.deleted",
        ):
            if sid in pst.background_activities:
                pst.background_activities.pop(sid, None)
                await self._emit_session_event(
                    parent,
                    {
                        "type": "background_update",
                        "sessionId": parent,
                        "backgroundActivities": list(pst.background_activities.values()),
                    },
                )

    async def _handle_session_event(
        self, etype: str, sid: str, data: dict[str, Any], event: dict[str, Any]
    ) -> None:
        st = self._ensure_state(sid)
        st.last_accessed = time.time()

        if etype == "session.inbox.enqueued":
            inbox_id = str(data.get("inboxID") or "")
            item = data.get("item") if isinstance(data.get("item"), dict) else {}
            delivery = str((item or {}).get("delivery") or data.get("delivery") or "steer")
            ts = _ms_to_iso(event.get("created")) if event.get("created") else _utc_now_iso()
            if inbox_id:
                await self._handle_inbox_enqueued(sid, inbox_id, item, delivery, ts)
            return
        if etype == "session.inbox.delivered":
            inbox_id = str(data.get("inboxID") or "")
            if inbox_id:
                await self._handle_inbox_delivered(sid, inbox_id)
            return
        if etype == "session.inbox.cancelled":
            inbox_id = str(data.get("inboxID") or "")
            if inbox_id:
                st.queued_prompts = [q for q in st.queued_prompts if q.get("id") != inbox_id]
                self._inbox_handled.pop(inbox_id, None)
                await self._emit_session_event(
                    sid,
                    {
                        "type": "queue_update",
                        "sessionId": sid,
                        "queuedPrompts": self._serialize_queue(st),
                    },
                )
            return
        if etype == "session.execution.started":
            await self._on_execution_started(sid, st)
            return
        if etype == "session.execution.succeeded":
            await self._on_execution_succeeded(sid, st)
            return
        if etype == "session.execution.failed":
            await self._on_execution_failed(sid, st, data)
            return
        if etype == "session.execution.interrupted":
            await self._on_execution_interrupted(sid, st)
            return
        if etype == "session.usage.updated":
            await self._on_usage_updated(sid, st, data)
            return
        if etype == "session.text.delta":
            msg_id = str(data.get("assistantMessageID") or "")
            ordinal = data.get("ordinal")
            delta = str(data.get("delta") or "")
            if delta:
                self._text_seen.add((sid, msg_id, ordinal))
                ts = _utc_now_iso()
                item_ts, item_mid = self._append_text_item(
                    "assistant", delta, state=st, timestamp=ts, message_id=msg_id or None, return_meta=True
                )
                self._assistant_user_map.setdefault(sid, {}).setdefault(
                    msg_id, self._current_user_msg_id.get(sid, "")
                )
                payload: dict[str, Any] = {"type": "assistant_chunk", "text": delta}
                if item_ts:
                    payload["timestamp"] = item_ts
                if item_mid:
                    payload["messageId"] = item_mid
                await self._emit_session_event(sid, payload)
            return
        if etype == "session.text.ended":
            msg_id = str(data.get("assistantMessageID") or "")
            ordinal = data.get("ordinal")
            text = str(data.get("text") or "")
            if text and (sid, msg_id, ordinal) not in self._text_seen:
                self._text_seen.add((sid, msg_id, ordinal))
                ts = _utc_now_iso()
                item_ts, item_mid = self._append_text_item(
                    "assistant", text, state=st, timestamp=ts, message_id=msg_id or None, return_meta=True
                )
                self._assistant_user_map.setdefault(sid, {}).setdefault(
                    msg_id, self._current_user_msg_id.get(sid, "")
                )
                payload = {"type": "assistant_chunk", "text": text}
                if item_ts:
                    payload["timestamp"] = item_ts
                if item_mid:
                    payload["messageId"] = item_mid
                await self._emit_session_event(sid, payload)
            return
        if etype == "session.reasoning.delta":
            msg_id = str(data.get("assistantMessageID") or "")
            ordinal = data.get("ordinal")
            delta = str(data.get("delta") or "")
            if delta:
                self._reasoning_seen.add((sid, msg_id, ordinal))
                self._append_text_item("thought", delta, state=st)
                await self._emit_session_event(sid, {"type": "thought_chunk", "text": delta})
            return
        if etype == "session.reasoning.ended":
            msg_id = str(data.get("assistantMessageID") or "")
            ordinal = data.get("ordinal")
            text = str(data.get("text") or "")
            if text and (sid, msg_id, ordinal) not in self._reasoning_seen:
                self._reasoning_seen.add((sid, msg_id, ordinal))
                self._append_text_item("thought", text, state=st)
                await self._emit_session_event(sid, {"type": "thought_chunk", "text": text})
            return
        if etype == "session.tool.input.started":
            tool_id = str(data.get("id") or "")
            name = str(data.get("name") or "tool")
            if tool_id:
                self._tool_input_text[(sid, tool_id)] = ""
                if self._extract_todo_entries(name, None) is not None or (
                    name.lower() in ("todowrite", "todo", "update_steps")
                ):
                    self._todo_tool_ids.add((sid, tool_id))
                    return
                update = {
                    "toolCallId": tool_id,
                    "name": name,
                    "title": name,
                    "kind": "other",
                    "status": "in_progress",
                    "args": {},
                    "content": [],
                    "locations": [],
                    "rawOutput": None,
                }
                item = self._upsert_tool_call(update, state=st)
                await self._emit_session_event(
                    sid, {"type": "tool_call", "toolCall": copy.deepcopy(item)}
                )
            return
        if etype == "session.tool.input.delta":
            tool_id = str(data.get("id") or "")
            if tool_id:
                key = (sid, tool_id)
                self._tool_input_text[key] = self._tool_input_text.get(key, "") + str(
                    data.get("delta") or ""
                )
            return
        if etype == "session.tool.input.ended":
            tool_id = str(data.get("id") or "")
            raw_text = str(data.get("text") or self._tool_input_text.get((sid, tool_id), ""))
            self._tool_input_text.pop((sid, tool_id), None)
            if not tool_id:
                return
            if (sid, tool_id) in self._todo_tool_ids:
                parsed_args: Any = raw_text
                try:
                    parsed_args = json.loads(raw_text)
                except json.JSONDecodeError:
                    pass
                entries = self._extract_todo_entries("todowrite", parsed_args)
                if entries:
                    compacted = self._upsert_plan(entries, state=st)
                    await self._emit_session_event(sid, {"type": "plan_update", "entries": compacted})
                return
            parsed_args: Any = raw_text
            try:
                loaded = json.loads(raw_text)
                if isinstance(loaded, dict):
                    parsed_args = loaded
            except json.JSONDecodeError:
                pass
            existing = st.tool_call_index.get(tool_id)
            name = str(existing.get("name") if existing else "tool")
            update = {
                "toolCallId": tool_id,
                "name": name,
                "title": self._tool_title(name, parsed_args),
                "status": "in_progress",
                "args": parsed_args,
            }
            item = self._upsert_tool_call(update, state=st)
            await self._emit_session_event(
                sid, {"type": "tool_call", "toolCall": copy.deepcopy(item)}
            )
            return
        if etype == "session.tool.called":
            tool_id = str(data.get("id") or "")
            if not tool_id:
                return
            args = data.get("input") if isinstance(data.get("input"), dict) else {}
            existing = st.tool_call_index.get(tool_id)
            name = str((existing or {}).get("name") or "tool")
            todo_entries = self._extract_todo_entries(name, args)
            if todo_entries:
                compacted = self._upsert_plan(todo_entries, state=st)
                await self._emit_session_event(sid, {"type": "plan_update", "entries": compacted})
                # Ensure the tool itself does not render as a regular card.
                if existing and existing.get("name") in ("todowrite", "todo", "update_steps"):
                    self._remove_tool_item(st, tool_id)
                return
            update = {
                "toolCallId": tool_id,
                "name": name,
                "title": self._tool_title(name, args),
                "status": "in_progress",
                "args": args,
                "executed": bool(data.get("executed")),
            }
            item = self._upsert_tool_call(update, state=st)
            self._remember_file_paths(sid, name, args)
            await self._emit_session_event(
                sid, {"type": "tool_call", "toolCall": copy.deepcopy(item)}
            )
            return
        if etype == "session.tool.progress":
            tool_id = str(data.get("id") or "")
            if tool_id:
                existing = st.tool_call_index.get(tool_id)
                name = str((existing or {}).get("name") or "tool")
                update = {
                    "toolCallId": tool_id,
                    "name": name,
                    "status": (existing or {}).get("status") or "in_progress",
                    "metadata": data.get("metadata") if isinstance(data.get("metadata"), dict) else {},
                    "progress": data.get("metadata") if isinstance(data.get("metadata"), dict) else {},
                }
                item = self._upsert_tool_call(update, state=st)
                await self._emit_session_event(
                    sid, {"type": "tool_call", "toolCall": copy.deepcopy(item)}
                )
            return
        if etype == "session.tool.success":
            tool_id = str(data.get("id") or "")
            if not tool_id:
                return
            existing = st.tool_call_index.get(tool_id)
            name = str((existing or {}).get("name") or "tool")
            content = data.get("content") if isinstance(data.get("content"), list) else []
            raw_output = _content_text(content)
            args = (existing or {}).get("args")
            update = {
                "toolCallId": tool_id,
                "name": name,
                "status": "completed",
                "content": content,
                "rawOutput": raw_output or None,
                "executed": bool(data.get("executed")),
            }
            if isinstance(data.get("metadata"), dict):
                update["metadata"] = data["metadata"]
            item = self._upsert_tool_call(update, state=st)
            self._remember_file_paths(sid, name, args)
            await self._emit_session_event(
                sid, {"type": "tool_call", "toolCall": copy.deepcopy(item)}
            )
            return
        if etype == "session.tool.failed":
            tool_id = str(data.get("id") or "")
            if not tool_id:
                return
            existing = st.tool_call_index.get(tool_id)
            name = str((existing or {}).get("name") or "tool")
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            content = data.get("content") if isinstance(data.get("content"), list) else []
            message = str(err.get("message") or _content_text(content) or "Tool failed")
            update = {
                "toolCallId": tool_id,
                "name": name,
                "status": "failed",
                "rawOutput": message,
                "executed": bool(data.get("executed")),
            }
            if content:
                update["content"] = content
            if isinstance(data.get("metadata"), dict):
                update["metadata"] = data["metadata"]
            item = self._upsert_tool_call(update, state=st)
            await self._emit_session_event(
                sid, {"type": "tool_call", "toolCall": copy.deepcopy(item)}
            )
            return
        if etype == "session.step.started":
            msg_id = str(data.get("assistantMessageID") or "")
            if msg_id:
                self._assistant_user_map.setdefault(sid, {})[msg_id] = self._current_user_msg_id.get(sid, "")
            if isinstance(data.get("model"), dict):
                st.model = copy.deepcopy(data["model"])
            if data.get("agent"):
                st.current_agent = str(data["agent"])
            # Clear any scheduled retry activity once the retry actually runs.
            changed = False
            for aid, act in list(st.background_activities.items()):
                if act.get("kind") == "retry":
                    st.background_activities.pop(aid, None)
                    changed = True
            if changed:
                await self._emit_session_event(
                    sid,
                    {
                        "type": "background_update",
                        "sessionId": sid,
                        "backgroundActivities": list(st.background_activities.values()),
                    },
                )
            return
        if etype in ("session.step.first-token", "session.step.streamed", "session.step.ended", "session.step.failed"):
            if etype == "session.step.failed":
                changed = False
                for aid, act in list(st.background_activities.items()):
                    if act.get("kind") == "retry":
                        st.background_activities.pop(aid, None)
                        changed = True
                if changed:
                    await self._emit_session_event(
                        sid,
                        {
                            "type": "background_update",
                            "sessionId": sid,
                            "backgroundActivities": list(st.background_activities.values()),
                        },
                    )
            return
        if etype == "session.retry.scheduled":
            attempt = data.get("attempt")
            at = data.get("at")
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            act_id = f"retry-{data.get('assistantMessageID') or sid}"
            entry = {
                "id": act_id,
                "kind": "retry",
                "label": f"Retrying (attempt {attempt})" if attempt else "Retrying",
                "attempt": attempt,
                "at": at,
                "message": str(err.get("message") or ""),
                "state": "scheduled",
                "startedAt": time.time(),
                "fireAt": (float(at) / 1000.0) if isinstance(at, (int, float)) else None,
            }
            st.background_activities[act_id] = entry
            await self._emit_session_event(
                sid,
                {
                    "type": "background_update",
                    "sessionId": sid,
                    "backgroundActivities": list(st.background_activities.values()),
                },
            )
            return
        if etype == "session.compaction.started":
            entry = {
                "id": f"compaction-{sid}",
                "kind": "compaction",
                "label": "Compacting context…",
                "state": "started",
                "message": "",
                "reason": data.get("reason"),
                "startedAt": time.time(),
                "fireAt": None,
            }
            st.background_activities[entry["id"]] = entry
            await self._emit_session_event(
                sid,
                {
                    "type": "background_update",
                    "sessionId": sid,
                    "backgroundActivities": list(st.background_activities.values()),
                },
            )
            return
        if etype == "session.compaction.delta":
            act = st.background_activities.get(f"compaction-{sid}")
            if isinstance(act, dict):
                act["message"] = _truncate_str(
                    str(act.get("message") or "") + str(data.get("text") or ""), MAX_FIELD_CHARS
                )
            return
        if etype == "session.compaction.ended":
            act = st.background_activities.get(f"compaction-{sid}") or {
                "id": f"compaction-{sid}",
                "kind": "compaction",
                "label": "Context compacted",
                "startedAt": time.time(),
                "fireAt": None,
            }
            act.update(
                {
                    "state": "completed",
                    "status": "completed",
                    "message": str(data.get("text") or act.get("message") or ""),
                }
            )
            st.background_activities[act["id"]] = act
            await self._emit_session_event(
                sid,
                {
                    "type": "background_update",
                    "sessionId": sid,
                    "backgroundActivities": list(st.background_activities.values()),
                },
            )
            return
        if etype == "session.compaction.failed":
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            act = st.background_activities.get(f"compaction-{sid}") or {
                "id": f"compaction-{sid}",
                "kind": "compaction",
                "label": "Compaction failed",
                "startedAt": time.time(),
                "fireAt": None,
            }
            act.update(
                {
                    "state": "failed",
                    "status": "failed",
                    "message": str(err.get("message") or "Compaction failed"),
                }
            )
            st.background_activities[act["id"]] = act
            await self._emit_session_event(
                sid,
                {
                    "type": "background_update",
                    "sessionId": sid,
                    "backgroundActivities": list(st.background_activities.values()),
                },
            )
            return
        if etype == "session.shell.started":
            shell = data.get("shell") if isinstance(data.get("shell"), dict) else {}
            meta = shell.get("metadata") if isinstance(shell.get("metadata"), dict) else {}
            call_id = str(meta.get("callID") or shell.get("id") or "")
            if call_id and call_id in st.tool_call_index:
                existing = st.tool_call_index[call_id]
                existing["progress"] = {"shellID": shell.get("id"), "status": shell.get("status")}
                await self._emit_session_event(
                    sid, {"type": "tool_call", "toolCall": copy.deepcopy(existing)}
                )
            return
        if etype == "session.shell.ended":
            shell = data.get("shell") if isinstance(data.get("shell"), dict) else {}
            meta = shell.get("metadata") if isinstance(shell.get("metadata"), dict) else {}
            call_id = str(meta.get("callID") or shell.get("id") or "")
            if call_id and call_id in st.tool_call_index:
                existing = st.tool_call_index[call_id]
                output = data.get("output") if isinstance(data.get("output"), dict) else {}
                existing["progress"] = {
                    "shellID": shell.get("id"),
                    "status": shell.get("status"),
                    "exit": shell.get("exit"),
                }
                existing["rawOutput"] = output.get("output") or existing.get("rawOutput")
                await self._emit_session_event(
                    sid, {"type": "tool_call", "toolCall": copy.deepcopy(existing)}
                )
            return

    def _remove_tool_item(self, st: SessionState, tool_id: str) -> None:
        item = st.tool_call_index.pop(tool_id, None)
        if item is not None:
            st.timeline = [x for x in st.timeline if x is not item]

    async def _handle_inbox_enqueued(
        self,
        sid: str,
        inbox_id: str,
        item: dict[str, Any],
        delivery: str,
        timestamp: str,
    ) -> None:
        if not isinstance(item, dict):
            return
        st = self._ensure_state(sid)
        if str(item.get("type") or "user") != "user":
            return
        self._inbox_payloads[inbox_id] = {"item": item, "timestamp": timestamp}
        if inbox_id in self._inbox_handled:
            return
        payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        text = str(payload.get("text") or "")
        files = payload.get("files") if isinstance(payload.get("files"), list) else []
        atts = [_attachment_meta_from_file(f) for f in files if isinstance(f, dict)]
        if delivery == "queue":
            self._inbox_handled[inbox_id] = "queued"
            q = {
                "id": inbox_id,
                "text": text,
                "images": [a for a in atts if a.get("kind") == "image"],
                "attachments": atts,
            }
            if all(q2.get("id") != inbox_id for q2 in st.queued_prompts):
                st.queued_prompts.append(q)
            await self._emit_session_event(
                sid,
                {
                    "type": "queue_update",
                    "sessionId": sid,
                    "queuedPrompts": self._serialize_queue(st),
                },
            )
            return

        user_item = self._make_user_item(text, atts, timestamp)
        self._append_timeline_item(st, user_item)
        self._current_user_msg_id[sid] = inbox_id
        if sid in self._running_sessions or sid in self._turn_open:
            self._inbox_handled[inbox_id] = "emitted"
            await self._emit_session_event(
                sid,
                {
                    "type": "user_chunk",
                    "text": user_item.get("text") or "",
                    **({"timestamp": user_item["timestamp"]} if user_item.get("timestamp") else {}),
                },
            )
        else:
            self._inbox_handled[inbox_id] = "pending"
            self._pending_user_items[sid] = user_item
            self._pending_user_inbox[sid] = inbox_id

    @staticmethod
    def _make_user_item(text: str, atts: list[dict[str, Any]], timestamp: str | None) -> dict[str, Any]:
        item: dict[str, Any] = {"type": "user", "text": _truncate_str(text, MAX_TEXT_ITEM_CHARS)}
        if timestamp:
            item["timestamp"] = timestamp
        if atts:
            images = [a for a in atts if a.get("kind") == "image"]
            if images:
                item["images"] = [{"mimeType": a.get("mimeType"), "name": a.get("name")} for a in images]
            item["attachments"] = [
                {
                    "kind": a.get("kind", "file"),
                    "mimeType": a.get("mimeType", ""),
                    "name": a.get("name", "attachment"),
                }
                for a in atts
            ]
        return item

    async def _handle_inbox_delivered(self, sid: str, inbox_id: str) -> None:
        st = self._ensure_state(sid)
        was_queued = False
        remaining: list[dict[str, Any]] = []
        for q in st.queued_prompts:
            if q.get("id") == inbox_id:
                was_queued = True
            else:
                remaining.append(q)
        if was_queued:
            st.queued_prompts = remaining
            await self._emit_session_event(
                sid,
                {
                    "type": "queue_update",
                    "sessionId": sid,
                    "queuedPrompts": self._serialize_queue(st),
                },
            )
        entry = self._inbox_payloads.get(inbox_id)
        if not entry:
            return
        item = entry.get("item") if isinstance(entry.get("item"), dict) else {}
        if str(item.get("type") or "user") != "user":
            return
        handled = self._inbox_handled.get(inbox_id)
        if handled not in (None, "queued"):
            return
        payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        text = str(payload.get("text") or "")
        files = payload.get("files") if isinstance(payload.get("files"), list) else []
        atts = [_attachment_meta_from_file(f) for f in files if isinstance(f, dict)]
        user_item = self._make_user_item(text, atts, entry.get("timestamp"))
        self._append_timeline_item(st, user_item)
        self._current_user_msg_id[sid] = inbox_id
        if sid in self._running_sessions or sid in self._turn_open:
            self._inbox_handled[inbox_id] = "emitted"
            await self._emit_session_event(
                sid,
                {
                    "type": "user_chunk",
                    "text": user_item.get("text") or "",
                    **({"timestamp": user_item["timestamp"]} if user_item.get("timestamp") else {}),
                },
            )
        else:
            self._inbox_handled[inbox_id] = "pending"
            self._pending_user_items[sid] = user_item
            self._pending_user_inbox[sid] = inbox_id

    async def _on_execution_started(self, sid: str, st: SessionState) -> None:
        self._running_sessions.add(sid)
        st.background_activities.clear()
        user_item = self._pending_user_items.pop(sid, None)
        pending_id = self._pending_user_inbox.pop(sid, None)
        if pending_id:
            self._inbox_handled[pending_id] = "emitted"
        self._turn_open.add(sid)
        payload: dict[str, Any] = {"type": "turn_start", "sessionId": sid}
        if user_item:
            payload["userItem"] = user_item
        await self._emit_session_event(sid, payload)
        await self._broadcast_session_statuses()

    async def _on_execution_succeeded(self, sid: str, st: SessionState) -> None:
        self._running_sessions.discard(sid)
        self._turn_open.discard(sid)
        st.background_activities.clear()
        self._pending_user_items.pop(sid, None)
        self._pending_user_inbox.pop(sid, None)
        waiting = sid in self._awaiting_input_sessions or any(
            str(f.get("session_id")) == sid for f in self._pending_forms.values()
        )
        viewed = self._is_session_viewed(sid)
        if not viewed and not waiting:
            self._unread_sessions.add(sid)
        await self._broadcast_session_statuses()
        if not waiting:
            self._notify_attention("Finished", sid, "finish")
        await self._emit_session_event(
            sid, {"type": "background_update", "sessionId": sid, "backgroundActivities": []}
        )
        await self._emit_session_event(
            sid,
            {
                "type": "turn_end",
                "sessionId": sid,
                "stopReason": "end_turn",
                "usage": copy.deepcopy(st.usage) if st.usage else None,
            },
        )

    async def _on_execution_failed(self, sid: str, st: SessionState, data: dict[str, Any]) -> None:
        self._running_sessions.discard(sid)
        self._turn_open.discard(sid)
        st.background_activities.clear()
        self._pending_user_items.pop(sid, None)
        self._pending_user_inbox.pop(sid, None)
        err = data.get("error") if isinstance(data.get("error"), dict) else {}
        err_text = str(err.get("message") or err.get("type") or "Agent turn failed")
        viewed = self._is_session_viewed(sid)
        if not viewed and sid not in self._awaiting_input_sessions:
            self._unread_sessions.add(sid)
        await self._broadcast_session_statuses()
        self._notify_attention("Failed", sid, "failure")
        logger.warning("OpenCode turn failed on session %s: %s", sid, err_text)
        await self._emit_session_event(
            sid, {"type": "background_update", "sessionId": sid, "backgroundActivities": []}
        )
        await self._emit_session_event(
            sid, {"type": "turn_error", "sessionId": sid, "error": err_text}
        )

    async def _on_execution_interrupted(self, sid: str, st: SessionState) -> None:
        self._running_sessions.discard(sid)
        self._turn_open.discard(sid)
        st.background_activities.clear()
        self._pending_user_items.pop(sid, None)
        self._pending_user_inbox.pop(sid, None)
        await self._broadcast_session_statuses()
        await self._emit_session_event(
            sid, {"type": "background_update", "sessionId": sid, "backgroundActivities": []}
        )
        await self._emit_session_event(
            sid, {"type": "turn_end", "sessionId": sid, "stopReason": "cancelled"}
        )

    async def _on_usage_updated(self, sid: str, st: SessionState, data: dict[str, Any]) -> None:
        tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else {}
        cost = data.get("cost")
        try:
            used = sum(int(tokens.get(k) or 0) for k in ("input", "output", "reasoning"))
        except (TypeError, ValueError):
            used = 0
        size = 0
        try:
            size = int((st.usage or {}).get("size") or 0)
        except (TypeError, ValueError):
            pass
        if st.model:
            size = self._context_limit(st.model) or size
        usage_obj: dict[str, Any] = {
            "used": used,
            "size": size,
            "tokens": copy.deepcopy(tokens),
        }
        if cost is not None:
            usage_obj["cost"] = cost
        if size > 0:
            usage_obj["contextPct"] = max(0, min(100, int(round(used / size * 100))))
        st.usage = usage_obj
        if self.active_session_id == sid:
            self.usage = copy.deepcopy(usage_obj)
        await self._emit_session_event(
            sid, {"type": "usage_update", "sessionId": sid, "usage": copy.deepcopy(usage_obj)}
        )

    async def _hydrate_usage(self, sid: str, st: SessionState, info: dict[str, Any]) -> None:
        usage_obj: dict[str, Any] = {}
        ctx = await self._experimental_context_usage(sid)
        if isinstance(ctx, dict):
            window = ctx.get("window") if isinstance(ctx.get("window"), dict) else {}
            try:
                used = int(window.get("measured") or 0)
                size = int(window.get("limit") or 0)
            except (TypeError, ValueError):
                used, size = 0, 0
            if size > 0:
                usage_obj.update({"used": max(0, used), "size": size})
        tokens = info.get("tokens") if isinstance(info.get("tokens"), dict) else {}
        cost = info.get("cost")
        if tokens:
            usage_obj["tokens"] = copy.deepcopy(tokens)
        if cost is not None:
            usage_obj["cost"] = cost
        if "size" not in usage_obj:
            model_ref = st.model if isinstance(st.model, dict) else None
            size = self._context_limit(model_ref)
            if size <= 0:
                return
            try:
                used = sum(int(tokens.get(k) or 0) for k in ("input", "output", "reasoning"))
            except (TypeError, ValueError):
                used = 0
            usage_obj.update({"used": used, "size": size})
        if usage_obj.get("size", 0) > 0:
            usage_obj["contextPct"] = max(
                0,
                min(100, int(round(usage_obj.get("used", 0) / usage_obj["size"] * 100))),
            )
        st.usage = usage_obj
        if self.active_session_id == sid:
            self.usage = copy.deepcopy(usage_obj)

    async def _on_permission_asked(self, data: dict[str, Any]) -> None:
        perm = self._permission_from_request(data)
        if not perm.request_id:
            return
        sid = perm.session_id
        if sid:
            self._ensure_state(sid)
        self._pending_permissions[perm.request_id] = perm
        await self._emit_session_event(
            sid or self.active_session_id,
            {"type": "permission_request", "permission": perm.to_dict()},
        )
        await self._broadcast_session_statuses()
        self._notify_attention("Needs approval", sid, "attention")

    async def _on_permission_replied(self, data: dict[str, Any]) -> None:
        request_id = str(data.get("requestID") or "")
        sid = str(data.get("sessionID") or "")
        perm = self._pending_permissions.pop(request_id, None)
        if perm and not sid:
            sid = perm.session_id
        reply = str(data.get("reply") or "")
        await self._emit_session_event(
            sid or self.active_session_id,
            {
                "type": "permission_resolved",
                "requestId": request_id,
                "optionId": reply,
                "cancelled": False,
            },
        )
        await self._broadcast_session_statuses()

    async def _on_form_created(self, data: dict[str, Any]) -> None:
        form = data.get("form") if isinstance(data.get("form"), dict) else data
        fid = str(form.get("id") or "")
        sid = str(form.get("sessionID") or "")
        if not fid or not sid:
            return
        st = self._ensure_state(sid)
        meta = form.get("metadata") if isinstance(form.get("metadata"), dict) else {}
        tool = meta.get("tool") if isinstance(meta.get("tool"), dict) else {}
        tool_id = str(tool.get("id") or fid)
        newly_waiting = sid not in self._awaiting_input_sessions
        self._pending_forms[fid] = {
            "form_id": fid,
            "session_id": sid,
            "tool_call_id": tool_id,
            "form": form,
        }
        self._awaiting_input_sessions.add(sid)
        item = self._upsert_ask_form(sid, st, form)
        await self._emit_session_event(
            sid, {"type": "tool_call", "toolCall": copy.deepcopy(item)}
        )
        await self._broadcast_session_statuses()
        if newly_waiting:
            self._notify_attention("Needs your answer", sid, "attention")

    async def _on_form_replied(self, data: dict[str, Any]) -> None:
        fid = str(data.get("id") or "")
        sid = str(data.get("sessionID") or "")
        entry = self._pending_forms.get(fid)
        if entry is None:
            return
        if not sid:
            sid = str(entry.get("session_id") or "")
        self._finish_pending_form(fid)
        st = self._session_states.get(sid)
        item = st.tool_call_index.get(str(entry.get("tool_call_id") or "")) if st else None
        if item is not None:
            item["status"] = "completed"
            answer = data.get("answer")
            item["rawOutput"] = json.dumps(answer, ensure_ascii=False) if answer is not None else item.get("rawOutput")
            await self._emit_session_event(
                sid, {"type": "tool_call", "toolCall": copy.deepcopy(item)}
            )
        await self._broadcast_session_statuses()

    async def _on_form_cancelled(self, data: dict[str, Any]) -> None:
        fid = str(data.get("id") or "")
        sid = str(data.get("sessionID") or "")
        entry = self._pending_forms.get(fid)
        if entry is None:
            return
        if not sid:
            sid = str(entry.get("session_id") or "")
        self._finish_pending_form(fid, failed=True)
        st = self._session_states.get(sid)
        item = st.tool_call_index.get(str(entry.get("tool_call_id") or "")) if st else None
        if item is not None:
            await self._emit_session_event(
                sid, {"type": "tool_call", "toolCall": copy.deepcopy(item)}
            )
        await self._broadcast_session_statuses()

    # ------------------------------------------------------------------
    # Snapshots and history windowing
    # ------------------------------------------------------------------

    def _window_timeline(
        self,
        end_index: int | None = None,
        max_items: int = INITIAL_SYNC_MAX_ITEMS,
        max_bytes: int = INITIAL_SYNC_MAX_BYTES,
        *,
        state: SessionState | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        tl = state.timeline if state is not None else self.timeline
        total = len(tl)
        end = total if end_index is None else max(0, min(end_index, total))
        if end == 0:
            return [], 0

        selected: list[dict[str, Any]] = []
        used_bytes = 0
        start = end
        while start > 0 and len(selected) < max_items:
            item = tl[start - 1]
            item_bytes = len(json.dumps(item, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
            if selected and used_bytes + item_bytes > max_bytes:
                break
            selected.append(item)
            used_bytes += item_bytes
            start -= 1
        selected.reverse()
        return selected, start

    def snapshot(
        self,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        if user_id is not None:
            target_sid = (
                session_id
                if session_id and self.can_access_session(session_id, user_id=user_id, is_admin=is_admin)
                else None
            )
            st = self._state_for(target_sid) if target_sid else SessionState(session_id="", title="New Chat")
            window, offset = self._window_timeline(state=st)
            visible_models = self._visible_models(user_id, is_admin)
            allowed_models = None if is_admin else self.allowed_models(user_id, False)
            modes_obj = self._modes_dict(st if target_sid else None, user_id=user_id, is_admin=is_admin)
            config_opts = self._build_config_options(st, visible_models, modes_obj)
            btw_items = [b.to_dict() for b in self._btw_history.get(target_sid or "", [])] if target_sid else []
            pending = [
                p.to_dict()
                for p in self._pending_permissions.values()
                if target_sid and p.session_id == target_sid
            ]
            queued = self._serialize_queue(st) if target_sid else []
            background = list(st.background_activities.values()) if target_sid else []
            usage_obj = copy.deepcopy(st.usage) if target_sid else {}
            return {
                "connected": self.connected,
                "agentInfo": self.agent_info,
                "accountTier": copy.deepcopy(self.account_tier) if self.account_tier else None,
                "workingDir": self.cwd,
                "sessionId": target_sid,
                "title": st.title if target_sid else "New Chat",
                "modes": copy.deepcopy(modes_obj),
                "currentModeId": modes_obj.get("currentModeId"),
                "chatRules": self._chat_rules(st.permissions),
                "allowTurbo": self.allow_turbo,
                "turboMode": False,
                "models": copy.deepcopy(visible_models),
                "allowedModels": copy.deepcopy(allowed_models),
                "configOptions": copy.deepcopy(config_opts),
                "availableCommands": copy.deepcopy(self.available_commands),
                "usage": usage_obj,
                "isRunning": bool(target_sid and target_sid in self._running_sessions),
                **self._session_status_payload(user_id=user_id, is_admin=is_admin),
                "authRequired": self.auth_required,
                "lastError": self.last_error,
                "timeline": window,
                "timelineOffset": offset + (1 if st.older_cursor else 0),
                "timelineTotal": len(st.timeline),
                "queuedPrompts": queued,
                "backgroundActivities": copy.deepcopy(background),
                "btwItems": btw_items,
                "pendingPermissions": pending,
            }

        target_sid = session_id or self.active_session_id
        st = self._state_for(target_sid) if session_id else self._active_state()
        window, offset = self._window_timeline(state=st)
        visible_models = self._visible_models(None, True)
        modes_obj = self._modes_dict(st, user_id=None, is_admin=True)
        config_opts = self._build_config_options(st, visible_models, modes_obj)
        return {
            "connected": self.connected,
            "agentInfo": self.agent_info,
            "accountTier": dict(self.account_tier) if self.account_tier else None,
            "workingDir": self.cwd,
            "sessionId": target_sid,
            "title": st.title if session_id else self.session_title,
            "modes": copy.deepcopy(modes_obj),
            "currentModeId": modes_obj.get("currentModeId"),
            "chatRules": self._chat_rules(st.permissions),
            "allowTurbo": self.allow_turbo,
            "turboMode": False,
            "models": copy.deepcopy(visible_models),
            "allowedModels": None,
            "configOptions": copy.deepcopy(config_opts),
            "availableCommands": copy.deepcopy(self.available_commands),
            "usage": st.usage if session_id else self.usage,
            "isRunning": (target_sid in self._running_sessions) if target_sid else False,
            **self._session_status_payload(),
            "authRequired": self.auth_required,
            "lastError": self.last_error,
            "timeline": window,
            "timelineOffset": offset + (1 if st.older_cursor else 0),
            "timelineTotal": len(st.timeline),
            "queuedPrompts": self._serialize_queue(st),
            "backgroundActivities": list(st.background_activities.values()),
            "btwItems": [
                b.to_dict() for b in self._btw_history.get(target_sid or "", [])
            ],
            "pendingPermissions": [
                p.to_dict()
                for p in self._pending_permissions.values()
                if not p.session_id or p.session_id == target_sid
            ],
        }

    # ------------------------------------------------------------------
    # Experimental endpoints (/api/experimental/...): may change without notice.
    # All calls to these endpoints live in this section only.
    # ------------------------------------------------------------------

    async def _experimental_context_usage(self, session_id: str) -> dict[str, Any] | None:
        try:
            body = await self._api(
                "GET", f"/api/experimental/session/{session_id}/context/usage", timeout=15.0
            )
        except Exception as exc:
            logger.debug("Experimental context usage failed for %s: %s", session_id, exc)
            return None
        data = body.get("data") if isinstance(body, dict) else body
        return data if isinstance(data, dict) else None

    async def _experimental_usage_limits(self) -> dict[str, Any] | None:
        try:
            body = await self._api(
                "GET",
                "/api/experimental/usage/limits",
                params={"location[directory]": self.cwd},
                timeout=15.0,
            )
        except Exception as exc:
            logger.debug("Experimental usage limits failed: %s", exc)
            return None
        data = body.get("data") if isinstance(body, dict) else body
        return data if isinstance(data, dict) else None

    async def _direct_go_usage(self) -> dict[str, dict[str, Any]] | None:
        candidates = _opencode_go_tokens()
        if not candidates:
            return None
        timeout = aiohttp.ClientTimeout(total=10.0, sock_connect=5.0)
        url = "https://opencode.ai/zen/go/v1/usage"
        async with aiohttp.ClientSession() as session:
            for candidate in candidates:
                headers = {"Authorization": f"Bearer {candidate['token']}", "Accept": "application/json"}
                if candidate.get("orgID"):
                    headers["x-opencode-org-id"] = candidate["orgID"]
                try:
                    async with session.get(url, headers=headers, timeout=timeout) as resp:
                        if resp.status != 200:
                            continue
                        body = await resp.json(content_type=None)
                except Exception as exc:
                    logger.debug("OpenCode Go usage lookup failed: %s", exc)
                    continue
                meters = _go_meters_from_response(body)
                if meters:
                    return meters
        return None

    async def _experimental_session_stats(
        self, params: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        try:
            body = await self._api(
                "GET", "/api/experimental/session/stats", params=params, timeout=20.0
            )
        except Exception as exc:
            logger.debug("Experimental session stats failed: %s", exc)
            return None
        data = body.get("data") if isinstance(body, dict) else body
        return data if isinstance(data, dict) else None


def _format_info(data: Any, title: str) -> str:
    if isinstance(data, list) and data:
        lines = [title]
        for item in data[:200]:
            if isinstance(item, dict):
                name = item.get("name") or item.get("id") or item.get("command") or ""
                desc = item.get("description") or item.get("status") or item.get("state") or ""
                if isinstance(desc, dict):
                    desc = desc.get("status") or desc.get("value") or ""
                lines.append(f"- {name}" + (f": {desc}" if desc else ""))
            else:
                lines.append(f"- {item}")
        return "\n".join(lines)
    return json.dumps(data, indent=2, ensure_ascii=False, default=str) if data is not None else "(empty)"
