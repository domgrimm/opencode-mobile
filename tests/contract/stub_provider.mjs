#!/usr/bin/env node
// Minimal OpenAI-compatible streaming stub for contract tests. No npm packages.
import http from "node:http";

const port = Number(process.argv[2] || process.env.STUB_PORT || 0);
if (!port) {
  console.error("usage: node stub_provider.mjs <port>");
  process.exit(2);
}

let streamSeq = 0;
let toolSeq = 0;
const MODELS = [{ id: "text", object: "model", created: 0, owned_by: "contract-stub" }];

function sendJson(res, status, body) {
  const data = JSON.stringify(body);
  res.writeHead(status, {
    "Content-Type": "application/json",
    "Content-Length": Buffer.byteLength(data),
  });
  res.end(data);
}

function messageText(message) {
  if (!message) return "";
  if (typeof message.content === "string") return message.content;
  if (Array.isArray(message.content)) {
    return message.content
      .filter((part) => part && typeof part.text === "string")
      .map((part) => part.text)
      .join("");
  }
  return "";
}

function lastUser(messages) {
  for (let i = messages.length - 1; i >= 0; i--) {
    if (messages[i]?.role === "user") {
      return { index: i, text: messageText(messages[i]).trim() };
    }
  }
  return { index: -1, text: "" };
}

function startStream(res, model) {
  res.writeHead(200, {
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache",
    Connection: "keep-alive",
  });
  const id = `chatcmpl-stub-${++streamSeq}`;
  const created = Math.floor(Date.now() / 1000);
  const send = (delta, finish = null) => {
    if (res.writableEnded || res.destroyed) return;
    res.write(
      `data: ${JSON.stringify({
        id,
        object: "chat.completion.chunk",
        created,
        model,
        choices: [{ index: 0, delta, finish_reason: finish }],
      })}\n\n`,
    );
  };
  const finish = (reason) => {
    if (res.writableEnded || res.destroyed) return;
    send({}, reason);
    if (!res.writableEnded && !res.destroyed) {
      res.write("data: [DONE]\n\n");
      res.end();
    }
  };
  return { send, finish };
}

function streamText(res, model, text) {
  const s = startStream(res, model);
  s.send({ role: "assistant", content: "" });
  const chars = Array.from(text);
  for (let i = 0; i < chars.length; i += 12) {
    s.send({ content: chars.slice(i, i + 12).join("") });
  }
  s.finish("stop");
}

function streamToolCall(res, model, name, args) {
  const s = startStream(res, model);
  const callId = `call_stub_${++toolSeq}`;
  const raw = JSON.stringify(args);
  s.send({
    role: "assistant",
    content: null,
    tool_calls: [{ index: 0, id: callId, type: "function", function: { name, arguments: "" } }],
  });
  const midpoint = Math.max(1, Math.floor(raw.length / 2));
  s.send({ tool_calls: [{ index: 0, function: { arguments: raw.slice(0, midpoint) } }] });
  s.send({ tool_calls: [{ index: 0, function: { arguments: raw.slice(midpoint) } }] });
  s.finish("tool_calls");
}

function streamSlow(res, model) {
  const s = startStream(res, model);
  let closed = false;
  let timer = null;
  res.on("close", () => {
    closed = true;
    if (timer) clearTimeout(timer);
  });
  s.send({ role: "assistant", content: "" });
  s.send({ content: "Slow start. " });
  let chunk = 0;
  const tick = () => {
    if (closed || res.writableEnded || res.destroyed) return;
    if (chunk >= 200) {
      s.finish("stop");
      return;
    }
    s.send({ content: `chunk ${chunk++}. ` });
    timer = setTimeout(tick, 250);
  };
  timer = setTimeout(tick, 250);
}

const server = http.createServer((req, res) => {
  const path = (req.url || "").split("?")[0];
  if (req.method === "GET" && path === "/v1/models") {
    return sendJson(res, 200, { object: "list", data: MODELS });
  }
  if (req.method !== "POST" || path !== "/v1/chat/completions") {
    return sendJson(res, 404, { error: { message: "not found" } });
  }

  let raw = "";
  req.setEncoding("utf8");
  req.on("data", (chunk) => (raw += chunk));
  req.on("end", () => {
    let body;
    try {
      body = JSON.parse(raw);
    } catch {
      return sendJson(res, 400, { error: { message: "invalid json" } });
    }
    const model = body.model || "text";
    const messages = Array.isArray(body.messages) ? body.messages : [];
    const { index, text } = lastUser(messages);
    const afterTool = messages.slice(index + 1).some((m) => m?.role === "tool");

    if (body.stream === false) {
      return sendJson(res, 200, {
        id: `chatcmpl-stub-${++streamSeq}`,
        object: "chat.completion",
        created: Math.floor(Date.now() / 1000),
        model,
        choices: [
          {
            index: 0,
            message: { role: "assistant", content: afterTool ? "Tool finished. Done." : `Stub reply: ${text}` },
            finish_reason: "stop",
          },
        ],
      });
    }

    if (afterTool) return streamText(res, model, "Tool finished. Done.");

    const read = text.match(/^READ\s+([\s\S]+)$/i);
    if (read) return streamToolCall(res, model, "read", { path: read[1].trim() });

    const shell = text.match(/^SHELL(?:\s+([\s\S]+))?$/i);
    if (shell) {
      return streamToolCall(res, model, "shell", {
        command: (shell[1] || "echo stub-ok").trim(),
        description: "stub shell",
      });
    }

    if (/^SLOW\b/i.test(text)) return streamSlow(res, model);
    return streamText(res, model, `Stub reply: ${text}`);
  });
});

server.listen(port, "127.0.0.1", () => {
  console.log(`stub_provider listening on 127.0.0.1:${server.address().port}`);
});

process.on("SIGTERM", () => server.close(() => process.exit(0)));
