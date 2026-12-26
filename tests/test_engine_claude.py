"""The Claude Code engine: command line, configuration, stream and quota stop."""
import asyncio
import json
import os
import pathlib
import tempfile
import types
import unittest
from unittest import mock

import claude_cli
from tests.test_flow_stages import TASK, Session

try:  # serve.py needs the host venv (websockets); task containers lack it
  import serve
except ImportError:
  serve = None

SECRET = "k-0123456789"  # not a credential
KIT = {"MODEL_NAME": "claude-opus-5-5", "ANTHROPIC_BASE_URL": "https://gateway.example",
       "ANTHROPIC_API_KEY": SECRET, "MODEL_API_KEY": SECRET, "OPENAI_API_KEY": SECRET}
LOGIN = {"PLE_CLAUDE_LOGIN": "1"}
SID = "e69ea4ad-6d2e-497d-830f-50b9454e3a35"


# Events in the form recorded from claude 2.1.358, shortened.
def init(status="connected", sid=SID):
  return {"type": "system", "subtype": "init", "session_id": sid, "model": "claude-opus-5-5",
          "tools": ["mcp__task__shell"], "mcp_servers": [{"name": "task", "status": status}]}


def said(mid, *blocks, **extra):
  return {"type": "assistant", "parent_tool_use_id": None, "session_id": SID, "message": {
      "model": "claude-opus-5-5", "id": mid, "role": "assistant", "content": list(blocks),
      "usage": {"input_tokens": 2, "cache_creation_input_tokens": 70,
                "cache_read_input_tokens": 4000, "output_tokens": 6}}, **extra}


def text(t):
  return {"type": "text", "text": t}


CALL = {"type": "tool_use", "id": "t1", "name": "mcp__task__shell", "input": {"command": "ls"}}
TOOL_RESULT = {"type": "user", "parent_tool_use_id": None, "message": {"role": "user", "content": [
    {"type": "tool_result", "tool_use_id": "t1", "content": [text("exit_code=0")]}]}}


def result(answer="Summary.", error=False, **extra):
  return {"type": "result", "subtype": "success", "is_error": error, "result": answer,
          "session_id": SID, "total_cost_usd": 0.0346, "usage": {
              "input_tokens": 4, "cache_creation_input_tokens": 4070,
              "cache_read_input_tokens": 3999, "output_tokens": 61}, **extra}


LIMIT = "You've hit your weekly limit \u00b7 resets Mon 12:00am"
LIMITED = [init(), said("m9", text(LIMIT), error="rate_limit"),
           result(LIMIT, True, api_error_status=429)]


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class StreamTest(unittest.TestCase):

  def setUp(self):  # the quota stop belongs to a subscription
    patch = mock.patch.dict(os.environ, LOGIN)
    patch.start()
    self.addCleanup(patch.stop)

  def play(self, *events, kept="", thread="main", code=0, stopped=False, stderr=""):
    session = Session(TASK)
    session.final_message = kept
    stream = serve.ClaudeStream(session, thread, kept)

    async def feed():
      for event in events:
        await stream.feed(json.dumps(event).encode())
      await stream.feed(b"not json")
    asyncio.run(feed())
    run = stream.finish(types.SimpleNamespace(code=code, stderr=stderr, stopped=stopped))
    return run, session

  def test_a_complete_run(self):
    run, session = self.play(init(), said("m1", text("Looking.")), said("m1", CALL),
                             TOOL_RESULT, said("m2", text("Summary.")), result())
    self.assertEqual((run["conversation"], run["status"], run["response"], run["error"]),
                     (SID, "SUCCESS", "Summary.", ""))
    self.assertEqual(run["tools"], {"mcp__task__shell": 1})
    self.assertEqual(run["usage"], {"input_tokens": 4074, "output_tokens": 61,
                                    "cache_read_tokens": 3999})
    self.assertTrue(run["answered"])
    self.assertEqual(session.final_message, "Summary.")
    self.assertIsNone(serve.resume_wait(run, False, 0))
    line = serve.run_line(0, run, "claude")
    self.assertIn("claude run 0 (main): status SUCCESS", line)
    self.assertIn("$0.0346", line)

  def test_a_run_cut_off_keeps_its_place_and_counts_its_tokens(self):
    run, session = self.play(init(), said("m1", text("Now fixing.")), said("m1", CALL),
                             said("m2", CALL), kept="First summary.", code=-1, stopped=True)
    self.assertEqual((run["status"], run["conversation"]), ("STOPPED", SID))
    self.assertEqual(run["usage"], {"input_tokens": 144, "output_tokens": 12,
                                    "cache_read_tokens": 8000})
    self.assertEqual(session.final_message, "First summary.")

  def test_subagent_and_checker_text_is_not_the_answer(self):
    run, session = self.play(init(), said("m1", text("x"), parent_tool_use_id="t"),
                             said("m2", text("findings")), result("findings"), thread="check")
    self.assertEqual((run["texts"], session.final_message), (["findings"], ""))

  def test_an_error_notice_is_never_the_answer(self):
    run, session = self.play(*LIMITED, code=1)
    self.assertEqual((run["status"], session.final_message), ("ERROR", ""))
    self.assertIn("weekly limit", run["error"])
    self.assertTrue(serve.out_of_quota(run, "claude"))

  def test_quota_wording(self):
    for error in (LIMIT, "Claude AI usage limit reached", "API Error: Request rejected (429)",
                  "rate_limit_error", "Quota exceeded", "Credit balance is too low",
                  "You've hit your team's shared budget"):
      run, _ = self.play(init(), result(error, True), code=1)
      self.assertTrue(serve.out_of_quota(run, "claude"), error)
    run, _ = self.play(init(), {"type": "rate_limit_event", "rate_limit_info": {
        "status": "rejected", "rateLimitType": "five_hour"}}, result("odd words", True))
    self.assertTrue(serve.out_of_quota(run, "claude"))
    # talk of limits in an answer is no error
    run, _ = self.play(init(), result("The rate limit of 429 gpm governs; quota met."))
    self.assertFalse(serve.out_of_quota(run, "claude"))

  def test_service_errors_are_resumed(self):
    for error in ("API Error: Repeated 529 Overloaded errors.", "API Error: 500 Internal",
                  "API Error: Connection error."):
      run, _ = self.play(init(), result(error, True), code=1)
      self.assertFalse(serve.out_of_quota(run, "claude"), error)
      self.assertEqual(serve.resume_wait(run, False, 0), serve.BACKOFF_SEC, error)
    run, _ = self.play(init(), result("Not logged in \u00b7 Please run /login", True), code=1)
    self.assertIsNone(serve.resume_wait(run, False, 0))

  def test_a_rate_limit_of_the_evaluators_endpoint_is_waited_out(self):
    for error in ("API Error: Request rejected (429)", "rate_limit_error"):
      with mock.patch.dict(os.environ, {"PLE_CLAUDE_LOGIN": ""}):
        run, _ = self.play(init(), said("m9", text(error), error="rate_limit"),
                           result(error, True), code=1)
        self.assertFalse(serve.out_of_quota(run, "claude"))
        self.assertEqual(serve.resume_wait(run, False, 1), 2 * serve.BACKOFF_SEC)
    for error in ("API Error: 401 Invalid API key", "API Error: 403 model not allowed"):
      with mock.patch.dict(os.environ, {"PLE_CLAUDE_LOGIN": ""}):
        run, _ = self.play(init(), result(error, True), code=1)
        self.assertIsNone(serve.resume_wait(run, False, 0), error)

  def test_a_kept_stream_has_no_key(self):
    stream = serve.ClaudeStream(Session(TASK), "main")
    with mock.patch.object(serve, "KEEP_STREAMS", "/x"), mock.patch.dict(os.environ, KIT):
      stream.read(json.dumps({"type": "system", "note": SECRET}).encode())
    self.assertEqual(json.loads(stream.tail[0]), {"type": "system", "note": "[redacted]"})

  def test_a_missing_tool_server_is_logged(self):
    _, session = self.play(init("failed"))
    self.assertIn("claude: MCP server not connected: task failed", session.logs)


class CommandTest(unittest.TestCase):

  def test_command(self):
    with mock.patch.dict(os.environ, {**LOGIN, "CLAUDE_BIN": "/x/claude"}, clear=True):
      argv = claude_cli.command("/h/mcp.json", "RULES", ["task", "app"])
      again = claude_cli.command("/h/mcp.json", "RULES", ["task", "app"], SID)
    after = lambda flag: argv[argv.index(flag) + 1]
    self.assertEqual(argv[:2], ["/x/claude", "-p"])
    self.assertEqual(after("--model"), "claude-opus-5-5")
    self.assertEqual(after("--effort"), "high")
    self.assertEqual(after("--tools"), "")
    self.assertEqual(after("--allowedTools"), "mcp__task,mcp__app")
    self.assertEqual(after("--append-system-prompt"), "RULES")
    self.assertIn("--strict-mcp-config", argv)
    self.assertNotIn("--resume", argv)
    self.assertEqual(again, argv + ["--resume", SID])

  def test_the_requested_model(self):
    for env, want in (({"CLAUDE_MODEL": "other", **KIT}, "claude-opus-5-5"),
                      ({"MODEL_NAME": "claude-next"}, "claude-next"),
                      ({"MODEL_NAME": "claude-next", **LOGIN}, "claude-opus-5-5"),
                      ({"MODEL_NAME": "claude-next", "CLAUDE_MODEL": "other", **LOGIN}, "other")):
      with mock.patch.dict(os.environ, env, clear=True):
        argv = claude_cli.command("/h/mcp.json", "RULES", ["task"])
      self.assertEqual(argv[argv.index("--model") + 1], want)
      self.assertNotIn("--fallback-model", argv)

  def test_environment_of_the_competition(self):
    env = claude_cli.environment({
        **KIT, "PATH": "/bin", "HOME": "/h", "HTTPS_PROXY": "http://egress:3128",
        "CLAUDE_CONFIG_HOME": "/signed-in", "CLAUDE_CONFIG_DIR": "/no",
        "CLAUDE_CODE_OAUTH_TOKEN": "t", "ANTHROPIC_AUTH_TOKEN": "t", "ANTHROPIC_MODEL": "m",
        "ANTHROPIC_CUSTOM_HEADERS": "h", "CLAUDE_CODE_USE_VERTEX": "1", "GEMINI_API_KEY": "g"})
    self.assertEqual((env["ANTHROPIC_BASE_URL"], env["ANTHROPIC_API_KEY"]),
                     ("https://gateway.example", SECRET))
    self.assertEqual((env["API_FORCE_IDLE_TIMEOUT"], env["HOME"], env["HTTPS_PROXY"]),
                     ("0", "/h", "http://egress:3128"))
    self.assertEqual({v for k, v in env.items() if k.endswith("_MODEL")}, {"claude-opus-5-5"})
    self.assertFalse({"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN",
                      "ANTHROPIC_MODEL", "ANTHROPIC_CUSTOM_HEADERS", "CLAUDE_CODE_USE_VERTEX",
                      "GEMINI_API_KEY", "MODEL_API_KEY", "OPENAI_API_KEY"} & set(env))

  def test_missing_credentials_are_an_error(self):
    for name in ("MODEL_NAME", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY"):
      for env in ({k: v for k, v in KIT.items() if k != name}, {**KIT, name: ""}):
        with self.assertRaisesRegex(ValueError, name) as caught:
          claude_cli.environment(env)
        self.assertNotIn(SECRET, str(caught.exception))
    self.assertRaisesRegex(ValueError, "gemini-4-neon", claude_cli.check,
                           {**KIT, "MODEL_NAME": "gemini-4-neon"})
    claude_cli.check(KIT)
    claude_cli.check(LOGIN)

  def test_the_task_tools_get_no_credential(self):
    entry = {"command": "py", "args": [], "env": {"TASK_RELAY_URL": "r"}, "timeoutSeconds": 1}
    env = claude_cli.mcp_config({"task": entry}, {"task": "task"})["mcpServers"]["task"]["env"]
    self.assertEqual(env.pop("TASK_RELAY_URL"), "r")
    self.assertEqual(env, dict.fromkeys(claude_cli.SECRETS, ""))

  def test_environment_of_a_developer_sign_in(self):
    env = claude_cli.environment({
        **LOGIN,
        "PATH": "/bin", "HOME": "/h", "CLAUDE_CONFIG_HOME": "/signed-in", "CLAUDE_CONFIG_DIR": "/no",
        "ANTHROPIC_API_KEY": "k", "ANTHROPIC_BASE_URL": "u", "CLAUDE_CODE_USE_BEDROCK": "1",
        "CLAUDE_CODE_RETRY_WATCHDOG": "1", "CLAUDE_CODE_OAUTH_TOKEN": "t", "GEMINI_API_KEY": "g"})
    self.assertEqual((env["CLAUDE_CONFIG_DIR"], env["HOME"]), ("/signed-in", "/h"))
    self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", env)
    self.assertFalse({"ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
                      "CLAUDE_CODE_RETRY_WATCHDOG", "GEMINI_API_KEY"} & set(env))
    self.assertNotIn("API_FORCE_IDLE_TIMEOUT", env)
    self.assertNotIn("CLAUDE_CONFIG_DIR", claude_cli.environment(LOGIN))

  def test_server_names(self):
    self.assertEqual(
        claude_cli.server_names(["task", "workspace", "my app", "my.app"]),
        {"task": "task", "workspace": "app_workspace", "my app": "my_app", "my.app": "my_app_2"})


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class SolveTest(unittest.TestCase):
  """`solve` from end to end, with the CLI process and the tool discovery faked."""

  def solve(self, runs, engine="claude", session=None, **env):
    session = session or Session("Say what the slab weighs.")
    session.used, calls = [], []

    async def usage(*args):
      session.used.append(args)
    session.usage = usage
    runs = list(runs)

    async def process(argv, _, *, env, stdin, on_line, cwd, **kw):
      home = pathlib.Path(cwd).parent
      calls.append(types.SimpleNamespace(
          argv=argv[3:], env=env, stdin=stdin,
          files={p.name: p.read_text(encoding="utf-8") for p in home.rglob("*") if p.is_file()}))
      events, code = runs.pop(0)
      for event in events:
        await on_line(json.dumps(event).encode())
      return types.SimpleNamespace(code=code, stderr="", stopped=False)

    async def tools(*args, **kw):
      return ["ping"]

    async def no_wait(seconds):
      session.logs.append(f"slept {seconds}")

    clean = {k: v for k, v in os.environ.items()
             if not k.startswith(("PLE_", "AGY_", "CLAUDE", "ANTHROPIC_", "HOME"))}
    with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {
        **clean, "MODEL_NAME": "gemini-4-neon", "PLE_ENGINE": engine, "PLE_FLOW": "plain",
        **LOGIN,
        "HOME": tmp, **env}, clear=True), mock.patch.object(
            serve.taskbridge, "run_process", process), mock.patch.object(
                serve, "mcp_tools", tools), mock.patch.object(
                    serve, "BACKOFF_SEC", 0), mock.patch.object(serve, "DEV_HOMES", []):
      try:
        answer = asyncio.run(serve.solve(session))
      except (RuntimeError, ValueError) as exc:
        answer = exc
    return answer, calls, session

  def test_a_run_as_in_the_competition(self):
    """Only the variables of the kit: engine, model and flow follow from them."""
    ok = ([init(), result("Done.")], 0)
    answer, calls, _ = self.solve([ok] * 4, PLE_ENGINE="", PLE_FLOW="", PLE_CLAUDE_LOGIN="", **KIT)
    self.assertEqual(answer, "Done.")
    call = calls[0]
    self.assertEqual(call.argv[:2], ["/opt/harness/bin/claude", "-p"])
    self.assertEqual(call.argv[call.argv.index("--model") + 1], "claude-opus-5-5")
    self.assertEqual(call.env["ANTHROPIC_API_KEY"], SECRET)
    self.assertNotIn("CLAUDE_CONFIG_DIR", call.env)
    self.assertIn("list_clauses", call.files["system.md"])  # plain4
    self.assertNotIn(SECRET, "".join([*call.argv, *call.files.values(), call.stdin.decode()]))

  def test_no_key_stops_the_task_before_the_cli(self):
    answer, calls, _ = self.solve([], PLE_CLAUDE_LOGIN="", MODEL_NAME="claude-opus-5-5")
    self.assertIsInstance(answer, ValueError)
    self.assertIn("ANTHROPIC_BASE_URL, ANTHROPIC_API_KEY", str(answer))
    self.assertEqual(calls, [])

  def test_claude_run(self):
    session = Session("Say what the slab weighs.",
                      servers=[{"name": "my app", "url": "http://127.0.0.1:9/mcp"}])
    answer, calls, session = self.solve(
        [([init(), said("m1", text("12 kN")), result("12 kN")], 0)], session=session,
        CLAUDE_CONFIG_HOME="/signed-in")
    self.assertEqual((answer, len(calls)), ("12 kN", 1))
    call = calls[0]
    self.assertEqual(call.argv[:2], ["/opt/harness/bin/claude", "-p"])
    self.assertEqual(call.env["CLAUDE_CONFIG_DIR"], "/signed-in")
    self.assertTrue(call.stdin.decode().startswith("Say what the slab weighs."))
    servers = json.loads(call.files["mcp.json"])["mcpServers"]
    self.assertEqual(list(servers), ["task", "my_app"])
    self.assertEqual(servers["task"]["type"], "stdio")
    self.assertIn("TASK_RELAY_URL", servers["task"]["env"])
    self.assertEqual((servers["my_app"]["type"], servers["my_app"]["timeout"]), ("http", 660000))
    self.assertTrue(servers["my_app"]["url"].endswith("/mcp/my%20app/"))
    system = call.argv[call.argv.index("--append-system-prompt") + 1]
    self.assertIn("`mcp__task__shell` runs bash", system)
    self.assertIn("mcp__my_app__<tool>", system)
    self.assertNotIn("name: task-agent", system)
    self.assertNotIn("task-agent.md", call.files)
    self.assertEqual(session.used, [("gemini-4-neon", 8073, 61, 3999)])

  def test_claude_resumes_its_session(self):
    answer, calls, _ = self.solve([
        ([init(), result("API Error: Repeated 529 Overloaded errors.", True)], 1),
        ([init(), result("Done.")], 0)])
    self.assertEqual((answer, len(calls)), ("Done.", 2))
    self.assertEqual(calls[1].argv[-2:], ["--resume", SID])
    self.assertEqual(calls[1].stdin.decode(), serve.RESUME)

  def test_a_lost_session_starts_over(self):
    # as recorded: no init event, an error result
    lost = {"type": "result", "subtype": "error_during_execution", "is_error": True,
            "errors": [f"No conversation found with session ID: {SID}"], "usage": {}}
    answer, calls, _ = self.solve([
        ([init(), result("API Error: 500", True)], 1), ([lost], 1),
        ([init(sid="new"), result("Done.")], 0)])
    self.assertEqual((answer, len(calls)), ("Done.", 3))
    self.assertNotIn("--resume", calls[2].argv)
    self.assertIn("Say what the slab weighs.", calls[2].stdin.decode())

  def test_quota_ends_the_turn_and_starts_no_other(self):
    answer, calls, session = self.solve([(LIMITED, 1)])
    self.assertIsInstance(answer, RuntimeError)
    self.assertIn("quota exhausted", str(answer))
    self.assertEqual(len(calls), 1)
    self.assertTrue(any("QUOTA EXHAUSTED" in x for x in session.logs))
    # work already done is kept, and the files that are missing start no new run
    limited = [init(), said("m1", text("Half done.")), *LIMITED[1:]]
    answer, calls, session = self.solve([(limited, 1)], session=Session(TASK))
    self.assertEqual((answer, len(calls)), ("Half done.", 1))
    self.assertTrue(any("turn not started" in x for x in session.logs))

  def test_agy_command_is_unchanged_and_quota_stops_it(self):
    error = {"event": "result", "result": {
        "status": "ERROR", "error": "Error 429: Individual quota reached. Resets in 4h"}}
    start = {"event": "init", "conversation_id": "c1"}
    answer, calls, _ = self.solve([([start, error], 1)], engine="agy")
    self.assertIn("agy quota exhausted", str(answer))
    self.assertEqual(len(calls), 1)
    with mock.patch.dict(os.environ, {"PLE_FLOW": "plain"}):
      prompt = serve.flow.draft_prompt("Say what the slab weighs.")
    self.assertEqual(calls[0].argv, [
        serve.AGY, "-p", prompt, "--agent", "task-agent", "--model", "gemini-4-neon-medium",
        "--output-format", "stream-json", "--dangerously-skip-permissions"])
    self.assertIn("`mcp_task_shell` runs bash", calls[0].files["task-agent.md"])
    self.assertNotIn("mcp.json", calls[0].files)

  def test_agy_still_waits_out_a_plain_rate_limit(self):
    start = {"event": "init", "conversation_id": "c1"}
    busy = {"event": "result", "result": {"status": "ERROR", "error": "Error 429 Too Many Requests"}}
    done = {"event": "result", "result": {"status": "SUCCESS", "response": "Done."}}
    answer, calls, _ = self.solve([([start, busy], 1), ([start, done], 0)], engine="agy")
    self.assertEqual(answer, "Done.")
    self.assertEqual(calls[1].argv[-2:], ["--conversation", "c1"])

  def test_both_engines_get_the_two_safeguards(self):
    done = {"event": "result", "result": {"status": "SUCCESS", "response": "Done."}}
    _, agy, _ = self.solve([([done], 0)], engine="agy")
    _, claude, _ = self.solve([([init(), result()], 0)])
    for said_to in (agy[0].files["task-agent.md"], claude[0].files["system.md"]):
      self.assertIn("complete, valid first version of every required deliverable", said_to)
      self.assertIn("time limit of a few minutes", said_to)

  def test_plain2_on_both_engines(self):
    """The rules reach the first prompt; the review resumes the conversation."""
    start = {"event": "init", "conversation_id": "c1"}
    done = {"event": "result", "result": {"status": "SUCCESS", "response": "Done."}}
    rules = serve.flow.stages.PLAIN2_RULES
    _, agy, _ = self.solve([([start, done], 0)] * 2, engine="agy", PLE_FLOW="plain2")
    self.assertIn(rules, agy[0].argv[2])
    self.assertIn("Before this job is closed", agy[1].argv[2])
    self.assertEqual(agy[1].argv[-2:], ["--conversation", "c1"])
    answer, claude, _ = self.solve(
        [([init(), result("First.")], 0), ([init(), result("Reviewed.")], 0)], PLE_FLOW="plain2")
    self.assertIn(rules, claude[0].stdin.decode())
    self.assertIn("Before this job is closed", claude[1].stdin.decode())
    self.assertEqual(claude[1].argv[-2:], ["--resume", SID])
    self.assertEqual(answer, "Reviewed.")

  def test_no_review_after_a_quota_stop(self):
    limited = [init(), said("m1", text("Half done.")), *LIMITED[1:]]
    answer, calls, session = self.solve([(limited, 1)], PLE_FLOW="plain2")
    self.assertEqual((answer, len(calls)), ("Half done.", 1))
    self.assertIn("review: not started, the quota is used up", session.logs)

  def test_the_engine_follows_the_declared_model(self):
    for name, override, want in (
        ("claude-opus-5-5", "", "claude"), ("gemini-4-neon", "", "agy"),
        ("claude-opus-5-5", "agy", "agy"), ("gemini-4-neon", "claude", "claude")):
      with mock.patch.dict(os.environ, {"MODEL_NAME": name, "PLE_ENGINE": override}):
        self.assertEqual(serve.engine(), want)

  def test_startup(self):
    def start(**env):
      with mock.patch.dict(os.environ, env, clear=True):
        return serve.startup()
    with tempfile.TemporaryDirectory() as tmp:
      cli = pathlib.Path(tmp, "claude")
      self.assertRaisesRegex(ValueError, "is missing", start, CLAUDE_BIN=str(cli), **KIT)
      cli.write_text("")
      cli.chmod(0o755)
      line = start(CLAUDE_BIN=str(cli), **KIT)
      self.assertIn("claude-opus-5-5 through the evaluator's endpoint, flow plain4", line)
      self.assertNotIn(SECRET, line)
      self.assertIn("a developer sign-in", start(
          CLAUDE_BIN=str(cli), MODEL_NAME="claude-opus-5-5", **LOGIN))
    self.assertRaisesRegex(ValueError, "ANTHROPIC_API_KEY", start, MODEL_NAME="claude-opus-5-5")
    self.assertRaises(ValueError, start, MODEL_NAME="gemini-4-neon", PLE_FLOW="plain9")
    self.assertEqual(start(MODEL_NAME="gemini-4-neon"),
                     "engine agy, model gemini-4-neon, flow plain4")

  def test_unknown_engine_is_refused(self):
    with mock.patch.dict(os.environ, {"PLE_ENGINE": "other"}):
      self.assertRaises(ValueError, serve.engine)


if __name__ == "__main__":
  unittest.main()
