#!/usr/bin/env python3
"""Probe upstream Google Antigravity CLI (`agy`) & ACP capabilities and diff against a baseline.

Runs strictly unauthenticated in a temporary HOME directory so it can execute
safely in GitHub Actions without any Google credentials or secrets.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

FLAG_RE = re.compile(r"^\s{2,}(-{1,2}[A-Za-z0-9][A-Za-z0-9_-]*)\s{2,}(.+?)\s*$")
SUBCMD_RE = re.compile(r"^\s{2,}([a-z][a-z0-9_-]*)\s{2,}(.+?)\s*$")
VERSION_HEADING_RE = re.compile(r"^(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?):\s*$")
RELEVANT_KEYWORDS_RE = re.compile(
    r"\b(?:acp|session/[a-z_]+|usage|fork|pdf|audio|mcp|sandbox|quota|tier|btw|attachment|artifact|compact|stream|oauth|auth)\b",
    re.IGNORECASE,
)


def _run_cmd(args: list[str], *, env: dict[str, str], timeout: int = 20) -> str:
    proc = subprocess.run(
        args,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    output = (proc.stdout or "").strip()
    if not output and proc.stderr:
        output = proc.stderr.strip()
    return output


def parse_cli_help(text: str) -> dict[str, dict[str, str]]:
    """Parse `agy --help` or `agy <subcmd> --help` into sorted flags and subcommands."""
    flags: dict[str, str] = {}
    subcommands: dict[str, str] = {}
    in_subcommands = False

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        lower = stripped.lower()
        if not raw_line.startswith((" ", "\t")):
            if lower.startswith("available subcommands:"):
                in_subcommands = True
                continue
            if lower.startswith("flags:") or lower.startswith("usage:") or lower.startswith("usage of "):
                in_subcommands = False
                continue
        if not stripped:
            continue

        if in_subcommands:
            m = SUBCMD_RE.match(raw_line)
            if m:
                subcommands[m.group(1)] = m.group(2).strip()
        else:
            m = FLAG_RE.match(raw_line)
            if m:
                flags[m.group(1)] = m.group(2).strip()

    return {
        "flags": dict(sorted(flags.items())),
        "subcommands": dict(sorted(subcommands.items())),
    }


def parse_changelog_sections(text: str) -> list[tuple[str, str]]:
    """Parse `agy changelog` output into ordered `(version, body)` sections (newest first)."""
    sections: list[tuple[str, str]] = []
    current_ver: str | None = None
    buf: list[str] = []

    for line in text.splitlines():
        m = VERSION_HEADING_RE.match(line.strip())
        if m:
            if current_ver is not None:
                sections.append((current_ver, "\n".join(buf).strip()))
            current_ver = m.group(1)
            buf = []
        elif current_ver is not None:
            buf.append(line)

    if current_ver is not None:
        sections.append((current_ver, "\n".join(buf).strip()))
    return sections


def extract_new_changelog(
    text: str,
    baseline_version: str,
    *,
    max_chars: int = 24000,
) -> tuple[list[tuple[str, str]], bool]:
    """Return all changelog sections strictly newer than `baseline_version` (capped by `max_chars`)."""
    sections = parse_changelog_sections(text)
    if not sections:
        return [], False

    picked: list[tuple[str, str]] = []
    for ver, body in sections:
        if baseline_version and ver == baseline_version:
            break
        picked.append((ver, body))
        # Safety cap if baseline_version is never encountered (e.g. very old baseline)
        if len(picked) >= 10:
            break

    total = 0
    capped: list[tuple[str, str]] = []
    truncated = False
    for ver, body in picked:
        chunk_len = len(ver) + len(body) + 8
        if total + chunk_len > max_chars:
            remaining = max(0, max_chars - total - len(ver) - 32)
            if remaining > 200:
                capped.append((ver, body[:remaining].rstrip() + "\n... (truncated)"))
            truncated = True
            break
        capped.append((ver, body))
        total += chunk_len

    return capped, truncated


def extract_relevant_changelog_bullets(sections: list[tuple[str, str]], *, limit: int = 20) -> list[str]:
    """Pull out changelog bullets mentioning ACP/mobile-relevant features."""
    highlights: list[str] = []
    for ver, body in sections:
        for raw_line in body.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith(("·", "-", "*")):
                cleaned = line.lstrip("·-* ").strip()
                if RELEVANT_KEYWORDS_RE.search(cleaned):
                    highlights.append(f"[{ver}] {cleaned}")
                    if len(highlights) >= limit:
                        return highlights
    return highlights


def probe_acp_initialize(agy_bin: str, *, timeout: int = 15) -> dict[str, Any]:
    """Run an unauthenticated `agy acp` `initialize` handshake in a clean temp HOME."""
    with tempfile.TemporaryDirectory(prefix="agy-probe-") as tmpdir:
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": tmpdir,
        }
        proc = subprocess.Popen(
            [agy_bin, "acp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
        )
        try:
            req = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": 1, "clientCapabilities": {}},
            }
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()

            # Read until we receive the id=1 response
            result_payload: dict[str, Any] | None = None
            import selectors

            sel = selectors.DefaultSelector()
            sel.register(proc.stdout, selectors.EVENT_READ)
            deadline = _monotonic() + timeout
            while _monotonic() < deadline:
                rem = max(0.1, deadline - _monotonic())
                events = sel.select(timeout=rem)
                if not events:
                    break
                line = proc.stdout.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and msg.get("id") == 1:
                    result_payload = msg.get("result") or {}
                    break
            sel.close()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)

        if result_payload is None:
            raise RuntimeError("Timed out waiting for `agy acp` initialize response")

        auth_methods = result_payload.get("authMethods") or []
        norm_auth = sorted(
            [
                {
                    "id": str(m.get("id", "")),
                    "name": str(m.get("name", "")),
                    "description": str(m.get("description", "")),
                }
                for m in auth_methods
                if isinstance(m, dict)
            ],
            key=lambda x: x["id"],
        )

        return {
            "protocolVersion": result_payload.get("protocolVersion"),
            "agentInfo": result_payload.get("agentInfo") or {},
            "agentCapabilities": result_payload.get("agentCapabilities") or {},
            "authMethods": norm_auth,
        }


def _monotonic() -> float:
    import time

    return time.monotonic()


def build_snapshot(agy_bin: str, *, version_override: str | None = None) -> dict[str, Any]:
    """Capture a deterministic capability & CLI snapshot for `agy_bin`."""
    with tempfile.TemporaryDirectory(prefix="agy-help-") as tmpdir:
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": tmpdir,
        }
        top_help = _run_cmd([agy_bin, "--help"], env=env)
        acp_help = _run_cmd([agy_bin, "acp", "--help"], env=env)

    acp_init = probe_acp_initialize(agy_bin)
    cli_parsed = parse_cli_help(top_help)
    acp_parsed = parse_cli_help(acp_help)

    version = (
        (version_override or "").strip()
        or str((acp_init.get("agentInfo") or {}).get("version") or "").strip()
        or "unknown"
    )

    return {
        "schemaVersion": 1,
        "version": version,
        "acp": acp_init,
        "cli": cli_parsed,
        "acpCliFlags": acp_parsed["flags"],
    }


def _flatten_dict(obj: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten nested dicts into dotted key paths (keeping empty dicts as leaf markers)."""
    if isinstance(obj, dict):
        if not obj:
            return {prefix: {}} if prefix else {}
        out: dict[str, Any] = {}
        for k in sorted(obj.keys()):
            path = f"{prefix}.{k}" if prefix else str(k)
            out.update(_flatten_dict(obj[k], path))
        return out
    return {prefix: obj}


def diff_nested(old: dict[str, Any], new: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Compute sorted added, removed, and changed dotted paths between two nested dicts."""
    old_flat = _flatten_dict(old or {})
    new_flat = _flatten_dict(new or {})

    added = [
        {"path": k, "value": new_flat[k]}
        for k in sorted(set(new_flat) - set(old_flat))
    ]
    removed = [
        {"path": k, "value": old_flat[k]}
        for k in sorted(set(old_flat) - set(new_flat))
    ]
    changed = [
        {"path": k, "old": old_flat[k], "new": new_flat[k]}
        for k in sorted(set(old_flat) & set(new_flat))
        if old_flat[k] != new_flat[k]
    ]
    return {"added": added, "removed": removed, "changed": changed}


def diff_flat_map(old: dict[str, str], new: dict[str, str]) -> dict[str, list[dict[str, str]]]:
    """Compute added and removed entries in a flat string map (flags or subcommands)."""
    old_map = old or {}
    new_map = new or {}
    return {
        "added": [
            {"name": k, "description": new_map[k]}
            for k in sorted(set(new_map) - set(old_map))
        ],
        "removed": [
            {"name": k, "description": old_map[k]}
            for k in sorted(set(old_map) - set(new_map))
        ],
    }


def _index_auth_methods(methods: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(m.get("id", "")): m for m in (methods or []) if isinstance(m, dict) and m.get("id")}


def compute_diff(
    baseline: dict[str, Any],
    current: dict[str, Any],
    *,
    changelog_text: str = "",
) -> dict[str, Any]:
    """Diff two snapshots and extract relevant upstream changelog entries."""
    old_ver = str(baseline.get("version") or "unknown")
    new_ver = str(current.get("version") or "unknown")

    old_acp = baseline.get("acp") or {}
    new_acp = current.get("acp") or {}

    cap_diff = diff_nested(
        old_acp.get("agentCapabilities") or {},
        new_acp.get("agentCapabilities") or {},
    )
    auth_diff = diff_nested(
        _index_auth_methods(old_acp.get("authMethods") or []),
        _index_auth_methods(new_acp.get("authMethods") or []),
    )

    old_cli = baseline.get("cli") or {}
    new_cli = current.get("cli") or {}
    subcmd_diff = diff_flat_map(old_cli.get("subcommands") or {}, new_cli.get("subcommands") or {})
    cli_flag_diff = diff_flat_map(old_cli.get("flags") or {}, new_cli.get("flags") or {})
    acp_flag_diff = diff_flat_map(
        baseline.get("acpCliFlags") or {},
        current.get("acpCliFlags") or {},
    )

    changelog_sections, changelog_truncated = extract_new_changelog(changelog_text, old_ver)
    relevant_bullets = extract_relevant_changelog_bullets(changelog_sections)

    surface_changes = any(
        [
            cap_diff["added"],
            cap_diff["removed"],
            cap_diff["changed"],
            auth_diff["added"],
            auth_diff["removed"],
            auth_diff["changed"],
            subcmd_diff["added"],
            subcmd_diff["removed"],
            cli_flag_diff["added"],
            cli_flag_diff["removed"],
            acp_flag_diff["added"],
            acp_flag_diff["removed"],
            old_acp.get("protocolVersion") != new_acp.get("protocolVersion"),
        ]
    )

    return {
        "old_version": old_ver,
        "new_version": new_ver,
        "version_changed": old_ver != new_ver,
        "has_surface_changes": surface_changes,
        "protocol_version_old": old_acp.get("protocolVersion"),
        "protocol_version_new": new_acp.get("protocolVersion"),
        "acp_capabilities": cap_diff,
        "acp_auth_methods": auth_diff,
        "cli_subcommands": subcmd_diff,
        "cli_flags": cli_flag_diff,
        "acp_cli_flags": acp_flag_diff,
        "relevant_changelog_bullets": relevant_bullets,
        "changelog_sections": [
            {"version": ver, "body": body} for ver, body in changelog_sections
        ],
        "changelog_truncated": changelog_truncated,
    }


def _fmt_val(val: Any) -> str:
    return json.dumps(val, sort_keys=True)


def render_issue_markdown(diff: dict[str, Any]) -> str:
    """Render a structured, human- and agent-friendly GitHub issue body."""
    old_v = diff["old_version"]
    new_v = diff["new_version"]
    meta = json.dumps(
        {
            "old_version": old_v,
            "new_version": new_v,
            "has_surface_changes": diff["has_surface_changes"],
        },
        sort_keys=True,
    )

    lines: list[str] = [
        f"<!-- agy-upstream: {meta} -->",
        f"## Upstream `agy` Release Detected: `{old_v}` → `{new_v}`",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Baseline version | `{old_v}` |",
        f"| Latest version | `{new_v}` |",
        f"| ACP protocolVersion | `{diff['protocol_version_old']}` → `{diff['protocol_version_new']}` |",
        f"| ACP capabilities diff | +{len(diff['acp_capabilities']['added'])} / -{len(diff['acp_capabilities']['removed'])} / ~{len(diff['acp_capabilities']['changed'])} |",
        f"| `agy acp` flags diff | +{len(diff['acp_cli_flags']['added'])} / -{len(diff['acp_cli_flags']['removed'])} |",
        f"| CLI subcommands & flags diff | +{len(diff['cli_subcommands']['added']) + len(diff['cli_flags']['added'])} / -{len(diff['cli_subcommands']['removed']) + len(diff['cli_flags']['removed'])} |",
        "",
    ]

    # 1. ACP & mobile-relevant highlights from changelog
    highlights = diff.get("relevant_changelog_bullets") or []
    lines.append("### ACP & Mobile-Relevant Changelog Highlights")
    if highlights:
        for item in highlights:
            lines.append(f"- {item}")
    else:
        lines.append("_No ACP/mobile keyword matches in the new changelog entries._")
    lines.append("")

    # 2. ACP capabilities & _meta diff
    cap = diff["acp_capabilities"]
    auth = diff["acp_auth_methods"]
    lines.append("### ACP `initialize` Capability & Auth Changes")
    if not any([cap["added"], cap["removed"], cap["changed"], auth["added"], auth["removed"], auth["changed"]]):
        lines.append("_No changes in unauthenticated `initialize` capabilities or auth methods._")
    else:
        for entry in cap["added"]:
            lines.append(f"- **Added capability** `{entry['path']}` = `{_fmt_val(entry['value'])}`")
        for entry in cap["changed"]:
            lines.append(f"- **Changed capability** `{entry['path']}`: `{_fmt_val(entry['old'])}` → `{_fmt_val(entry['new'])}`")
        for entry in cap["removed"]:
            lines.append(f"- **Removed capability** `{entry['path']}` (was `{_fmt_val(entry['value'])}`)")
        for entry in auth["added"]:
            lines.append(f"- **Added authMethod** `{entry['path']}` = `{_fmt_val(entry['value'])}`")
        for entry in auth["changed"]:
            lines.append(f"- **Changed authMethod** `{entry['path']}`: `{_fmt_val(entry['old'])}` → `{_fmt_val(entry['new'])}`")
        for entry in auth["removed"]:
            lines.append(f"- **Removed authMethod** `{entry['path']}`")
    lines.append("")

    # 3. CLI & agy acp flag changes
    acp_flags = diff["acp_cli_flags"]
    subcmds = diff["cli_subcommands"]
    cli_flags = diff["cli_flags"]
    lines.append("### CLI & `agy acp` Surface Changes")
    if not any([acp_flags["added"], acp_flags["removed"], subcmds["added"], subcmds["removed"], cli_flags["added"], cli_flags["removed"]]):
        lines.append("_No added or removed CLI subcommands or flags._")
    else:
        for entry in acp_flags["added"]:
            lines.append(f"- **Added `agy acp` flag** `{entry['name']}` — {entry['description']}")
        for entry in acp_flags["removed"]:
            lines.append(f"- **Removed `agy acp` flag** `{entry['name']}`")
        for entry in subcmds["added"]:
            lines.append(f"- **Added CLI subcommand** `agy {entry['name']}` — {entry['description']}")
        for entry in subcmds["removed"]:
            lines.append(f"- **Removed CLI subcommand** `agy {entry['name']}`")
        for entry in cli_flags["added"]:
            lines.append(f"- **Added CLI flag** `{entry['name']}` — {entry['description']}")
        for entry in cli_flags["removed"]:
            lines.append(f"- **Removed CLI flag** `{entry['name']}`")
    lines.append("")

    # 4. Full upstream changelog collapsible block
    sections = diff.get("changelog_sections") or []
    if sections:
        lines.append("<details>")
        lines.append(f"<summary>Full upstream <code>agy changelog</code> since <code>{old_v}</code> ({len(sections)} release(s))</summary>")
        lines.append("")
        for sec in sections:
            lines.append(f"#### `{sec['version']}`")
            lines.append(sec["body"])
            lines.append("")
        if diff.get("changelog_truncated"):
            lines.append("_Note: changelog output was truncated to fit GitHub issue limits._")
            lines.append("")
        lines.append("</details>")
        lines.append("")

    # 5. Review checklist
    lines.extend(
        [
            "### Triage Checklist",
            "- [ ] Review new ACP capabilities, `_meta` fields, and `agy acp` flags for potential Antigravity Mobile features or regressions",
            "- [ ] Check if bundled GHCR image rebuild is warranted",
            f"- [ ] Refresh `.github/agy-baseline.json` to `{new_v}` once reviewed",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Probe and diff upstream agy CLI / ACP capabilities")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_snap = sub.add_parser("snapshot", help="Capture a capability/CLI snapshot JSON from an agy binary")
    p_snap.add_argument("--agy", required=True, help="Path to agy executable")
    p_snap.add_argument("--version", default=None, help="Explicit version string (e.g. from manifest)")
    p_snap.add_argument("--out", required=True, help="Output JSON path")

    p_diff = sub.add_parser("diff", help="Diff baseline and current snapshots and render issue Markdown")
    p_diff.add_argument("--baseline", required=True, help="Path to baseline JSON")
    p_diff.add_argument("--current", required=True, help="Path to current snapshot JSON")
    p_diff.add_argument("--changelog", default=None, help="Optional path to raw `agy changelog` output")
    p_diff.add_argument("--out-md", default=None, help="Optional output Markdown report path")
    p_diff.add_argument("--out-json", default=None, help="Optional output structured JSON diff path")

    args = parser.parse_args(argv)

    if args.cmd == "snapshot":
        snap = build_snapshot(args.agy, version_override=args.version)
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(snap, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return 0

    if args.cmd == "diff":
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        current = json.loads(Path(args.current).read_text(encoding="utf-8"))
        changelog_text = ""
        if args.changelog and Path(args.changelog).exists():
            changelog_text = Path(args.changelog).read_text(encoding="utf-8", errors="replace")
        diff_obj = compute_diff(baseline, current, changelog_text=changelog_text)
        md = render_issue_markdown(diff_obj)
        if args.out_json:
            Path(args.out_json).write_text(
                json.dumps(diff_obj, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        if args.out_md:
            Path(args.out_md).write_text(md, encoding="utf-8")
        else:
            sys.stdout.write(md)
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
