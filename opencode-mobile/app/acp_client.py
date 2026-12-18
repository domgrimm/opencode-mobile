"""Async JSON-RPC 2.0 client for Antigravity ACP Server (`agy acp`)."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import re
import shlex
import shutil
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import artifacts as _artifacts

logger = logging.getLogger("antigravity.acp")

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]

_SESSION_ID_RE = _artifacts.SESSION_ID_RE
_BEARER_TOKEN_RE = re.compile(r"(?i)(Bearer\s+)[^\s\"']+")
_USAGE_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$")
_USAGE_CONTEXT_RE = re.compile(
    r"^-\s*Context:\s*([\d,]+)\s*/\s*([\d,]+)(?:\s*tokens)?(?:\s*\((\d+(?:\.\d+)?)%\))?\s*$",
    re.IGNORECASE,
)
_USAGE_TOTAL_TOKENS_RE = re.compile(
    r"^-\s*Total\s+tokens:\s*([\d,]+)(?:\s*\((.+)\))?\s*$",
    re.IGNORECASE,
)
_USAGE_KV_RE = re.compile(r"^-\s*([^:]+?):\s*(.+?)\s*$")
_USAGE_GROUP_RE = re.compile(r"^-\s*\*\*(.+?)\*\*(?:\s*[:—-]\s*(.*))?\s*$")
_USAGE_BUCKET_RE = re.compile(r"^(.+?):\s*(\d+(?:\.\d+)?)%(?:\s*\((.+)\))?\s*$")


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
    return {
        "context_used": max(0, used),
        "context_size": size,
        "context_percent": pct,
    }


def _normalize_usage_note(note: str) -> str:
    cleaned = note.strip()
    if cleaned.lower().startswith("resets "):
        return "Resets " + cleaned[7:]
    return cleaned


def parse_acp_usage_markdown(
    text: str,
    *,
    fallback_context: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Parse `agy acp` `/usage` Markdown output into structured session + quota data.

    Returns `None` if the text does not contain recognizable `/usage` sections,
    allowing callers to fall back cleanly to `agy usage --json`.
    """
    if not text or not text.strip():
        return None

    section: str | None = None
    session: dict[str, Any] = {}
    session_details: list[dict[str, str]] = []
    groups: list[dict[str, Any]] = []
    current_group: dict[str, Any] | None = None
    quota_notes: list[str] = []

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue

        h_match = _USAGE_HEADING_RE.match(stripped)
        if h_match:
            title = h_match.group(1).strip().lower()
            if title == "session" or title.startswith("session "):
                section = "session"
            elif title == "quota" or title.startswith("quota "):
                section = "quota"
                current_group = None
            else:
                section = None
            continue

        if section == "session":
            ctx_m = _USAGE_CONTEXT_RE.match(stripped)
            if ctx_m:
                used = int(ctx_m.group(1).replace(",", ""))
                size = int(ctx_m.group(2).replace(",", ""))
                if ctx_m.group(3) is not None:
                    pct = int(round(float(ctx_m.group(3))))
                elif size > 0:
                    pct = int(round((used / size) * 100))
                else:
                    pct = 0
                session["context_used"] = max(0, used)
                session["context_size"] = max(0, size)
                session["context_percent"] = max(0, min(100, pct))
                continue

            tot_m = _USAGE_TOTAL_TOKENS_RE.match(stripped)
            if tot_m:
                session["total_tokens"] = int(tot_m.group(1).replace(",", ""))
                if tot_m.group(2) and tot_m.group(2).strip():
                    session["total_tokens_detail"] = tot_m.group(2).strip()
                continue

            kv_m = _USAGE_KV_RE.match(stripped)
            if kv_m:
                session_details.append({"label": kv_m.group(1).strip(), "value": kv_m.group(2).strip()})
            continue

        if section == "quota":
            indent = len(raw_line) - len(raw_line.lstrip(" "))
            if indent >= 2 and stripped.startswith("-") and current_group is not None:
                body = stripped[1:].strip()
                b_m = _USAGE_BUCKET_RE.match(body)
                if b_m:
                    pct_val = max(0.0, min(100.0, float(b_m.group(2))))
                    bucket: dict[str, Any] = {
                        "name": b_m.group(1).strip(),
                        "remaining_fraction": round(pct_val / 100.0, 4),
                    }
                    if b_m.group(3):
                        note = _normalize_usage_note(b_m.group(3))
                        if note:
                            bucket["description"] = note
                            bucket["reset_text"] = note
                    current_group["buckets"].append(bucket)
                elif body:
                    prev_desc = current_group.get("description") or ""
                    current_group["description"] = f"{prev_desc}\n{body}".strip()
                continue

            g_m = _USAGE_GROUP_RE.match(stripped)
            if g_m:
                current_group = {"name": g_m.group(1).strip(), "buckets": []}
                if g_m.group(2) and g_m.group(2).strip():
                    current_group["description"] = g_m.group(2).strip()
                groups.append(current_group)
                continue

            if stripped.startswith("-"):
                body = stripped[1:].strip()
                b_m = _USAGE_BUCKET_RE.match(body)
                if b_m:
                    if current_group is None:
                        current_group = {"name": "Quota", "buckets": []}
                        groups.append(current_group)
                    pct_val = max(0.0, min(100.0, float(b_m.group(2))))
                    bucket = {
                        "name": b_m.group(1).strip(),
                        "remaining_fraction": round(pct_val / 100.0, 4),
                    }
                    if b_m.group(3):
                        note = _normalize_usage_note(b_m.group(3))
                        if note:
                            bucket["description"] = note
                            bucket["reset_text"] = note
                    current_group["buckets"].append(bucket)
                elif body:
                    quota_notes.append(body)
                continue

            quota_notes.append(stripped)

    if session_details:
        session["details"] = session_details

    if not session and not groups and not quota_notes:
        return None

    if "context_size" not in session:
        fallback_ctx = _context_usage_dict(fallback_context)
        if fallback_ctx:
            session.update(fallback_ctx)

    parsed: dict[str, Any] = {
        "source": "acp",
        "groups": groups,
    }
    if session:
        parsed["session"] = session
    if quota_notes:
        parsed["description"] = "\n".join(quota_notes)
    return parsed

# Bounds to prevent oversized WebSocket frames (HA Ingress ~4 MiB proxy limit)
# and mobile WebView freezes when resuming large CLI conversations.
MAX_FIELD_CHARS = 8_000
MAX_TEXT_ITEM_CHARS = 64_000
MAX_TIMELINE_ITEMS = 600
INITIAL_SYNC_MAX_ITEMS = 80
INITIAL_SYNC_MAX_BYTES = 900_000
HISTORY_PAGE_MAX_ITEMS = 60
HISTORY_PAGE_MAX_BYTES = 500_000
MAX_BTW_PER_SESSION = 5
MAX_PROMPT_ATTACHMENTS = 4
MAX_ATTACHMENT_BASE64_CHARS = 14_000_000  # ~10 MiB binary payload
MAX_TEXT_ATTACHMENT_CHARS = 512_000

_SAFE_ATT_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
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
    """Normalize legacy `images` and general `attachments` (images, PDFs, audio, text files)."""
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
        mime = str(raw.get("mimeType") or "").strip().lower()
        text_val = raw.get("text")
        data_val = raw.get("data")
        ext = Path(name).suffix.lower()

        # Text-based attachment (plain text, YAML, JSON, logs, code, CSV, Markdown)
        if isinstance(text_val, str) and text_val:
            if len(text_val) > MAX_TEXT_ATTACHMENT_CHARS:
                raise ValueError(f"Attachment '{name}' exceeds maximum text size (512 KB)")
            resolved_mime = mime or "text/plain"
            normalized.append(
                {
                    "kind": "text",
                    "name": name,
                    "mimeType": resolved_mime,
                    "text": text_val,
                }
            )
            continue

        if not isinstance(data_val, str) or not data_val.strip():
            continue
        b64 = data_val.strip()
        if len(b64) > MAX_ATTACHMENT_BASE64_CHARS:
            raise ValueError(f"Attachment '{name}' exceeds maximum file size (10 MB)")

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
            import base64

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


def _attachment_to_acp_block(att: dict[str, Any]) -> dict[str, Any] | None:
    kind = att.get("kind")
    mime = str(att.get("mimeType") or "").strip()
    name = _sanitize_attachment_name(att.get("name"), default="attachment")
    if kind == "image" and att.get("data"):
        return {"type": "image", "mimeType": mime or "image/jpeg", "data": att["data"]}
    if kind == "audio" and att.get("data"):
        return {"type": "audio", "mimeType": mime or "audio/mpeg", "data": att["data"]}
    if kind == "pdf" and att.get("data"):
        return {
            "type": "resource",
            "resource": {
                "uri": f"file:///attachment/{name}",
                "mimeType": "application/pdf",
                "blob": att["data"],
            },
        }
    if kind == "text" and isinstance(att.get("text"), str):
        return {
            "type": "resource",
            "resource": {
                "uri": f"file:///attachment/{name}",
                "mimeType": mime or "text/plain",
                "text": att["text"],
            },
        }
    return None


def _extract_safe_tier(res: dict[str, Any] | None) -> dict[str, str] | None:
    if not isinstance(res, dict):
        return None
    meta = res.get("_meta")
    if not isinstance(meta, dict):
        return None
    ag = meta.get("antigravity")
    if not isinstance(ag, dict):
        return None
    tier = ag.get("tier")
    if not isinstance(tier, dict):
        return None
    name = str(tier.get("name") or "").strip()
    tier_id = str(tier.get("id") or "").strip()
    if not name and not tier_id:
        return None
    out: dict[str, str] = {"name": name or tier_id, "id": tier_id}
    uri = str(tier.get("upgradeUri") or "").strip()
    if uri.startswith("https://"):
        out["upgradeUri"] = uri
    return out

_BTW_PROMPT_PREFIX = (
    "[Side question (/btw) — stay read-only: answer concisely using this conversation and "
    "read-only inspection only. Do not edit files, run mutating commands, start subagents, "
    "or schedule background tasks unless explicitly asked.]\n\n"
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


@dataclass(eq=False)
class _SubscriberEntry:
    callback: EventCallback
    session_getter: Callable[[], str | None] | None = None
    user_context: tuple[str, bool] | None = None


MAX_CACHED_IDLE_SESSIONS = 5


class ACPClient:
    """Manages a persistent `agy acp` subprocess and bridges ACP events."""

    _EFFORT_ALIASES = {
        "none": "none",
        "low": "low",
        "medium": "medium",
        "high": "high",
        "xhigh": "xhigh",
        "extra": "xhigh",
        "max": "xhigh",
    }

    def __init__(
        self,
        cwd: str = "/homeassistant",
        command: list[str] | None = None,
        env: dict[str, str] | None = None,
        default_mode: str = "default",
        clean_command: list[str] | None = None,
        meta_path: str | Path | None = None,
        allow_turbo: bool = False,
        settings_path: str | Path | None = None,
        notifier: Any = None,
    ) -> None:
        self.cwd = cwd
        self.allow_turbo = bool(allow_turbo)
        self.notifier = notifier
        self._view_checker: Callable[[str], bool] | None = None
        self._notify_tasks: set[asyncio.Task[Any]] = set()
        self.default_mode = default_mode
        if default_mode == "turbo" and not self.allow_turbo:
            logger.warning(
                "execution_mode is 'turbo' but allow_turbo_mode is false; starting safely in 'default' mode."
            )
            self.default_mode = "default"
        self._base_command = (
            [arg for arg in command if arg != "--dangerously-skip-permissions"]
            if command is not None
            else self._default_base_command()
        )
        self._turbo_active = (
            self.allow_turbo and self.default_mode == "turbo"
        ) or (command is not None and "--dangerously-skip-permissions" in command)
        self.command = self._build_command()
        self.env = env
        self.clean_command = clean_command
        self.meta_path: Path = self._resolve_meta_path(meta_path)
        self.settings_path: Path = self._resolve_settings_path(settings_path, env)
        self._session_meta: dict[str, dict[str, Any]] = self._load_session_meta()

        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()
        self._start_lock = asyncio.Lock()
        self._session_lock = asyncio.Lock()

        self._next_id = 1
        self._pending_requests: dict[Any, asyncio.Future[dict[str, Any]]] = {}
        self._pending_permissions: dict[str, PendingPermission] = {}
        self._subscribers: set[_SubscriberEntry] = set()

        # Runtime state synced to reconnecting mobile clients
        self.connected = False
        self.agent_info: dict[str, Any] = {}
        self.agent_capabilities: dict[str, Any] = {}
        self.auth_methods: list[dict[str, Any]] = []
        self.account_tier: dict[str, str] | None = None
        self.active_session_id: str | None = None
        self.session_title: str = ""
        self.modes: dict[str, Any] = {}
        self.models: dict[str, Any] = {}
        self.config_options: list[dict[str, Any]] = []
        self.available_commands: list[dict[str, Any]] = []
        self.usage: dict[str, Any] = {}
        self.auth_required: bool = False
        self.last_error: str | None = None

        # Per-session live state cache so background sessions keep updating without
        # triggering `session/load` (which causes `agy acp` to ForceStopCascadeTree).
        self._default_state = SessionState(session_id="")
        self._session_states: dict[str, SessionState] = {}
        self._loading_session_id: str | None = None
        self._running_tasks: dict[str, asyncio.Task[None]] = {}
        self._unread_sessions: set[str] = set()
        self._awaiting_input_sessions: set[str] = set()
        self._usage_probe_lock = asyncio.Lock()
        self._internal_usage_buffers: dict[str, list[str]] = {}
        self._internal_usage_events: dict[str, asyncio.Event] = {}
        self._btw_history: dict[str, list[BtwItem]] = {}
        self._btw_by_fork: dict[str, BtwItem] = {}
        self._btw_tasks: dict[str, asyncio.Task[None]] = {}

    def has_session_state(self, session_id: str | None) -> bool:
        return bool(session_id and session_id in self._session_states)

    def session_owner(self, session_id: str | None) -> str:
        if not session_id:
            return ""
        st = self._session_states.get(session_id)
        if st and st.owner_user_id:
            return st.owner_user_id
        meta = self._session_meta.get(session_id) or {}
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
                for sid in self._running_tasks.keys()
                if self.can_access_session(sid, user_id=user_id, is_admin=is_admin)
            ],
            "waitingSessionIds": self._waiting_session_ids(user_id=user_id, is_admin=is_admin),
            "unreadSessionIds": [
                sid
                for sid in self._unread_sessions
                if self.can_access_session(sid, user_id=user_id, is_admin=is_admin)
            ],
        }

    def _mark_asks_answered(self, st: SessionState) -> None:
        for item in st.timeline:
            if (
                item.get("type") == "tool_call"
                and "ask_question" in str(item.get("name") or "").lower()
                and item.get("toolCallId")
            ):
                st.answered_ask_ids.add(str(item["toolCallId"]))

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

    @staticmethod
    def _extract_tool_output_text(item: dict[str, Any]) -> str:
        parts: list[str] = []
        raw_out = item.get("rawOutput")
        if isinstance(raw_out, str):
            parts.append(raw_out)
        elif raw_out is not None:
            parts.append(str(raw_out))
        for blk in item.get("content") or []:
            if isinstance(blk, dict):
                if isinstance(blk.get("text"), str):
                    parts.append(blk["text"])
                inner = blk.get("content")
                if isinstance(inner, dict) and isinstance(inner.get("text"), str):
                    parts.append(inner["text"])
        return "\n".join(parts)

    def _track_background_activity(self, st: SessionState, item: dict[str, Any]) -> bool:
        """Detect background tasks, timers, and subagents from tool calls. Returns True if changed."""
        tc_name = str(item.get("name") or "").lower()
        tc_id = str(item.get("toolCallId") or "")
        args = item.get("args") if isinstance(item.get("args"), dict) else {}
        out_text = self._extract_tool_output_text(item)
        changed = False

        if "schedule" in tc_name and not args.get("IsDaemon"):
            dur = args.get("DurationSeconds")
            cron = args.get("CronExpression")
            prompt_hint = str(args.get("Prompt") or "").strip().splitlines()[0][:60] if args.get("Prompt") else ""
            if dur:
                try:
                    secs = int(dur)
                except (TypeError, ValueError):
                    secs = 0
                label = f"Timer ({secs}s)" + (f": {prompt_hint}" if prompt_hint else "")
                entry: dict[str, Any] = {
                    "id": tc_id or f"timer-{int(time.time())}",
                    "kind": "timer",
                    "label": label,
                    "startedAt": time.time(),
                    "fireAt": time.time() + secs if secs > 0 else None,
                }
            else:
                label = f"Schedule ({cron or 'cron'})" + (f": {prompt_hint}" if prompt_hint else "")
                entry = {
                    "id": tc_id or f"cron-{int(time.time())}",
                    "kind": "timer",
                    "label": label,
                    "startedAt": time.time(),
                    "fireAt": None,
                }
            if st.background_activities.get(entry["id"]) != entry:
                # Preserve original fireAt if already tracked on a tool_call_update
                if entry["id"] in st.background_activities:
                    entry["startedAt"] = st.background_activities[entry["id"]].get("startedAt", entry["startedAt"])
                    entry["fireAt"] = st.background_activities[entry["id"]].get("fireAt", entry["fireAt"])
                st.background_activities[entry["id"]] = entry
                changed = True

        elif "invoke_subagent" in tc_name:
            role = str(args.get("Role") or args.get("TypeName") or "Subagent").strip()
            conv_match = re.search(r'"conversationId"\s*:\s*"([^"]+)"', out_text)
            act_id = conv_match.group(1) if conv_match else (tc_id or f"sub-{role}")
            # Migrate temporary tc_id key once conversationId appears in output
            if conv_match and tc_id and tc_id in st.background_activities and act_id != tc_id:
                st.background_activities.pop(tc_id, None)
            entry = {
                "id": act_id,
                "kind": "subagent",
                "label": f"Subagent: {role}",
                "startedAt": st.background_activities.get(act_id, {}).get("startedAt", time.time()),
                "fireAt": None,
            }
            if st.background_activities.get(act_id) != entry:
                st.background_activities[act_id] = entry
                changed = True

        elif "run_command" in tc_name and "running as a background task" in out_text.lower():
            task_match = re.search(r"task id:\s*([^\s\n]+)", out_text, re.IGNORECASE)
            act_id = task_match.group(1) if task_match else (tc_id or f"task-{int(time.time())}")
            summary = str(args.get("toolSummary") or item.get("title") or "Background command").strip()[:70]
            entry = {
                "id": act_id,
                "kind": "task",
                "label": summary,
                "startedAt": st.background_activities.get(act_id, {}).get("startedAt", time.time()),
                "fireAt": None,
            }
            if st.background_activities.get(act_id) != entry:
                st.background_activities[act_id] = entry
                changed = True

        elif "manage_task" in tc_name and str(args.get("Action") or "").lower() == "kill":
            tid = str(args.get("TaskId") or "")
            if tid and tid in st.background_activities:
                st.background_activities.pop(tid, None)
                changed = True

        elif "manage_subagents" in tc_name:
            action = str(args.get("Action") or "").lower()
            if action == "kill_all":
                before = len(st.background_activities)
                st.background_activities = {
                    k: v for k, v in st.background_activities.items() if v.get("kind") != "subagent"
                }
                changed = len(st.background_activities) != before
            elif action == "kill":
                for cid in args.get("ConversationIds") or []:
                    if str(cid) in st.background_activities:
                        st.background_activities.pop(str(cid), None)
                        changed = True

        return changed

    async def _broadcast_session_statuses(self) -> None:
        if not self._subscribers:
            return
        dead: list[_SubscriberEntry] = []
        legacy_payload = {"type": "running_sessions", **self._session_status_payload()}
        for sub in list(self._subscribers):
            if sub.user_context is None:
                payload = legacy_payload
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

    def _active_state(self) -> SessionState:
        if self.active_session_id and self.active_session_id in self._session_states:
            return self._session_states[self.active_session_id]
        return self._default_state

    @property
    def timeline(self) -> list[dict[str, Any]]:
        return self._active_state().timeline

    @property
    def is_running(self) -> bool:
        return bool(self.active_session_id and self.active_session_id in self._running_tasks)

    @property
    def has_any_running(self) -> bool:
        return bool(self._running_tasks)

    def _prune_session_states(self) -> None:
        protected = {sid for sid in self._running_tasks}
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

    @staticmethod
    def _resolve_meta_path(meta_path: str | Path | None) -> Path:
        if meta_path is not None:
            return Path(meta_path)
        env_path = os.environ.get("AGY_SESSION_META_PATH", "").strip()
        if env_path:
            return Path(env_path)
        data_dir = Path("/data")
        if data_dir.is_dir() and os.access(data_dir, os.W_OK):
            return data_dir / "session_meta.json"
        return Path.home() / ".gemini" / "antigravity-mobile-meta.json"

    @staticmethod
    def _resolve_settings_path(
        settings_path: str | Path | None,
        env: dict[str, str] | None = None,
    ) -> Path:
        if settings_path is not None:
            return Path(settings_path)
        home = ((env or {}).get("HOME") or os.environ.get("HOME") or str(Path.home())).strip()
        return Path(home) / ".gemini" / "antigravity-cli" / "settings.json"

    def _read_default_model_setting(self) -> str:
        try:
            if not self.settings_path.is_file():
                return ""
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return str(data.get("model") or "").strip()
        except Exception as exc:
            logger.debug("Failed reading default model from %s: %s", self.settings_path, exc)
        return ""

    @classmethod
    def _parse_model_setting(cls, setting: str) -> tuple[str, str | None]:
        text = (setting or "").strip()
        if not text:
            return ("", None)
        m = re.match(r"^(?P<base>.+?)\s*\((?P<effort>[A-Za-z]+)\)\s*$", text)
        if m:
            effort_key = m.group("effort").strip().lower()
            if effort_key in cls._EFFORT_ALIASES:
                return (m.group("base").strip(), cls._EFFORT_ALIASES[effort_key])
        return (text, None)

    @staticmethod
    def _match_config_option(
        config_options: list[dict[str, Any]],
        config_id: str,
        target: str,
        aliases: dict[str, str] | None = None,
    ) -> tuple[str | None, str | None]:
        needle = (target or "").strip().lower()
        if not needle:
            return (None, None)
        needle_alt = aliases[needle].lower() if (aliases and needle in aliases) else needle
        for opt_group in config_options:
            if not isinstance(opt_group, dict) or opt_group.get("id") != config_id:
                continue
            current = opt_group.get("currentValue")
            current_s = str(current) if current is not None else None
            for choice in opt_group.get("options") or []:
                if not isinstance(choice, dict):
                    continue
                val = str(choice.get("value") or "")
                name = str(choice.get("name") or "")
                if val.lower() in (needle, needle_alt) or name.lower() in (needle, needle_alt):
                    return (current_s, val)
            return (current_s, None)
        return (None, None)

    async def _apply_default_model(
        self,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> None:
        raw_setting = self._read_default_model_setting()
        if not raw_setting:
            return
        base_model, desired_effort = self._parse_model_setting(raw_setting)
        if not base_model:
            return

        target_sid = session_id if user_id is not None else (session_id or self.active_session_id)
        if not target_sid:
            return
        st = self._state_for(target_sid)
        opts = st.config_options or self.config_options

        cur_model, matched_model = self._match_config_option(opts, "model", base_model)
        if matched_model is None and desired_effort is None:
            m = re.match(r"^(?P<base>.+?)-(?P<effort>low|medium|high|xhigh)$", base_model, re.IGNORECASE)
            if m:
                alt_base = m.group("base").strip()
                cur_model, matched_model = self._match_config_option(opts, "model", alt_base)
                if matched_model is not None:
                    desired_effort = m.group("effort").lower()

        if matched_model and matched_model != cur_model:
            try:
                await self.set_config_option(
                    "model",
                    matched_model,
                    session_id=target_sid,
                    user_id=user_id,
                    is_admin=is_admin,
                )
            except Exception:
                logger.warning("Failed to apply default model %s", matched_model)

        if desired_effort:
            opts = self._state_for(target_sid).config_options or self.config_options
            cur_effort, matched_effort = self._match_config_option(
                opts, "thought_level", desired_effort, aliases=self._EFFORT_ALIASES
            )
            if matched_effort and matched_effort != cur_effort:
                try:
                    await self.set_config_option(
                        "thought_level",
                        matched_effort,
                        session_id=target_sid,
                        user_id=user_id,
                        is_admin=is_admin,
                    )
                except Exception:
                    logger.warning("Failed to apply default effort %s", matched_effort)

    def _load_session_meta(self) -> dict[str, dict[str, Any]]:
        try:
            if self.meta_path.is_file():
                loaded = json.loads(self.meta_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    return {
                        str(k): dict(v)
                        for k, v in loaded.items()
                        if isinstance(v, dict)
                    }
        except Exception as exc:
            logger.warning("Failed reading session metadata %s: %s", self.meta_path, exc)
        return {}

    def _save_session_meta(self) -> None:
        try:
            self.meta_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.meta_path.with_suffix(".tmp")
            payload = json.dumps(self._session_meta, indent=2) + "\n"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(payload)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.meta_path)
        except Exception as exc:
            logger.warning("Failed saving session metadata %s: %s", self.meta_path, exc)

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
            return _artifacts.list_artifacts(sid, env=self.env)
        sid = session_id.strip() if session_id is not None else (self.active_session_id or "").strip()
        return _artifacts.list_artifacts(sid, env=self.env)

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
            return _artifacts.read_artifact(sid, name, env=self.env)
        sid = session_id.strip() if session_id is not None else (self.active_session_id or "").strip()
        return _artifacts.read_artifact(sid, name, env=self.env)

    def resolve_artifact_image(self, session_id: str, name: str) -> tuple[Path, str]:
        return _artifacts.resolve_artifact_image(session_id, name, env=self.env)

    def resolve_artifact_download(self, session_id: str, name: str) -> tuple[Path, str, str]:
        return _artifacts.resolve_artifact_download(session_id, name, env=self.env)

    def _custom_title(self, session_id: str | None) -> str | None:
        if not session_id:
            return None
        meta = self._session_meta.get(session_id)
        if not meta:
            return None
        title = str(meta.get("title") or "").strip()
        return title or None

    def _enrich_sessions(
        self,
        sessions: list[dict[str, Any]],
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> list[dict[str, Any]]:
        enriched: list[dict[str, Any]] = []
        for s in sessions:
            item = dict(s)
            sid = str(item.get("sessionId") or "")
            meta = self._session_meta.get(sid) or {}
            if meta.get("btwHidden") is True:
                continue
            if meta.get("deleted") is True and sid != self.active_session_id and sid not in self._running_tasks:
                continue
            if not self.can_access_session(sid, user_id=user_id, is_admin=is_admin):
                continue
            custom_title = str(meta.get("title") or "").strip()
            if custom_title:
                item["title"] = custom_title
            item["pinned"] = bool(meta.get("pinned", False))
            owner = str(meta.get("ownerUserId") or "").strip()
            if owner:
                item["ownerUserId"] = owner
            enriched.append(item)
        enriched.sort(key=lambda s: 0 if s.get("pinned") else 1)
        return enriched

    def _purge_orphan_session_artifacts(self, session_id: str) -> None:
        """Remove leftover brain/annotation/summary-DB entries when the conversation file is gone."""
        home_dir = Path((self.env or {}).get("HOME") or Path.home())
        base = home_dir / ".gemini" / "antigravity-cli"
        conv_dir = base / "conversations"
        if not base.is_dir():
            return
        # Only purge if the main conversation file is genuinely absent
        if (conv_dir / f"{session_id}.db").exists() or (conv_dir / f"{session_id}.pb").exists():
            return

        brain_dir = base / "brain" / session_id
        if brain_dir.is_dir():
            shutil.rmtree(brain_dir, ignore_errors=True)

        ann_dir = base / "annotations"
        if ann_dir.is_dir():
            for p in ann_dir.glob(f"{session_id}*"):
                try:
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        p.unlink(missing_ok=True)
                except Exception:
                    pass

        summary_db = base / "conversation_summaries.db"
        if summary_db.is_file():
            try:
                with sqlite3.connect(str(summary_db), timeout=2.0) as con:
                    for sql in (
                        "DELETE FROM conversation_summaries WHERE conversation_id = ?",
                        "DELETE FROM conversations_fts WHERE conversation_id = ?",
                        "DELETE FROM conversation_parents WHERE conversation_id = ? OR parent_id = ?",
                    ):
                        try:
                            params = (session_id, session_id) if sql.count("?") == 2 else (session_id,)
                            con.execute(sql, params)
                        except sqlite3.Error:
                            pass
                    con.commit()
            except Exception as exc:
                logger.debug("Orphan summary DB cleanup skipped for %s: %s", session_id, exc)

    @staticmethod
    def _default_base_command() -> list[str]:
        raw = os.environ.get("AGY_ACP_CMD", "").strip()
        if raw:
            return [arg for arg in shlex.split(raw) if arg != "--dangerously-skip-permissions"]
        return ["agy", "acp"]

    def _build_command(self) -> list[str]:
        cmd = list(self._base_command)
        if self._turbo_active and "--dangerously-skip-permissions" not in cmd:
            cmd.append("--dangerously-skip-permissions")
        return cmd

    def _agy_binary(self) -> str:
        return self.command[0] if self.command and os.path.basename(self.command[0]) == "agy" else "agy"

    def _default_clean_command(self) -> list[str]:
        if self.clean_command is not None:
            return list(self.clean_command)
        return [self._agy_binary(), "conversations", "clean", "--yes"]

    def _acp_supports_usage(self) -> bool:
        return any(
            isinstance(cmd, dict) and str(cmd.get("name") or "").strip().lower() == "usage"
            for cmd in self.available_commands
        )

    async def _run_acp_usage(
        self,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any] | None:
        """Query live session + quota usage via ACP `/usage` when the target session is idle.

        Returns `None` when ACP is disconnected, does not advertise `/usage`, the target
        session is missing/inaccessible/busy/loading, or the response cannot be parsed, so
        callers can fall back to `agy usage --json`.
        """
        if not self.connected or not self._acp_supports_usage():
            return None
        if user_id is not None:
            if not session_id:
                return None
            self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
            target_sid = session_id
        else:
            target_sid = session_id or self.active_session_id
        if not target_sid:
            return None

        async with self._usage_probe_lock:
            sid = target_sid
            if (
                not self.connected
                or not sid
                or sid in self._running_tasks
                or self._loading_session_id == sid
                or not self._acp_supports_usage()
            ):
                return None

            buf: list[str] = []
            done_event = asyncio.Event()
            self._internal_usage_buffers[sid] = buf
            self._internal_usage_events[sid] = done_event
            try:
                await self._request(
                    "session/prompt",
                    {"sessionId": sid, "prompt": [{"type": "text", "text": "/usage"}]},
                    timeout=10.0,
                )
            except Exception as exc:
                logger.debug("ACP /usage probe failed for session %s; falling back to CLI: %s", sid, exc)
                return None
            finally:
                self._internal_usage_buffers.pop(sid, None)
                self._internal_usage_events.pop(sid, None)
                done_event.set()

            st_usage = self._session_states[sid].usage if sid in self._session_states else self.usage
            raw_text = _BEARER_TOKEN_RE.sub(r"\1[REDACTED]", "".join(buf).strip())
            parsed = parse_acp_usage_markdown(raw_text, fallback_context=st_usage)
            if parsed is None:
                logger.debug("ACP /usage output was not recognized; falling back to CLI")
                return None

            if len(raw_text) > 12_000:
                raw_text = _truncate_str(raw_text, 12_000)

            if self.account_tier and "tier" not in parsed:
                parsed["tier"] = dict(self.account_tier)

            return {"command": "usage", "data": parsed, "text": raw_text}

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
        allowed: dict[str, list[str]] = {
            "usage": ["usage", "--json"],
            "mcp": ["mcp", "list"],
            "plugins": ["plugin", "list"],
            "changelog": ["changelog"],
        }
        if cmd_key not in allowed:
            raise ValueError(f"Unsupported CLI info command: {command_name}")

        if cmd_key == "usage":
            acp_usage = await self._run_acp_usage(
                session_id=session_id,
                user_id=user_id,
                is_admin=is_admin,
            )
            if acp_usage is not None:
                return acp_usage

        prefix = list(cli_prefix) if cli_prefix is not None else [self._agy_binary()]
        full_cmd = [*prefix, *allowed[cmd_key]]

        proc_env = os.environ.copy()
        if self.env:
            proc_env.update(self.env)

        try:
            proc = await asyncio.create_subprocess_exec(
                *full_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=proc_env,
            )
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=20.0)
        except asyncio.TimeoutError as exc:
            raise RuntimeError(f"Timed out running /{cmd_key}") from exc
        except FileNotFoundError as exc:
            raise RuntimeError(f"CLI binary not found: {full_cmd[0]}") from exc

        stdout_text = _BEARER_TOKEN_RE.sub(r"\1[REDACTED]", stdout_b.decode("utf-8", errors="replace").strip())
        stderr_text = _BEARER_TOKEN_RE.sub(r"\1[REDACTED]", stderr_b.decode("utf-8", errors="replace").strip())
        if proc.returncode != 0:
            raise RuntimeError(stderr_text or stdout_text or f"/{cmd_key} failed (exit {proc.returncode})")

        data: dict[str, Any] | None = None
        if cmd_key == "usage" and stdout_text.startswith("{"):
            try:
                parsed = json.loads(stdout_text)
                if isinstance(parsed, dict):
                    cmd_obj = parsed.get("command") or {}
                    data = cmd_obj.get("data") if isinstance(cmd_obj, dict) else None
                    if not data and "groups" in parsed:
                        data = parsed
                    if isinstance(parsed.get("response"), str) and parsed["response"].strip():
                        stdout_text = parsed["response"].strip()
            except json.JSONDecodeError:
                data = None

        if cmd_key == "usage":
            if session_id and self.can_access_session(session_id, user_id=user_id, is_admin=is_admin):
                ctx_raw = self._session_states[session_id].usage if session_id in self._session_states else {}
            elif user_id is not None:
                ctx_raw = {}
            else:
                ctx_raw = self.usage
            if isinstance(data, dict):
                data.setdefault("source", "cli")
                if "session" not in data:
                    ctx = _context_usage_dict(ctx_raw)
                    if ctx:
                        data["session"] = ctx
            else:
                ctx = _context_usage_dict(ctx_raw)
                if ctx:
                    data = {"source": "cli", "groups": [], "session": ctx}
            if isinstance(data, dict) and self.account_tier and "tier" not in data:
                data["tier"] = dict(self.account_tier)

        if len(stdout_text) > 12_000:
            stdout_text = _truncate_str(stdout_text, 12_000)

        return {"command": cmd_key, "data": data, "text": stdout_text}

    def subscribe(
        self,
        callback: EventCallback,
        *,
        session_getter: Callable[[], str | None] | None = None,
        user_context: tuple[str, bool] | None = None,
    ) -> Callable[[], None]:
        entry = _SubscriberEntry(
            callback=callback,
            session_getter=session_getter,
            user_context=user_context,
        )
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
        title = "Antigravity"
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

        task = asyncio.create_task(_send(), name="agy-notify")
        self._notify_tasks.add(task)
        task.add_done_callback(self._notify_tasks.discard)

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

    async def _broadcast_sessions_list(
        self,
        raw_sessions: list[dict[str, Any]],
        *,
        target_user_id: str | None = None,
    ) -> None:
        if not self._subscribers:
            return
        dead: list[_SubscriberEntry] = []
        legacy_payload = {"type": "sessions_list", "sessions": self._enrich_sessions(raw_sessions)}
        for sub in list(self._subscribers):
            if sub.user_context is None:
                payload = legacy_payload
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

    async def start(self) -> dict[str, Any]:
        """Spawn `agy acp` and perform the ACP initialize handshake."""
        async with self._start_lock:
            if self.connected and self._proc and self._proc.returncode is None:
                return {"agentInfo": self.agent_info, "connected": True}

            await self._cleanup_process()
            self.last_error = None

            proc_env = os.environ.copy()
            if self.env:
                proc_env.update(self.env)

            work_dir = self.cwd if os.path.isdir(self.cwd) else "/"
            logger.info("Starting ACP subprocess: %s (cwd=%s)", self.command, work_dir)
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    *self.command,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=work_dir,
                    env=proc_env,
                    limit=16 * 1024 * 1024,  # 16 MiB line buffer for large diffs/tool outputs
                )
            except FileNotFoundError as exc:
                self.last_error = f"Antigravity CLI not found ({self.command[0]}). Open the Terminal tab to install or sign in."
                await self._broadcast({"type": "status", "connected": False, "error": self.last_error})
                raise RuntimeError(self.last_error) from exc

            self._reader_task = asyncio.create_task(self._read_stdout(), name="acp-stdout")
            self._stderr_task = asyncio.create_task(self._read_stderr(), name="acp-stderr")

            try:
                init_res = await self._request(
                    "initialize",
                    {
                        "protocolVersion": 1,
                        "clientCapabilities": {
                            "fs": {"readTextFile": False, "writeTextFile": False},
                            "terminal": False,
                        },
                        "clientInfo": {
                            "name": "Antigravity Mobile HA",
                            "version": "1.0.0",
                        },
                    },
                    timeout=20.0,
                )
            except Exception as exc:
                self.last_error = f"ACP initialize failed: {exc}"
                await self._cleanup_process()
                raise

            self.agent_info = init_res.get("agentInfo") or {}
            self.agent_capabilities = init_res.get("agentCapabilities") or {}
            self.auth_methods = init_res.get("authMethods") or []
            self.connected = True
            self.auth_required = False
            logger.info("Connected to %s %s", self.agent_info.get("name"), self.agent_info.get("version"))
            await self._broadcast(
                {
                    "type": "status",
                    "connected": True,
                    "agentInfo": self.agent_info,
                }
            )
            return init_res

    async def stop(self) -> None:
        await self._cleanup_process()

    async def restart(self) -> dict[str, Any]:
        await self._cleanup_process()
        self.active_session_id = None
        self.account_tier = None
        self._session_states.clear()
        self._btw_history.clear()
        self._btw_by_fork.clear()
        self._default_state = SessionState(session_id="")
        self._pending_permissions.clear()
        return await self.start()

    async def _cleanup_process(self) -> None:
        self.connected = False
        self._loading_session_id = None
        self.available_commands = []
        self._internal_usage_buffers.clear()
        for ev in list(self._internal_usage_events.values()):
            ev.set()
        self._internal_usage_events.clear()
        for task in list(self._running_tasks.values()):
            if not task.done():
                task.cancel()
        self._running_tasks.clear()
        for task in list(self._btw_tasks.values()):
            if not task.done():
                task.cancel()
        self._btw_tasks.clear()
        for task in list(self._notify_tasks):
            if not task.done():
                task.cancel()
        self._notify_tasks.clear()
        for btw in list(self._btw_by_fork.values()):
            if btw.status == "running":
                btw.status = "cancelled"
        self._unread_sessions.clear()
        self._awaiting_input_sessions.clear()
        self._session_states.clear()

        for fut in self._pending_requests.values():
            if not fut.done():
                fut.set_exception(ConnectionError("ACP process closed"))
        self._pending_requests.clear()

        for task in (self._reader_task, self._stderr_task):
            if task and not task.done():
                task.cancel()
        self._reader_task = None
        self._stderr_task = None

        if self._proc:
            proc = self._proc
            self._proc = None
            if proc.returncode is None:
                try:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=3.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

    async def _write_json(self, payload: dict[str, Any]) -> None:
        if not self._proc or not self._proc.stdin or self._proc.returncode is not None:
            raise ConnectionError("ACP subprocess is not running")
        data = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        async with self._write_lock:
            self._proc.stdin.write(data)
            await self._proc.stdin.drain()

    async def _request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = 60.0,
    ) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending_requests[req_id] = fut

        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params

        try:
            await self._write_json(msg)
            if timeout is not None:
                return await asyncio.wait_for(fut, timeout=timeout)
            return await fut
        except Exception:
            self._pending_requests.pop(req_id, None)
            raise

    async def _notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        await self._write_json(msg)

    async def _read_stderr(self) -> None:
        assert self._proc and self._proc.stderr
        try:
            while True:
                line = await self._proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip()
                if text:
                    logger.debug("[agy acp stderr] %s", text)
                    low = text.lower()
                    if "authentication required" in low or "not authenticated" in low or "sign in" in low:
                        self.auth_required = True
                        await self._broadcast({"type": "auth_required", "message": text})
        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("Error reading ACP stderr")

    async def _read_stdout(self) -> None:
        assert self._proc and self._proc.stdout
        try:
            while True:
                raw = await self._proc.stdout.readline()
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    logger.warning("Non-JSON line from ACP stdout: %s", text[:200])
                    continue
                await self._handle_incoming(msg)
        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("Error reading ACP stdout")
        finally:
            was_connected = self.connected
            self.connected = False
            self._running_tasks.clear()
            for fut in self._pending_requests.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("ACP subprocess exited"))
            self._pending_requests.clear()
            if was_connected:
                logger.warning("ACP subprocess exited unexpectedly")
                await self._broadcast(
                    {
                        "type": "status",
                        "connected": False,
                        "error": "Antigravity ACP process exited. Tap Reconnect to restart.",
                    }
                )

    async def _handle_incoming(self, msg: dict[str, Any]) -> None:
        # 1. Server-initiated RPC request (has both id and method)
        if "id" in msg and "method" in msg:
            method = msg["method"]
            rpc_id = msg["id"]
            params = msg.get("params") or {}
            if method == "session/request_permission":
                await self._handle_permission_request(rpc_id, params)
            else:
                logger.warning("Unsupported server RPC request: %s", method)
                await self._write_json(
                    {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {"code": -32601, "message": f"Method not supported: {method}"},
                    }
                )
            return

        # 2. Response to our outgoing request
        if "id" in msg:
            req_id = msg["id"]
            fut = self._pending_requests.pop(req_id, None)
            if fut and not fut.done():
                if "error" in msg and msg["error"] is not None:
                    err = msg["error"]
                    err_msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                    err_code = err.get("code") if isinstance(err, dict) else None
                    if err_code == -32000 or "auth" in err_msg.lower() or "login" in err_msg.lower():
                        self.auth_required = True
                    fut.set_exception(RuntimeError(err_msg))
                else:
                    fut.set_result(msg.get("result") or {})
            return

        # 3. Server notification
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "session/update":
            await self._handle_session_update(params)

    async def _handle_permission_request(self, rpc_id: Any, params: dict[str, Any]) -> None:
        session_id = params.get("sessionId") or self.active_session_id or ""
        btw = self._btw_by_fork.get(session_id) if session_id else None
        if btw is not None and not btw.promoted:
            # CLI-style /btw: never pop competing permission modals; auto-deny approval prompts
            # so read-only allowed tools run seamlessly and /btw stays non-intrusive.
            options = params.get("options") or []
            reject_id: str | None = None
            for opt in options:
                if not isinstance(opt, dict):
                    continue
                kind = str(opt.get("kind") or "").lower()
                opt_id = str(opt.get("optionId") or "")
                if kind in ("reject_once", "reject", "deny", "reject_always") or (
                    opt_id and ("reject" in opt_id.lower() or "deny" in opt_id.lower())
                ):
                    reject_id = opt_id
                    if kind == "reject_once":
                        break
            if reject_id:
                result: dict[str, Any] = {"outcome": {"outcome": "selected", "optionId": reject_id}}
            else:
                result = {"outcome": {"outcome": "cancelled"}}
            await self._write_json({"jsonrpc": "2.0", "id": rpc_id, "result": result})

            tc = params.get("toolCall") or {}
            tool_name = str(tc.get("name") or tc.get("title") or tc.get("kind") or "tool").strip()
            if tool_name and tool_name not in btw.denied_tools:
                btw.denied_tools.append(tool_name)
            tc_id = str(tc.get("toolCallId") or "")
            if tc_id:
                for t in btw.tools:
                    if t.get("toolCallId") == tc_id:
                        t["status"] = "denied"
                        break
            await self._emit_session_event(
                btw.parent_session_id,
                {
                    "type": "btw_tool",
                    "btwId": btw.btw_id,
                    "parentSessionId": btw.parent_session_id,
                    "tools": list(btw.tools),
                    "deniedTools": list(btw.denied_tools),
                },
            )
            return

        req_id = str(uuid.uuid4())
        perm = PendingPermission(
            request_id=req_id,
            rpc_id=rpc_id,
            session_id=session_id,
            params=params,
        )
        self._pending_permissions[req_id] = perm
        await self._emit_session_event(
            session_id or self.active_session_id,
            {"type": "permission_request", "permission": perm.to_dict()},
        )
        await self._broadcast_session_statuses()
        self._notify_attention("Needs approval", session_id, "attention")

    async def respond_permission(
        self,
        request_id: str,
        option_id: str | None = None,
        cancelled: bool = False,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> bool:
        perm = self._pending_permissions.get(request_id)
        if not perm:
            return False
        if perm.session_id:
            self.require_session_access(perm.session_id, user_id=user_id, is_admin=is_admin)
        self._pending_permissions.pop(request_id, None)

        if cancelled or not option_id:
            result = {"outcome": {"outcome": "cancelled"}}
        else:
            result = {"outcome": {"outcome": "selected", "optionId": option_id}}

        await self._write_json({"jsonrpc": "2.0", "id": perm.rpc_id, "result": result})
        await self._emit_session_event(
            perm.session_id or self.active_session_id,
            {
                "type": "permission_resolved",
                "requestId": request_id,
                "optionId": option_id,
                "cancelled": cancelled,
            },
        )
        await self._broadcast_session_statuses()
        return True

    async def _handle_btw_update(self, btw: BtwItem, update: dict[str, Any]) -> None:
        kind = update.get("sessionUpdate")

        if kind == "agent_message_chunk":
            content = update.get("content") or {}
            text = content.get("text", "") if content.get("type") == "text" else ""
            if text:
                if len(btw.answer) < MAX_TEXT_ITEM_CHARS:
                    btw.answer += text
                    if len(btw.answer) > MAX_TEXT_ITEM_CHARS:
                        btw.answer = _truncate_str(btw.answer, MAX_TEXT_ITEM_CHARS)
                await self._emit_session_event(
                    btw.parent_session_id,
                    {
                        "type": "btw_chunk",
                        "btwId": btw.btw_id,
                        "parentSessionId": btw.parent_session_id,
                        "text": text,
                    },
                )
            return

        if kind in ("tool_call", "tool_call_update"):
            tc_id = str(update.get("toolCallId") or "")
            raw_name = str(update.get("name") or update.get("title") or update.get("kind") or "").strip()
            raw_title = str(update.get("title") or raw_name or "Tool").strip()
            status = str(update.get("status") or ("completed" if kind == "tool_call_update" else "in_progress"))
            existing = next((t for t in btw.tools if tc_id and t.get("toolCallId") == tc_id), None)
            if existing is None:
                if len(btw.tools) < 40:
                    btw.tools.append(
                        {
                            "toolCallId": tc_id or f"btw-tc-{len(btw.tools) + 1}",
                            "name": raw_name or raw_title,
                            "title": _truncate_str(raw_title, 120),
                            "status": status,
                        }
                    )
            else:
                if raw_name:
                    existing["name"] = raw_name
                if raw_title:
                    existing["title"] = _truncate_str(raw_title, 120)
                if existing.get("status") != "denied":
                    existing["status"] = status
            await self._emit_session_event(
                btw.parent_session_id,
                {
                    "type": "btw_tool",
                    "btwId": btw.btw_id,
                    "parentSessionId": btw.parent_session_id,
                    "tools": list(btw.tools),
                    "deniedTools": list(btw.denied_tools),
                },
            )
            return

    async def _handle_session_update(self, params: dict[str, Any]) -> None:
        session_id = params.get("sessionId") or self.active_session_id
        if session_id:
            btw = self._btw_by_fork.get(session_id)
            if btw is not None and not btw.promoted:
                await self._handle_btw_update(btw, params.get("update") or {})
                return

        if session_id and session_id in self._session_states:
            st = self._session_states[session_id]
        elif not self.active_session_id or session_id == self.active_session_id:
            st = self._active_state()
        else:
            return

        is_active = (not self.active_session_id) or (session_id == self.active_session_id)
        should_emit = self._loading_session_id != session_id

        update = params.get("update") or {}
        kind = update.get("sessionUpdate")

        if kind == "current_mode_update":
            mode_id = update.get("currentModeId")
            if mode_id:
                st.modes["currentModeId"] = mode_id
                self._sync_mode_config_option(mode_id, state_obj=st, update_active=is_active)
                if is_active:
                    self.modes["currentModeId"] = mode_id
            modes_payload = copy.deepcopy(st.modes) if st.modes else copy.deepcopy(self.modes)
            await self._emit_session_event(
                session_id,
                {"type": "mode_update", "currentModeId": mode_id, "modes": modes_payload},
            )
            return

        if kind == "config_option_update":
            opts = update.get("configOptions")
            if isinstance(opts, list):
                st.config_options = opts
                if is_active:
                    self.config_options = opts
            await self._emit_session_event(
                session_id,
                {"type": "config_update", "configOptions": copy.deepcopy(st.config_options or self.config_options)},
            )
            return

        if kind == "available_commands_update":
            cmds = update.get("availableCommands")
            if isinstance(cmds, list):
                self.available_commands = cmds
            await self._emit_session_event(
                session_id,
                {"type": "commands_update", "commands": self.available_commands},
            )
            return

        if kind == "usage_update":
            usage_obj = {
                "used": update.get("used", 0),
                "size": update.get("size", 0),
            }
            st.usage = usage_obj
            if is_active:
                self.usage = usage_obj
            await self._emit_session_event(session_id, {"type": "usage_update", "usage": usage_obj})
            return

        if kind == "session_info_update":
            custom = self._custom_title(session_id)
            if custom:
                st.title = custom
                if is_active:
                    self.session_title = custom
            elif "title" in update and update["title"]:
                st.title = update["title"]
                if is_active:
                    self.session_title = update["title"]
            await self._emit_session_event(
                session_id,
                {"type": "session_info", "title": st.title, "sessionId": session_id},
            )
            return

        # Timeline content events (always accumulated into per-session state,
        # only streamed live to WS clients when viewing that session)
        if kind == "user_message_chunk":
            content = update.get("content") or {}
            text = content.get("text", "") if content.get("type") == "text" else ""
            if text:
                self._mark_asks_answered(st)
                if session_id:
                    self._awaiting_input_sessions.discard(session_id)
                ts = None if self._loading_session_id == session_id else _utc_now_iso()
                item_ts = self._append_text_item("user", text, state=st, timestamp=ts)
                if should_emit:
                    payload: dict[str, Any] = {"type": "user_chunk", "text": text}
                    if item_ts:
                        payload["timestamp"] = item_ts
                    await self._emit_session_event(session_id, payload)
            return

        if kind == "agent_thought_chunk":
            content = update.get("content") or {}
            text = content.get("text", "") if content.get("type") == "text" else ""
            if text:
                self._append_text_item("thought", text, state=st)
                if should_emit:
                    await self._emit_session_event(session_id, {"type": "thought_chunk", "text": text})
            return

        if kind == "agent_message_chunk":
            content = update.get("content") or {}
            text = content.get("text", "") if content.get("type") == "text" else ""
            msg_id = str(update.get("messageId") or update.get("message_id") or "").strip() or None
            if text:
                if session_id and session_id in self._internal_usage_buffers:
                    self._internal_usage_buffers[session_id].append(text)
                    return
                ts = None if self._loading_session_id == session_id else _utc_now_iso()
                item_ts, item_msg_id = self._append_text_item(
                    "assistant",
                    text,
                    state=st,
                    timestamp=ts,
                    message_id=msg_id,
                    return_meta=True,
                )
                if should_emit:
                    payload: dict[str, Any] = {"type": "assistant_chunk", "text": text}
                    if item_ts:
                        payload["timestamp"] = item_ts
                    if item_msg_id:
                        payload["messageId"] = item_msg_id
                    await self._emit_session_event(session_id, payload)
            return

        if kind in ("tool_call", "tool_call_update"):
            is_steps, step_entries = self._extract_steps_update(update, state=st)
            if is_steps:
                if step_entries:
                    compacted = self._upsert_plan(step_entries, state=st)
                    if should_emit:
                        await self._emit_session_event(session_id, {"type": "plan_update", "entries": compacted})
                return
            item = self._upsert_tool_call(update, state=st)
            tc_name = str(item.get("name") or "").lower()
            tc_id = str(item.get("toolCallId") or "")
            if "ask_question" in tc_name:
                if session_id and kind == "tool_call" and tc_id not in st.answered_ask_ids:
                    newly_waiting = session_id not in self._awaiting_input_sessions
                    self._awaiting_input_sessions.add(session_id)
                    if self._loading_session_id != session_id:
                        await self._broadcast_session_statuses()
                        if newly_waiting:
                            self._notify_attention("Needs your answer", session_id, "attention")
            elif session_id and session_id in self._awaiting_input_sessions:
                self._mark_asks_answered(st)
                self._awaiting_input_sessions.discard(session_id)
                if self._loading_session_id != session_id:
                    await self._broadcast_session_statuses()
            if self._loading_session_id != session_id and self._track_background_activity(st, item):
                await self._emit_session_event(
                    session_id,
                    {
                        "type": "background_update",
                        "sessionId": session_id,
                        "backgroundActivities": list(st.background_activities.values()),
                    },
                )
            if should_emit:
                await self._emit_session_event(session_id, {"type": "tool_call", "toolCall": item})
            return

        if kind == "plan":
            entries = update.get("entries") or []
            compacted = self._upsert_plan(entries, state=st)
            if should_emit:
                await self._emit_session_event(session_id, {"type": "plan_update", "entries": compacted})
            return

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
            # If ACP attaches a distinct messageId, start a separate assistant bubble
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

    def _extract_steps_update(
        self,
        update: dict[str, Any],
        state: SessionState | None = None,
    ) -> tuple[bool, list[dict[str, Any]] | None]:
        st = state or self._active_state()
        tc_id = str(update.get("toolCallId") or "")
        name = str(update.get("name") or "").lower()
        title = str(update.get("title") or "").lower()

        raw_args = update.get("args") or update.get("rawInput")
        parsed_args: dict[str, Any] | None = None
        if isinstance(raw_args, dict):
            parsed_args = raw_args
        elif isinstance(raw_args, str) and raw_args.strip().startswith("{"):
            try:
                loaded = json.loads(raw_args)
                if isinstance(loaded, dict):
                    parsed_args = loaded
            except json.JSONDecodeError:
                parsed_args = None

        steps_list = parsed_args.get("steps") if isinstance(parsed_args, dict) else None
        has_valid_steps = (
            isinstance(steps_list, list)
            and len(steps_list) > 0
            and all(isinstance(s, dict) and "title" in s for s in steps_list)
        )
        is_steps = (
            (tc_id and tc_id in st.steps_tool_call_ids)
            or "update_steps" in name
            or "update_steps" in title
            or has_valid_steps
        )
        if not is_steps:
            return False, None

        if tc_id:
            st.steps_tool_call_ids.add(tc_id)

        if not has_valid_steps:
            return True, None

        status_map = {
            "done": "completed",
            "completed": "completed",
            "in_progress": "in_progress",
            "pending": "pending",
            "skipped": "skipped",
            "failed": "failed",
        }
        entries: list[dict[str, Any]] = []
        for s in steps_list:
            raw_status = str(s.get("status") or "pending").lower()
            entries.append(
                {
                    "content": str(s.get("title") or ""),
                    "status": status_map.get(raw_status, "pending"),
                }
            )
        return True, entries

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

    def _upsert_tool_call(
        self,
        update: dict[str, Any],
        state: SessionState | None = None,
    ) -> dict[str, Any]:
        st = state or self._active_state()
        tc_id = update.get("toolCallId") or str(uuid.uuid4())
        existing = st.tool_call_index.get(tc_id)

        if existing is None:
            existing = {
                "type": "tool_call",
                "toolCallId": tc_id,
                "name": update.get("name") or "",
                "title": _truncate_str(str(update.get("title") or update.get("name") or "Tool call"), 500),
                "kind": update.get("kind") or "other",
                "status": update.get("status") or "in_progress",
                "args": _compact_value(update.get("args") or update.get("rawInput") or {}),
                "content": _compact_value(update.get("content") or []),
                "locations": _compact_value(update.get("locations") or [], limit=500),
                "rawOutput": _compact_value(update.get("rawOutput")),
            }
            st.timeline.append(existing)
            st.tool_call_index[tc_id] = existing
            self._trim_timeline(st)
        else:
            for field_name in ("name", "kind", "status"):
                if update.get(field_name):
                    existing[field_name] = update[field_name]
            if update.get("title"):
                existing["title"] = _truncate_str(str(update["title"]), 500)
            if update.get("args") or update.get("rawInput"):
                existing["args"] = _compact_value(update.get("args") or update.get("rawInput"))
            if update.get("content"):
                existing["content"] = _compact_value(update["content"])
            if update.get("locations"):
                existing["locations"] = _compact_value(update["locations"], limit=500)
            if "rawOutput" in update and update["rawOutput"] is not None:
                existing["rawOutput"] = _compact_value(update["rawOutput"])
        return existing

    # ------------------------------------------------------------------
    # High-level session operations
    # ------------------------------------------------------------------

    async def ensure_connected(self) -> None:
        if not self.connected or not self._proc or self._proc.returncode is not None:
            await self.start()

    async def list_sessions(
        self,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> list[dict[str, Any]]:
        await self.ensure_connected()
        res = await self._request("session/list", {"cwd": self.cwd}, timeout=20.0)
        return self._enrich_sessions(res.get("sessions") or [], user_id=user_id, is_admin=is_admin)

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

        meta = dict(self._session_meta.get(sid) or {})
        if pinned:
            meta["pinned"] = True
        else:
            meta.pop("pinned", None)
        if meta:
            self._session_meta[sid] = meta
        else:
            self._session_meta.pop(sid, None)
        self._save_session_meta()

        await self.ensure_connected()
        res = await self._request("session/list", {"cwd": self.cwd}, timeout=20.0)
        raw_sessions = res.get("sessions") or []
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

        clean_title = " ".join((title or "").split())[:120]
        meta = dict(self._session_meta.get(sid) or {})
        if clean_title:
            meta["title"] = clean_title
        else:
            meta.pop("title", None)
        if meta:
            self._session_meta[sid] = meta
        else:
            self._session_meta.pop(sid, None)
        self._save_session_meta()

        await self.ensure_connected()
        res = await self._request("session/list", {"cwd": self.cwd}, timeout=20.0)
        raw_sessions = res.get("sessions") or []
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
                sid,
                {"type": "session_info", "title": effective_title, "sessionId": sid},
            )
        await self._broadcast_sessions_list(raw_sessions, target_user_id=user_id)
        return sessions

    async def new_session(
        self,
        mode_id: str | None = None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        async with self._session_lock:
            return await self._new_session_locked(
                mode_id=mode_id,
                user_id=user_id,
                is_admin=is_admin,
            )

    async def _new_session_locked(
        self,
        mode_id: str | None = None,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        uid = ""
        if user_id is not None:
            uid = user_id.strip()
            if not uid:
                raise PermissionError("User identity is required")
        await self.ensure_connected()

        # Keep any in-flight turns on previous sessions running in the background
        res = await self._request(
            "session/new",
            {"cwd": self.cwd, "mcpServers": []},
            timeout=30.0,
        )
        new_sid = res.get("sessionId")
        update_active = user_id is None
        if new_sid:
            st = SessionState(session_id=new_sid, title="New Chat", owner_user_id=uid)
            self._session_states[new_sid] = st
            if update_active:
                self.active_session_id = new_sid
            if uid:
                meta = dict(self._session_meta.get(new_sid) or {})
                meta["ownerUserId"] = uid
                self._session_meta[new_sid] = meta
                self._save_session_meta()
        if update_active:
            self.usage = {}
            self.session_title = "New Chat"
        self._apply_session_metadata(res, fallback_session_id=new_sid, update_active=update_active)
        self._prune_session_states()

        st_modes = (
            self._session_states[new_sid].modes
            if new_sid and new_sid in self._session_states and self._session_states[new_sid].modes
            else self.modes
        )
        desired_mode = mode_id or self.default_mode
        if new_sid and desired_mode and desired_mode != st_modes.get("currentModeId"):
            avail = {m.get("id") for m in st_modes.get("availableModes", [])}
            if desired_mode in avail:
                try:
                    await self.set_mode(
                        desired_mode,
                        session_id=new_sid,
                        user_id=user_id,
                        is_admin=is_admin,
                    )
                except Exception:
                    logger.warning("Failed to apply default mode %s", desired_mode)

        await self._apply_default_model(
            session_id=new_sid,
            user_id=user_id,
            is_admin=is_admin,
        )

        snap = self.snapshot(session_id=new_sid, user_id=user_id, is_admin=is_admin)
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

            if sid in self._running_tasks:
                await self.cancel_turn(session_id=sid)

            if deleting_active or sid in self._running_tasks:
                session_caps = (
                    self.agent_capabilities.get("sessionCapabilities")
                    or self.agent_capabilities.get("session_capabilities")
                    or {}
                )
                if isinstance(session_caps, dict) and "close" in session_caps:
                    try:
                        await self._request("session/close", {"sessionId": sid}, timeout=10.0)
                    except Exception as exc:
                        logger.debug("session/close before delete ignored: %s", exc)

            self._session_states.pop(sid, None)
            self._unread_sessions.discard(sid)
            self._awaiting_input_sessions.discard(sid)
            if sid in self._session_meta:
                self._session_meta.pop(sid, None)
                self._save_session_meta()
            if deleting_active:
                self.active_session_id = None
                self.usage = {}
                self.session_title = "New Chat"

            cmd = [*self._default_clean_command(), sid]
            proc_env = os.environ.copy()
            if self.env:
                proc_env.update(self.env)

            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=proc_env,
                )
                stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=30.0)
            except asyncio.TimeoutError as exc:
                raise RuntimeError("Timed out deleting conversation") from exc
            except FileNotFoundError as exc:
                raise RuntimeError(f"Delete command not found: {cmd[0]}") from exc

            if proc.returncode != 0:
                err_msg = (
                    stderr_b.decode("utf-8", errors="replace").strip()
                    or stdout_b.decode("utf-8", errors="replace").strip()
                    or f"Failed to delete conversation (exit {proc.returncode})"
                )
                if "not found" not in err_msg.lower():
                    raise RuntimeError(err_msg)
                logger.info("Conversation %s already missing from CLI store (%s); cleaning ghost entry.", sid, err_msg)

            self._purge_orphan_session_artifacts(sid)

            # Clean up any unpromoted /btw forks spawned from this deleted parent session
            parent_btws = self._btw_history.pop(sid, [])
            for btw in parent_btws:
                if not btw.promoted:
                    self._btw_by_fork.pop(btw.fork_session_id, None)
                    task = self._btw_tasks.pop(btw.btw_id, None)
                    if task and not task.done():
                        task.cancel()
                    asyncio.create_task(self._purge_btw_fork(btw.fork_session_id))

            res_list = await self._request("session/list", {"cwd": self.cwd}, timeout=20.0)
            raw_sessions = res_list.get("sessions") or []

            # If ACP cached the deleted session in memory, recycle ACP cleanly when idle
            if any(s.get("sessionId") == sid for s in raw_sessions) and not self.has_any_running:
                prev_active = self.active_session_id
                prev_title = self.session_title
                prev_owner = self.session_owner(prev_active) if prev_active else ""
                await self.restart()
                if prev_active and prev_active != sid:
                    st = SessionState(
                        session_id=prev_active,
                        title=prev_title or "Conversation",
                        owner_user_id=prev_owner,
                    )
                    self._session_states[prev_active] = st
                    self.active_session_id = prev_active
                    try:
                        self._loading_session_id = prev_active
                        res = await self._request(
                            "session/load",
                            {"sessionId": prev_active, "cwd": self.cwd, "mcpServers": []},
                            timeout=30.0,
                        )
                        self.session_title = prev_title
                        st.title = prev_title
                        self._apply_session_metadata(res, fallback_session_id=prev_active)
                    finally:
                        self._loading_session_id = None
                    await self._broadcast({"type": "state_sync", "state": self.snapshot()}, legacy_only=True)
                res_list = await self._request("session/list", {"cwd": self.cwd}, timeout=20.0)
                raw_sessions = res_list.get("sessions") or []

            # If ACP still reports a ghost entry (e.g. from jetbox_summaries_proto.pb or active turn),
            # persist a tombstone so it disappears immediately and never resurrects across restarts.
            if any(s.get("sessionId") == sid for s in raw_sessions):
                self._session_meta[sid] = {"deleted": True}
                self._save_session_meta()
            elif sid in self._session_meta:
                self._session_meta.pop(sid, None)
                self._save_session_meta()

            sessions = self._enrich_sessions(raw_sessions, user_id=user_id, is_admin=is_admin)

            if deleting_active and not self.active_session_id and user_id is None:
                await self._new_session_locked()

            await self._broadcast_sessions_list(raw_sessions, target_user_id=user_id)
            return sessions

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
        session_id = sid
        update_active = user_id is None
        async with self._session_lock:
            await self.ensure_connected()
            self._unread_sessions.discard(session_id)

            # If this session is already warm in memory (especially if currently running!),
            # switch straight to its live state WITHOUT calling `session/load` on ACP,
            # because `agy acp`'s `session/load` triggers ForceStopCascadeTree on active runs.
            existing = self._session_states.get(session_id)
            custom_title = self._custom_title(session_id)
            owner_uid = self.session_owner(session_id)
            if existing is not None:
                existing.last_accessed = time.time()
                if owner_uid and not existing.owner_user_id:
                    existing.owner_user_id = owner_uid
                if custom_title:
                    existing.title = custom_title
                elif title and existing.title in ("", "New Chat", "Conversation"):
                    existing.title = title
                if update_active:
                    self.active_session_id = session_id
                    self.session_title = existing.title or title or "Conversation"
                    self.usage = existing.usage
                    if existing.modes:
                        self.modes = existing.modes
                    if existing.models:
                        self.models = existing.models
                    if existing.config_options:
                        self.config_options = existing.config_options
                self._prune_session_states()
                snap = self.snapshot(session_id=session_id, user_id=user_id, is_admin=is_admin)
                await self._broadcast({"type": "state_sync", "state": snap}, legacy_only=(user_id is not None))
                return snap

            st = SessionState(
                session_id=session_id,
                title=custom_title or title or "Conversation",
                owner_user_id=owner_uid,
            )
            self._session_states[session_id] = st
            if update_active:
                self.active_session_id = session_id
                self.session_title = st.title
                self.usage = {}
            self._loading_session_id = session_id
            try:
                res = await self._request(
                    "session/load",
                    {"sessionId": session_id, "cwd": self.cwd, "mcpServers": []},
                    timeout=90.0,
                )
                self._apply_session_metadata(
                    res,
                    fallback_session_id=session_id,
                    update_active=update_active,
                )
                _artifacts.backfill_timeline_timestamps(session_id, st.timeline, env=self.env)
            except Exception:
                self._session_states.pop(session_id, None)
                raise
            finally:
                self._loading_session_id = None

            self._prune_session_states()
            snap = self.snapshot(session_id=session_id, user_id=user_id, is_admin=is_admin)
            await self._broadcast({"type": "state_sync", "state": snap}, legacy_only=(user_id is not None))
            return snap

    def _apply_session_metadata(
        self,
        res: dict[str, Any],
        fallback_session_id: str | None = None,
        update_active: bool = True,
    ) -> None:
        sid = res.get("sessionId") or fallback_session_id
        if update_active:
            self.active_session_id = sid
        st = self._session_states.get(sid) if sid else None
        if "modes" in res and isinstance(res["modes"], dict):
            if update_active or not self.modes:
                self.modes = res["modes"]
            if st is not None:
                st.modes = res["modes"]
        if "models" in res and isinstance(res["models"], dict):
            if update_active or not self.models:
                self.models = res["models"]
            if st is not None:
                st.models = res["models"]
        if "configOptions" in res and isinstance(res["configOptions"], list):
            if update_active or not self.config_options:
                self.config_options = res["configOptions"]
            if st is not None:
                st.config_options = res["configOptions"]
        tier = _extract_safe_tier(res)
        if tier:
            self.account_tier = tier

    async def fork_session(
        self,
        session_id: str | None = None,
        *,
        message_id: str | None = None,
        title: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        """Fork an existing conversation (optionally after a specific assistant `messageId`)."""
        await self.ensure_connected()
        target_sid = session_id if user_id is not None else (session_id or self.active_session_id)
        if not target_sid:
            raise ValueError("No conversation selected to fork")
        self.require_session_access(target_sid, user_id=user_id, is_admin=is_admin)

        params: dict[str, Any] = {
            "sessionId": target_sid,
            "cwd": self.cwd,
            "mcpServers": [],
        }
        clean_mid = (message_id or "").strip()
        if clean_mid:
            params["_meta"] = {"jetbrains": {"air": {"fork": {"messageId": clean_mid}}}}

        try:
            fork_res = await self._request("session/fork", params, timeout=20.0)
        except Exception as exc:
            msg = str(exc)
            if "not supported" in msg.lower() or "method not found" in msg.lower() or "-32601" in msg:
                raise RuntimeError("Your agy CLI version does not support conversation forking (requires agy 1.5.23+).") from exc
            raise RuntimeError(f"Could not fork conversation: {msg}") from exc

        fork_sid = str(fork_res.get("sessionId") or "").strip()
        if not fork_sid:
            raise RuntimeError("ACP session/fork did not return a sessionId")

        tier = _extract_safe_tier(fork_res)
        if tier:
            self.account_tier = tier

        parent_st = self._session_states.get(target_sid)
        parent_title = (
            (self._custom_title(target_sid) or (parent_st.title if parent_st else "") or self.session_title or "Conversation")
            .strip()
        )
        fork_title = (title or "").strip() or (
            parent_title if parent_title.endswith("(fork)") else f"{parent_title[:56]} (fork)"
        )

        meta = self._session_meta.setdefault(fork_sid, {})
        meta.pop("btwHidden", None)
        meta.pop("deleted", None)
        meta["title"] = fork_title
        owner_uid = self.session_owner(target_sid) or (user_id.strip() if user_id is not None else "")
        if owner_uid:
            meta["ownerUserId"] = owner_uid
        self._save_session_meta()

        snap = await self.load_session(
            fork_sid,
            title=fork_title,
            user_id=user_id,
            is_admin=is_admin,
        )
        res_list = await self._request("session/list", {"cwd": self.cwd}, timeout=20.0)
        raw_sessions = res_list.get("sessions") or []
        await self._broadcast_sessions_list(raw_sessions, target_user_id=user_id)
        sessions = self._enrich_sessions(raw_sessions, user_id=user_id, is_admin=is_admin)
        return {"sessionId": fork_sid, "snapshot": snap, "sessions": sessions}

    def _sync_mode_config_option(
        self,
        mode_id: str,
        state_obj: SessionState | None = None,
        update_active: bool = True,
    ) -> None:
        def _patch(opts: list[dict[str, Any]]) -> None:
            for opt in opts:
                if isinstance(opt, dict) and opt.get("id") == "mode":
                    opt["currentValue"] = mode_id

        if update_active and isinstance(self.config_options, list):
            _patch(self.config_options)
        st = state_obj or (self._session_states.get(self.active_session_id) if self.active_session_id else None)
        if st is not None:
            st.modes["currentModeId"] = mode_id
            if isinstance(st.config_options, list):
                _patch(st.config_options)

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
        st = self._state_for(target_sid)
        is_active = target_sid == self.active_session_id

        if mode_id == "turbo":
            if not self.allow_turbo:
                raise RuntimeError(
                    "Turbo mode is disabled. Enable allow_turbo_mode in Home Assistant app Configuration."
                )
            if self._turbo_active:
                res = await self._request(
                    "session/set_mode",
                    {"sessionId": target_sid, "modeId": "default"},
                    timeout=15.0,
                )
                if is_active:
                    self.modes["currentModeId"] = "default"
                self._sync_mode_config_option("default", state_obj=st, update_active=is_active)
                modes_payload = copy.deepcopy(st.modes) if st.modes else copy.deepcopy(self.modes)
                await self._emit_session_event(
                    target_sid,
                    {"type": "mode_update", "currentModeId": "default", "modes": modes_payload, "turboMode": True},
                )
                return res

            if self.has_any_running:
                raise RuntimeError("Wait for running conversations to finish before enabling Turbo mode.")
            prev_title = st.title or self.session_title
            self._turbo_active = True
            self.command = self._build_command()
            await self.restart()
            if target_sid:
                await self.load_session(target_sid, title=prev_title, user_id=user_id, is_admin=is_admin)
            else:
                await self.new_session(user_id=user_id, is_admin=is_admin)
            return {"turboMode": True}

        # Switching out of Turbo into Default or Accept Edits requires restarting ACP without the flag
        if self._turbo_active and mode_id != "plan":
            if self.has_any_running:
                raise RuntimeError("Wait for running conversations to finish before disabling Turbo mode.")
            prev_title = st.title or self.session_title
            self._turbo_active = False
            self.command = self._build_command()
            await self.restart()
            if target_sid:
                await self.load_session(target_sid, title=prev_title, user_id=user_id, is_admin=is_admin)
            else:
                await self.new_session(user_id=user_id, is_admin=is_admin)
            st = self._state_for(target_sid)
            is_active = target_sid == self.active_session_id
            if mode_id != "default" and target_sid:
                res = await self._request(
                    "session/set_mode",
                    {"sessionId": target_sid, "modeId": mode_id},
                    timeout=15.0,
                )
                if is_active:
                    self.modes["currentModeId"] = mode_id
                self._sync_mode_config_option(mode_id, state_obj=st, update_active=is_active)
                modes_payload = copy.deepcopy(st.modes) if st.modes else copy.deepcopy(self.modes)
                await self._emit_session_event(
                    target_sid,
                    {"type": "mode_update", "currentModeId": mode_id, "modes": modes_payload, "turboMode": False},
                )
                return res
            return {"turboMode": False}

        res = await self._request(
            "session/set_mode",
            {"sessionId": target_sid, "modeId": mode_id},
            timeout=15.0,
        )
        if is_active:
            self.modes["currentModeId"] = mode_id
        self._sync_mode_config_option(mode_id, state_obj=st, update_active=is_active)
        modes_payload = copy.deepcopy(st.modes) if st.modes else copy.deepcopy(self.modes)
        await self._emit_session_event(
            target_sid,
            {"type": "mode_update", "currentModeId": mode_id, "modes": modes_payload, "turboMode": self._turbo_active},
        )
        return res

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
        res = await self._request(
            "session/set_config_option",
            {"sessionId": target_sid, "configId": config_id, "value": value},
            timeout=15.0,
        )
        opts = res.get("configOptions")
        if isinstance(opts, list):
            if target_sid == self.active_session_id or user_id is None:
                self.config_options = opts
            st = self._session_states.get(target_sid)
            if st is not None:
                st.config_options = opts
            await self._emit_session_event(
                target_sid,
                {"type": "config_update", "configOptions": copy.deepcopy(opts)},
            )
        return res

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
                sid = created.get("sessionId")
        else:
            if session_id:
                sid = session_id
            else:
                if not self.active_session_id:
                    await self.new_session()
                sid = self.active_session_id

        if not sid:
            raise RuntimeError("No active session")
        clean_attachments = _normalize_prompt_attachments(images=images, attachments=attachments)
        if not text and not clean_attachments:
            return {"queued": False, "sessionId": sid}

        st = self._session_states.setdefault(
            sid,
            SessionState(
                session_id=sid,
                title=self.session_title or "New Chat",
                owner_user_id=self.session_owner(sid) or (user_id or ""),
            ),
        )
        st.last_accessed = time.time()

        # If an internal `/usage` probe is mid-flight on this session (~0.5s), wait for it
        # to finish so we never send overlapping `session/prompt` RPCs on the same sessionId.
        probe_ev = self._internal_usage_events.get(sid)
        if probe_ev is not None:
            try:
                await asyncio.wait_for(probe_ev.wait(), timeout=12.0)
            except asyncio.TimeoutError:
                pass

        # If this session is already processing a turn, queue the follow-up message
        if sid in self._running_tasks:
            entry = {
                "id": str(uuid.uuid4()),
                "text": text,
                "images": [a for a in clean_attachments if a.get("kind") == "image"],
                "attachments": clean_attachments,
            }
            st.queued_prompts.append(entry)
            serialized = self._serialize_queue(st)
            await self._emit_session_event(
                sid,
                {"type": "queue_update", "sessionId": sid, "queuedPrompts": serialized},
            )
            return {"queued": True, "id": entry["id"], "queuedPrompts": serialized, "sessionId": sid}

        await self._start_turn_for_session(sid, text, clean_attachments)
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
        if target_sid not in self._session_states:
            return []
        st = self._session_states[target_sid]
        if item_id:
            st.queued_prompts = [q for q in st.queued_prompts if q.get("id") != item_id]
        else:
            st.queued_prompts.clear()
        serialized = self._serialize_queue(st)
        await self._emit_session_event(
            target_sid,
            {"type": "queue_update", "sessionId": target_sid, "queuedPrompts": serialized},
        )
        return serialized

    async def _start_turn_for_session(
        self,
        sid: str,
        text: str,
        attachments: list[dict[str, Any]] | None = None,
    ) -> None:
        normalized = _normalize_prompt_attachments(attachments=attachments)
        blocks: list[dict[str, Any]] = []
        if text:
            blocks.append({"type": "text", "text": text})
        for att in normalized:
            blk = _attachment_to_acp_block(att)
            if blk is not None:
                blocks.append(blk)
        if not blocks:
            return

        st = self._session_states.setdefault(
            sid,
            SessionState(
                session_id=sid,
                title=self.session_title or "New Chat",
                owner_user_id=self.session_owner(sid),
            ),
        )
        st.last_accessed = time.time()
        self._mark_asks_answered(st)
        st.background_activities.clear()
        self._unread_sessions.discard(sid)
        self._awaiting_input_sessions.discard(sid)

        # Record user turn immediately in timeline and notify clients
        user_item: dict[str, Any] = {"type": "user", "text": text, "timestamp": _utc_now_iso()}
        if normalized:
            img_meta = [
                {"mimeType": att.get("mimeType", "image/jpeg"), "name": att.get("name", "image")}
                for att in normalized
                if att.get("kind") == "image"
            ]
            if img_meta:
                user_item["images"] = img_meta
            user_item["attachments"] = [
                {
                    "kind": att.get("kind", "file"),
                    "mimeType": att.get("mimeType", ""),
                    "name": att.get("name", "attachment"),
                }
                for att in normalized
            ]
        st.timeline.append(user_item)
        self._trim_timeline(st)

        async def _run_turn() -> None:
            try:
                res = await self._request(
                    "session/prompt",
                    {"sessionId": sid, "prompt": blocks},
                    timeout=None,
                )
                self._running_tasks.pop(sid, None)
                st.background_activities.clear()
                stop_reason = res.get("stopReason", "end_turn")

                # Automatically dispatch next queued prompt if turn completed normally
                if stop_reason != "cancelled" and st.queued_prompts and self.connected:
                    next_q = st.queued_prompts.pop(0)
                    await self._emit_session_event(
                        sid,
                        {
                            "type": "queue_update",
                            "sessionId": sid,
                            "queuedPrompts": self._serialize_queue(st),
                        },
                    )
                    await self._start_turn_for_session(
                        sid,
                        str(next_q.get("text") or ""),
                        next_q.get("attachments") or next_q.get("images") or [],
                    )
                    return

                viewed = self._is_session_viewed(sid)
                if not viewed and sid not in self._awaiting_input_sessions:
                    self._unread_sessions.add(sid)
                await self._broadcast_session_statuses()
                if sid not in self._awaiting_input_sessions:
                    self._notify_attention("Finished", sid, "finish")
                await self._emit_session_event(
                    sid,
                    {"type": "background_update", "sessionId": sid, "backgroundActivities": []},
                )
                await self._emit_session_event(
                    sid,
                    {
                        "type": "turn_end",
                        "sessionId": sid,
                        "stopReason": stop_reason,
                        "usage": res.get("usage"),
                    },
                )
            except asyncio.CancelledError:
                self._running_tasks.pop(sid, None)
                st.background_activities.clear()
                await self._broadcast_session_statuses()
                await self._emit_session_event(
                    sid,
                    {"type": "background_update", "sessionId": sid, "backgroundActivities": []},
                )
                await self._emit_session_event(
                    sid,
                    {"type": "turn_end", "sessionId": sid, "stopReason": "cancelled"},
                )
            except Exception as exc:
                self._running_tasks.pop(sid, None)
                st.background_activities.clear()
                viewed = self._is_session_viewed(sid)
                if not viewed:
                    self._unread_sessions.add(sid)
                await self._broadcast_session_statuses()
                self._notify_attention("Failed", sid, "failure")
                err_text = str(exc)
                logger.warning("Prompt failed on session %s: %s", sid, err_text)
                if self.auth_required or "auth" in err_text.lower() or "sign in" in err_text.lower():
                    self.auth_required = True
                    await self._broadcast({"type": "auth_required", "message": err_text})
                await self._emit_session_event(
                    sid,
                    {"type": "background_update", "sessionId": sid, "backgroundActivities": []},
                )
                await self._emit_session_event(
                    sid,
                    {"type": "turn_error", "sessionId": sid, "error": err_text},
                )

        task = asyncio.create_task(_run_turn(), name=f"acp-prompt-{sid[:8]}")
        self._running_tasks[sid] = task
        await self._emit_session_event(sid, {"type": "turn_start", "sessionId": sid, "userItem": user_item})
        await self._broadcast_session_statuses()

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
        # Cancel any pending permissions for this session so the turn can unwind immediately
        for req_id, perm in list(self._pending_permissions.items()):
            if perm.session_id == target_sid or (not perm.session_id and user_id is None):
                try:
                    await self.respond_permission(
                        req_id,
                        cancelled=True,
                        user_id=user_id if perm.session_id else None,
                        is_admin=is_admin,
                    )
                except Exception:
                    pass
        try:
            await self._notify("session/cancel", {"sessionId": target_sid})
        except Exception:
            logger.exception("Failed sending session/cancel")

    # ------------------------------------------------------------------
    # Side Questions (/btw) via native ACP session/fork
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

    async def _close_fork_quietly(self, fork_sid: str) -> None:
        if not self.connected or not fork_sid:
            return
        try:
            await self._request("session/close", {"sessionId": fork_sid}, timeout=5.0)
        except Exception as exc:
            logger.debug("session/close for /btw fork %s ignored: %s", fork_sid, exc)

    async def _purge_btw_fork(self, fork_sid: str) -> None:
        """Best-effort background cleanup for evicted/discarded unpromoted /btw forks."""
        sid = (fork_sid or "").strip()
        if not _SESSION_ID_RE.match(sid):
            return
        await self._close_fork_quietly(sid)
        if sid in self._session_meta:
            self._session_meta[sid]["deleted"] = True
            self._session_meta[sid]["btwHidden"] = True
            self._save_session_meta()
        cmd = [*self._default_clean_command(), sid]
        proc_env = os.environ.copy()
        if self.env:
            proc_env.update(self.env)
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=proc_env,
            )
            await asyncio.wait_for(proc.communicate(), timeout=20.0)
        except Exception as exc:
            logger.debug("Cleanup of /btw fork %s ignored: %s", sid, exc)
        self._purge_orphan_session_artifacts(sid)

    async def start_btw(
        self,
        question: str,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        """Run a read-only `/btw` side question in a parallel fork of the active conversation."""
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
                parent_sid = created.get("sessionId")
        else:
            if session_id:
                parent_sid = session_id
            else:
                if not self.active_session_id:
                    await self.new_session()
                parent_sid = self.active_session_id
        if not parent_sid:
            raise RuntimeError("No active session")

        existing_items = self._btw_history.setdefault(parent_sid, [])
        if any(b.status == "running" for b in existing_items):
            raise RuntimeError("A /btw side question is already running. Stop it or wait for it to finish.")

        try:
            fork_res = await self._request(
                "session/fork",
                {"sessionId": parent_sid, "cwd": self.cwd, "mcpServers": []},
                timeout=15.0,
            )
        except Exception as exc:
            msg = str(exc)
            if "not supported" in msg.lower() or "method not found" in msg.lower() or "-32601" in msg:
                raise RuntimeError("Your agy CLI version does not support /btw (requires agy 1.5.23+).") from exc
            raise RuntimeError(f"Could not fork conversation for /btw: {msg}") from exc

        fork_sid = str(fork_res.get("sessionId") or "").strip()
        if not fork_sid:
            raise RuntimeError("ACP session/fork did not return a sessionId")

        # Keep ephemeral /btw forks hidden from the Conversations sidebar unless promoted
        meta = self._session_meta.setdefault(fork_sid, {})
        meta["btwHidden"] = True
        owner_uid = self.session_owner(parent_sid) or (user_id.strip() if user_id is not None else "")
        if owner_uid:
            meta["ownerUserId"] = owner_uid
        self._save_session_meta()

        item = BtwItem(
            btw_id=str(uuid.uuid4()),
            parent_session_id=parent_sid,
            fork_session_id=fork_sid,
            question=clean_q,
        )
        self._btw_by_fork[fork_sid] = item
        existing_items.append(item)

        # Bound per-session /btw history and clean up oldest unpromoted forks
        while len(existing_items) > MAX_BTW_PER_SESSION:
            evicted = existing_items.pop(0)
            if not evicted.promoted:
                self._btw_by_fork.pop(evicted.fork_session_id, None)
                asyncio.create_task(self._purge_btw_fork(evicted.fork_session_id))

        async def _run_btw() -> None:
            try:
                res = await self._request(
                    "session/prompt",
                    {
                        "sessionId": fork_sid,
                        "prompt": [{"type": "text", "text": _BTW_PROMPT_PREFIX + clean_q}],
                    },
                    timeout=None,
                )
                stop_reason = str(res.get("stopReason") or "end_turn")
                if item.status == "running":
                    item.status = "cancelled" if stop_reason == "cancelled" else "done"
            except asyncio.CancelledError:
                if item.status == "running":
                    item.status = "cancelled"
            except Exception as exc:
                logger.warning("/btw %s failed: %s", item.btw_id[:8], exc)
                item.status = "error"
                item.error = str(exc)
            finally:
                self._btw_tasks.pop(item.btw_id, None)
                await self._close_fork_quietly(fork_sid)
                await self._emit_session_event(
                    item.parent_session_id,
                    {
                        "type": "btw_end",
                        "parentSessionId": item.parent_session_id,
                        "item": item.to_dict(),
                    },
                )

        task = asyncio.create_task(_run_btw(), name=f"acp-btw-{item.btw_id[:8]}")
        self._btw_tasks[item.btw_id] = task

        await self._emit_session_event(
            parent_sid,
            {
                "type": "btw_start",
                "parentSessionId": parent_sid,
                "item": item.to_dict(),
            },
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
        """Cancel a running `/btw` side question without affecting the main conversation."""
        target: BtwItem | None = None
        if btw_id:
            target = self._find_btw(btw_id)
            if target is not None:
                self.require_session_access(
                    target.parent_session_id,
                    user_id=user_id,
                    is_admin=is_admin,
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
        if self.connected and target.fork_session_id:
            try:
                await self._notify("session/cancel", {"sessionId": target.fork_session_id})
            except Exception as exc:
                logger.debug("session/cancel for /btw fork ignored: %s", exc)
        return True

    async def promote_btw(
        self,
        btw_id: str,
        *,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        """Promote a completed `/btw` fork into a regular conversation and switch to it."""
        item = self._find_btw(btw_id)
        if item is None:
            raise ValueError("Side question not found")
        self.require_session_access(item.parent_session_id, user_id=user_id, is_admin=is_admin)
        if item.status == "running":
            raise RuntimeError("Wait for /btw to finish (or stop it) before continuing as a chat.")

        fork_sid = item.fork_session_id
        title = item.question.splitlines()[0].strip()[:64] or "Side Question"
        item.promoted = True
        self._btw_by_fork.pop(fork_sid, None)

        meta = self._session_meta.setdefault(fork_sid, {})
        meta.pop("btwHidden", None)
        meta.pop("deleted", None)
        owner_uid = self.session_owner(item.parent_session_id) or (user_id.strip() if user_id is not None else "")
        if owner_uid:
            meta["ownerUserId"] = owner_uid
        if not meta.get("title"):
            meta["title"] = title
        self._save_session_meta()

        snap = await self.load_session(
            fork_sid,
            title=meta.get("title") or title,
            user_id=user_id,
            is_admin=is_admin,
        )
        res_list = await self._request("session/list", {"cwd": self.cwd}, timeout=20.0)
        raw_sessions = res_list.get("sessions") or []
        await self._broadcast_sessions_list(raw_sessions, target_user_id=user_id)
        sessions = self._enrich_sessions(raw_sessions, user_id=user_id, is_admin=is_admin)
        return {"sessionId": fork_sid, "snapshot": snap, "sessions": sessions}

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

    def get_older_history(
        self,
        before_offset: int,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> dict[str, Any]:
        target_sid = session_id if user_id is not None else (session_id or self.active_session_id)
        if target_sid:
            self.require_session_access(target_sid, user_id=user_id, is_admin=is_admin)
            st = self._state_for(target_sid)
        elif user_id is not None:
            return {"items": [], "timelineOffset": 0, "timelineTotal": 0}
        else:
            st = self._active_state()
        items, new_offset = self._window_timeline(
            end_index=before_offset,
            max_items=HISTORY_PAGE_MAX_ITEMS,
            max_bytes=HISTORY_PAGE_MAX_BYTES,
            state=st,
        )
        return {
            "items": items,
            "timelineOffset": new_offset,
            "timelineTotal": len(st.timeline),
        }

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
            modes_obj = st.modes or self.modes
            models_obj = st.models or self.models
            config_opts = st.config_options or self.config_options
            return {
                "connected": self.connected,
                "agentInfo": self.agent_info,
                "accountTier": copy.deepcopy(self.account_tier) if self.account_tier else None,
                "workingDir": self.cwd,
                "sessionId": target_sid,
                "title": st.title if target_sid else "New Chat",
                "modes": copy.deepcopy(modes_obj),
                "allowTurbo": self.allow_turbo,
                "turboMode": self._turbo_active,
                "models": copy.deepcopy(models_obj),
                "configOptions": copy.deepcopy(config_opts),
                "availableCommands": self.available_commands,
                "usage": copy.deepcopy(st.usage) if target_sid else {},
                "isRunning": bool(target_sid and target_sid in self._running_tasks),
                **self._session_status_payload(user_id=user_id, is_admin=is_admin),
                "authRequired": self.auth_required,
                "lastError": self.last_error,
                "timeline": window,
                "timelineOffset": offset,
                "timelineTotal": len(st.timeline),
                "queuedPrompts": self._serialize_queue(st) if target_sid else [],
                "backgroundActivities": list(st.background_activities.values()) if target_sid else [],
                "btwItems": [
                    b.to_dict()
                    for b in self._btw_history.get(target_sid, [])
                ] if target_sid else [],
                "pendingPermissions": [
                    p.to_dict()
                    for p in self._pending_permissions.values()
                    if target_sid and p.session_id == target_sid
                ],
            }

        target_sid = session_id or self.active_session_id
        st = self._state_for(target_sid) if session_id else self._active_state()
        window, offset = self._window_timeline(state=st)
        return {
            "connected": self.connected,
            "agentInfo": self.agent_info,
            "accountTier": dict(self.account_tier) if self.account_tier else None,
            "workingDir": self.cwd,
            "sessionId": target_sid,
            "title": st.title if session_id else self.session_title,
            "modes": st.modes or self.modes,
            "allowTurbo": self.allow_turbo,
            "turboMode": self._turbo_active,
            "models": st.models or self.models,
            "configOptions": st.config_options or self.config_options,
            "availableCommands": self.available_commands,
            "usage": st.usage if session_id else self.usage,
            "isRunning": (target_sid in self._running_tasks) if target_sid else False,
            **self._session_status_payload(),
            "authRequired": self.auth_required,
            "lastError": self.last_error,
            "timeline": window,
            "timelineOffset": offset,
            "timelineTotal": len(st.timeline),
            "queuedPrompts": self._serialize_queue(st),
            "backgroundActivities": list(st.background_activities.values()),
            "btwItems": [
                b.to_dict()
                for b in self._btw_history.get(target_sid or "", [])
            ],
            "pendingPermissions": [
                p.to_dict()
                for p in self._pending_permissions.values()
                if not p.session_id or p.session_id == target_sid
            ],
        }
