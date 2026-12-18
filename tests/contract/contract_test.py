#!/usr/bin/env python3
"""Contract test against a real `opencode serve` and a local stub provider."""
import base64
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback

STUB_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stub_provider.mjs")
PASSWORD = "contract-test-password"
STUB_KEY = "contract-stub-key"


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def free_port():
    for _ in range(50):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port > 4900:
            return port
    raise RuntimeError("could not find a free port above 4900")


def auth_header():
    token = base64.b64encode(f"opencode:{PASSWORD}".encode()).decode()
    return f"Basic {token}"


class Api:
    def __init__(self, port):
        self.port = port

    def request(self, method, path, body=None, timeout=30):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        headers = {"Authorization": auth_header()}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            text = raw.decode("utf-8", "replace")
            try:
                parsed = json.loads(text) if text else None
            except json.JSONDecodeError:
                parsed = text
            return resp.status, parsed
        finally:
            conn.close()


class EventStream:
    def __init__(self, port):
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        self.conn.request(
            "GET",
            "/api/event",
            headers={"Authorization": auth_header(), "Accept": "text/event-stream"},
        )
        self.resp = self.conn.getresponse()
        if self.resp.status != 200:
            raise RuntimeError(f"GET /api/event returned {self.resp.status}")
        self.content_type = self.resp.getheader("Content-Type", "")
        self.events = []
        self.bad_frames = []
        self.cond = threading.Condition()
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._read, name="sse-reader", daemon=True)
        self.thread.start()

    def _read(self):
        try:
            while not self.stopped.is_set():
                line = self.resp.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").rstrip("\r\n")
                if not text or text.startswith(":"):
                    continue
                if not text.startswith("data:"):
                    with self.cond:
                        self.bad_frames.append(text)
                        self.cond.notify_all()
                    continue
                payload = text[5:].strip()
                try:
                    event = json.loads(payload)
                    if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                        raise ValueError("missing string type field")
                except Exception as exc:
                    with self.cond:
                        self.bad_frames.append(f"{text!r}: {exc}")
                        self.cond.notify_all()
                    continue
                with self.cond:
                    self.events.append(event)
                    self.cond.notify_all()
        except Exception as exc:
            if not self.stopped.is_set():
                with self.cond:
                    self.bad_frames.append(f"reader error: {exc}")
                    self.cond.notify_all()

    def mark(self):
        with self.cond:
            return len(self.events)

    def wait(self, predicate, timeout=20, since=0):
        deadline = time.monotonic() + timeout
        with self.cond:
            while True:
                for event in self.events[since:]:
                    if predicate(event):
                        return event
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self.cond.wait(remaining)

    def events_since(self, since):
        with self.cond:
            return list(self.events[since:])

    def bad(self):
        with self.cond:
            return list(self.bad_frames)

    def close(self):
        self.stopped.set()
        for closeable in (self.resp, self.conn):
            try:
                closeable.close()
            except Exception:
                pass


def wait_http_ready(port, path, timeout=60, proc=None, auth=False):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"process exited early with status {proc.returncode}")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            headers = {"Authorization": auth_header()} if auth else {}
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            resp.read()
            if resp.status == 200:
                return
            last_error = f"status {resp.status}"
        except Exception as exc:
            last_error = str(exc)
        finally:
            conn.close()
        time.sleep(0.2)
    raise RuntimeError(f"timed out waiting for http://127.0.0.1:{port}{path}: {last_error}")


def stop_process(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=5)


def tail(path, limit=4000):
    try:
        with open(path, "rb") as handle:
            return handle.read()[-limit:].decode("utf-8", "replace")
    except OSError:
        return ""


def assistant_text(messages):
    chunks = []
    for message in messages:
        if not isinstance(message, dict) or message.get("type") != "assistant":
            continue
        for part in message.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "text":
                chunks.append(part.get("text") or "")
    return "".join(chunks)


def event_for_session(session_id):
    return lambda event: isinstance(event.get("data"), dict) and event["data"].get("sessionID") == session_id


def run_contract(tmp):
    stub_port = free_port()
    opencode_port = free_port()

    stub_log = os.path.join(tmp, "stub.log")
    opencode_log = os.path.join(tmp, "opencode.log")
    stub_handle = open(stub_log, "wb")
    opencode_handle = open(opencode_log, "wb")
    stub = None
    opencode = None
    sse = None
    try:
        stub = subprocess.Popen(
            ["node", STUB_SCRIPT, str(stub_port)],
            stdout=stub_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        wait_http_ready(stub_port, "/v1/models", timeout=15, proc=stub)
        # GET /v1/models is part of the stub contract; make sure it is a model list.
        conn = http.client.HTTPConnection("127.0.0.1", stub_port, timeout=5)
        try:
            conn.request("GET", "/v1/models")
            resp = conn.getresponse()
            models = json.loads(resp.read())
            check(
                resp.status == 200 and isinstance(models, dict) and isinstance(models.get("data"), list),
                f"stub GET /v1/models returned unexpected body: {models!r}",
            )
        finally:
            conn.close()

        config_dir = os.path.join(tmp, "config")
        home_dir = os.path.join(tmp, "home")
        workspace = os.path.join(tmp, "workspace")
        os.makedirs(config_dir)
        os.makedirs(home_dir)
        os.makedirs(workspace)
        read_file = os.path.join(workspace, "contract_read.txt")
        read_payload = "contract read payload"
        with open(read_file, "w", encoding="utf-8") as handle:
            handle.write(read_payload + "\n")

        with open(os.path.join(config_dir, "opencode.json"), "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "$schema": "https://opencode.ai/config.json",
                    "update": "disable",
                    "model": "stub/text",
                    "providers": {
                        "stub": {
                            "name": "Contract Stub",
                            "env": ["STUB_API_KEY"],
                            "package": "@opencode/ai/providers/openai-compatible",
                            "settings": {"baseURL": f"http://127.0.0.1:{stub_port}/v1"},
                            "models": {"text": {"name": "Stub Text"}},
                        }
                    },
                    "permissions": [{"action": "shell", "resource": "*", "effect": "ask"}],
                },
                handle,
                indent=2,
            )

        env = os.environ.copy()
        env.pop("OPENAI_API_KEY", None)
        env["HOME"] = home_dir
        env["OPENCODE_CONFIG_DIR"] = config_dir
        env["OPENCODE_DB"] = ":memory:"
        env["OPENCODE_PASSWORD"] = PASSWORD
        env["STUB_API_KEY"] = STUB_KEY
        env["OPENCODE_DISABLE_MODELS_FETCH"] = "1"

        opencode_bin = os.environ["OPENCODE_BIN"]
        opencode = subprocess.Popen(
            [opencode_bin, "serve", "--hostname", "127.0.0.1", "--port", str(opencode_port)],
            cwd=workspace,
            env=env,
            stdout=opencode_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        wait_http_ready(opencode_port, "/api/info", timeout=60, proc=opencode, auth=True)

        api = Api(opencode_port)
        sse = EventStream(opencode_port)

        # POST /api/session
        status, body = api.request(
            "POST",
            "/api/session",
            {"title": "Contract test", "model": {"id": "text", "providerID": "stub"}},
        )
        check(
            status == 200
            and isinstance(body, dict)
            and isinstance(body.get("data"), dict)
            and isinstance(body["data"].get("id"), str)
            and bool(body["data"]["id"]),
            f"POST /api/session did not return {{data:{{id}}}}: status={status} body={body!r}",
        )
        session_id = body["data"]["id"]

        # POST /api/session/{id}/prompt + SSE events for a text turn
        prompt_text = "hello contract"
        mark = sse.mark()
        status, body = api.request("POST", f"/api/session/{session_id}/prompt", {"text": prompt_text})
        inbox_item = body.get("data") if isinstance(body, dict) else None
        check(
            status == 200
            and isinstance(inbox_item, dict)
            and isinstance(inbox_item.get("id"), str)
            and inbox_item.get("sessionID") == session_id
            and inbox_item.get("type") == "user"
            and isinstance(inbox_item.get("payload"), dict)
            and inbox_item["payload"].get("text") == prompt_text
            and "delivery" in inbox_item,
            f"POST /api/session/{{id}}/prompt did not return the inbox item: status={status} body={body!r}",
        )

        succeeded = sse.wait(
            lambda event: event.get("type") == "session.execution.succeeded" and event_for_session(session_id)(event),
            timeout=30,
            since=mark,
        )
        session_events = [event for event in sse.events_since(mark) if event_for_session(session_id)(event)]
        session_types = {event["type"] for event in session_events}
        check(
            succeeded is not None
            and "session.execution.started" in session_types
            and "session.execution.succeeded" in session_types
            and "session.text.delta" in session_types
            and sse.content_type.startswith("text/event-stream")
            and not sse.bad(),
            "GET /api/event did not deliver data: <JSON> frames with started/succeeded/text.delta: "
            f"types={sorted(session_types)} bad={sse.bad()[:3]!r}",
        )

        # GET /api/session/{id}/message
        status, body = api.request("GET", f"/api/session/{session_id}/message")
        expected_reply = f"Stub reply: {prompt_text}"
        check(
            status == 200
            and isinstance(body, dict)
            and "cursor" in body
            and isinstance(body.get("data"), list)
            and expected_reply in assistant_text(body["data"]),
            f"GET /api/session/{{id}}/message missing {{data, cursor}} or assistant text: "
            f"status={status} body={body!r}",
        )

        # Read tool call through the stub
        mark = sse.mark()
        status, body = api.request("POST", f"/api/session/{session_id}/prompt", {"text": f"READ {read_file}"})
        read_done = sse.wait(
            lambda event: event.get("type") == "session.execution.succeeded" and event_for_session(session_id)(event),
            timeout=20,
            since=mark,
        )
        tool_successes = [
            event
            for event in sse.events_since(mark)
            if event.get("type") == "session.tool.success" and event_for_session(session_id)(event)
        ]
        check(
            status == 200
            and read_done is not None
            and any(
                read_payload in json.dumps(event.get("data", {}).get("content", []))
                for event in tool_successes
            ),
            "stub read tool call did not succeed with file content: "
            f"status={status} tool_events={tool_successes[:2]!r}",
        )

        # POST /api/session/{id}/interrupt against a slow stub turn
        mark = sse.mark()
        status, body = api.request("POST", f"/api/session/{session_id}/prompt", {"text": "SLOW"})
        if status != 200:
            raise AssertionError(f"slow prompt failed: status={status} body={body!r}")
        first_delta = sse.wait(
            lambda event: event.get("type") == "session.text.delta" and event_for_session(session_id)(event),
            timeout=15,
            since=mark,
        )
        if first_delta is None:
            raise AssertionError("slow turn did not emit session.text.delta")
        status, body = api.request("POST", f"/api/session/{session_id}/interrupt")
        terminal = sse.wait(
            lambda event: event.get("type")
            in ("session.execution.interrupted", "session.execution.succeeded", "session.execution.failed")
            and event_for_session(session_id)(event),
            timeout=15,
            since=mark,
        )
        check(
            status == 200
            and isinstance(body, dict)
            and body.get("interrupted") is True
            and terminal is not None,
            f"POST /api/session/{{id}}/interrupt did not interrupt the turn: status={status} body={body!r}",
        )

        # GET /api/session/{id}/inbox and GET /api/session/active
        status, body = api.request("GET", f"/api/session/{session_id}/inbox")
        check(
            status == 200 and isinstance(body, dict) and isinstance(body.get("data"), list),
            f"GET /api/session/{{id}}/inbox did not return {{data}}: status={status} body={body!r}",
        )
        status, body = api.request("GET", "/api/session/active")
        check(
            status == 200 and isinstance(body, dict) and isinstance(body.get("data"), dict),
            f"GET /api/session/active did not return {{data}}: status={status} body={body!r}",
        )

        # Shell permission ask + reply once -> 204
        mark = sse.mark()
        status, body = api.request(
            "POST", f"/api/session/{session_id}/prompt", {"text": "SHELL echo permission-test"}
        )
        if status != 200:
            raise AssertionError(f"shell prompt failed: status={status} body={body!r}")
        permission_event = sse.wait(
            lambda event: event.get("type") == "permission.asked" and event_for_session(session_id)(event),
            timeout=20,
            since=mark,
        )
        reply_status = None
        if permission_event is not None:
            request_id = permission_event["data"].get("id")
            if isinstance(request_id, str):
                reply_status, _ = api.request(
                    "POST",
                    f"/api/session/{session_id}/permission/{request_id}/reply",
                    {"decision": "once"},
                )
        permission_done = sse.wait(
            lambda event: event.get("type") == "session.execution.succeeded" and event_for_session(session_id)(event),
            timeout=20,
            since=mark,
        ) if permission_event is not None else None
        check(
            permission_event is not None
            and permission_event["data"].get("action") == "shell"
            and reply_status == 204
            and permission_done is not None,
            "shell permission ask/reply failed: "
            f"event={permission_event!r} reply_status={reply_status} finished={permission_done is not None}",
        )

        # POST /api/session/{id}/generate
        status, body = api.request("POST", f"/api/session/{session_id}/generate", {"prompt": "side question"})
        generate_data = body.get("data") if isinstance(body, dict) else None
        check(
            status == 200
            and isinstance(generate_data, dict)
            and isinstance(generate_data.get("text"), str)
            and "Stub reply: side question" in generate_data["text"],
            f"POST /api/session/{{id}}/generate did not return {{data:{{text}}}}: "
            f"status={status} body={body!r}",
        )

        # Listing endpoints return {data}
        failures = []
        for path in ("/api/agent", "/api/model", "/api/command", "/api/skill", "/api/integration"):
            status, body = api.request("GET", path)
            if not (status == 200 and isinstance(body, dict) and "data" in body):
                failures.append(f"{path}: status={status} body={str(body)[:200]}")
        check(
            not failures,
            "listing endpoints did not return {data}: " + "; ".join(failures),
        )
    finally:
        if sse is not None:
            sse.close()
        stop_process(opencode)
        stop_process(stub)
        stub_handle.close()
        opencode_handle.close()
        # Keep log paths available for caller via attributes only on failure.
        run_contract.last_logs = (stub_log, opencode_log)


def main():
    opencode_bin = os.environ.get("OPENCODE_BIN")
    if not opencode_bin:
        print("SKIP: OPENCODE_BIN is not set; skipping the OpenCode contract test.")
        return 0
    if not os.path.isfile(opencode_bin):
        print(f"FAIL: OPENCODE_BIN does not point to a file: {opencode_bin}", file=sys.stderr)
        return 1
    run_contract.last_logs = None
    with tempfile.TemporaryDirectory(prefix="opencode-contract-") as tmp:
        try:
            run_contract(tmp)
        except Exception:
            traceback.print_exc()
            logs = getattr(run_contract, "last_logs", None) or (
                os.path.join(tmp, "stub.log"),
                os.path.join(tmp, "opencode.log"),
            )
            for name, path in zip(("stub.log", "opencode.log"), logs):
                content = tail(path)
                if content:
                    print(f"\n--- {name} (tail) ---\n{content}", file=sys.stderr)
            return 1
    print("OK: OpenCode contract test passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
