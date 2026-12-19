"""Generate the add-on-owned parts of OpenCode's config (`opencode.json`).

The add-on owns a small set of keys (``ADDON_KEYS``). Everything else in the
user's file is preserved. Baseline permissions and hard guardrail policies are
always present and first; user rules are appended after them.
"""

from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

CONFIG_PATH = Path("/data/.config/opencode/opencode.json")

ADDON_KEYS: frozenset[str] = frozenset(
    {
        "update",
        "default_agent",
        "instructions",
        "skills",
        "mcp",
        "agents",
        "permissions",
        "policies",
    }
)

HA_MCP_URL = "http://supervisor/core/api/mcp"
HA_MCP_SERVER: dict[str, Any] = {
    "type": "remote",
    "url": HA_MCP_URL,
    "oauth": False,
    "headers": {"Authorization": "Bearer {env:SUPERVISOR_TOKEN}"},
}

# Ask before anything that changes the home. OpenCode's own default allows all.
BASELINE_PERMISSIONS: list[dict[str, str]] = [
    {"action": "shell", "resource": "*", "effect": "ask"},
    {"action": "edit", "resource": "*", "effect": "ask"},
    {"action": "ha_api", "resource": "*", "effect": "ask"},
    {"action": "ha_supervisor", "resource": "*", "effect": "ask"},
]

# Hard guardrails: "Always allow" cannot override policies.
BASELINE_POLICIES: list[dict[str, str]] = [
    {"action": "tool.use", "resource": "edit:.storage/*", "effect": "deny"},
    {"action": "tool.use", "resource": "read:/data/.local/share/opencode/*", "effect": "deny"},
]

INSTRUCTIONS_PATH = "/data/.config/opencode/ha/instructions.md"
SKILLS_PATH = "/data/.config/opencode/ha/skills"

AGENT_DEFS: dict[str, dict[str, Any]] = {
    "ha-safe": {"description": "Default: ask before commands and edits"},
    "ha-accept-edits": {
        "description": "Accept edits, ask before commands",
        "permissions": [{"action": "edit", "resource": "*", "effect": "allow"}],
    },
    "ha-full-auto": {
        "description": "Auto: no prompts",
        "permissions": [
            {"action": "shell", "resource": "*", "effect": "allow"},
            {"action": "edit", "resource": "*", "effect": "allow"},
        ],
    },
}

EXECUTION_AGENTS = {
    "default": "ha-safe",
    "accept-edits": "ha-accept-edits",
    "plan": "plan",
    "auto": "ha-full-auto",
}


def _strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas outside strings."""
    without_comments: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    while i < n:
        c = text[i]
        if in_string:
            without_comments.append(c)
            if c == "\\" and i + 1 < n:
                without_comments.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_string = False
            i += 1
            continue
        if c == '"':
            in_string = True
            without_comments.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] not in "\r\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        without_comments.append(c)
        i += 1

    source = "".join(without_comments)
    out: list[str] = []
    i = 0
    n = len(source)
    in_string = False
    while i < n:
        c = source[i]
        if in_string:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(source[i + 1])
                i += 2
                continue
            if c == '"':
                in_string = False
            i += 1
            continue
        if c == '"':
            in_string = True
            out.append(c)
            i += 1
            continue
        if c == ",":
            j = i + 1
            while j < n and source[j] in " \t\r\n":
                j += 1
            if j < n and source[j] in "}]":
                i += 1
                continue
        out.append(c)
        i += 1
    return "".join(out)


def load_config(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Read the OpenCode config; missing, invalid or non-object files give {}."""
    target = Path(path) if path is not None else CONFIG_PATH
    try:
        raw = target.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return {}
    try:
        data = json.loads(_strip_jsonc(raw))
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_config(cfg: dict[str, Any], path: str | os.PathLike[str] | None = None) -> None:
    """Atomically write the config with owner-only permissions."""
    target = Path(path) if path is not None else CONFIG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target.parent, 0o700)
    except OSError:
        pass
    payload = json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
        os.chmod(target, 0o600)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        tmp.unlink(missing_ok=True)
        raise
    try:
        dfd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _truthy(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in ("true", "1", "yes", "on"):
            return True
        if norm in ("false", "0", "no", "off", "null", ""):
            return False
    return default


def _bool_option(options: dict[str, Any], keys: tuple[str, ...], default: bool) -> bool:
    for key in keys:
        if key in options and options[key] is not None:
            return _truthy(options[key], default)
    return default


def _merge_rules(baseline: list[dict[str, str]], existing: Any) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = [copy.deepcopy(rule) for rule in baseline]
    seen = {json.dumps(rule, sort_keys=True) for rule in merged}
    if isinstance(existing, list):
        for rule in existing:
            if not isinstance(rule, dict):
                continue
            key = json.dumps(rule, sort_keys=True)
            if key in seen:
                continue
            merged.append(copy.deepcopy(rule))
            seen.add(key)
    return merged


def user_permissions(rules: Any = None) -> list[dict[str, Any]]:
    """The full permission list for the add-on's own rules plus the user's allow rules."""
    return _merge_rules(BASELINE_PERMISSIONS, rules)


def strip_baseline(rules: Any) -> list[dict[str, Any]]:
    """Return only the rules the user added, without the add-on baseline."""
    baseline = {json.dumps(rule, sort_keys=True) for rule in BASELINE_PERMISSIONS}
    return [rule for rule in rules if json.dumps(rule, sort_keys=True) not in baseline]


def merge_addon_keys(cfg: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    """Return a new config with the add-on-owned keys filled from add-on options."""
    base = cfg if isinstance(cfg, dict) else {}
    opts = options if isinstance(options, dict) else {}
    result: dict[str, Any] = copy.deepcopy(base)

    # Earlier releases wrote "provider/model#variant"; OpenCode only applies
    # variants from the object form, so normalize existing configs.
    model_val = result.get("model")
    if isinstance(model_val, str) and "#" in model_val:
        provider_id, _, rest = model_val.partition("/")
        model_id, _, variant = rest.partition("#")
        if provider_id.strip() and model_id.strip() and variant.strip():
            result["model"] = {
                "providerID": provider_id.strip(),
                "model": model_id.strip(),
                "variant": variant.strip(),
            }

    # Guardrails and baseline permissions always survive and come first.
    result["permissions"] = _merge_rules(BASELINE_PERMISSIONS, base.get("permissions"))
    result["policies"] = _merge_rules(BASELINE_POLICIES, base.get("policies"))

    allow_full_auto = _truthy(opts.get("allow_full_auto"), False)
    mode = str(opts.get("execution_mode") or "default").strip().lower()
    default_agent = EXECUTION_AGENTS.get(mode, "ha-safe")
    if default_agent == "ha-full-auto" and not allow_full_auto:
        default_agent = "ha-safe"
    result["default_agent"] = default_agent

    existing_agents = base.get("agents") if isinstance(base.get("agents"), dict) else {}
    agents: dict[str, Any] = {k: copy.deepcopy(v) for k, v in existing_agents.items()}
    agents["ha-safe"] = copy.deepcopy(AGENT_DEFS["ha-safe"])
    agents["ha-accept-edits"] = copy.deepcopy(AGENT_DEFS["ha-accept-edits"])
    if allow_full_auto:
        agents["ha-full-auto"] = copy.deepcopy(AGENT_DEFS["ha-full-auto"])
    else:
        agents.pop("ha-full-auto", None)
    result["agents"] = agents

    result["update"] = "disable"
    result["instructions"] = [INSTRUCTIONS_PATH]
    result["skills"] = [SKILLS_PATH]

    existing_mcp = base.get("mcp") if isinstance(base.get("mcp"), dict) else {}
    mcp: dict[str, Any] = copy.deepcopy(existing_mcp)
    servers = mcp.get("servers") if isinstance(mcp.get("servers"), dict) else {}
    servers = copy.deepcopy(servers)
    servers.pop("home-assistant", None)
    if _bool_option(opts, ("ha_mcp", "enable_ha_mcp"), True):
        servers["home-assistant"] = copy.deepcopy(HA_MCP_SERVER)
    mcp["servers"] = servers
    result["mcp"] = mcp

    existing_exp = base.get("experimental") if isinstance(base.get("experimental"), dict) else {}
    experimental = copy.deepcopy(existing_exp)
    experimental["location_idle_timeout"] = False
    result["experimental"] = experimental

    default_model = opts.get("default_model")
    if isinstance(default_model, str) and default_model.strip() and default_model.strip().lower() != "null":
        result["model"] = default_model.strip()
    elif isinstance(default_model, dict) and default_model:
        result["model"] = copy.deepcopy(default_model)

    return result


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    options_path = Path(args[0]) if len(args) > 0 else Path(os.environ.get("OC_OPTIONS_PATH", "/data/options.json"))
    config_path = Path(args[1]) if len(args) > 1 else Path(os.environ.get("OC_CONFIG_PATH", str(CONFIG_PATH)))
    options: dict[str, Any] = {}
    try:
        loaded = json.loads(options_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            options = loaded
    except (OSError, ValueError, UnicodeError):
        options = {}
    merged = merge_addon_keys(load_config(config_path), options)
    save_config(merged, config_path)
    servers = merged.get("mcp", {}).get("servers", {})
    print(
        f"oc_config: default_agent={merged.get('default_agent')} "
        f"mcp={'on' if 'home-assistant' in servers else 'off'} "
        f"full_auto={'on' if 'ha-full-auto' in merged.get('agents', {}) else 'off'} "
        f"-> {config_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
