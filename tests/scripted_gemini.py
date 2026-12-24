"""A scripted stand-in for the Gemini API, to test the harness for free.

  python tests/scripted_gemini.py [port]

The conversation calls every task tool once and writes the first file the task
names. It answers "TOOL FAILED" when a tool is missing or any call failed, so a
smoke run cannot look right without working tools. Each request is summarised on
stdout: thinking level, number of tools, and what was called.
"""
import http.server
import json
import re
import sys


def plan(body):
  """Returns the next tool call `(suffix, args)`, or None to answer."""
  contents = body.get("contents") or []
  texts = "\n".join(p.get("text", "") for c in contents for p in c.get("parts", []))
  done = sum("functionResponse" in p for c in contents for p in c.get("parts", []))
  failed = [r for c in contents for p in c.get("parts", []) if "functionResponse" in p
            for r in [json.dumps(p["functionResponse"].get("response"))]
            if re.search(r'"error"|"isError": true|exit_code=(?!0\b)|onnection refused', r)]
  tiny = ("python3 - <<'X'\nimport base64\nopen('/tmp/p.png','wb').write(base64.b64decode("
          "'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='))\nX")
  paths = re.findall(r"(?<![\w])(/[\w./-]+\.\w{2,4})", texts)
  target = "hello.txt" if "`hello.txt`" in texts else paths[0] if paths else "/tmp/none.txt"
  steps = [("shell", {"command": "pwd; ls"}),
             ("write_file", {"path": "/tmp/note.txt", "content": "alpha\n"}),
             ("edit_file", {"path": "/tmp/note.txt", "old_text": "alpha", "new_text": "beta"}),
             ("read_document", {"path": "/tmp/note.txt"}),
             ("shell", {"command": tiny}),
             ("view", {"path": "/tmp/p.png"}),
             ("write_file", {"path": target, "content": "HELLO\n"})]
  return failed, done, steps[done] if done < len(steps) else None


class Handler(http.server.BaseHTTPRequestHandler):
  protocol_version = "HTTP/1.1"

  def log_message(self, *args):
    pass

  def send(self, data, kind="application/json", status=200):
    self.send_response(status)
    self.send_header("Content-Type", kind)
    self.send_header("Content-Length", str(len(data)))
    self.end_headers()
    self.wfile.write(data)

  def do_GET(self):
    self.send(b'{"data": [], "models": []}')

  def do_POST(self):
    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
    if "chat/completions" in self.path:
      self.send(json.dumps({"id": "x", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode())
      return
    schemas = {f["name"]: f.get("parametersJsonSchema") or f.get("parameters") or {}
               for t in body.get("tools") or [] for f in t.get("functionDeclarations", [])}
    if "/models/gemini-4-neon:" not in self.path:
      # as in the evaluation, where the key serves one model only
      print(json.dumps({"refused": self.path[:90]}), flush=True)
      self.send(b'{"error": {"code": 403, "status": "PERMISSION_DENIED",'
                b' "message": "this key serves one model"}}', status=403)
      return
    names = [f["name"] for t in body.get("tools") or [] for f in t.get("functionDeclarations", [])]
    level = (body.get("generationConfig") or {}).get("thinkingConfig")
    failed, done, step = plan(body)
    call = next((n for n in names if step and n.endswith(step[0])), None)
    last = [json.dumps(p["functionResponse"])[:160] for c in body.get("contents", [])
            for p in c.get("parts", []) if "functionResponse" in p][-1:]
    print(json.dumps({"path": self.path[:80], "level": level, "tools": len(names),
                      "failed": failed[:1], "done": done, "call": call, "last": last}), flush=True)
    if call:
      # agy adds required fields of its own to every tool
      extra = {k: "x" for k in schemas[call].get("required", []) if k not in step[1]}
      part = {"functionCall": {"name": call, "args": {**extra, **step[1]}}}
    else:
      part = {"text": f"TOOL FAILED: {step or failed}" if step or failed else "OK. Summary."}
    out = {"candidates": [{"index": 0, "finishReason": "STOP",
                           "content": {"role": "model", "parts": [part]}}],
           "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 10, "totalTokenCount": 110}}
    if "stream" in self.path:
      self.send(f"data: {json.dumps(out)}\n\n".encode(), "text/event-stream")
    else:
      self.send(json.dumps(out).encode())


if __name__ == "__main__":
  port = int(sys.argv[1]) if len(sys.argv) > 1 else 4001
  http.server.ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
