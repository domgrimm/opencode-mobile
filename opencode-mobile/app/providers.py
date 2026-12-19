"""Provider sign-in flows on OpenCode's integrations API."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, quote, urlparse

import aiohttp

logger = logging.getLogger("opencode.providers")

BroadcastFn = Callable[[dict[str, Any]], Awaitable[None]]
SuccessFn = Callable[[], Awaitable[None]]

_URL_RE = re.compile(r"https?://[^\s\"'<>]+")
_CONNECTABLE = ("key", "oauth", "command")
_STATE_STATUS = {
    "idle": "idle",
    "link": "awaiting_code",
    "wait_code": "awaiting_code",
    "success": "success",
    "error": "error",
}


def _seg(value: str) -> str:
    return quote(str(value or ""), safe="")


def _clean_error(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    return text[:400] or exc.__class__.__name__


def _error_message(status: int, body: Any) -> str:
    detail = ""
    if isinstance(body, dict):
        detail = str(body.get("message") or body.get("error") or body.get("_tag") or "")
    elif body:
        detail = str(body)
    detail = " ".join(detail.split())[:300]
    return f"OpenCode rejected the request (HTTP {status})" + (f": {detail}" if detail else "")


def _method_summary(method: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"type": str(method.get("type") or "").strip()}
    if method.get("id"):
        out["id"] = str(method["id"])
    if method.get("label"):
        out["label"] = str(method["label"])
    return out


def _provider_summary(raw: dict[str, Any]) -> dict[str, Any] | None:
    pid = str(raw.get("id") or "").strip()
    if not pid:
        return None
    methods = []
    for m in raw.get("methods") or []:
        if not isinstance(m, dict):
            continue
        summary = _method_summary(m)
        if summary["type"]:
            methods.append(summary)
    connections = raw.get("connections")
    return {
        "id": pid,
        "name": str(raw.get("name") or pid),
        "methods": methods,
        "connected": bool(connections) if isinstance(connections, list) else bool(connections),
    }


class ProviderLogin:
    """Drives provider sign-in through OpenCode's `/api/integration` endpoints."""

    def __init__(
        self,
        *,
        http_client: aiohttp.ClientSession | None = None,
        base_url: str | None = None,
        password: str | None = None,
        poll_interval: float = 1.0,
    ) -> None:
        self.http_client = http_client
        self.base_url = (
            base_url
            or os.environ.get("OC_URL")
            or os.environ.get("OPENCODE_URL")
            or "http://127.0.0.1:4096"
        ).rstrip("/")
        self.password = (
            password
            if password is not None
            else (os.environ.get("OC_PASSWORD") or os.environ.get("OPENCODE_PASSWORD") or "")
        )
        self.poll_interval = poll_interval

        self._lock = asyncio.Lock()
        self._poll_task: asyncio.Task[None] | None = None
        self._broadcast: BroadcastFn | None = None
        self._on_success: SuccessFn | None = None

        self.active = False
        self.state = "idle"  # idle | link | wait_code | success | error
        self.status = "idle"  # legacy status read by the UI
        self.url = ""
        self.error = ""
        self.message = ""
        self.provider_id = ""
        self.method_id = ""
        self.attempt_id = ""
        self.providers: list[dict[str, Any]] = []
        self._method_type = ""
        self._needs_paste = False

    # ------------------------------------------------------------------
    # HTTP transport to OpenCode
    # ------------------------------------------------------------------

    async def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        timeout: float = 15.0,
    ) -> tuple[int, Any]:
        url = f"{self.base_url}{path}"
        auth = aiohttp.BasicAuth("opencode", self.password) if self.password else None
        session = self.http_client
        own = session is None or session.closed
        if own:
            session = aiohttp.ClientSession()
        try:
            async with session.request(
                method,
                url,
                json=body,
                auth=auth,
                timeout=aiohttp.ClientTimeout(total=timeout, sock_connect=5),
            ) as resp:
                status = resp.status
                if status in (204, 205):
                    return status, None
                raw = await resp.text()
                if not raw.strip():
                    return status, None
                try:
                    return status, json.loads(raw)
                except ValueError:
                    return status, raw[:500]
        finally:
            if own:
                await session.close()

    async def _fetch_integrations(self) -> list[dict[str, Any]]:
        status, body = await self._request("GET", "/api/integration")
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(_error_message(status, body))
        data = body.get("data")
        raw_items = [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
        providers = [p for p in (_provider_summary(item) for item in raw_items) if p]
        self.providers = providers
        return raw_items

    async def list_providers(self) -> list[dict[str, Any]]:
        try:
            await self._fetch_integrations()
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Could not reach OpenCode: {_clean_error(exc)}") from exc
        return list(self.providers)

    async def disconnect_provider(self, provider_id: str) -> list[dict[str, Any]]:
        pid = str(provider_id or "").strip()
        if not pid:
            raise RuntimeError("Missing provider")
        status, body = await self._request("GET", f"/api/integration/{_seg(pid)}")
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(_error_message(status, body))
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        connections = data.get("connections") if isinstance(data.get("connections"), list) else []
        credential_ids = [
            str(c.get("id"))
            for c in connections
            if isinstance(c, dict) and c.get("type") == "credential" and c.get("id")
        ]
        if not credential_ids:
            if any(isinstance(c, dict) and c.get("type") == "env" for c in connections):
                raise RuntimeError("This provider is connected through environment variables and cannot be disconnected here.")
            raise RuntimeError("This provider is not connected.")
        for credential_id in credential_ids:
            dstatus, dbody = await self._request("DELETE", f"/api/credential/{_seg(credential_id)}")
            if dstatus not in (200, 204, 404):
                raise RuntimeError(_error_message(dstatus, dbody))
        return await self.refresh_providers()

    async def refresh_providers(self) -> list[dict[str, Any]]:
        try:
            return await self.list_providers()
        except Exception as exc:
            logger.debug("Could not refresh providers: %s", exc)
            return list(self.providers)

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "status": self.status,
            "url": self.url,
            "error": self.error,
            "state": self.state,
            "providerId": self.provider_id,
            "methodId": self.method_id,
            "methodType": self._method_type,
            "attemptId": self.attempt_id,
            "message": self.message,
            "providers": list(self.providers),
        }

    def _set_state(self, state: str, *, legacy: str | None = None) -> None:
        self.state = state
        status = legacy or _STATE_STATUS.get(state, state)
        self.status = status
        self.active = status in ("starting", "awaiting_code", "verifying")

    def _event(self) -> dict[str, Any]:
        snap = self.snapshot()
        return {
            "type": "login_update",
            "login": snap,
            "state": snap["state"],
            "providerId": snap["providerId"],
            "methodId": snap["methodId"],
            "url": snap["url"],
            "attemptId": snap["attemptId"],
            "message": snap["message"],
            "providers": snap["providers"],
        }

    async def _emit(self) -> None:
        cb = self._broadcast
        if cb is not None:
            try:
                await cb(self._event())
            except Exception as exc:
                logger.debug("login_update broadcast failed: %s", exc)

    def _fail(self, message: str) -> None:
        self.error = str(message)[:400]
        self.message = ""
        self.url = ""
        self._set_state("error")
        self._on_success = None

    def _pick_method(
        self,
        raw_items: list[dict[str, Any]],
        provider_id: str,
        method: str,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        wanted_method = (method or "").strip()
        for raw in raw_items:
            pid = str(raw.get("id") or "").strip()
            if not pid or (provider_id and pid != provider_id):
                continue
            methods = [m for m in raw.get("methods") or [] if isinstance(m, dict) and m.get("type") in _CONNECTABLE]
            if not methods:
                continue
            if wanted_method:
                for m in methods:
                    if wanted_method in (str(m.get("id") or ""), str(m.get("type") or "")):
                        return raw, m
                # A method id that does not exist on this provider: keep looking only when
                # the caller named a provider explicitly, otherwise try the next provider.
                if provider_id:
                    return None
                continue
            return raw, methods[0]
        return None

    @staticmethod
    def _new_attempt_id(provider_id: str, method_type: str) -> str:
        return f"local:{provider_id}:{method_type}"

    # ------------------------------------------------------------------
    # Public flow: start / submit_code / cancel
    # ------------------------------------------------------------------

    async def start(
        self,
        broadcast: BroadcastFn,
        provider_id: str = "",
        method: str = "",
        *,
        on_success: SuccessFn | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            await self._cancel_backend()
            self._clear_poll()
            self.provider_id = ""
            self.method_id = ""
            self.attempt_id = ""
            self.url = ""
            self.error = ""
            self.message = ""
            self._method_type = ""
            self._needs_paste = False
            self._on_success = on_success
            self._broadcast = broadcast
            self._set_state("wait_code", legacy="starting")
            await self._emit()

            try:
                raw_items = await self._fetch_integrations()
            except Exception as exc:
                self._fail(_clean_error(exc))
                await self._emit()
                return self.snapshot()

            picked = self._pick_method(raw_items, provider_id, method)
            if picked is None:
                self._fail("No connectable provider or sign-in method is available.")
                await self._emit()
                return self.snapshot()
            provider, method_obj = picked
            pid = str(provider.get("id") or "").strip()
            mtype = str(method_obj.get("type") or "").strip()
            mid = str(method_obj.get("id") or mtype)
            self.provider_id = pid
            self.method_id = mid
            self._method_type = mtype

            try:
                if mtype == "key":
                    self.attempt_id = self._new_attempt_id(pid, "key")
                    self._set_state("wait_code")
                    self.message = str(method_obj.get("label") or "") or f"Enter the API key for {provider.get('name') or pid}."
                elif mtype == "oauth":
                    await self._begin_oauth(pid, mid)
                elif mtype == "command":
                    await self._begin_command(pid, mid)
                else:
                    self._fail("This sign-in method is not supported in the app.")
            except Exception as exc:
                logger.warning("Provider sign-in start failed: %s", exc)
                self._fail(_clean_error(exc))

            await self._emit()
            return self.snapshot()

    async def _begin_oauth(self, provider_id: str, method_id: str) -> None:
        status, body = await self._request(
            "POST",
            f"/api/integration/{_seg(provider_id)}/connect/oauth",
            {"methodID": method_id},
        )
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(_error_message(status, body))
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        attempt_id = str(data.get("attemptID") or "").strip()
        if not attempt_id:
            raise RuntimeError("OpenCode did not return a sign-in attempt")
        self.attempt_id = attempt_id
        self.url = str(data.get("url") or "").strip()
        mode = str(data.get("mode") or "").strip().lower()
        self._needs_paste = bool(data.get("paste")) or mode == "code"
        notice = str(data.get("notice") or "").strip()
        instructions = str(data.get("instructions") or "").strip()
        self.message = notice or instructions
        self._set_state("link" if self.url else "wait_code")
        self._start_poll()

    async def _begin_command(self, provider_id: str, method_id: str) -> None:
        status, body = await self._request(
            "POST",
            f"/api/integration/{_seg(provider_id)}/connect/command",
            {"methodID": method_id},
        )
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(_error_message(status, body))
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        attempt_id = str(data.get("attemptID") or "").strip()
        if not attempt_id:
            raise RuntimeError("OpenCode did not return a sign-in attempt")
        self.attempt_id = attempt_id
        self.url = ""
        self.message = self.message or "Follow the sign-in instructions shown here or in the Terminal tab. This dialog updates when you finish."
        self._set_state("wait_code")
        self._start_poll()

    def _start_poll(self) -> None:
        self._clear_poll()
        self._poll_task = asyncio.create_task(self._poll_attempt(), name="provider-login-poll")

    def _clear_poll(self) -> None:
        task = self._poll_task
        self._poll_task = None
        if task is not None and not task.done():
            try:
                current = asyncio.current_task()
            except RuntimeError:
                current = None
            if task is not current:
                task.cancel()

    async def _poll_attempt(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.poll_interval)
                if not self.attempt_id or not self.provider_id:
                    return
                endpoint = "oauth" if self._method_type == "oauth" else "command"
                path = (
                    f"/api/integration/{_seg(self.provider_id)}/connect/{endpoint}"
                    f"/{_seg(self.attempt_id)}"
                )
                try:
                    status, body = await self._request("GET", path)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    continue
                if status in (404, 410):
                    self._fail("Sign-in attempt expired. Start sign-in again.")
                    await self._emit()
                    return
                if status != 200 or not isinstance(body, dict):
                    continue
                data = body.get("data") if isinstance(body.get("data"), dict) else {}
                st = str(data.get("status") or "").strip().lower()
                msg = str(data.get("message") or "").strip()
                if st == "complete":
                    await self._succeed()
                    return
                if st in ("failed", "expired"):
                    self._fail(msg or ("Sign-in expired." if st == "expired" else "Sign-in failed."))
                    await self._emit()
                    return
                if st == "pending":
                    changed = False
                    if msg and msg != self.message:
                        self.message = msg
                        changed = True
                    if not self.url and msg:
                        match = _URL_RE.search(msg)
                        if match:
                            self.url = match.group(0).rstrip(").,;")
                            self._set_state("link")
                            changed = True
                    if changed:
                        await self._emit()
        except asyncio.CancelledError:
            return
        finally:
            if self._poll_task is asyncio.current_task():
                self._poll_task = None

    async def submit_code(
        self,
        attempt_id: str,
        code: str,
        broadcast: BroadcastFn | None = None,
        on_success: SuccessFn | None = None,
    ) -> dict[str, Any]:
        if broadcast is not None:
            self._broadcast = broadcast
        if on_success is not None:
            self._on_success = on_success
        cleaned = (code or "").strip()
        trimmed = cleaned.splitlines()[0].strip() if cleaned else ""
        if not trimmed or len(trimmed) > 4096:
            self._fail("Paste the authorization code or callback URL first.")
            await self._emit()
            return self.snapshot()

        wanted = (attempt_id or "").strip()
        if not self.attempt_id or not self.provider_id or self._method_type not in ("key", "oauth"):
            self._fail("Sign-in session expired. Start sign-in again.")
            await self._emit()
            return self.snapshot()
        if wanted and wanted != self.attempt_id:
            self._fail("Sign-in session expired. Start sign-in again.")
            await self._emit()
            return self.snapshot()

        self.status = "verifying"
        self.active = True
        self.error = ""
        await self._emit()

        try:
            if self._method_type == "key":
                status, body = await self._request(
                    "POST",
                    f"/api/integration/{_seg(self.provider_id)}/connect/key",
                    {"key": trimmed},
                )
                if status in (200, 204):
                    await self._succeed()
                else:
                    self._fail(_error_message(status, body))
                    await self._emit()
            else:
                await self._complete_oauth(trimmed)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._fail(_clean_error(exc))
            await self._emit()
        return self.snapshot()

    async def _complete_oauth(self, code: str) -> None:
        parsed = urlparse(code)
        if parsed.scheme in ("http", "https"):
            values = parse_qs(parsed.query).get("code")
            if values:
                code = values[0]
        self._clear_poll()
        path = (
            f"/api/integration/{_seg(self.provider_id)}/connect/oauth/"
            f"{_seg(self.attempt_id)}/complete"
        )
        status, body = await self._request("POST", path, {"code": code})
        if status not in (200, 204):
            self._fail(_error_message(status, body))
            await self._emit()
            return
        status_path = f"/api/integration/{_seg(self.provider_id)}/connect/oauth/{_seg(self.attempt_id)}"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 25.0
        while loop.time() < deadline:
            try:
                st_code, st_body = await self._request("GET", status_path)
            except Exception:
                st_code, st_body = 0, None
            if st_code == 200 and isinstance(st_body, dict):
                data = st_body.get("data") if isinstance(st_body.get("data"), dict) else {}
                st = str(data.get("status") or "").strip().lower()
                msg = str(data.get("message") or "").strip()
                if st == "complete":
                    await self._succeed()
                    return
                if st in ("failed", "expired"):
                    self._fail(msg or ("Sign-in expired." if st == "expired" else "Sign-in failed."))
                    await self._emit()
                    return
            await asyncio.sleep(0.5)
        self._fail("Timed out verifying the authorization code. Please try signing in again.")
        await self._emit()

    async def _succeed(self) -> None:
        self._clear_poll()
        self.url = ""
        self.error = ""
        self.message = ""
        self._set_state("success")
        cb = self._on_success
        self._on_success = None
        await self._emit()
        if cb is not None:
            try:
                await cb()
            except Exception as exc:
                logger.warning("Post sign-in callback failed: %s", exc)

    async def cancel(self, attempt_id: Any = "", broadcast: BroadcastFn | None = None) -> None:
        # Tolerate the legacy cancel(broadcast) call style.
        if callable(attempt_id) and broadcast is None:
            broadcast = attempt_id
            attempt_id = ""
        wanted = str(attempt_id or "").strip()
        if wanted and self.attempt_id and wanted != self.attempt_id:
            return
        if broadcast is not None:
            self._broadcast = broadcast
        async with self._lock:
            await self._cancel_backend()
            self._clear_poll()
            self.provider_id = ""
            self.method_id = ""
            self.attempt_id = ""
            self.url = ""
            self.error = ""
            self.message = ""
            self._method_type = ""
            self._needs_paste = False
            self._on_success = None
            self._set_state("idle")
        await self._emit()

    async def _cancel_backend(self) -> None:
        pid = self.provider_id
        attempt = self.attempt_id
        mtype = self._method_type
        if not pid or not attempt or attempt.startswith("local:") or mtype not in ("oauth", "command"):
            return
        endpoint = "oauth" if mtype == "oauth" else "command"
        path = f"/api/integration/{_seg(pid)}/connect/{endpoint}/{_seg(attempt)}"
        try:
            await self._request("DELETE", path, timeout=5.0)
        except Exception as exc:
            logger.debug("Could not cancel provider sign-in attempt: %s", exc)
