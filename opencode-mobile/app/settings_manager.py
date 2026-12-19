"""Read and change OpenCode settings and add-on options for the Settings screen.

Three sources are covered:

* ``/data/.config/opencode/opencode.json`` — OpenCode's global config. Only keys
  that the add-on does not own can be changed; every other key is preserved.
* ``/data/options.json`` — the Home Assistant add-on options. Changes are sent to
  the Supervisor API (``POST /addons/self/options``) so HA stays the source of truth.
* OpenCode's HTTP API — MCP servers, plugins, skills, commands, sessions, usage,
  compaction and reload. All calls go through the adapter/client transport.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shlex
import time
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlsplit

import oc_config
from app_integrations import AppIntegrationManager, validate_allowed_apps, validate_app_slug
from notifier import normalize_notify_service, parse_notify_services

logger = logging.getLogger("opencode.settings")

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_BEARER_TOKEN_RE = re.compile(r"(?i)(Bearer\s+)[^\s\"']+")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}=.{0,2000}$")
_HEADER_RE = re.compile(r"^[A-Za-z0-9-]{1,64}:\s?.{1,4000}$")
_MODEL_ENTRY_RE = re.compile(r"^[^/#\s]+/[^#\s]+(?:#[^#\s]+)?$")
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,127}$")
_PERCENT_RE = re.compile(r"^([1-9]\d?(\.\d+)?)%$")

MAX_LIST_ITEMS = 500
DEFAULT_MODEL_RESTRICTIONS_PATH = "/data/model_restrictions.json"
OPENAI_COMPAT_PACKAGE = "@opencode/ai/providers/openai-compatible"
CUSTOM_PROVIDER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

# Add-on option keys and their types, mirroring config.yaml's schema.
ADDON_OPTION_TYPES: dict[str, Any] = {
    "opencode_auto_update": bool,
    "working_directory": str,
    "execution_mode": ("default", "accept-edits", "plan", "auto"),
    "allow_full_auto": bool,
    "enable_safety_hooks": bool,
    "auto_backup_before_edit": bool,
    "backup_retention_days": int,
    "ha_mcp": bool,
    "enable_terminal_tab": bool,
    "allowed_non_admin_users": list,
    "allowed_apps": list,
    "per_user_chats": bool,
    "notify_service": str,
    "notify_services": list,
    "notify_on_finish": bool,
    "notify_on_failure": bool,
    "notify_on_attention": bool,
    "notify_only_when_away": bool,
    "notify_title": str,
    "event_token": str,
}

SECRET_ADDON_OPTIONS = {"event_token"}

# Security boundaries that must be opted into from Home Assistant's App Configuration tab.
HA_ONLY_ADDON_OPTIONS = {"allow_full_auto", "enable_terminal_tab", "allowed_non_admin_users"}

CONVERSATION_AGES = {"7d": 7, "30d": 30, "90d": 90, "180d": 180}


class SettingsError(ValueError):
    """A settings change was rejected (bad input or a failed HTTP/Supervisor call)."""


def _clean_output(text: str) -> str:
    text = _ANSI_RE.sub("", text or "")
    return _BEARER_TOKEN_RE.sub(r"\1[REDACTED]", text).strip()


def _mask_url(url: str) -> str:
    """Show scheme, host and path, hiding query strings and long secret-looking path parts."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if not parts.scheme or not parts.netloc:
        return url
    segments = []
    for seg in parts.path.split("/"):
        if len(seg) >= 20 and re.fullmatch(r"[A-Za-z0-9_\-]+", seg):
            segments.append("…")
        else:
            segments.append(seg)
    return f"{parts.scheme}://{parts.netloc}{'/'.join(segments)}"


def _oc_error_message(status: int, body: Any) -> str:
    detail = ""
    if isinstance(body, dict):
        detail = str(body.get("message") or body.get("error") or body.get("_tag") or "")
    elif body:
        detail = str(body)
    detail = _clean_output(" ".join(detail.split()))[:300]
    return f"OpenCode rejected the request (HTTP {status})" + (f": {detail}" if detail else "")


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    payload = json.dumps(data, indent=2) + "\n"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _restrictions_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    return Path(os.environ.get("MODEL_RESTRICTIONS_PATH") or DEFAULT_MODEL_RESTRICTIONS_PATH)


def load_model_restrictions(path: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """Read `/data/model_restrictions.json` fresh; malformed files give an empty map."""
    try:
        loaded = json.loads(_restrictions_path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    if not isinstance(loaded, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for user_id, record in loaded.items():
        if not isinstance(user_id, str) or not user_id.strip() or not isinstance(record, dict):
            continue
        raw_entries = record.get("entries")
        entries = (
            [e.strip() for e in raw_entries if isinstance(e, str) and e.strip()]
            if isinstance(raw_entries, list)
            else []
        )
        out[user_id.strip()] = {"name": str(record.get("name") or "").strip(), "entries": entries}
    return out


def save_model_restrictions(
    records: dict[str, dict[str, Any]],
    path: str | Path | None = None,
) -> None:
    _write_json_atomic(_restrictions_path(path), records)


def _validate_permission_rules(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        raise SettingsError("permissions must be a list of rules")
    rules: list[dict[str, str]] = []
    for rule in value:
        if not isinstance(rule, dict):
            raise SettingsError("each permission rule must be an object")
        action = str(rule.get("action") or "").strip()
        resource = str(rule.get("resource") or "").strip()
        effect = str(rule.get("effect") or "").strip()
        if not action or not resource or len(action) > 64 or len(resource) > 500:
            raise SettingsError("permission rules need an action and a resource")
        if effect not in ("allow", "ask", "deny"):
            raise SettingsError("permission effect must be allow, ask or deny")
        rules.append({"action": action, "resource": resource, "effect": effect})
    return rules


def _validate_model_entries(value: Any, field: str = "entries") -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_LIST_ITEMS:
        raise SettingsError(f"{field} must be a list")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise SettingsError(f"{field} entries must be text")
        entry = item.strip()
        if not entry:
            continue
        if len(entry) > 200 or not _MODEL_ENTRY_RE.match(entry):
            raise SettingsError(f"Invalid model entry '{entry}'. Use provider/model or provider/model#effort.")
        if entry not in out:
            out.append(entry)
    return out


HttpPoster = Callable[[str, dict[str, Any] | None], Awaitable[tuple[int, Any]]]
HttpGet = Callable[[str], Awaitable[tuple[int, Any]]]
OcApi = Callable[[str, str, dict[str, Any] | None], Awaitable[tuple[int, Any]]]


class SettingsManager:
    OPENCODE_EDITABLE_KEYS = ("model", "share", "snapshots", "compaction", "tool_output", "permissions")

    def __init__(
        self,
        *,
        options_path: str | Path = "/data/options.json",
        config_dir: str | Path | None = None,
        config_path: str | Path | None = None,
        model_restrictions_path: str | Path | None = None,
        supervisor_url: str = "http://supervisor",
        supervisor_token: str | None = None,
        http_post: HttpPoster | None = None,
        http_get: HttpGet | None = None,
        oc_api: OcApi | None = None,
        oc_url: str | None = None,
        oc_password: str | None = None,
        http_client: Any = None,
        oc_client: Any = None,
        notifier: Any = None,
        app_mgr: AppIntegrationManager | None = None,
    ) -> None:
        self.options_path = Path(options_path)
        self.config_path = (
            Path(config_path)
            if config_path is not None
            else Path(os.environ.get("OC_CONFIG_PATH") or oc_config.CONFIG_PATH)
        )
        self._config_dir = Path(config_dir) if config_dir is not None else None
        self.model_restrictions_path = _restrictions_path(model_restrictions_path)
        self.supervisor_url = supervisor_url.rstrip("/")
        self.supervisor_token = (
            supervisor_token
            if supervisor_token is not None
            else os.environ.get("SUPERVISOR_TOKEN", "").strip()
        )
        self.oc_client = oc_client
        self._oc_api = oc_api
        self.oc_url = (
            oc_url
            or os.environ.get("OC_URL")
            or os.environ.get("OPENCODE_URL")
            or "http://127.0.0.1:4096"
        ).rstrip("/")
        self.oc_password = (
            oc_password
            if oc_password is not None
            else (os.environ.get("OC_PASSWORD") or os.environ.get("OPENCODE_PASSWORD") or "")
        )
        self._http_client = http_client
        self._http_post = http_post or self._default_http_post
        self._http_get = http_get or self._default_http_get
        self.notifier = notifier
        self.app_mgr = app_mgr or AppIntegrationManager(
            config_dir=self.config_dir,
            config_path=self.config_path,
            supervisor_url=self.supervisor_url,
            supervisor_token=self.supervisor_token,
        )
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------

    @property
    def config_dir(self) -> Path:
        if self._config_dir is not None:
            return self._config_dir
        return Path(os.environ.get("OPENCODE_CONFIG_DIR") or self.config_path.parent)

    # ------------------------------------------------------------------
    # OpenCode config (non add-on-owned keys)
    # ------------------------------------------------------------------

    def opencode_settings(self) -> dict[str, Any]:
        cfg = oc_config.load_config(self.config_path)
        addon_keys = set(oc_config.ADDON_KEYS)
        model = cfg.get("model")
        if isinstance(model, dict):
            pid = str(model.get("providerID") or "").strip()
            mid = str(model.get("model") or "").strip()
            variant = str(model.get("variant") or "").strip()
            model_str = f"{pid}/{mid}#{variant}" if pid and mid and variant else f"{pid}/{mid}" if pid and mid else ""
        else:
            model_str = str(model or "")
        compaction = cfg.get("compaction") if isinstance(cfg.get("compaction"), dict) else {}
        tool_output = cfg.get("tool_output") if isinstance(cfg.get("tool_output"), dict) else {}
        return {
            "model": model_str,
            "permissions": oc_config.strip_baseline(cfg.get("permissions") or []),
            "share": str(cfg.get("share") or "manual"),
            "snapshots": bool(cfg.get("snapshots", True)),
            "compaction": {k: v for k, v in compaction.items() if k in ("auto", "background", "keep", "buffer") and k not in addon_keys},
            "tool_output": {
                k: v for k, v in tool_output.items() if k in ("max_lines", "max_bytes") and k not in addon_keys
            },
        }

    def update_opencode_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict) or not patch:
            raise SettingsError("Nothing to change")
        addon_keys = set(oc_config.ADDON_KEYS) - {"permissions"}
        for key in patch:
            if key in addon_keys:
                raise SettingsError(f"{key} is managed by the add-on and cannot be edited here")
            if key not in self.OPENCODE_EDITABLE_KEYS:
                raise SettingsError(f"Unknown OpenCode setting: {key}")
        cfg = oc_config.load_config(self.config_path)
        for key, value in patch.items():
            if key == "model":
                if value in ("", None):
                    cfg.pop("model", None)
                elif isinstance(value, str) and len(value) <= 200 and _MODEL_ENTRY_RE.match(value.strip()):
                    entry = value.strip()
                    provider_id, _, rest = entry.partition("/")
                    model_id, sep, variant = rest.partition("#")
                    if sep and variant.strip():
                        # OpenCode only accepts variants in the object form; a
                        # "provider/model#variant" string falls back to its default model.
                        cfg["model"] = {
                            "providerID": provider_id.strip(),
                            "model": model_id.strip(),
                            "variant": variant.strip(),
                        }
                    else:
                        cfg["model"] = entry
                else:
                    raise SettingsError("model must be a provider/model or provider/model#variant entry")
            elif key == "permissions":
                cfg["permissions"] = oc_config.user_permissions(_validate_permission_rules(value))
            elif key == "share":
                if value not in ("manual", "auto", "disabled"):
                    raise SettingsError("share must be manual, auto or disabled")
                cfg["share"] = value
            elif key == "snapshots":
                if not isinstance(value, bool):
                    raise SettingsError("snapshots must be true or false")
                cfg["snapshots"] = value
            elif key == "compaction":
                if not isinstance(value, dict):
                    raise SettingsError("compaction must be an object")
                current = cfg.get("compaction") if isinstance(cfg.get("compaction"), dict) else {}
                merged = dict(current)
                for ck, cv in value.items():
                    if ck in ("auto", "background"):
                        if not isinstance(cv, bool):
                            raise SettingsError(f"compaction.{ck} must be true or false")
                        merged[ck] = cv
                    elif ck == "keep":
                        tokens = cv.get("tokens") if isinstance(cv, dict) else None
                        if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
                            raise SettingsError("compaction.keep.tokens must be a non-negative integer")
                        merged["keep"] = {"tokens": tokens}
                    elif ck == "buffer":
                        if isinstance(cv, str) and _PERCENT_RE.match(cv):
                            merged["buffer"] = cv
                        elif isinstance(cv, int) and not isinstance(cv, bool) and cv >= 0:
                            merged["buffer"] = cv
                        else:
                            raise SettingsError("compaction.buffer must be a percentage like 80% or a number")
                    else:
                        raise SettingsError(f"Unknown compaction setting: {ck}")
                cfg["compaction"] = merged
            elif key == "tool_output":
                if not isinstance(value, dict):
                    raise SettingsError("tool_output must be an object")
                current = cfg.get("tool_output") if isinstance(cfg.get("tool_output"), dict) else {}
                merged = dict(current)
                for tk, tv in value.items():
                    if tk not in ("max_lines", "max_bytes"):
                        raise SettingsError(f"Unknown tool_output setting: {tk}")
                    if tv is None:
                        merged.pop(tk, None)
                    elif isinstance(tv, bool) or not isinstance(tv, int) or tv < 1 or tv > 10_000_000:
                        raise SettingsError(f"tool_output.{tk} must be a positive integer")
                    else:
                        merged[tk] = tv
                if merged:
                    cfg["tool_output"] = merged
                else:
                    cfg.pop("tool_output", None)
        oc_config.save_config(cfg, self.config_path)
        return self.opencode_settings()

    # ------------------------------------------------------------------
    # Model and effort restrictions (/data/model_restrictions.json)
    # ------------------------------------------------------------------

    def model_restrictions(self, catalog: dict[str, set[str]] | None = None) -> dict[str, dict[str, Any]]:
        raw = load_model_restrictions(self.model_restrictions_path)
        out: dict[str, dict[str, Any]] = {}
        for user_id, record in raw.items():
            valid: list[str] = []
            invalid: list[str] = []
            for entry in record.get("entries", []):
                if not _MODEL_ENTRY_RE.match(entry):
                    invalid.append(entry)
                    continue
                if catalog is not None:
                    base, _, variant = entry.partition("#")
                    variants = catalog.get(base)
                    if variants is None or (variant and variants and variant not in variants):
                        invalid.append(entry)
                        continue
                valid.append(entry)
            item: dict[str, Any] = {"name": record.get("name", ""), "entries": valid}
            if invalid:
                item["invalid"] = invalid
            out[user_id] = item
        return out

    def update_model_restrictions(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict) or not patch:
            raise SettingsError("Nothing to change")
        records = load_model_restrictions(self.model_restrictions_path)
        for user_id, entries in patch.items():
            if not isinstance(user_id, str) or not user_id.strip() or len(user_id) > 128:
                raise SettingsError("Invalid user ID")
            uid = user_id.strip()
            cleaned = _validate_model_entries(entries, "entries")
            current = records.get(uid) if isinstance(records.get(uid), dict) else {}
            records[uid] = {"name": str(current.get("name") or "").strip(), "entries": cleaned}
        save_model_restrictions(records, self.model_restrictions_path)
        return self.model_restrictions()

    # ------------------------------------------------------------------
    # Custom OpenAI-compatible providers (opencode.json providers map)
    # ------------------------------------------------------------------

    def custom_providers(self) -> list[dict[str, Any]]:
        cfg = oc_config.load_config(self.config_path)
        raw = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
        out: list[dict[str, Any]] = []
        for pid, entry in raw.items():
            if not isinstance(entry, dict) or entry.get("package") != OPENAI_COMPAT_PACKAGE:
                continue
            settings = entry.get("settings") if isinstance(entry.get("settings"), dict) else {}
            models_raw = entry.get("models") if isinstance(entry.get("models"), dict) else {}
            models: list[dict[str, str]] = []
            for mid, minfo in models_raw.items():
                if not isinstance(mid, str) or not mid.strip():
                    continue
                name = minfo.get("name") if isinstance(minfo, dict) else ""
                models.append({"id": mid, "name": str(name or mid)})
            out.append(
                {
                    "id": str(pid),
                    "name": str(entry.get("name") or pid),
                    "baseURL": str(settings.get("baseURL") or ""),
                    "apiKeySet": bool(str(settings.get("apiKey") or "").strip()),
                    "models": models,
                }
            )
        out.sort(key=lambda p: p["id"])
        return out

    def update_custom_providers(self, patch: dict[str, Any]) -> list[dict[str, Any]]:
        if not isinstance(patch, dict):
            raise SettingsError("custom providers must be a map of provider ID to provider")
        cfg = oc_config.load_config(self.config_path)
        existing_raw = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
        # Preserve entries not managed by this feature (e.g. built-in provider overrides).
        providers = {
            pid: entry
            for pid, entry in existing_raw.items()
            if not (isinstance(entry, dict) and entry.get("package") == OPENAI_COMPAT_PACKAGE)
        }
        for pid, entry in patch.items():
            if not isinstance(pid, str) or not CUSTOM_PROVIDER_ID_RE.match(pid):
                raise SettingsError(
                    "Provider ID must be lowercase letters, digits or dashes (1-64 characters, starting with a letter or digit)"
                )
            if not isinstance(entry, dict):
                raise SettingsError(f"Provider '{pid}' must be an object")
            name = entry.get("name")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 200:
                raise SettingsError(f"Provider '{pid}' needs a name")
            name = name.strip()
            base_url = entry.get("baseURL")
            if not isinstance(base_url, str) or not base_url.strip():
                raise SettingsError(f"Provider '{pid}' needs an http(s) base URL")
            base_url = base_url.strip().rstrip("/")
            try:
                parts = urlsplit(base_url)
            except ValueError:
                parts = None
            if parts is None or parts.scheme not in ("http", "https") or not parts.netloc or len(base_url) > 2000:
                raise SettingsError(f"Provider '{pid}' base URL must start with http:// or https://")
            models_raw = entry.get("models")
            if not isinstance(models_raw, dict) or not models_raw:
                raise SettingsError(f"Provider '{pid}' needs at least one model")
            models: dict[str, dict[str, str]] = {}
            for mid, mname in models_raw.items():
                if not isinstance(mid, str) or not mid.strip() or len(mid.strip()) > 200:
                    raise SettingsError(f"Provider '{pid}' has an invalid model ID")
                if not isinstance(mname, str) or not mname.strip() or len(mname.strip()) > 200:
                    raise SettingsError(f"Model '{mid}' for provider '{pid}' needs a display name")
                models[mid.strip()] = {"name": mname.strip()}
            prev = existing_raw.get(pid)
            prev_key = ""
            if isinstance(prev, dict) and isinstance(prev.get("settings"), dict):
                prev_key = str(prev["settings"].get("apiKey") or "").strip()
            incoming_key = entry.get("apiKey")
            api_key = incoming_key.strip() if isinstance(incoming_key, str) and incoming_key.strip() else prev_key
            settings: dict[str, Any] = {"baseURL": base_url}
            if api_key:
                settings["apiKey"] = api_key
            providers[pid] = {
                "name": name,
                "package": OPENAI_COMPAT_PACKAGE,
                "settings": settings,
                "models": models,
            }
        if providers:
            cfg["providers"] = providers
        else:
            cfg.pop("providers", None)
        oc_config.save_config(cfg, self.config_path)
        return self.custom_providers()

    # ------------------------------------------------------------------
    # Add-on options (/data/options.json + Supervisor API)
    # ------------------------------------------------------------------

    def _read_options_raw(self) -> dict[str, Any]:
        try:
            data = json.loads(self.options_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Could not read add-on options %s: %s", self.options_path, exc)
            return {}

    def allowed_apps(self) -> list[str]:
        raw = self._read_options_raw().get("allowed_apps")
        if not isinstance(raw, list):
            return []
        try:
            return validate_allowed_apps(raw)
        except ValueError:
            return []

    def addon_options(self) -> dict[str, Any]:
        raw = self._read_options_raw()
        out: dict[str, Any] = {}
        for key in ADDON_OPTION_TYPES:
            if key in SECRET_ADDON_OPTIONS:
                out[f"{key}_set"] = bool(str(raw.get(key) or "").strip())
            elif key in raw:
                out[key] = raw[key]
        out["available"] = bool(raw) and bool(self.supervisor_token)
        return out

    async def update_addon_options(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict) or not patch:
            raise SettingsError("Nothing to change")
        if not self.supervisor_token:
            raise SettingsError("Add-on options can only be changed when running inside Home Assistant")
        current = self._read_options_raw()
        merged = dict(current)
        for key, value in patch.items():
            if key in HA_ONLY_ADDON_OPTIONS:
                raise SettingsError(
                    f"{key} can only be changed in Home Assistant: Settings → Apps → OpenCode HA → Configuration"
                )
            kind = ADDON_OPTION_TYPES.get(key)
            if kind is None:
                raise SettingsError(f"Unknown add-on option: {key}")
            if kind is bool:
                if not isinstance(value, bool):
                    raise SettingsError(f"{key} must be true or false")
            elif kind is int:
                if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 3650:
                    raise SettingsError(f"{key} must be a whole number between 1 and 3650")
            elif kind is str:
                if not isinstance(value, str) or len(value) > 4096:
                    raise SettingsError(f"{key} must be text")
                value = value.strip()
                if key == "working_directory" and not value.startswith("/"):
                    raise SettingsError("working_directory must be an absolute path")
                if key == "notify_service":
                    slug = normalize_notify_service(value)
                    if value and not slug:
                        raise SettingsError(
                            "notify_service must be a notify service name like notify.mobile_app_pixel"
                        )
                    value = f"notify.{slug}" if slug else ""
                elif key == "notify_title":
                    if len(value) > 100:
                        raise SettingsError("notify_title must be 100 characters or fewer")
            elif kind is list:
                if key == "notify_services":
                    if not isinstance(value, list) or len(value) > MAX_LIST_ITEMS:
                        raise SettingsError("notify_services must be a list")
                    normalized: list[str] = []
                    for item in value:
                        if not isinstance(item, str):
                            raise SettingsError("notify_services entries must be text")
                        slug = normalize_notify_service(item)
                        if not slug:
                            raise SettingsError(f"Invalid notify service: {item}. Use notify.mobile_app_...")
                        service = f"notify.{slug}"
                        if service not in normalized:
                            normalized.append(service)
                    value = normalized
                elif key == "allowed_apps":
                    try:
                        value = validate_allowed_apps(value)
                    except ValueError as exc:
                        raise SettingsError(str(exc)) from exc
                elif isinstance(value, list) and all(isinstance(item, str) for item in value):
                    value = [item.strip() for item in value if item.strip()]
                else:
                    raise SettingsError(f"{key} must be a list of strings")
            elif isinstance(kind, tuple):
                if value not in kind:
                    raise SettingsError(f"{key} must be one of: {', '.join(kind)}")
                if key == "execution_mode" and value == "auto" and not current.get("allow_full_auto"):
                    raise SettingsError(
                        "execution_mode cannot be set to 'auto' until allow_full_auto is enabled in "
                        "Home Assistant: Settings → Apps → OpenCode HA → Configuration"
                    )
            merged[key] = value
        status, body = await self._http_post("/addons/self/options", {"options": merged})
        if status != 200:
            msg = body.get("message") if isinstance(body, dict) else None
            raise SettingsError(f"Supervisor refused the change: {msg or status}")
        # Supervisor rewrites /data/options.json on restart; keep our view current now.
        try:
            _write_json_atomic(self.options_path, merged)
        except OSError as exc:
            logger.debug("Could not refresh %s locally: %s", self.options_path, exc)
        return self.addon_options()

    async def restart_addon(self) -> None:
        if not self.supervisor_token:
            raise SettingsError("Restarting the add-on needs the Home Assistant Supervisor")
        status, body = await self._http_post("/addons/self/restart", None)
        if status != 200:
            msg = body.get("message") if isinstance(body, dict) else None
            raise SettingsError(f"Supervisor could not restart the add-on: {msg or status}")

    async def _default_http_post(self, path: str, payload: dict[str, Any] | None) -> tuple[int, Any]:
        import aiohttp

        headers = {"Authorization": f"Bearer {self.supervisor_token}"}
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(f"{self.supervisor_url}{path}", json=payload or {}, headers=headers) as resp:
                try:
                    body = await resp.json(content_type=None)
                except Exception:
                    body = {"message": (await resp.text())[:500]}
                return resp.status, body

    async def _default_http_get(self, path: str) -> tuple[int, Any]:
        import aiohttp

        headers = {"Authorization": f"Bearer {self.supervisor_token}"}
        timeout = aiohttp.ClientTimeout(total=10, sock_connect=2)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(f"{self.supervisor_url}{path}", headers=headers) as resp:
                try:
                    body = await resp.json(content_type=None)
                except Exception:
                    body = (await resp.text())[:500]
                return resp.status, body

    async def notify_services(self) -> list[dict[str, str]]:
        """List Home Assistant `notify.*` services/devices for the Settings picker."""
        if not self.supervisor_token:
            return []
        try:
            status, body = await self._http_get("/core/api/services")
        except Exception as exc:
            raise SettingsError(f"Could not load notification services: {exc}") from exc
        if status != 200:
            detail = body.get("message") if isinstance(body, dict) else str(body or "")[:200]
            raise SettingsError(f"Could not load notification services (HTTP {status}): {detail or 'request failed'}")
        return parse_notify_services(body)

    async def backups(self) -> list[dict[str, Any]]:
        """List Home Assistant backups for the Settings screen (newest first)."""
        if not self.supervisor_token:
            return []
        try:
            status, body = await self._http_get("/backups")
        except Exception:
            return []
        if status != 200 or not isinstance(body, dict):
            return []
        data = body.get("data")
        items = data.get("backups") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return []
        out: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            size = item.get("size")
            out.append(
                {
                    "slug": str(item.get("slug") or ""),
                    "name": str(item.get("name") or ""),
                    "date": str(item.get("date") or ""),
                    "size": int(size) if isinstance(size, (int, float)) and not isinstance(size, bool) else 0,
                    "type": str(item.get("type") or ""),
                    "protected": bool(item.get("protected")),
                }
            )
        out.sort(key=lambda b: b["date"], reverse=True)
        return out

    async def home_status(self) -> dict[str, Any]:
        """Read-only glance at HA entity availability, battery and recent errors."""
        if not self.supervisor_token:
            return {"available": False}
        states: list[Any] = []
        available = True
        try:
            status, body = await self._http_get("/core/api/states")
            if status == 200 and isinstance(body, list):
                states = body
            else:
                available = False
        except Exception:
            available = False
        unavailable: list[dict[str, Any]] = []
        low_battery: list[dict[str, Any]] = []
        for item in states:
            if not isinstance(item, dict):
                continue
            eid = str(item.get("entity_id") or "")
            state = str(item.get("state") or "")
            attrs = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
            name = str(attrs.get("friendly_name") or eid)
            if state in ("unavailable", "unknown"):
                unavailable.append({"entity_id": eid, "state": state, "name": name})
                continue
            level = attrs.get("battery_level", attrs.get("battery"))
            # Fixed 20% threshold; report low battery only for numeric levels.
            if isinstance(level, (int, float)) and not isinstance(level, bool) and 0 <= level < 20:
                low_battery.append({"entity_id": eid, "name": name, "level": int(level)})
        errors = ""
        try:
            errors = await self._ha_cli(["logs", "--tail", "20"])
        except Exception:
            errors = ""
        error_count = sum(1 for line in errors.splitlines() if line.strip() and "error" in line.lower())
        return {
            "available": available,
            "unavailableCount": len(unavailable),
            "unavailable": sorted(unavailable, key=lambda e: e["entity_id"])[:50],
            "lowBatteryCount": len(low_battery),
            "lowBattery": sorted(low_battery, key=lambda e: e["level"])[:50],
            "errorCount": error_count,
            "errors": errors,
        }

    # ------------------------------------------------------------------
    # OpenCode HTTP API
    # ------------------------------------------------------------------

    async def _oc_request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        timeout: float = 15.0,
    ) -> tuple[int, Any]:
        if self._oc_api is not None:
            return await self._oc_api(method, path, body)
        api = getattr(self.oc_client, "api", None) if self.oc_client is not None else None
        if callable(api):
            res = await api(method, path, json=body)
            if isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], int):
                return res
            return (204 if res is None else 200), res
        raw_request = getattr(self.oc_client, "_request_raw", None) if self.oc_client is not None else None
        if callable(raw_request):
            res = await raw_request(method, path, json_body=body)
            if isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], int):
                return res
        import aiohttp

        auth = aiohttp.BasicAuth("opencode", self.oc_password) if self.oc_password else None
        session = self._http_client
        own = session is None or session.closed
        if own:
            session = aiohttp.ClientSession()
        try:
            async with session.request(
                method,
                f"{self.oc_url}{path}",
                json=body,
                auth=auth,
                timeout=aiohttp.ClientTimeout(total=timeout, sock_connect=5),
            ) as resp:
                if resp.status in (204, 205):
                    return resp.status, None
                raw = await resp.text()
                if not raw.strip():
                    return resp.status, None
                try:
                    return resp.status, json.loads(raw)
                except ValueError:
                    return resp.status, raw[:500]
        finally:
            if own:
                await session.close()

    async def _oc_json(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        status, resp = await self._oc_request(method, path, body)
        if status >= 400:
            raise SettingsError(_oc_error_message(status, resp))
        if isinstance(resp, dict) and "data" in resp:
            return resp.get("data")
        return resp

    async def cli_version(self) -> str:
        data = await self._oc_json("GET", "/api/info")
        if isinstance(data, dict):
            return str(data.get("version") or "")
        return ""

    async def mcp_servers(self) -> list[dict[str, Any]]:
        data = await self._oc_json("GET", "/api/mcp")
        servers: list[dict[str, Any]] = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict):
                continue
            status_obj = item.get("status") if isinstance(item.get("status"), dict) else {}
            state = str(status_obj.get("status") or "")
            target = str(item.get("title") or item.get("integrationID") or "")
            servers.append(
                {
                    "name": str(item.get("name") or ""),
                    "type": state,
                    "status": state,
                    "enabled": state != "disabled",
                    "target": _mask_url(target) if target.startswith(("http://", "https://")) else target,
                    "error": _clean_output(str(status_obj.get("error") or ""))[:300],
                }
            )
        return [s for s in servers if s["name"]]

    async def plugins(self) -> list[dict[str, Any]]:
        data = await self._oc_json("GET", "/api/plugin")
        items: list[dict[str, Any]] = []
        for p in data if isinstance(data, list) else []:
            if not isinstance(p, dict):
                continue
            source = p.get("source") if isinstance(p.get("source"), dict) else {}
            state = p.get("state") if isinstance(p.get("state"), dict) else {}
            name = str(p.get("id") or source.get("target") or source.get("path") or source.get("type") or "")
            if not name:
                continue
            items.append(
                {
                    "name": name,
                    "version": str(source.get("version") or ""),
                    "source": str(source.get("target") or source.get("path") or source.get("type") or ""),
                    "description": _clean_output(str(state.get("error") or ""))[:300],
                    "enabled": str(state.get("status") or "") == "active",
                    "status": str(state.get("status") or ""),
                }
            )
        return items

    async def skills(self) -> list[dict[str, str]]:
        data = await self._oc_json("GET", "/api/skill")
        out = []
        for s in data if isinstance(data, list) else []:
            if not isinstance(s, dict):
                continue
            name = str(s.get("name") or s.get("id") or "").strip()
            if name:
                out.append({"name": name, "description": str(s.get("description") or "")[:300]})
        return out

    async def commands(self) -> list[dict[str, str]]:
        data = await self._oc_json("GET", "/api/command")
        out = []
        for c in data if isinstance(data, list) else []:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()
            if name:
                out.append({"name": name, "description": str(c.get("description") or "")[:300]})
        return out

    async def conversations(self) -> dict[str, Any]:
        data = await self._oc_json("GET", "/api/session?limit=500")
        sessions = data if isinstance(data, list) else []
        return {"count": len(sessions), "size": ""}

    async def usage(self) -> dict[str, Any]:
        data = await self._oc_json("GET", "/api/experimental/usage/limits")
        return data if isinstance(data, dict) else {}

    async def stats(self) -> dict[str, Any]:
        data = await self._oc_json("GET", "/api/experimental/session/stats?tools=none")
        return data if isinstance(data, dict) else {}

    async def model_catalog(self) -> list[dict[str, Any]]:
        data = await self._oc_json("GET", "/api/model")
        return [m for m in data if isinstance(m, dict)] if isinstance(data, list) else []

    # ------------------------------------------------------------------
    # Bundled harness
    # ------------------------------------------------------------------

    def harness(self) -> dict[str, Any]:
        plugin_dir = self.config_dir / "plugins" / "ha-harness"
        return {"installed": plugin_dir.is_dir(), "pluginPath": str(plugin_dir)}

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    async def _ha_cli(self, args: list[str], timeout: float = 60.0) -> str:
        """Run the fixed-argv ha-api helper and return its cleaned output."""
        proc = await asyncio.create_subprocess_exec(
            "ha-api",
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise SettingsError(f"ha-api {' '.join(args)} timed out") from None
        out = _clean_output((stdout or b"").decode("utf-8", "replace"))
        err = _clean_output((stderr or b"").decode("utf-8", "replace"))
        if proc.returncode:
            detail = (err or out)[:1024]
            raise SettingsError(detail or f"ha-api {' '.join(args)} exited with code {proc.returncode}")
        text = "\n".join(part for part in (out, err) if part)
        if len(text) > 8192:
            text = text[:8192].rstrip() + "\n…"
        return text

    async def run_action(self, action: str, args: dict[str, Any] | None = None) -> str:
        """Run one allow-listed change. Returns a short message for the UI."""
        args = args or {}

        def name_arg() -> str:
            name = str(args.get("name") or "").strip()
            if not _NAME_RE.match(name):
                raise SettingsError("Names can use letters, numbers, dot, dash and underscore")
            return name

        async with self._lock:
            if action == "notify_test":
                notifier = self.notifier
                if notifier is None or not hasattr(notifier, "send_test"):
                    raise SettingsError("Notifications are not available")
                result = await notifier.send_test()
                if not isinstance(result, dict) or not result.get("ok"):
                    msg = result.get("message") if isinstance(result, dict) else None
                    raise SettingsError(str(msg or "Could not send test notification"))
                return str(result.get("message") or "Test notification sent")

            if action in ("ha_check", "ha_log", "ha_unavailable"):
                if not self.supervisor_token:
                    raise SettingsError(
                        "Home Assistant diagnostics need homeassistant_api enabled in the add-on configuration."
                    )
                if action == "ha_check":
                    out = await self._ha_cli(["check"])
                    try:
                        parsed = json.loads(out)
                    except ValueError:
                        parsed = None
                    if isinstance(parsed, dict):
                        valid = str(parsed.get("result") or "").strip().lower() == "valid"
                    else:
                        valid = bool(re.search(r'"result"\s*:\s*"valid"', out))
                    if valid:
                        return "Configuration is valid."
                    return out or "Could not validate the Home Assistant configuration."
                if action == "ha_log":
                    out = await self._ha_cli(["logs", "--tail", "30"])
                    return out or "No recent error-log lines."
                out = await self._ha_cli(["states"])
                rows = []
                for line in out.splitlines():
                    # ha-api states emits TSV internally, but the human formatter turns tabs into spaces.
                    cols = line.split("\t") if "\t" in line else line.split()
                    if len(cols) >= 2 and cols[1].strip() in ("unavailable", "unknown"):
                        rows.append(line.rstrip())
                return "\n".join(rows) if rows else "No unavailable or unknown entities."

            if action in ("mcp_enable", "mcp_disable"):
                name = name_arg()
                verb = "connect" if action == "mcp_enable" else "disconnect"
                await self._oc_json("POST", f"/api/experimental/mcp/{quote(name, safe='')}/{verb}", {})
                return f"{'Enabled' if verb == 'connect' else 'Disabled'} {name}"

            if action == "mcp_remove":
                name = name_arg()
                await self._oc_json("DELETE", f"/api/experimental/mcp/{quote(name, safe='')}")
                return f"Removed {name}"

            if action == "mcp_add":
                name = name_arg()
                target = str(args.get("target") or "").strip()
                if not target:
                    raise SettingsError("Enter a command or URL")
                headers: dict[str, str] = {}
                for header in args.get("headers") or []:
                    header = str(header).strip()
                    if not header:
                        continue
                    if not _HEADER_RE.match(header):
                        raise SettingsError(f"Header '{header}' should look like Name: value")
                    key, val = header.split(":", 1)
                    headers[key.strip()] = val.strip()
                env_map: dict[str, str] = {}
                for env in args.get("env") or []:
                    env = str(env).strip()
                    if not env:
                        continue
                    if not _ENV_RE.match(env):
                        raise SettingsError(f"Environment entry '{env}' should look like KEY=value")
                    key, val = env.split("=", 1)
                    env_map[key] = val
                if target.startswith(("http://", "https://")):
                    config: dict[str, Any] = {"type": "remote", "url": target}
                    if headers:
                        config["headers"] = headers
                else:
                    if self._read_options_raw().get("enable_terminal_tab") is False:
                        raise SettingsError(
                            "Local MCP servers require enable_terminal_tab to be enabled in "
                            "Home Assistant: Settings → Apps → OpenCode HA → Configuration"
                        )
                    try:
                        parts = shlex.split(target)
                    except ValueError as exc:
                        raise SettingsError(f"Could not read the command: {exc}") from exc
                    if not parts:
                        raise SettingsError("Enter a command or URL")
                    config = {"type": "local", "command": parts}
                    if env_map:
                        config["environment"] = env_map
                await self._oc_json("PUT", f"/api/experimental/mcp/{quote(name, safe='')}", {"config": config})
                return f"Added {name}"

            if action == "conversations_clean":
                age = str(args.get("olderThan") or "")
                if age not in CONVERSATION_AGES:
                    raise SettingsError("Pick how old conversations must be")
                cutoff = time.time() - CONVERSATION_AGES[age] * 86400
                data = await self._oc_json("GET", "/api/session?limit=500")
                sessions = data if isinstance(data, list) else []
                deleted = 0
                for s in sessions:
                    if not isinstance(s, dict):
                        continue
                    sid = str(s.get("id") or "").strip()
                    if not sid or not _SESSION_ID_RE.match(sid):
                        continue
                    t = s.get("time") if isinstance(s.get("time"), dict) else {}
                    updated = t.get("updated") or t.get("created")
                    if not isinstance(updated, (int, float)):
                        continue
                    updated_s = updated / 1000.0 if updated > 1e12 else float(updated)
                    if updated_s >= cutoff:
                        continue
                    try:
                        await self._oc_json("DELETE", f"/api/session/{quote(sid, safe='')}")
                        deleted += 1
                    except SettingsError:
                        continue
                return f"Deleted {deleted} conversations older than {age}"

            if action == "conversations_compact":
                data = await self._oc_json("GET", "/api/session?limit=500")
                sessions = data if isinstance(data, list) else []
                active_res = await self._oc_json("GET", "/api/session/active")
                running = set(active_res.keys()) if isinstance(active_res, dict) else set()
                count = 0
                for s in sessions:
                    if not isinstance(s, dict):
                        continue
                    sid = str(s.get("id") or "").strip()
                    if not sid or sid in running or not _SESSION_ID_RE.match(sid):
                        continue
                    try:
                        await self._oc_json("POST", f"/api/session/{quote(sid, safe='')}/compact", {})
                        count += 1
                    except SettingsError:
                        continue
                return f"Queued compaction for {count} idle conversations"

            if action == "compact":
                sid = str(args.get("sessionId") or args.get("session") or "").strip()
                if not _SESSION_ID_RE.match(sid):
                    raise SettingsError("Missing or invalid sessionId")
                await self._oc_json("POST", f"/api/session/{quote(sid, safe='')}/compact", {})
                return "Compaction queued"

            if action == "restart":
                await self._oc_json("POST", "/api/location/reload", {})
                return "Reloaded OpenCode"

            if action == "plugin_check":
                target = str(args.get("target") or "").strip() or None
                await self._oc_json("POST", "/api/plugin/check", {"target": target})
                return "Checked plugin updates"

            if action == "plugin_update":
                raw_targets = args.get("targets")
                targets = [str(t) for t in raw_targets if str(t).strip()] if isinstance(raw_targets, list) else []
                if not targets and args.get("name"):
                    targets = [name_arg()]
                await self._oc_json("POST", "/api/plugin/update", {"targets": targets})
                return "Plugins updated"

            if action == "cli_update":
                version = await self.cli_version()
                return f"OpenCode {version or 'is running'}. Updates are managed by the add-on."

            if action == "addon_restart":
                await self.restart_addon()
                return "Restarting the add-on"

            if action == "backup_create":
                if not self.supervisor_token:
                    raise SettingsError("Creating a backup needs the Home Assistant Supervisor")
                status, body = await self._http_post("/backups/new/full", {})
                if status == 200:
                    data = body.get("data") if isinstance(body, dict) else None
                    slug = str(data.get("slug") or "") if isinstance(data, dict) else ""
                    return "Backup started." + (f" Slug: {slug}" if slug else "")
                msg = body.get("message") if isinstance(body, dict) else None
                raise SettingsError(f"Supervisor could not create the backup: {msg or status}")

            if action == "app_toggle":
                try:
                    slug = validate_app_slug(args.get("slug"))
                except ValueError as exc:
                    raise SettingsError(str(exc)) from exc
                enabled = bool(args.get("enabled"))
                current = self.allowed_apps()
                if enabled:
                    next_allowed = current if slug in current else [*current, slug]
                else:
                    next_allowed = [s for s in current if s != slug]
                await self.update_addon_options({"allowed_apps": next_allowed})
                sync_res = await self.app_mgr.sync_app_mcp(slug, enabled)
                verb = "Enabled" if enabled else "Disabled"
                detail = str(sync_res.get("detail") or "").strip()
                if sync_res.get("changed"):
                    return f"{verb} {slug}. {detail} Restart OpenCode to apply."
                if detail:
                    return f"{verb} {slug}. {detail}"
                return f"{verb} {slug}."

            if action == "app_sync_mcp":
                try:
                    slug = validate_app_slug(args.get("slug"))
                except ValueError as exc:
                    raise SettingsError(str(exc)) from exc
                if slug not in self.allowed_apps():
                    raise SettingsError(f"Enable {slug} in Connected apps first")
                sync_res = await self.app_mgr.sync_app_mcp(slug, True)
                detail = str(sync_res.get("detail") or f"No MCP endpoint found on {slug} (/api/mcp or /mcp).")
                if sync_res.get("changed"):
                    return f"{detail} Restart OpenCode to apply."
                return detail

        raise SettingsError(f"Unknown action: {action}")

    async def apps(self) -> list[dict[str, Any]]:
        return await self.app_mgr.list_apps(self.allowed_apps())

    # ------------------------------------------------------------------
    # Snapshot for the UI
    # ------------------------------------------------------------------

    async def snapshot(self) -> dict[str, Any]:
        errors: dict[str, str] = {}

        async def safe(key: str, coro: Awaitable[Any], default: Any) -> Any:
            try:
                return await coro
            except Exception as exc:
                errors[key] = _clean_output(str(exc))[:500]
                return default

        (
            version,
            mcp,
            plugins,
            skills,
            commands,
            convs,
            usage,
            stats,
            models,
            apps,
            notify_services,
            backups,
            home_status,
        ) = await asyncio.gather(
            safe("version", self.cli_version(), ""),
            safe("mcp", self.mcp_servers(), []),
            safe("plugins", self.plugins(), []),
            safe("skills", self.skills(), []),
            safe("commands", self.commands(), []),
            safe("conversations", self.conversations(), {"count": 0, "size": ""}),
            safe("usage", self.usage(), {}),
            safe("stats", self.stats(), {}),
            safe("models", self.model_catalog(), None),
            safe("apps", self.apps(), []),
            safe("notify_services", self.notify_services(), []),
            safe("backups", self.backups(), []),
            safe("home_status", self.home_status(), {"available": False}),
        )
        try:
            opencode = self.opencode_settings()
        except Exception as exc:
            errors["opencode"] = str(exc)[:500]
            opencode = {}
        catalog: dict[str, set[str]] | None = None
        catalog_models: list[dict[str, Any]] = []
        if isinstance(models, list):
            catalog = {}
            for m in models:
                if not isinstance(m, dict):
                    continue
                pid = str(m.get("providerID") or "").strip()
                mid = str(m.get("modelID") or m.get("id") or "").strip()
                if not pid or not mid:
                    continue
                variants = {
                    str(v.get("id"))
                    for v in m.get("variants") or []
                    if isinstance(v, dict) and v.get("id")
                }
                base = f"{pid}/{mid}"
                catalog[base] = variants
                catalog_models.append(
                    {
                        "id": base,
                        "name": str(m.get("name") or mid),
                        "provider": pid,
                        "variants": sorted(variants),
                    }
                )
        catalog_models.sort(key=lambda x: (x["provider"], x["name"].lower(), x["id"]))
        try:
            restrictions = self.model_restrictions(catalog)
        except Exception as exc:
            errors["model_restrictions"] = str(exc)[:500]
            restrictions = {}
        try:
            custom_providers = self.custom_providers()
        except Exception as exc:
            errors["custom_providers"] = str(exc)[:500]
            custom_providers = []
        return {
            "opencode": opencode,
            "addon": self.addon_options(),
            "apps": apps,
            "harness": self.harness(),
            "model_restrictions": restrictions,
            "models": catalog_models,
            "custom_providers": custom_providers,
            "version": version,
            "mcp": mcp,
            "plugins": plugins,
            "skills": skills,
            "commands": commands,
            "conversations": convs,
            "usage": usage,
            "stats": stats,
            "notify_services": notify_services,
            "backups": backups,
            "home_status": home_status,
            "errors": errors,
        }
