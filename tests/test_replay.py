"""replay.py with a scripted CLI, a fake task container and the real tool server."""
import asyncio
import contextlib
import io
import json
import os
import pathlib
import re
import tarfile
import tempfile
import types
import unittest
from unittest import mock

import replay
from tests import test_engine_claude as engine
from tests.test_flow_stages import Session

serve = engine.serve
SID = "11111111-2222-3333-4444-555555555555"
TASK = "Check the slab. Write your memo to /app/out/memo.md."
MEMO, RECORD, CHECKS = "/app/out/memo.md", "/tmp/ple/record.csv", "/tmp/ple/checks.py"
OLD_OUT = "out_99_0123456789abcdef_4.txt"


class Container(Session):
  """The fake session, with the check script and the replay's tar working."""

  def __init__(self, *args, **kw):
    super().__init__(*args, **kw)
    self.used, self.failing = [], b"BAD"

  async def usage(self, *args):
    self.used.append(args)

  async def exec(self, command, timeout_sec=120):
    if "PLE_EXIT" in command:
      bad = self.failing in self.files.get(MEMO, b"")
      self.files["/tmp/ple/checks.out"] = (
          b"FAIL memo\nCHECKS: 5 run, 1 failed\n" if bad else b"CHECKS: 5 run, 0 failed\n")
      return {"exit_code": 0, "output": f"PLE_EXIT:{int(bad)}"}
    if "tar -P -m -xf" in command:
      with tarfile.open(fileobj=io.BytesIO(self.files.pop("/tmp/ple/replay.tar"))) as tar:
        for info in tar:
          self.files[info.name] = tar.extractfile(info).read()
    return await super().exec(command, timeout_sec)


def use(n, name, text="ok", error=False, **arguments):
  return [
      {"type": "assistant", "cwd": None, "message": {
          "model": "claude-opus-5-5", "content": [
              {"type": "tool_use", "id": f"t{n}", "name": f"mcp__task__{name}",
               "input": arguments}],
          "usage": {"input_tokens": 1, "cache_read_input_tokens": 900,
                    "cache_creation_input_tokens": 90, "output_tokens": 9}}},
      {"type": "user", "message": {"content": [
          {"type": "tool_result", "tool_use_id": f"t{n}", "is_error": error,
           "content": [{"type": "text", "text": text}]}]}}]


CALLS = [
    *use(1, "write_file", "wrote 4 bytes to " + RECORD, path=RECORD, content="a,b\n"),
    *use(2, "write_file", "wrote 8 bytes to " + CHECKS, path=CHECKS, content="print(1)"),
    *use(3, "write_file", path=MEMO, content="# Draft\n"),
    *use(4, "edit_file", path=RECORD, old_text="a,b", new_text="a,b,c"),
    *use(5, "read_file", "error: gone", True, path="/nowhere.txt"),
]


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class ReplayTest(unittest.TestCase):

  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.home = pathlib.Path(folder.name)
    self.work = self.home / "agy-abc"
    self.trial = self.home / "runs" / "a4z" / "attempt1" / "jobs" / "dev" / "slab__x"
    self.session = (self.home / "claude-config-b" / "projects" / "-home-u-agy-abc-workspace"
                    / f"{SID}.jsonl")
    put = lambda path, text: (path.parent.mkdir(parents=True, exist_ok=True),
                              path.write_text(text, encoding="utf-8", newline="\n"))
    put(self.trial / "result.json", json.dumps({
        "task_name": "ple/slab", "verifier_result": {"rewards": {"reward": .5}},
        "agent_execution": {"started_at": "2026-12-25T10:00:00Z",
                            "finished_at": "2026-12-25T11:00:00.5Z"}}))
    put(self.trial / "agent" / "trajectory.json", json.dumps({"steps": [{"message": TASK}]}))
    put(self.trial / "agent" / "ledger-check.txt",
        f"harness: record: after the gate, {RECORD} 6 bytes, 1 rows\n"
        "harness: checks: at the end, 5 run, 0 failed\n")
    put(self.trial / "deliverables" / "files" / MEMO[1:], "# Memo\nok\n")
    put(self.trial / "deliverables" / "files" / "app" / "tools" / ".apps_data" / "x.db", "x")
    put(self.trial / "deliverables" / "final_message.md", "Saved summary.")
    put(self.home / "claude-config-b" / ".credentials.json", "{}")
    self.write_session()
    self.turn = self.home / "turn.txt"
    self.turn.write_text("Compare the register.", encoding="utf-8")

  def write_session(self, calls=CALLS, path=None, last="2026-12-25T10:59:00Z", prompt=TASK):
    events = [
        {"type": "user", "timestamp": "2026-12-25T10:00:03Z", "version": "2.1.358",
         "cwd": str(self.work / "workspace"), "message": {"content": prompt + "\n\n---\nRules"}},
        *calls,
        {"type": "assistant", "timestamp": last, "message": {
            "model": "claude-opus-5-5", "content": [{"type": "text", "text": "Saved summary."}],
            "usage": {"input_tokens": 2, "cache_read_input_tokens": 1000, "output_tokens": 20}}},
        {"type": "cost-state", "totalCostUSD": 9.0, "totalToolDuration": 4000}]
    path = path or self.session
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(map(json.dumps, events)), encoding="utf-8")

  def go(self, *runs, task=TASK, edit=None, **env):
    """Runs one replay; `edit` changes the container while the first run works."""
    session, calls, runs = Container(task), [], list(runs)

    async def process(argv, _, *, env, stdin, on_line, cwd, **kw):
      calls.append(types.SimpleNamespace(argv=argv[3:], cwd=cwd, stdin=stdin.decode()))
      if edit and len(calls) == 1:
        edit(session)
      events, code = runs.pop(0)
      for event in events:
        await on_line(json.dumps(event).encode())
      return types.SimpleNamespace(code=code, stderr="", stopped=False)

    async def nothing(*args, **kw):
      return None

    clean = {k: v for k, v in os.environ.items()
             if not k.startswith(("PLE_", "AGY_", "CLAUDE", "ANTHROPIC_"))}
    with mock.patch.dict(os.environ, {
        **clean, "MODEL_NAME": "claude-opus-5-5", "PLE_ENGINE": "claude", "PLE_FLOW": "plain4",
        "PLE_CLAUDE_LOGIN": "1",
        "PLE_REPLAY_FROM": str(self.trial), "PLE_REPLAY_SESSION": str(self.session),
        "PLE_REPLAY_HOME": str(self.work), "PLE_REPLAY_TURN_FILE": str(self.turn), **env,
        }, clear=True), contextlib.ExitStack() as stack:
      for owner, name in ((serve, "work_home"), (serve, "launch"), (serve, "ClaudeStream"),
                          (serve.flow, "Flow")):
        stack.enter_context(mock.patch.object(owner, name, getattr(owner, name)))
      stack.enter_context(mock.patch.object(serve.taskbridge, "run_process", process))
      stack.enter_context(mock.patch.object(serve, "BACKOFF_SEC", 0))
      stack.enter_context(mock.patch.object(serve.flow.installed, "describe", nothing))
      handler = replay.Replay.from_env().install(serve)
      try:
        answer = asyncio.run(handler(session))
      except RuntimeError as exc:
        answer = exc
      self.handler = handler
    self.logs = session.logs
    return answer, calls, session

  def done(self, answer="New summary.", cost=10.5):
    return ([engine.init(sid="fork"), {**engine.result(answer), "total_cost_usd": cost}], 0)

  def test_the_whole_replay(self):
    before = self.session.read_bytes()

    def edit(session):
      self.assertEqual(session.files[MEMO], b"# Memo\nok\n")  # the delivered version
      self.assertEqual(session.files[RECORD], b"a,b,c\n")  # rebuilt by the calls
      self.assertEqual(session.files[CHECKS], b"print(1)")
      session.files[MEMO] = b"# Memo\nbetter\n"
    answer, calls, session = self.go(self.done(), edit=edit)
    self.assertEqual((answer, len(calls)), ("New summary.", 1))
    self.assertEqual(calls[0].argv[-3:], ["--resume", SID, "--fork-session"])
    self.assertEqual(calls[0].cwd, str(self.work / "workspace"))
    self.assertEqual(calls[0].stdin, "Compare the register." + replay.CLOSING)
    self.assertEqual(session.files[MEMO], b"# Memo\nbetter\n")
    logs = "\n".join(session.logs)
    self.assertIn("making 5 recorded tool calls again", logs)
    self.assertIn("0 ended differently", logs)
    self.assertIn("1 delivered file(s) put back, 1 differed", logs)
    self.assertIn("record.csv has 6 bytes, last logged with 6", logs)
    self.assertIn(replay.DONE + ", files changed", logs)
    self.assertIn("$1.50; task so far $1.50", logs)  # without the saved run's $9
    self.assertFalse([p for p in session.files if ".apps_data" in p])
    self.assertEqual(self.session.read_bytes(), before)
    self.assertFalse(self.work.exists())

  def test_a_total_that_starts_anew_is_not_reduced(self):
    _, _, session = self.go(self.done(cost=1.25))
    self.assertIn("$1.25; task so far $1.25", "\n".join(session.logs))

  def test_a_later_turn_resumes_the_copy(self):
    answer, calls, _ = self.go(
        ([engine.init(sid="fork"), engine.result("API Error: 529 Overloaded", True)], 1),
        self.done())
    self.assertEqual((answer, len(calls)), ("New summary.", 2))
    self.assertEqual(calls[1].argv[-2:], ["--resume", "fork"])

  def test_a_usage_limit_ends_it_as_an_error(self):
    answer, calls, session = self.go((engine.LIMITED, 1))
    self.assertIsInstance(answer, RuntimeError)
    self.assertIn("did not complete", str(answer))
    self.assertEqual((len(calls), session.final_message), (1, ""))
    self.assertNotIn(replay.DONE, "\n".join(session.logs))

  def test_a_lost_session_never_starts_the_task_over(self):
    lost = {"type": "result", "subtype": "error_during_execution", "is_error": True,
            "errors": [f"No conversation found with session ID: {SID}"], "usage": {}}
    answer, calls, session = self.go(([lost], 1))
    self.assertIsInstance(answer, RuntimeError)
    self.assertEqual((len(calls), session.final_message), (1, ""))

  def test_no_model_call_when_the_restored_files_fail(self):
    (self.trial / "deliverables" / "files" / MEMO[1:]).write_text("BAD", encoding="utf-8")
    answer, calls, session = self.go()
    self.assertIn("no model was called", str(answer))
    self.assertEqual((calls, session.final_message), ([], ""))
    answer, calls, _ = self.go(self.done(), PLE_REPLAY_LOOSE="1", PLE_MAX_REPAIRS="0")
    self.assertEqual((answer, len(calls)), ("New summary.", 1))

  def test_a_worse_turn_is_undone_and_said_so(self):
    def edit(session):
      session.files[MEMO] = b"BAD"
    answer, _, session = self.go(self.done(), edit=edit)
    self.assertEqual((answer, session.files[MEMO]), ("Saved summary.", b"# Memo\nok\n"))
    self.assertIn("files unchanged; the harness undid it", "\n".join(session.logs))

  def audit(self, listed, found, repair=None, **env):
    """An audit replay whose checker and agent answer with the given texts."""
    runs = [([engine.init(sid="chk"), engine.result(json.dumps(listed))], 0)]
    if found is not None:
      runs.append(([engine.init(sid="chk"), {**engine.result(json.dumps(found)),
                                             "total_cost_usd": .5}], 0))
    return self.go(*runs, *([repair] if repair else []), PLE_REPLAY_MODE="audit",
                   PLE_REPLAY_TURN_FILE="", **env)

  LIST = {"must_appear": [{"file": MEMO, "text": "Net load", "quote": "the net load"}],
          "deciding_points": [{"point": "Which?", "source": "brief", "quote": "the slab"}]}
  DEFECT = {"requirement": "Q1", "file": MEMO, "location": "line 1", "found": "x",
            "source": "brief", "quote": "the slab", "fix": "say it"}

  def test_audit_writes_the_list_before_anything_is_restored(self):
    for mode in ("plain4", "lean"):
      def edit(session):  # while the checker writes its list
        self.assertFalse([p for p in (MEMO, RECORD, CHECKS) if p in session.files])
      answer, calls, session = self.audit(
          self.LIST, {"defects": [self.DEFECT]}, self.done(), edit=edit, PLE_FLOW=mode)
      self.assertEqual((answer, len(calls)), ("New summary.", 3))
      self.assertNotIn("--resume", calls[0].argv)
      self.assertEqual(calls[1].argv[calls[1].argv.index("--resume") + 1], "chk")
      self.assertNotIn("--fork-session", calls[1].argv)
      self.assertEqual(calls[2].argv[-3:], ["--resume", SID, "--fork-session"])
      self.assertIn("D1. " + MEMO, calls[2].stdin)
      self.assertIn('M1. "Net load"', calls[2].stdin)
      logs = "\n".join(session.logs)
      steps = ["list sealed", "recorded tool calls again", "put back", "program checks",
               "audit: 1 defect(s)", "repair turn on", "repair kept",
               replay.DONE + ": audit done, repair kept, files unchanged"]
      self.assertEqual(steps, sorted(steps, key=logs.index))
      self.assertIn("(main), run", logs)
      self.assertIn(", $1.50; task so far $2.00", logs)  # the checker's $0.50, without the saved $9

  def test_audit_without_a_repair_keeps_the_saved_answer(self):
    for found, env in ({"defects": [self.DEFECT]}, {"PLE_LEAN_REPAIR": "0"}), (
        {"defects": []}, {}):
      listed = {**self.LIST, "must_appear": []}
      answer, calls, session = self.audit(listed, found, **env)
      self.assertEqual((answer, len(calls)), ("Saved summary.", 2))
      self.assertIn(replay.DONE, "\n".join(session.logs))

  def test_audit_that_does_not_complete_is_no_score(self):
    answer, calls, session = self.audit([], None)
    self.assertIn("no usable list", str(answer))
    self.assertEqual((len(calls), session.final_message, MEMO in session.files), (1, "", False))
    listed = {**self.LIST, "must_appear": []}
    answer, calls, session = self.audit(listed, "nothing")
    self.assertIn("the audit did not complete", str(answer))
    self.assertEqual((len(calls), session.final_message), (2, ""))
    answer, _, session = self.audit(self.LIST, {"defects": []}, (engine.LIMITED, 1))
    self.assertIn("the repair turn did not complete", str(answer))
    self.assertNotIn(replay.DONE, "\n".join(session.logs))

  def test_the_wrong_task_and_a_second_task_are_refused(self):
    answer, calls, _ = self.go(task="Another task.")
    self.assertIn("not the task of the saved run", str(answer))
    self.assertEqual(calls, [])
    with self.assertRaisesRegex(RuntimeError, "already run its one task"):
      asyncio.run(self.handler(Container(TASK)))

  def test_kept_outputs_are_followed_to_their_new_names(self):
    self.write_session([
        *use(1, "read_file", f"saved at {replay.OUT_DIR}/{OLD_OUT}", path="/a"),
        *use(2, "read_file", path=f"{replay.OUT_DIR}/{OLD_OUT}")])
    new, seen = OLD_OUT.replace("99", "7"), []

    async def call(tools, name, arguments):
      seen.append(arguments["path"])
      return f"saved at {replay.OUT_DIR}/{new}", False
    with mock.patch.object(replay.Tools, "call", call):
      _, _, session = self.go(self.done())
    self.assertEqual(seen, ["/a", f"{replay.OUT_DIR}/{new}"])
    self.assertTrue(any(f"ln -sfn {new} {OLD_OUT}" in c for c in session.commands))

  def test_locate(self):
    out = io.StringIO()
    # a copy made by an earlier replay, and another task's session
    self.write_session(path=self.session.with_name("fork.jsonl"), last="2026-12-26T01:00:00Z")
    self.write_session(path=self.session.with_name("other.jsonl"), prompt="Another task")
    with contextlib.redirect_stdout(out):
      replay.locate("a4z", "slab", True, self.home)
    self.assertIn(f"{SID}.jsonl", out.getvalue())
    self.assertIn("CONTEXT_TOKENS=1022", out.getvalue())
    self.assertIn("ANSWER_MATCHES=True", out.getvalue())
    self.session.unlink()
    with self.assertRaisesRegex(SystemExit, "0 session files match"):
      replay.locate("a4z", "slab", True, self.home)
    with self.assertRaisesRegex(SystemExit, "no finished run"):
      replay.locate("a4z", "other", True, self.home)

  def test_report(self):
    new = pathlib.Path(re.sub("a4z", "r1", str(self.trial)))
    (new / "agent").mkdir(parents=True)
    (new / "result.json").write_text(json.dumps({
        "task_name": "ple/slab", "verifier_result": {"rewards": {"reward": .75}}}))
    for ledger, code, text in ((f"harness: {replay.DONE}, files changed\n", 0, "+0.2500"),
                               (f"harness: {replay.DONE}\nharness: claude: QUOTA EXHAUSTED\n", 3, "INVALID"),
                               ("harness: claude: stopped\n", 3, "INVALID")):
      (new / "agent" / "ledger-check.txt").write_text(ledger)
      out = io.StringIO()
      with contextlib.redirect_stdout(out):
        self.assertEqual(replay.report("a4z", "r1", "slab", self.home), code)
      self.assertIn(text, out.getvalue())

  def test_bad_input_is_refused(self):
    with self.assertRaisesRegex(ValueError, "empty"):
      replay.Replay(self.trial, self.session, self.work, " \n")
    with self.assertRaisesRegex(ValueError, "the session ran in"):
      replay.Replay(self.trial, self.session, self.home / "agy-other", "x")
    for mode in ("plain", "lean"):  # lean only in audit mode
      with self.assertRaisesRegex(ValueError, "plain4 or plain5"):
        self.go(PLE_FLOW=mode)
    with self.assertRaisesRegex(ValueError, "turn or audit"):
      self.go(PLE_REPLAY_MODE="check")
    with self.assertRaisesRegex(ValueError, "PLE_LEAN_AUDIT=0"):
      self.go(PLE_REPLAY_MODE="audit", PLE_LEAN_AUDIT="0")
    with self.assertRaisesRegex(ValueError, "PLE_CLAUDE_LOGIN=1"):
      self.go(PLE_CLAUDE_LOGIN="")


if __name__ == "__main__":
  unittest.main()
