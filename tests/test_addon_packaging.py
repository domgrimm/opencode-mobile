"""Packaging, manifest, script syntax, and Ingress-safety tests."""

from __future__ import annotations

import py_compile
import re
import subprocess
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ADDON = ROOT / "opencode-mobile"


class TestAddonPackaging(unittest.TestCase):
    def test_repository_yaml(self) -> None:
        data = yaml.safe_load((ROOT / "repository.yaml").read_text(encoding="utf-8"))
        self.assertEqual(data.get("name"), "OpenCode Mobile for Home Assistant (Beta)")
        self.assertEqual(data.get("url"), "https://github.com/domgrimm/opencode-mobile")
        self.assertEqual(data.get("maintainer"), "domgrimm")

    def test_config_yaml_and_translations(self) -> None:
        cfg = yaml.safe_load((ADDON / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(cfg["name"], "OpenCode Mobile (Beta)")
        self.assertEqual(cfg["slug"], "opencode_mobile")
        self.assertEqual(cfg["stage"], "experimental")
        self.assertEqual(cfg["url"], "https://github.com/domgrimm/opencode-mobile")
        self.assertEqual(cfg["panel_title"], "OpenCode Beta")
        self.assertEqual(cfg["panel_icon"], "mdi:console")
        self.assertIn("opencode", str(cfg.get("description", "")).lower())
        self.assertTrue(cfg["ingress"])
        self.assertEqual(cfg["ingress_port"], 7681)
        self.assertIs(cfg.get("panel_admin"), False)
        self.assertTrue(cfg["homeassistant_api"])
        self.assertTrue(cfg["hassio_api"])
        self.assertEqual(cfg["hassio_role"], "manager")
        self.assertEqual(
            cfg.get("map"),
            [
                "homeassistant_config:rw",
                "app_config:rw",
                "share:rw",
                "ssl:ro",
                "backup:rw",
            ],
        )
        expected_options = {
            "opencode_auto_update",
            "working_directory",
            "execution_mode",
            "allow_full_auto",
            "enable_safety_hooks",
            "auto_backup_before_edit",
            "backup_retention_days",
            "ha_mcp",
            "enable_terminal_tab",
            "allowed_non_admin_users",
            "allowed_apps",
            "per_user_chats",
            "notify_service",
            "event_token",
        }
        self.assertEqual(set(cfg["options"].keys()), expected_options)
        self.assertEqual(set(cfg["schema"].keys()), expected_options)
        self.assertNotIn("gemini_api_key", cfg["options"])
        self.assertIs(cfg["options"].get("opencode_auto_update"), True)
        self.assertEqual(cfg["options"].get("working_directory"), "/homeassistant")
        self.assertEqual(cfg["options"].get("execution_mode"), "default")
        self.assertIs(cfg["options"].get("allow_full_auto"), False)
        self.assertIs(cfg["options"].get("enable_safety_hooks"), True)
        self.assertIs(cfg["options"].get("auto_backup_before_edit"), True)
        self.assertEqual(cfg["options"].get("backup_retention_days"), 14)
        self.assertIs(cfg["options"].get("ha_mcp"), True)
        self.assertIs(cfg["options"].get("enable_terminal_tab"), True)
        self.assertEqual(cfg["options"].get("allowed_non_admin_users"), [])
        self.assertEqual(cfg["options"].get("allowed_apps"), [])
        self.assertIs(cfg["options"].get("per_user_chats"), False)
        self.assertEqual(cfg["options"].get("notify_service"), "")
        self.assertEqual(cfg["options"].get("event_token"), "")
        self.assertEqual(
            cfg["schema"].get("execution_mode"),
            "list(default|accept-edits|plan|auto)",
        )
        self.assertEqual(cfg["schema"].get("event_token"), "password?")
        self.assertEqual(cfg["schema"].get("backup_retention_days"), "int(1,)")

        trans = yaml.safe_load((ADDON / "translations" / "en.yaml").read_text(encoding="utf-8"))
        self.assertEqual(set(trans["configuration"].keys()), set(cfg["options"].keys()))
        for key, entry in trans["configuration"].items():
            self.assertTrue(entry.get("name"), f"Missing translation name for {key}")
            self.assertTrue(entry.get("description"), f"Missing translation description for {key}")
        self.assertRegex(str(cfg.get("image", "")), r"^ghcr\.io/[a-z0-9-]+/opencode-mobile-\{arch\}$")

    def test_publication_docs_and_branding_assets(self) -> None:
        for path in [
            ROOT / "README.md",
            ROOT / "LICENSE",
            ADDON / "README.md",
            ADDON / "DOCS.md",
            ADDON / "CHANGELOG.md",
        ]:
            self.assertTrue(path.is_file(), f"Missing {path}")
            self.assertGreater(path.stat().st_size, 100, f"File too small: {path}")

        import struct

        png_magic = b"\x89PNG\r\n\x1a\n"
        expected_sizes = {ADDON / "icon.png": (256, 256), ADDON / "logo.png": (512, 512)}
        for img, size in expected_sizes.items():
            self.assertTrue(img.is_file(), f"Missing branding image: {img}")
            data = img.read_bytes()
            self.assertTrue(data.startswith(png_magic), f"Invalid PNG header in {img}")
            self.assertGreater(len(data), 1024, f"Branding image too small: {img}")
            self.assertEqual(struct.unpack(">II", data[16:24]), size, f"Wrong dimensions for {img}")

    def test_python_files_compile(self) -> None:
        for py_file in (ADDON / "app").glob("*.py"):
            py_compile.compile(str(py_file), doraise=True)

    def test_shell_scripts_syntax(self) -> None:
        scripts = [
            ADDON / "rootfs/etc/cont-init.d/00-setup-opencode.sh",
            ADDON / "rootfs/etc/services.d/web/run",
            ADDON / "rootfs/etc/services.d/web/finish",
            ADDON / "rootfs/etc/services.d/opencode/run",
            ADDON / "rootfs/etc/services.d/ttyd/run",
            ADDON / "rootfs/etc/services.d/ttyd/finish",
            ADDON / "rootfs/usr/local/bin/ha-api",
            ADDON / "rootfs/usr/local/bin/prepare-ttyd-ui",
            ADDON / "rootfs/usr/local/bin/terminal-entrypoint",
        ]
        scripts.extend(sorted((ADDON / "harness/ha/skills").rglob("*.sh")))
        for script in scripts:
            self.assertTrue(script.is_file(), f"Missing {script}")
            res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"Syntax error in {script}: {res.stderr}")
        self.assertFalse((ADDON / "rootfs/etc/cont-init.d/00-setup-antigravity.sh").exists())

    def test_dockerfile_and_workflows(self) -> None:
        dockerfile = (ADDON / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("FROM ghcr.io/home-assistant/${BUILD_ARCH}-base-debian:bookworm", dockerfile)
        self.assertRegex(dockerfile, r"(?m)^ARG OPENCODE_VERSION=\d+\.\d+\.\d+")
        self.assertIn("opencode.ai/files/bin/${OPENCODE_VERSION}/opencode-linux-${OPENCODE_ARCH}.tar.gz", dockerfile)
        self.assertIn("COPY app/ /opt/opencode-mobile/", dockerfile)
        self.assertNotIn("antigravity", dockerfile.lower())
        self.assertNotIn("agy", dockerfile.lower())

        build_wf = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        self.assertIn("opencode-mobile", build_wf)
        self.assertIn("opencode-mobile-${BUILD_ARCH}", build_wf)
        self.assertIn("OPENCODE_VERSION", build_wf)

        tests_wf = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8"))
        steps = tests_wf["jobs"]["unittest"]["steps"]
        self.assertTrue(any("3.11" in str(step.get("with", {}).get("python-version", "")) for step in steps))
        self.assertTrue(any("20" in str(step.get("with", {}).get("node-version", "")) for step in steps))
        self.assertTrue(any("pyyaml" in str(step.get("run", "")) and "aiohttp" in str(step.get("run", "")) for step in steps))

        watch_wf = yaml.safe_load(
            (ROOT / ".github/workflows/watch-opencode-upstream.yml").read_text(encoding="utf-8")
        )
        triggers = watch_wf.get("on") or watch_wf.get(True)
        self.assertIn("schedule", triggers)
        self.assertIn("workflow_dispatch", triggers)
        self.assertIn("pull-requests", str(watch_wf.get("permissions", "")))
        self.assertFalse((ROOT / ".github/workflows/watch-agy-upstream.yml").exists())
        self.assertFalse((ROOT / ".github/scripts/probe_agy_upstream.py").exists())

    def test_service_scripts_use_opencode_paths_and_env(self) -> None:
        web_run = (ADDON / "rootfs/etc/services.d/web/run").read_text(encoding="utf-8")
        self.assertIn("/opt/opencode-mobile/server.py", web_run)
        self.assertIn("PORT=7681", web_run)
        self.assertIn("/etc/profile.d/opencode-ha.sh", web_run)
        self.assertIn("OC_ENABLE_TERMINAL", web_run)
        self.assertIn("OC_WORK_DIR", web_run)
        self.assertNotIn("antigravity", web_run.lower())
        self.assertNotIn("AGY_", web_run)

        for rel in (
            "rootfs/etc/services.d/web/run",
            "rootfs/etc/services.d/web/finish",
            "rootfs/etc/services.d/ttyd/run",
            "rootfs/etc/services.d/ttyd/finish",
            "rootfs/usr/local/bin/ha-api",
            "rootfs/usr/local/bin/terminal-entrypoint",
        ):
            text = (ADDON / rel).read_text(encoding="utf-8")
            self.assertNotIn("antigravity", text.lower(), rel)
            self.assertNotIn("AGY_", text, rel)

    def test_frontend_uses_ingress_safe_relative_urls(self) -> None:
        html = (ADDON / "app/static/index.html").read_text(encoding="utf-8")
        js = (ADDON / "app/static/app.js").read_text(encoding="utf-8")

        for rel in (
            "./static/css/themes.css",
            "./static/style.css",
            "./static/css/settings.css",
            "./static/js/themes.js",
            "./static/js/markdown.js",
            "./static/js/voice.js",
            "./static/js/artifacts.js",
            "./static/js/images.js",
            "./static/js/settings.js",
            "./static/app.js",
        ):
            self.assertIn(rel, html, f"Missing modular asset {rel} in index.html")
        self.assertNotIn('href="/static/', html)
        self.assertNotIn('src="/static/', html)
        self.assertIn('new URL("./ws", window.location.href)', js)
        self.assertIn("./terminal/", js)
        self.assertIsNone(re.search(r"https?://cdn\.", html))

    def test_frontend_safe_area_iframe_handling(self) -> None:
        css = (ADDON / "app/static/css/themes.css").read_text(encoding="utf-8")
        themes_js = (ADDON / "app/static/js/themes.js").read_text(encoding="utf-8")
        app_js = (ADDON / "app/static/app.js").read_text(encoding="utf-8")

        self.assertIn("--safe-top-offset: 0px;", css)
        self.assertIn("--safe-bottom-offset: 0px;", css)
        self.assertIn("env(safe-area-inset-top, 0px) - var(--safe-top-offset)", css)
        self.assertIn("env(safe-area-inset-bottom, 0px) - var(--safe-bottom-offset)", css)
        self.assertIn("initSafeArea()", app_js)
        self.assertIn("window.frameElement", themes_js)
        self.assertIn("--safe-top-offset", themes_js)
        self.assertIn("--safe-bottom-offset", themes_js)

    def test_frontend_opt_in_voice_dictation_guardrails(self) -> None:
        html = (ADDON / "app/static/index.html").read_text(encoding="utf-8")
        voice_js = (ADDON / "app/static/js/voice.js").read_text(encoding="utf-8")
        app_js = (ADDON / "app/static/app.js").read_text(encoding="utf-8")
        css = (ADDON / "app/static/style.css").read_text(encoding="utf-8")

        self.assertIn('id="btn-mic"', html)
        self.assertIn('class="composer-icon-btn mic-btn hidden"', html)
        self.assertIn('id="mic-lang-badge"', html)
        self.assertIn('id="voice-lang-popover"', html)
        self.assertIn('id="voice-status-bar"', html)
        self.assertIn('id="voice-status-lang"', html)
        self.assertIn('VOICE_INPUT_KEY = "agy_voice_input"', voice_js)
        self.assertIn('VOICE_LANG_KEY = "agy_voice_lang"', voice_js)
        self.assertIn("VOICE_LONG_PRESS_MS", voice_js)
        self.assertIn("shortVoiceLangCode", voice_js)
        self.assertIn("getEffectiveVoiceLang()", voice_js)
        self.assertIn("window.isSecureContext === false", voice_js)
        self.assertIn("VOICE_SILENCE_MS", voice_js)
        self.assertIn("syncButtonVisibility()", app_js)
        self.assertIn(".mic-btn.listening", css)
        self.assertIn(".mic-lang-badge", css)
        self.assertIn(".voice-lang-popover", css)
        self.assertIn(".voice-status-bar", css)

        # Dictation handlers must never auto-submit prompts
        start_idx = voice_js.index("function startVoiceInput()")
        end_idx = voice_js.index("if (els.btnMic)", start_idx)
        voice_block = voice_js[start_idx:end_idx]
        self.assertNotIn("submitPrompt(", voice_block)
        self.assertNotIn('type: "prompt"', voice_block)

    def test_frontend_permission_presets_valid_and_default_off(self) -> None:
        import json
        import sys

        js = (ADDON / "app/static/js/settings.js").read_text(encoding="utf-8")
        m = re.search(r"const PERMISSION_PRESETS = (\[.*?\]);", js, re.S)
        self.assertIsNotNone(m, "PERMISSION_PRESETS missing from js/settings.js")
        presets = json.loads(
            subprocess.check_output(
                ["node", "-e", f"console.log(JSON.stringify({m.group(1)}))"],
                text=True,
            )
        )
        self.assertGreaterEqual(len(presets), 5)

        sys.path.insert(0, str(ADDON / "app"))
        import settings_manager  # noqa: E402

        allowed_actions = {
            "read",
            "edit",
            "shell",
            "glob",
            "grep",
            "webfetch",
            "websearch",
            "skill",
            "subagent",
            "question",
            "external_directory",
            "ha_api",
            "ha_supervisor",
            "opencode_list_mcp_resources",
            "opencode_read_mcp_resource",
        }
        all_rules: list[tuple[str, str, str]] = []
        for p in presets:
            self.assertTrue(p.get("label"))
            self.assertTrue(p.get("desc"))
            self.assertTrue(p.get("rules"))
            validated = settings_manager._validate_permission_rules(p["rules"])
            self.assertEqual(validated, p["rules"])
            for rule in validated:
                self.assertIn(rule["action"], allowed_actions)
                self.assertEqual(rule["effect"], "allow")
                all_rules.append((rule["action"], rule["resource"], rule["effect"]))

        self.assertEqual(len(all_rules), len(set(all_rules)))

    def test_optional_theme_registry_and_minimal_theme_assets(self) -> None:
        import json

        fonts_dir = ADDON / "app/static/fonts"
        for name in (
            "OFL.txt",
            "ibm-plex-sans-latin-var.woff2",
            "ibm-plex-mono-latin-400.woff2",
            "ibm-plex-mono-latin-500.woff2",
        ):
            self.assertTrue((fonts_dir / name).is_file(), f"Missing bundled font file: {name}")

        css = (ADDON / "app/static/css/themes.css").read_text(encoding="utf-8")
        js = (ADDON / "app/static/js/themes.js").read_text(encoding="utf-8")

        self.assertIn("--bg: #111318;", css)
        self.assertIn("--accent: #38bdf8;", css)
        self.assertIn('url("../fonts/ibm-plex-sans-latin-var.woff2")', css)
        self.assertIn('[data-ui-theme="minimal"]', css)
        self.assertIn('[data-ui-theme="minimal"][data-theme="light"]', css)
        self.assertIn('[data-ui-emoji="false"]', css)

        m = re.search(r"const UI_THEMES = (\[.*?\]);", js, re.S)
        self.assertIsNotNone(m, "UI_THEMES registry missing from js/themes.js")
        themes = json.loads(
            subprocess.check_output(
                ["node", "-e", f"console.log(JSON.stringify({m.group(1)}))"],
                text=True,
            )
        )
        self.assertGreaterEqual(len(themes), 2)
        self.assertEqual(themes[0]["id"], "default")
        self.assertTrue(themes[0]["emoji"])
        minimal = next((t for t in themes if t["id"] == "minimal"), None)
        self.assertIsNotNone(minimal)
        self.assertFalse(minimal["emoji"])
        self.assertIn('localStorage.getItem("agy_ui_theme")', js)

    def test_artifact_blob_download_security_guardrails(self) -> None:
        server_py = (ADDON / "app/server.py").read_text(encoding="utf-8")
        artifacts_js = (ADDON / "app/static/js/artifacts.js").read_text(encoding="utf-8")

        # CSP keeps script-src strictly 'self' while allowing same-origin blob: reads
        self.assertIn("script-src 'self';", server_py)
        self.assertIn("connect-src 'self' blob: ws: wss:;", server_py)

        # PASSIVE_DOWNLOAD_MIMES must never assign active/scriptable MIME types to blob: URLs
        m = re.search(r"const PASSIVE_DOWNLOAD_MIMES = \{([^}]+)\};", artifacts_js, re.S)
        self.assertIsNotNone(m, "PASSIVE_DOWNLOAD_MIMES missing from js/artifacts.js")
        mime_block = m.group(1).lower()
        for active_mime in ("text/html", "image/svg", "xhtml", "javascript"):
            self.assertNotIn(active_mime, mime_block)
        self.assertIn('credentials: "same-origin"', artifacts_js)
        self.assertIn("URL.revokeObjectURL", artifacts_js)

    def test_markdown_nested_lists_preserve_numbering(self) -> None:
        md_js_path = ADDON / "app/static/js/markdown.js"
        script = (
            "const fs = require('fs');"
            "global.window = {};"
            f"eval(fs.readFileSync({str(md_js_path)!r}, 'utf8'));"
            "const r = global.window.AgMarkdown.renderMarkdown;"
            "const nested = r('1. First\\n   - Sub A\\n   - Sub B\\n2. Second\\n   - Sub C\\n3. Third');"
            "const resumed = r('1. First\\n\\nNote\\n\\n2. Second');"
            "console.log(JSON.stringify({ nested, resumed }));"
        )
        import json

        out = json.loads(subprocess.check_output(["node", "-e", script], text=True))
        self.assertEqual(
            out["nested"],
            "<ol><li>First<ul><li>Sub A</li><li>Sub B</li></ul></li>"
            "<li>Second<ul><li>Sub C</li></ul></li>"
            "<li>Third</li></ol>",
        )
        self.assertIn('<ol start="2"><li>Second</li></ol>', out["resumed"])

    def test_js_syntax_with_node(self) -> None:
        js_files = sorted((ADDON / "app/static").rglob("*.js")) + [
            ADDON / "rootfs/usr/share/ttyd/link-fix.js",
        ]
        self.assertGreaterEqual(len(js_files), 7)
        for js_file in js_files:
            res = subprocess.run(
                ["node", "--check", str(js_file)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, f"JS syntax error in {js_file}: {res.stderr}")


if __name__ == "__main__":
    unittest.main()
