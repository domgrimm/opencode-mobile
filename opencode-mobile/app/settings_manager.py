"""Read and change Antigravity (`agy`) settings and add-on options for the Settings screen.

Three sources are covered:

* ``~/.gemini/antigravity-cli/settings.json`` — agy's own settings file. Only a
  known set of keys can be changed; every other key is preserved as-is.
* ``/data/options.json`` — the Home Assistant add-on options. Changes are sent to
  the Supervisor API (``POST /addons/self/options``) so HA stays the source of truth.
* The ``agy`` CLI — MCP servers, plugins, saved conversations, remote control,
  version/update and sign-out. Every call is an allow-listed argument list; no shell.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shlex
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

from app_integrations import AppIntegrationManager, validate_allowed_apps, validate_app_slug
from notifier import normalize_notify_service, parse_notify_services

logger = logging.getLogger("antigravity.settings")

_BEARER_TOKEN_RE = re.compile(r"(?i)(Bearer\s+)[^\s\"']+")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_RULE_RE = re.compile(r"^[a-z_]{2,40}\(.{0,900}\)$")
_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}=.{0,2000}$")
_HEADER_RE = re.compile(r"^[A-Za-z0-9-]{1,64}:\s?.{1,4000}$")
_SCHEME_RE = re.compile(r"^[A-Za-z0-9 _-]{1,40}$")

MAX_LIST_ITEMS = 500

# Add-on option keys and their types, mirroring config.yaml's schema.
ADDON_OPTION_TYPES: dict[str, Any] = {
    "agy_auto_update": bool,
    "working_directory": str,
    "execution_mode": ("default", "accept-edits", "auto", "turbo", "plan"),
    "allow_turbo_mode": bool,
    "enable_safety_hooks": bool,
    "auto_backup_before_edit": bool,
    "enable_ha_mcp": bool,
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
    "gemini_api_key": str,
}

# Security boundaries that must be opted into from Home Assistant's App Configuration tab.
HA_ONLY_ADDON_OPTIONS = {"allow_turbo_mode", "enable_terminal_tab", "allowed_non_admin_users"}

CONVERSATION_AGES = {"7d", "30d", "90d", "180d"}


class SettingsError(ValueError):
    """A settings change was rejected (bad input or a failed CLI/Supervisor call)."""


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


def _validate_path_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_LIST_ITEMS:
        raise SettingsError(f"{field} must be a list")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise SettingsError(f"{field} entries must be text")
        item = item.strip()
        if not item:
            continue
        if not item.startswith("/") or "\x00" in item or len(item) > 4096:
            raise SettingsError(f"{field}: '{item}' must be an absolute path")
        if item not in out:
            out.append(item)
    return out


def _validate_rules(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_LIST_ITEMS:
        raise SettingsError("permissions.allow must be a list")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise SettingsError("Allow rules must be text")
        item = item.strip()
        if not item:
            continue
        if not _RULE_RE.match(item):
            raise SettingsError(f"'{item}' is not a rule. Use tool(pattern), e.g. command(ha core check).")
        if item not in out:
            out.append(item)
    return out


def _parse_table(text: str) -> list[dict[str, str]]:
    """Parse a CLI table whose columns are separated by two or more spaces."""
    lines = [ln for ln in _clean_output(text).splitlines() if ln.strip()]
    if not lines:
        return []
    header_idx = next((i for i, ln in enumerate(lines) if re.match(r"^\s*NAME\s{2,}", ln)), None)
    if header_idx is None:
        return []
    headers = [h.strip().lower() for h in re.split(r"\s{2,}", lines[header_idx].strip())]
    rows: list[dict[str, str]] = []
    for ln in lines[header_idx + 1 :]:
        cells = re.split(r"\s{2,}", ln.strip(), maxsplit=len(headers) - 1)
        if len(cells) < 2:
            continue
        rows.append({headers[i]: cells[i] for i in range(min(len(headers), len(cells)))})
    return rows


def _skill_description(skill_md: Path) -> str:
    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")[:4000]
    except OSError:
        return ""
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return ""
    for line in m.group(1).splitlines():
        if line.lower().startswith("description:"):
            return line.split(":", 1)[1].strip().strip("\"'")[:300]
    return ""


Runner = Callable[[list[str], float], Awaitable[tuple[int, str, str]]]
HttpPoster = Callable[[str, dict[str, Any] | None], Awaitable[tuple[int, Any]]]
HttpGet = Callable[[str], Awaitable[tuple[int, Any]]]


class SettingsManager:
    def __init__(
        self,
        *,
        home: str | Path | None = None,
        options_path: str | Path = "/data/options.json",
        agy_command: list[str] | None = None,
        env: dict[str, str] | None = None,
        supervisor_url: str = "http://supervisor",
        supervisor_token: str | None = None,
        runner: Runner | None = None,
        http_post: HttpPoster | None = None,
        http_get: HttpGet | None = None,
        notifier: Any = None,
        app_mgr: AppIntegrationManager | None = None,
    ) -> None:
        self.home = Path(home) if home is not None else Path(os.environ.get("HOME") or Path.home())
        self.options_path = Path(options_path)
        self.agy_command = list(agy_command) if agy_command else ["agy"]
        self.env = env
        self.supervisor_url = supervisor_url.rstrip("/")
        self.supervisor_token = (
            supervisor_token
            if supervisor_token is not None
            else os.environ.get("SUPERVISOR_TOKEN", "").strip()
        )
        self._runner = runner or self._default_runner
        self._http_post = http_post or self._default_http_post
        self._http_get = http_get or self._default_http_get
        self.notifier = notifier
        self.app_mgr = app_mgr or AppIntegrationManager(
            config_dir=self.config_dir,
            supervisor_url=self.supervisor_url,
            supervisor_token=self.supervisor_token,
        )
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------

    @property
    def agy_settings_path(self) -> Path:
        return self.home / ".gemini" / "antigravity-cli" / "settings.json"

    @property
    def config_dir(self) -> Path:
        return self.home / ".gemini" / "config"

    # ------------------------------------------------------------------
    # agy settings.json
    # ------------------------------------------------------------------

    def _read_agy_raw(self) -> dict[str, Any]:
        try:
            data = json.loads(self.agy_settings_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            raise SettingsError(f"Could not read {self.agy_settings_path}: {exc}") from exc

    def agy_settings(self) -> dict[str, Any]:
        raw = self._read_agy_raw()
        perms = raw.get("permissions") if isinstance(raw.get("permissions"), dict) else {}
        allow = perms.get("allow") if isinstance(perms.get("allow"), list) else []

        def str_list(v: Any) -> list[str]:
            return [str(x) for x in v] if isinstance(v, list) else []

        return {
            "model": str(raw.get("model") or ""),
            "runningLightSpeed": str(raw.get("runningLightSpeed") or ""),
            "allowNonWorkspaceAccess": bool(raw.get("allowNonWorkspaceAccess", False)),
            "additionalDirectories": str_list(raw.get("additionalDirectories")),
            "trustedWorkspaces": str_list(raw.get("trustedWorkspaces")),
            "permissionsAllow": [str(x) for x in allow],
            "colorScheme": str(raw.get("colorScheme") or ""),
            "enableTerminalSandbox": raw.get("enableTerminalSandbox", None),
        }

    def update_agy_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict) or not patch:
            raise SettingsError("Nothing to change")
        data = self._read_agy_raw()
        for key, value in patch.items():
            if key == "model":
                if not isinstance(value, str) or len(value) > 200:
                    raise SettingsError("model must be text")
                if value.strip():
                    data["model"] = value.strip()
                else:
                    data.pop("model", None)
            elif key == "runningLightSpeed":
                if value in ("", None, False):
                    data.pop("runningLightSpeed", None)
                elif value in ("fast", True):
                    data["runningLightSpeed"] = "fast"
                else:
                    raise SettingsError("runningLightSpeed can only be 'fast' or off")
            elif key == "allowNonWorkspaceAccess":
                if not isinstance(value, bool):
                    raise SettingsError("allowNonWorkspaceAccess must be true or false")
                data["allowNonWorkspaceAccess"] = value
            elif key in ("additionalDirectories", "trustedWorkspaces"):
                data[key] = _validate_path_list(value, key)
            elif key == "permissionsAllow":
                perms = data.get("permissions") if isinstance(data.get("permissions"), dict) else {}
                perms["allow"] = _validate_rules(value)
                data["permissions"] = perms
            elif key == "colorScheme":
                if not isinstance(value, str) or not _SCHEME_RE.match(value):
                    raise SettingsError("colorScheme must be a short name like 'dark'")
                data["colorScheme"] = value
            elif key == "enableTerminalSandbox":
                raise SettingsError(
                    "The terminal sandbox stays off: Home Assistant OS blocks the namespaces it needs."
                )
            else:
                raise SettingsError(f"Unknown setting: {key}")
        self._write_json_atomic(self.agy_settings_path, data)
        return self.agy_settings()

    @staticmethod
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
            if key == "gemini_api_key":
                out["gemini_api_key_set"] = bool(str(raw.get(key) or "").strip())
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
                    f"{key} can only be changed in Home Assistant: Settings → Apps → Antigravity Mobile → Configuration"
                )
            kind = ADDON_OPTION_TYPES.get(key)
            if kind is None:
                raise SettingsError(f"Unknown add-on option: {key}")
            if kind is bool:
                if not isinstance(value, bool):
                    raise SettingsError(f"{key} must be true or false")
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
                if key == "execution_mode" and value == "turbo" and not current.get("allow_turbo_mode"):
                    raise SettingsError(
                        "execution_mode cannot be set to 'turbo' until allow_turbo_mode is enabled in "
                        "Home Assistant: Settings → Apps → Antigravity Mobile → Configuration"
                    )
            merged[key] = value
        status, body = await self._http_post("/addons/self/options", {"options": merged})
        if status != 200:
            msg = body.get("message") if isinstance(body, dict) else None
            raise SettingsError(f"Supervisor refused the change: {msg or status}")
        # Supervisor rewrites /data/options.json on restart; keep our view current now.
        try:
            self._write_json_atomic(self.options_path, merged)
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

    # ------------------------------------------------------------------
    # Bundled harness: skills, rules, hooks
    # ------------------------------------------------------------------

    def harness(self) -> dict[str, Any]:
        skills: list[dict[str, str]] = []
        skills_dir = self.config_dir / "skills"
        if skills_dir.is_dir():
            for d in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
                skills.append({"name": d.name, "description": _skill_description(d / "SKILL.md")})
        rules: list[str] = []
        rules_dir = self.config_dir / "rules"
        if rules_dir.is_dir():
            rules = sorted(p.stem for p in rules_dir.glob("*.md"))
        hooks: list[dict[str, Any]] = []
        hooks_file = self.config_dir / "hooks.json"
        if hooks_file.is_file():
            try:
                data = json.loads(hooks_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                data = {}
            if isinstance(data, dict):
                for name, events in data.items():
                    if not isinstance(events, dict):
                        continue
                    evs = []
                    for ev, entries in events.items():
                        matcher = ""
                        if isinstance(entries, list) and entries and isinstance(entries[0], dict):
                            matcher = str(entries[0].get("matcher") or "")
                        evs.append({"event": ev, "matcher": matcher})
                    hooks.append({"name": str(name), "events": evs})
        return {"skills": skills, "rules": rules, "hooks": hooks}

    # ------------------------------------------------------------------
    # agy CLI
    # ------------------------------------------------------------------

    async def _default_runner(self, args: list[str], timeout: float) -> tuple[int, str, str]:
        env = os.environ.copy()
        if self.env:
            env.update(self.env)
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
        except FileNotFoundError as exc:
            raise SettingsError(f"agy is not installed ({args[0]} not found)") from exc
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise SettingsError(f"agy {' '.join(args[1:3])} timed out") from exc
        return (
            proc.returncode or 0,
            out_b.decode("utf-8", errors="replace"),
            err_b.decode("utf-8", errors="replace"),
        )

    async def _agy(self, *args: str, timeout: float = 20.0) -> str:
        rc, out, err = await self._runner([*self.agy_command, *args], timeout)
        out_c, err_c = _clean_output(out), _clean_output(err)
        if rc != 0:
            raise SettingsError(err_c or out_c or f"agy {' '.join(args)} failed (exit {rc})")
        return out_c

    async def cli_version(self) -> str:
        out = await self._agy("--version", timeout=10)
        return out.splitlines()[0].strip() if out else ""

    async def mcp_servers(self) -> list[dict[str, Any]]:
        out = await self._agy("mcp", "list")
        servers = []
        for row in _parse_table(out):
            target = row.get("command/url") or row.get("url") or row.get("command") or ""
            kind = row.get("type", "")
            servers.append(
                {
                    "name": row.get("name", ""),
                    "type": kind,
                    "enabled": row.get("status", "").lower() == "enabled",
                    "target": _mask_url(target) if kind == "http" else target,
                }
            )
        return servers

    async def plugins(self) -> list[dict[str, Any]]:
        out = await self._agy("plugin", "list", "--json")
        try:
            data = json.loads(out or "[]")
        except json.JSONDecodeError:
            return []
        if isinstance(data, dict):
            data = data.get("plugins") or []
        items = []
        for p in data if isinstance(data, list) else []:
            if not isinstance(p, dict):
                continue
            enabled = p.get("enabled")
            if enabled is None:
                enabled = not bool(p.get("disabled", False))
            items.append(
                {
                    "name": str(p.get("name") or p.get("id") or ""),
                    "version": str(p.get("version") or ""),
                    "source": str(p.get("source") or p.get("marketplace") or p.get("path") or ""),
                    "description": str(p.get("description") or "")[:300],
                    "enabled": bool(enabled),
                }
            )
        return [p for p in items if p["name"]]

    async def conversations(self) -> dict[str, Any]:
        out = await self._agy("conversations", "list", "--limit", "1")
        m = re.search(r"Saved conversations:\s*(\d+)\s*\(total\s*([^)]+)\)", out)
        if not m:
            return {"count": 0, "size": ""}
        return {"count": int(m.group(1)), "size": m.group(2).strip()}

    async def remote_control(self) -> dict[str, Any]:
        out = await self._agy("remote-control", "status", timeout=10)
        status = ""
        active = False
        name = ""
        for raw_line in out.splitlines():
            line = raw_line.strip()
            lower = line.lower()
            if lower.startswith("daemon status:"):
                raw_status = line.split(":", 1)[1].strip().lower()
                # Containers without a systemd user bus report:
                # "active (background process, PID 1234)" instead of bare "active".
                active = raw_status == "active" or raw_status.startswith(("active (", "active("))
                status = "active" if active else (raw_status or "unknown")
            elif lower.startswith("instance name:"):
                value = re.sub(r"\s*\(.*\)$", "", line.split(":", 1)[1].strip())
                name = "" if value.lower().startswith("not assigned yet") else value
        return {"active": active, "status": status or "unknown", "instance": name}

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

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

            if action in ("mcp_enable", "mcp_disable", "mcp_remove"):
                name = name_arg()
                verb = action.split("_", 1)[1]
                await self._agy("mcp", verb, name)
                return {"enable": f"Enabled {name}", "disable": f"Disabled {name}", "remove": f"Removed {name}"}[verb]

            if action == "mcp_add":
                name = name_arg()
                target = str(args.get("target") or "").strip()
                if not target:
                    raise SettingsError("Enter a command or URL")
                cli: list[str] = ["mcp", "add"]
                for header in args.get("headers") or []:
                    header = str(header).strip()
                    if header:
                        if not _HEADER_RE.match(header):
                            raise SettingsError(f"Header '{header}' should look like Name: value")
                        cli += ["--header", header]
                for env in args.get("env") or []:
                    env = str(env).strip()
                    if env:
                        if not _ENV_RE.match(env):
                            raise SettingsError(f"Environment entry '{env}' should look like KEY=value")
                        cli += ["--env", env]
                if target.startswith(("http://", "https://")):
                    cli += [name, target]
                else:
                    if self._read_options_raw().get("enable_terminal_tab") is False:
                        raise SettingsError(
                            "Local stdio MCP servers require enable_terminal_tab to be enabled in "
                            "Home Assistant: Settings → Apps → Antigravity Mobile → Configuration"
                        )
                    try:
                        parts = shlex.split(target)
                    except ValueError as exc:
                        raise SettingsError(f"Could not read the command: {exc}") from exc
                    cli += [name, "--", *parts]
                await self._agy(*cli, timeout=30)
                return f"Added {name}"

            if action in ("plugin_enable", "plugin_disable", "plugin_uninstall"):
                name = name_arg()
                verb = action.split("_", 1)[1]
                await self._agy("plugin", verb, name, timeout=60)
                return {"enable": f"Enabled {name}", "disable": f"Disabled {name}", "uninstall": f"Uninstalled {name}"}[verb]

            if action == "plugin_install":
                path = str(args.get("path") or "").strip()
                if not path.startswith("/") or not Path(path).is_dir():
                    raise SettingsError("Enter the absolute path of a plugin folder")
                out = await self._agy("plugin", "install", path, timeout=120)
                return out.splitlines()[-1] if out else "Plugin installed"

            if action == "conversations_compact":
                out = await self._agy("conversations", "compact", "--yes", timeout=300)
                return out.splitlines()[-1] if out else "Compacted idle conversations"

            if action == "conversations_clean":
                age = str(args.get("olderThan") or "")
                if age not in CONVERSATION_AGES:
                    raise SettingsError("Pick how old conversations must be")
                out = await self._agy("conversations", "clean", "--older-than", age, "--yes", timeout=300)
                return out.splitlines()[-1] if out else f"Deleted conversations older than {age}"

            if action in ("remote_start", "remote_stop"):
                verb = action.split("_", 1)[1]
                await self._agy("remote-control", verb, timeout=60)
                return "Remote control started" if verb == "start" else "Remote control stopped"

            if action == "cli_update":
                out = await self._agy("update", timeout=300)
                return out.splitlines()[-1] if out else "agy is up to date"

            if action == "logout":
                await self._agy("logout", timeout=30)
                return "Signed out"

            if action == "addon_restart":
                await self.restart_addon()
                return "Restarting the add-on"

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
                    return f"{verb} {slug}. {detail} Restart agy to apply."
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
                    return f"{detail} Restart agy to apply."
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
                errors[key] = str(exc)[:500]
                return default

        version, mcp, plugins, convs, remote, apps, notify_services = await asyncio.gather(
            safe("version", self.cli_version(), ""),
            safe("mcp", self.mcp_servers(), []),
            safe("plugins", self.plugins(), []),
            safe("conversations", self.conversations(), {"count": 0, "size": ""}),
            safe("remote", self.remote_control(), {"active": False, "status": "unknown", "instance": ""}),
            safe("apps", self.apps(), []),
            safe("notify_services", self.notify_services(), []),
        )
        try:
            agy = self.agy_settings()
        except SettingsError as exc:
            errors["agy"] = str(exc)
            agy = {}
        return {
            "agy": agy,
            "addon": self.addon_options(),
            "apps": apps,
            "harness": self.harness(),
            "version": version,
            "mcp": mcp,
            "plugins": plugins,
            "conversations": convs,
            "remote": remote,
            "notify_services": notify_services,
            "errors": errors,
        }
