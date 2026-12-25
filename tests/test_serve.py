import asyncio
import base64
import json
import os
import types
import unittest
from unittest import mock

try:  # serve.py needs the host venv (websockets); task containers lack it
  import serve
except ImportError:
  serve = None


def run(text, response, thread="main"):
  return {"texts": [text] if text else [], "response": response, "thread": thread}


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class FinalMessageTest(unittest.TestCase):

  def test_review_thread_never_becomes_the_final_message(self):
    runs = [run("working", "Delivered beam_check.md; IPE200 governs."),
            run("checking", "## MUST FIX\nnone", thread="review")]
    self.assertEqual(serve.final_message(runs),
                     "Delivered beam_check.md; IPE200 governs.")

  def test_cut_off_main_run_falls_back_to_its_last_text(self):
    runs = [run("first draft written", ""),
            run("review notes", "", thread="review")]
    self.assertEqual(serve.final_message(runs), "first draft written")

  def test_a_fresh_fix_conversation_gives_the_final_message(self):
    runs = [run("working", "First summary."),
            run("checking", "## MUST FIX\n- x", thread="review"),
            run("fixing", "Corrected summary.", thread="main-fix")]
    self.assertEqual(serve.final_message(runs), "Corrected summary.")

  def test_no_main_run_gives_nothing(self):
    self.assertEqual(serve.final_message([run("x", "y", thread="review")]), "")

  def test_runs_without_a_thread_tag_count_as_main(self):
    self.assertEqual(serve.final_message([{"texts": [], "response": "Done."}]),
                     "Done.")


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class AnswerSurvivesTest(unittest.TestCase):
  """A turn that is cut off must not replace an earlier complete answer."""

  def play(self, kept, status, response="New summary."):
    session = types.SimpleNamespace(final_message=kept)
    stream = serve.Stream(session, "main", kept)
    events = [{"step_update": {"step_type": "agent_response", "step_index": 1,
                               "text_delta": "Now fixing the file"}},
              {"step_update": {"step_type": "tool", "state": "DONE"}}]
    if status:
      events.append({"event": "result", "result": {
          "status": status, "response": response}})
    for event in events:
      asyncio.run(stream.feed(json.dumps(event).encode()))
    return session.final_message

  def test_cut_off_or_failed_repair_keeps_the_answer(self):
    self.assertEqual(self.play("Summary.", None), "Summary.")
    self.assertEqual(self.play("Summary.", "ERROR"), "Summary.")

  def test_a_finish_without_an_answer_keeps_it(self):
    self.assertEqual(self.play("42", "SUCCESS", ""), "42")

  def test_completed_repair_replaces_it(self):
    self.assertEqual(self.play("Summary.", "SUCCESS"), "New summary.")

  def test_first_turn_keeps_its_progress(self):
    self.assertEqual(self.play("", None), "Now fixing the file")


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class RejectedConversationTest(unittest.TestCase):

  def test_a_rejected_request_resumes_at_once(self):
    # an error seen in a dev run (11/22): an image the agent made
    error = ("INVALID_ARGUMENT (code 400): Unable to process input: the file or"
             " media data is empty, corrupted, or malformed.")
    run = {"status": "ERROR", "error": error, "answered": True,
           "ended_on_error": True}
    self.assertEqual(serve.resume_wait(run, False, 0), 0)
    self.assertTrue(serve.BAD_INPUT.search(error))
    prompt = serve.FRESH_START.format(error=error[:40], instruction="Do X.")
    self.assertTrue(prompt.endswith("The task, unchanged:\n\nDo X."))

  def test_other_errors_still_end_the_task(self):
    run = {"status": "ERROR", "error": "permission denied", "answered": True,
           "ended_on_error": True}
    self.assertIsNone(serve.resume_wait(run, False, 0))


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class McpToolsRetryTest(unittest.TestCase):

  def test_a_slow_server_is_retried(self):
    import asyncio
    tries = []

    class Client:
      def __init__(self, *args, **kwargs):
        pass

      async def initialize(self):
        tries.append(1)
        if len(tries) < 3:
          raise ConnectionError("not up yet")

      async def list_tools(self):
        return [{"name": "query"}, {"name": "plot"}]

    saved = (serve.taskbridge.MCPClient, serve.MCP_LIST_WAIT_SEC)
    serve.taskbridge.MCPClient, serve.MCP_LIST_WAIT_SEC = Client, 0
    try:
      names = asyncio.run(serve.mcp_tools(None, "http://app"))
    finally:
      serve.taskbridge.MCPClient, serve.MCP_LIST_WAIT_SEC = saved
    self.assertEqual(names, ["query", "plot"])
    self.assertEqual(len(tries), 3)

  def test_default_waits_total_90s_with_backoff(self):
    import os
    from unittest import mock
    with mock.patch.dict(os.environ, {}, clear=False):
      os.environ.pop("PLE_MCP_LIST_WAIT_SEC", None)
      waits = serve.mcp_list_waits()
    self.assertEqual(sum(waits), serve.MCP_LIST_TOTAL_WAIT_SEC)
    self.assertEqual(waits, [5.0, 10.0, 20.0, 20.0, 20.0, 15.0])

  def test_env_configures_total_wait(self):
    import os
    from unittest import mock
    with mock.patch.dict(os.environ, {"PLE_MCP_LIST_WAIT_SEC": "30"}, clear=False):
      waits = serve.mcp_list_waits()
    self.assertEqual(sum(waits), 30.0)
    self.assertEqual(waits, [5.0, 10.0, 15.0])
    with mock.patch.dict(os.environ, {"PLE_MCP_LIST_WAIT_SEC": "0"}, clear=False):
      self.assertEqual(serve.mcp_list_waits(), [])
    with mock.patch.dict(os.environ, {"PLE_MCP_LIST_WAIT_SEC": "bad"}, clear=False):
      self.assertEqual(sum(serve.mcp_list_waits()), serve.MCP_LIST_TOTAL_WAIT_SEC)

  def test_configure_logs_and_adds_unavailable_line_to_prompt(self):
    import asyncio
    import json
    import os
    import pathlib
    import tempfile
    from unittest import mock

    class Client:
      def __init__(self, session, url, **kwargs):
        self.url = url

      async def initialize(self):
        if "broken" in self.url:
          raise ConnectionError("connection refused")

      async def list_tools(self):
        return [{"name": "ping"}]

    class FakeSession:
      workdir = "/work"
      mcp_servers = [
          {"name": "healthy", "url": "http://127.0.0.1:9001/healthy"},
          {"name": "broken", "url": "http://127.0.0.1:9002/broken"},
      ]

      def __init__(self):
        self.logs = []

      def time_left(self):
        return 3600

      async def log(self, text):
        self.logs.append(text)

    class FakeRelay:
      url = "http://127.0.0.1:8888/tok"

      def mcp_url(self, name):
        return f"{self.url}/mcp/{name}/"

    saved_client = serve.taskbridge.MCPClient
    serve.taskbridge.MCPClient = Client
    session = FakeSession()
    try:
      with tempfile.TemporaryDirectory() as tmp:
        home = pathlib.Path(tmp)
        with mock.patch.dict(
            os.environ,
            {"MODEL_NAME": "gemini-4-neon", "PLE_MCP_LIST_WAIT_SEC": "0"},
            clear=False,
        ):
          asyncio.run(serve.configure(session, FakeRelay(), home))
        mcp_cfg = json.loads(
            (home / ".gemini" / "config" / "mcp_config.json").read_text()
        )
        agent_md = (
            home / ".gemini" / "config" / "agents" / "task-agent.md"
        ).read_text()
    finally:
      serve.taskbridge.MCPClient = saved_client

    self.assertIn("healthy", mcp_cfg["mcpServers"])
    self.assertNotIn("broken", mcp_cfg["mcpServers"])
    self.assertTrue(
        any("MCP server broken: could not list its tools" in lg for lg in session.logs)
    )
    self.assertIn("Unavailable MCP app(s) (could not connect at startup): `broken`.", agent_md)
    self.assertIn("`healthy` (1 tools", agent_md)


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class RunRecordTest(unittest.TestCase):

  def test_run_line_reports_usage_and_tools(self):
    import collections  # pylint: disable=import-outside-toplevel
    line = serve.run_line(3, {
        "thread": "review", "status": "OK",
        "usage": {"input_tokens": 10, "cache_read_tokens": 90,
                  "output_tokens": 5},
        "tools": collections.Counter({"shell": 4, "read_file": 1})})
    self.assertEqual(line, "agy run 3 (review): status OK, input 10, cache 90,"
                     " output 5, 5 tool call(s) (shell 4, read_file 1)")

  def test_streams_are_kept_only_when_asked(self):
    import os  # pylint: disable=import-outside-toplevel
    import pathlib  # pylint: disable=import-outside-toplevel
    import tempfile  # pylint: disable=import-outside-toplevel
    with tempfile.TemporaryDirectory() as tmp:
      stream = pathlib.Path(tmp) / "stream0.jsonl"
      stream.write_text("{}")
      keep = os.path.join(tmp, "kept")
      saved = serve.KEEP_STREAMS
      try:
        serve.KEEP_STREAMS = None
        serve.keep_stream(stream, 0, "main")
        self.assertFalse(os.path.exists(keep))
        serve.KEEP_STREAMS = keep
        serve.keep_stream(stream, 7, "re/view")
        self.assertEqual(os.listdir(keep), ["stream07-re-view.jsonl"])
      finally:
        serve.KEEP_STREAMS = saved


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class McpTruncationTest(unittest.TestCase):

  def test_clip_mcp_text_keeps_head_and_tail_with_exact_marker(self):
    tb = serve.taskbridge
    self.assertEqual(tb.clip_mcp_text("short", 100), "short")
    body = "HEAD-" + ("x" * 500) + "-TAIL"
    clipped = tb.clip_mcp_text(body, 120)
    self.assertLessEqual(len(clipped), 120)
    self.assertTrue(clipped.startswith("HEAD-"))
    self.assertTrue(clipped.endswith("-TAIL"))
    self.assertIn("[truncated ", clipped)
    self.assertIn(" chars]", clipped)
    # exact omitted character count
    import re
    m = re.search(r"\[truncated (\d+) chars\]", clipped)
    self.assertIsNotNone(m)
    omitted = int(m.group(1))
    head, _, tail = clipped.partition(f"\n[truncated {omitted} chars]\n")
    self.assertEqual(len(head) + omitted + len(tail), len(body))
    # idempotent
    self.assertEqual(tb.clip_mcp_text(clipped, 120), clipped)

  def test_truncate_mcp_result_handles_text_and_preserves_images(self):
    tb = serve.taskbridge
    big = "A" * 300 + "Z" * 300
    result = {
        "content": [
            {"type": "text", "text": big},
            {"type": "image", "data": "abc", "mimeType": "image/png"},
            {"type": "text", "text": "B" * 300},
        ],
        "isError": False,
    }
    clipped, changed = tb.truncate_mcp_result(result, max_chars=200)
    self.assertTrue(changed)
    self.assertEqual(clipped["content"][1], result["content"][1])
    self.assertLessEqual(len(clipped["content"][0]["text"]), 100)
    self.assertLessEqual(len(clipped["content"][2]["text"]), 100)
    self.assertIn("[truncated ", clipped["content"][0]["text"])

  def test_truncate_mcp_http_body_json_and_sse(self):
    import json
    tb = serve.taskbridge
    big = "START_" + ("m" * 400) + "_END"
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"content": [{"type": "text", "text": big}]},
    }
    raw_json = json.dumps(payload).encode()
    out_json = tb.truncate_mcp_http_body(raw_json, "application/json", 120)
    parsed = json.loads(out_json)
    text = parsed["result"]["content"][0]["text"]
    self.assertLessEqual(len(text), 120)
    self.assertTrue(text.startswith("START_"))
    self.assertTrue(text.endswith("_END"))

    raw_sse = (
        f"event: message\nid: 42\ndata: {json.dumps(payload)}\n\n"
    ).encode()
    out_sse = tb.truncate_mcp_http_body(raw_sse, "text/event-stream", 120).decode()
    self.assertIn("event: message", out_sse)
    self.assertIn("id: 42", out_sse)
    data_line = [ln for ln in out_sse.splitlines() if ln.startswith("data:")][0]
    sse_text = json.loads(data_line[5:].lstrip())["result"]["content"][0]["text"]
    self.assertLessEqual(len(sse_text), 120)
    self.assertIn("[truncated ", sse_text)

  def test_relay_mcp_truncates_only_tools_call(self):
    import asyncio
    import json
    tb = serve.taskbridge
    big = "HEAD_" + ("q" * 500) + "_TAIL"

    class FakeSession:
      mcp_servers = [{"name": "app", "url": "http://app/mcp"}]

      async def http(self, url, method="POST", headers=None, body=b"", timeout_sec=120):
        resp = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {"content": [{"type": "text", "text": big}]},
        }
        return {
            "status": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps(resp).encode(),
            "truncated": False,
        }

    relay = tb.Relay(FakeSession(), max_mcp_text=120)
    call_req = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "read_doc", "arguments": {}},
    }).encode()
    status, _, body = asyncio.run(
        relay._mcp("POST", "app/", "", {"Content-Type": "application/json"}, call_req)
    )
    self.assertEqual(status, 200)
    text = json.loads(body)["result"]["content"][0]["text"]
    self.assertLessEqual(len(text), 120)
    self.assertIn("[truncated ", text)

    list_req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
    status2, _, body2 = asyncio.run(
        relay._mcp("POST", "app/", "", {"Content-Type": "application/json"}, list_req)
    )
    self.assertEqual(status2, 200)
    self.assertEqual(json.loads(body2)["result"]["content"][0]["text"], big)


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class EagerToolCapTest(unittest.TestCase):

  def test_max_eager_tools_env_parsing(self):
    import os
    from unittest import mock
    with mock.patch.dict(os.environ, {}, clear=False):
      os.environ.pop("PLE_MAX_EAGER_TOOLS", None)
      self.assertEqual(serve.max_eager_tools(), serve.DEFAULT_MAX_EAGER_TOOLS)
    with mock.patch.dict(os.environ, {"PLE_MAX_EAGER_TOOLS": "64"}, clear=False):
      self.assertEqual(serve.max_eager_tools(), 64)
    with mock.patch.dict(os.environ, {"PLE_MAX_EAGER_TOOLS": "bad"}, clear=False):
      self.assertEqual(serve.max_eager_tools(), serve.DEFAULT_MAX_EAGER_TOOLS)

  def test_select_eager_servers_demotes_largest_until_within_cap(self):
    small = ({"name": "small", "url": "http://1"}, [f"s{i}" for i in range(5)])
    medium = ({"name": "medium", "url": "http://2"}, [f"m{i}" for i in range(30)])
    large = ({"name": "large", "url": "http://3"}, [f"l{i}" for i in range(150)])

    # Total = 4 + 5 + 30 = 39 <= 100: all direct
    d, ind = serve.select_eager_servers([small, medium], cap=100)
    self.assertEqual([s["name"] for s, _ in d], ["small", "medium"])
    self.assertEqual(ind, [])

    # Total = 4 + 5 + 30 + 150 = 189 > 100 -> demote large (150);
    # remaining eager = 4 + 2 (app_tools, app_call) + 5 + 30 = 41 <= 100
    d, ind = serve.select_eager_servers([small, medium, large], cap=100)
    self.assertEqual([s["name"] for s, _ in d], ["small", "medium"])
    self.assertEqual([s["name"] for s, _ in ind], ["large"])

    # Tight cap = 15: demote large (150) then medium (30), leaving 4 + 2 + 5 = 11 <= 15
    d2, ind2 = serve.select_eager_servers([small, medium, large], cap=15)
    self.assertEqual([s["name"] for s, _ in d2], ["small"])
    self.assertEqual([s["name"] for s, _ in ind2], ["medium", "large"])


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class LogReadTest(unittest.TestCase):
  """PLE_LOG_READ_CHARS: the part of a read that the evaluator's record cuts."""

  def read(self, data, chars=None):
    tb, logs = serve.taskbridge, []

    class FakeSession:
      mcp_servers, workdir = [], "/app"

      async def read_result(self, path):
        return {"ok": True, "size": len(data), "truncated": False,
                "content_b64": base64.b64encode(data).decode()}

      async def log(self, text):
        logs.append(text)

    env = {k: v for k, v in os.environ.items() if k != "PLE_LOG_READ_CHARS"}
    if chars:
      env["PLE_LOG_READ_CHARS"] = chars
    session = FakeSession()
    relay = tb.Relay(session)
    with mock.patch.dict(os.environ, env, clear=True):
      _, _, body = asyncio.run(relay._route(
          "POST", f"/{relay.token}/read_file", "", {}, b'{"path": "/a.txt"}'))
      read = serve.documents.routes(serve.gate.Gate(session))["tools/read"]
      extracted = asyncio.run(read({"path": "/a.txt"}))
    self.assertEqual(base64.b64decode(json.loads(body)["content_b64"]), data)
    return logs, extracted["text"] if extracted["ok"] else ""

  def test_default_logs_no_text(self):
    for chars in (None, "20000", "5000", "many"):
      logs, _ = self.read(b"row\n" * 15000, chars)
      self.assertEqual([x for x in logs if x.startswith("read ")], [], chars)

  def test_more_is_logged_in_parts_up_to_the_limit(self):
    data = "".join(f"{n:07d}\n" for n in range(9000))  # 72,000 characters
    logs, text = self.read(data.encode(), "50000")
    self.assertTrue(all(len(x) <= serve.taskbridge.LOG_CHARS for x in logs))
    parts = [x.partition("\n") for x in logs if x.startswith("read ")]
    raw = "".join(b for h, _, b in parts if h.endswith("of 72000"))
    # raw starts where the evaluator's own record ends; extracted text at 0
    self.assertTrue(raw.startswith(data[19900:50000]))
    shown = raw[30100:] or "".join(b for h, _, b in parts if not h.endswith("of 72000"))
    self.assertEqual(shown, text[:50000])

  def test_binary_files_are_not_logged(self):
    logs, _ = self.read(b"\x00\x01" * 20000, "100000")
    self.assertEqual([x for x in logs if x.startswith("read ")], [])


if __name__ == "__main__":
  unittest.main()


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class Stage2RetryTest(unittest.TestCase):
  """12/20: transient failures resume instead of ending the task."""

  def run_of(self, status, error, answered=False, ended=True, stderr=""):
    return {"status": status, "error": error, "answered": answered,
            "ended_on_error": ended, "stderr": stderr}

  def test_plain_5xx_backs_off(self):
    for error in ("Error 503 UNAVAILABLE: try later", "Error 500 INTERNAL",
                  "Error 504 DEADLINE_EXCEEDED", "Error 502 Bad Gateway"):
      self.assertEqual(serve.resume_wait(self.run_of("ERROR", error), False, 0),
                       serve.BACKOFF_SEC, error)

  def test_backoff_doubles_and_is_capped(self):
    run = self.run_of("ERROR", "Error 429 Too Many Requests")
    self.assertEqual(serve.resume_wait(run, False, 1), 2 * serve.BACKOFF_SEC)
    self.assertEqual(serve.resume_wait(run, False, 8), serve.MAX_BACKOFF_SEC)

  def test_abnormal_exit_resumes(self):
    run = self.run_of("ABNORMAL", "exit=-9 without result. ")
    self.assertEqual(serve.resume_wait(run, False, 0), serve.BACKOFF_SEC)
    lost = self.run_of("ABNORMAL", "exit=1 without result. unexpected EOF")
    self.assertEqual(serve.resume_wait(lost, False, 0), 0)

  def test_answered_abnormal_and_400_still_end(self):
    done = self.run_of("ABNORMAL", "exit=1. ", answered=True, ended=False)
    self.assertIsNone(serve.resume_wait(done, False, 0))
    bad = self.run_of("ERROR", "Error 400 INVALID_ARGUMENT: bad schema")
    self.assertIsNone(serve.resume_wait(bad, False, 0))
    self.assertGreaterEqual(serve.MAX_RUNS, 10)
