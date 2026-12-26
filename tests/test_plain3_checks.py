"""PLE_FLOW=plain3: the check script, apps, shell reads, lint and the reviewer."""
import asyncio
import io
import json
import os
import re
import unittest
from unittest import mock

import openpyxl

import apps
import checks
import flow
import gate
import lint
import shellreads
import sources
import stages
import taskbridge
from tests import _fixtures
from tests.test_flow_stages import TASK, Session, good

try:
  import serve
  from tests import test_engine_claude as engine
except ImportError:
  serve = engine = None

SCRIPT = flow.CHECK_FILE
MEMO, DATA = "/app/out/memo.md", "/app/out/data.json"


def script(*words, more="", head=""):
  """A check script: each word must be in the memo."""
  return (head + "import sys\ntext = open('/app/out/memo.md').read()\nbad = 0\n"
          f"for word in {list(words)!r}:\n  if word not in text:\n    bad += 1\n"
          "    print(f'FAIL | {word} | The memo shall name every item. | absent')\n"
          f"{more}print(f'CHECKS: {len(words)} run, {{bad}} failed')\nsys.exit(bad > 0)\n"
          ).encode()


class Box(Session):
  """A session that runs check scripts and moves files, on its own file table."""

  def __init__(self, *args, **kw):
    super().__init__(*args, **kw)
    self.ran = []

  async def exec(self, command, timeout_sec=120):
    run = re.search(r"timeout -k 5 \d+ python3 (\S+) > (\S+) ", command)
    if run:
      self.commands.append(command)
      out, code = [], 0

      def opened(path, *_, **__):
        if path not in self.files:
          raise FileNotFoundError(path)
        return io.StringIO(self.files[path].decode())
      self.ran.append(run[1])
      try:
        exec(self.files[run[1]].decode(), {  # pylint: disable=exec-used
            "open": opened, "print": lambda *a: out.append(" ".join(map(str, a)))})
      except SystemExit as exc:
        code = int(exc.code or 0)
      except Exception as exc:  # pylint: disable=broad-exception-caught
        out.append(f"{type(exc).__name__}: {exc}")
        code = 1
      self.files[run[2]] = "\n".join(out).encode()
      return {"exit_code": 0, "output": f"PLE_EXIT:{code}\n"}
    if command.startswith("rm -f "):
      for path in command.split()[2:]:
        self.files.pop(path, None)
      return {"exit_code": 0, "output": ""}
    aside = flow.ASIDE_DIR
    if f"-exec mv -f -t {aside}" in command:
      self.move("/tmp/ple/", aside + "/")
    elif "-exec mv -f -t /tmp/ple" in command:
      self.move(aside + "/", "/tmp/ple/")
    if " timeout -k 2 " in command and "find /tmp " in command:
      names = re.findall(r"-name (\S+)", command)
      return {"exit_code": 0, "output": "\n".join(
          p for p in self.files if p.startswith("/tmp/") and p.split("/")[-1] in names)}
    if command.startswith("timeout 20 find"):
      return {"exit_code": 0, "output": "\n".join(p for p in self.files if p.endswith(".py"))}
    return await super().exec(command, timeout_sec)

  def move(self, old, new):
    for path in [p for p in self.files if p.startswith(old) and "/kept" not in p]:
      self.files[new + path[len(old):]] = self.files.pop(path)


class Base(unittest.TestCase):

  def go(self, *turns, session=None, events=(), ends=(), costs=(), **env):
    """Runs plain3; turn n gets the dict of files to write (None removes one).

    `costs` holds the task's cost after each turn."""
    s, calls, count = session or Box(TASK), [], [0]
    self.switched = []

    async def turn(prompt, thread="main", budget_sec=None):
      n = len(calls)
      calls.append((thread, prompt, budget_sec))
      if not n:
        good(s, 1, thread)
      if thread == "main":
        s.final_message = f"summary {n + 1}"
      step = turns[n] if n < len(turns) else {}
      if callable(step):
        step = step(s) or {}
      for path, data in step.items():
        if data is None:
          s.files.pop(path, None)
        else:
          s.files[path] = data
      count[0] += events[n] if n < len(events) else 0
      return ends[n] if n < len(ends) else ""
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PLE_")}
    with mock.patch.dict(os.environ, {**clean, "PLE_FLOW": "plain3", **env}, clear=True):
      self.flow = flow.Flow(s, gate.Gate(s), turn, lambda: 0, lambda: s.exhausted, None,
                            lambda: count[0], None, self.switched.append,
                            lambda: costs[min(len(calls), len(costs)) - 1] if costs else 0)
      asyncio.run(self.flow.run())
    return s, calls

  def logs(self, s, name="checks"):
    return [x for x in s.logs if x.startswith(name + ":")]


class Checks(Base):

  def test_the_contract_and_the_parser_agree(self):
    text = checks.CONTRACT.format(script=SCRIPT, home="/app")
    self.assertIn("CHECKS: <number> run, <number> failed", text)
    p = lambda out, code=1: checks.parse(b"x", code, out)
    run = p("FAIL | a | b | c\nnoise\nCHECKS: 7 run, 1 failed\n")
    self.assertEqual((run.usable, run.total, run.failed, run.lines),
                     (True, 7, 1, ["FAIL | a | b | c"]))
    self.assertEqual(p("FAIL | a\nFAIL | b\nCHECKS: 7 run, 0 failed").failed, 2)
    self.assertIn("zero checks", p("CHECKS: 0 run, 0 failed", 0).why)
    self.assertIn("no count line", p("Traceback\nKeyError: 'x'").why)
    self.assertIn("KeyError", p("Traceback\nKeyError: 'x'").why)
    self.assertIn("exit code 3", p("CHECKS: 2 run, 0 failed", 3).why)
    self.assertIn("in time", p("CHECKS: 2 run, 0 failed", 124).why)

  def test_passing_checks_need_no_more_turns(self):
    s, calls = self.go({SCRIPT: script("ok")})
    self.assertEqual(len(calls), 2)
    self.assertIn(f"run as `python3 {SCRIPT}` from /app", calls[0][1])
    self.assertNotIn("not finished", calls[1][1])
    self.assertEqual(self.logs(s), ["checks: after the work, 1 run, 0 failed",
                                    "checks: after review, 1 run, 0 failed, nothing changed",
                                    "checks: at the end, 1 run, 0 failed"])
    self.assertEqual(s.ran, [SCRIPT])

  def test_a_failure_goes_to_the_review_then_to_repair_turns(self):
    s, calls = self.go({SCRIPT: script("ok", "beam")}, {}, {}, {MEMO: b"ok beam"})
    self.assertEqual(len(calls), 4)
    for call in calls[1:]:
      self.assertIn("FAIL | beam | The memo shall name every item. | absent", call[1])
      self.assertIn("1 of 2 checks failed", call[1])
    self.assertIn("Before this job is closed", calls[1][1])
    self.assertIn("The task is saved in /tmp/ple/brief.md", calls[2][1])
    self.assertIn("checks: after repair, 2 run, 0 failed; kept", s.logs)

  def test_repair_turns_are_capped(self):
    first = {SCRIPT: script("beam")}
    s, calls = self.go(first)
    self.assertEqual(len(calls), 2 + 3)
    self.assertTrue(any("3 repair turn(s) were already sent" in x for x in self.logs(s)))
    self.assertIn(MEMO, s.files)
    self.assertEqual(len(self.go(first, PLE_MAX_REPAIRS="1")[1]), 3)
    self.assertRaises(ValueError, self.go, first, PLE_MAX_REPAIRS="many")
    s = Box(TASK, left=20000)
    _, calls = self.go(lambda s: setattr(s, "left", 400) or first, session=s)
    self.assertEqual(len(calls), 1)

  def test_failing_lines_are_capped(self):
    words = [f"w{n}" for n in range(50)]
    _, calls = self.go({SCRIPT: script(*words)}, PLE_MAX_REPAIRS="1")
    self.assertEqual(calls[2][1].count("FAIL |"), checks.MAX_LINES)
    self.assertIn("and 20 more", calls[2][1])

  def test_a_worse_revision_is_undone(self):
    s, calls = self.go({SCRIPT: script("ok", "beam")}, {MEMO: b"nothing", DATA: b'{"a":1}'},
                       {MEMO: b"ok beam"})
    self.assertTrue(any("restored, 2 checks fail, 1 before" in x for x in self.logs(s)))
    self.assertIn("the harness put the earlier files back: 2 checks fail, 1 before",
                  calls[2][1])
    self.assertEqual(s.files[MEMO], b"ok beam")
    self.assertEqual(s.files[DATA], b"{}")  # all files of one version

  def test_an_equal_revision_is_kept_and_a_message_follows_its_files(self):
    s, _ = self.go({SCRIPT: script("beam")}, {MEMO: b"other"}, PLE_MAX_REPAIRS="0")
    self.assertEqual((s.files[MEMO], s.final_message), (b"other", "summary 2"))
    s, _ = self.go({SCRIPT: script("ok")}, {MEMO: b"other"}, PLE_MAX_REPAIRS="0")
    self.assertEqual((s.files[MEMO], s.final_message), (b"# Memo\nok\n", "summary 1"))

  def test_a_broken_file_is_undone_even_when_the_checks_pass(self):
    s, _ = self.go({SCRIPT: script("ok")}, {DATA: b"{", MEMO: b"ok new"})
    self.assertEqual((s.files[DATA], s.files[MEMO]), (b"{}", b"# Memo\nok\n"))
    self.assertTrue(any("a file was lost or broken" in x for x in self.logs(s)))

  def test_a_dropped_failure_is_not_passed(self):
    # the review removes the check it fails instead of the failure
    s, calls = self.go({SCRIPT: script("ok", "beam")}, {SCRIPT: script("ok")})
    self.assertNotIn(flow.OLD_CHECK_FILE, s.files)
    self.assertIn("checks: the script changed; for information, its earlier version on the"
                  " new files: 2 run, 1 failed", s.logs)
    self.assertIn("checks: after review, 1 run, 0 failed; kept, not passed: 1 failing"
                  " check(s) dropped", s.logs)
    self.assertEqual(len(calls), 3)  # said once
    self.assertIn("no longer has them", calls[2][1])
    self.assertEqual(calls[2][1].count("FAIL | "), 1)
    self.assertIn("FAIL | beam", calls[2][1])

  def test_a_dropped_failure_put_back_does_not_undo_the_turn(self):
    both = script("ok", "beam")
    s, calls = self.go({SCRIPT: both}, {SCRIPT: script("ok")},
                       {SCRIPT: both, MEMO: b"ok, better"}, {MEMO: b"ok beam"})
    self.assertIn("checks: after repair, 2 run, 1 failed; kept", s.logs)
    self.assertEqual((len(calls), s.files[MEMO]), (4, b"ok beam"))

  def test_a_dropped_failure_is_still_told_after_another_turn(self):
    s, calls = self.go({SCRIPT: script("ok", "beam")}, {SCRIPT: script("ok")},
                       events=[0, 1])
    self.assertIn("was compacted while", calls[2][1])
    self.assertIn("FAIL | beam", calls[3][1])
    self.assertEqual(len(calls), 4)

  def test_a_check_dropped_after_it_was_met(self):
    s, calls = self.go({SCRIPT: script("ok", "beam")}, {SCRIPT: script("ok"), MEMO: b"ok beam"})
    self.assertEqual(len(calls), 2)

  def test_text_and_checks_rewritten_together(self):
    # the old checks look for the old wording, so they fail on the new text
    first = script("A verdict", "index lands", "item closes")
    new = script("Verdict", "resolution index", "can be closed", "met", "basis")
    text = b"Verdict: resolution index met on this basis; it can be closed."
    s, calls = self.go({SCRIPT: first, MEMO: b"A verdict: index lands, item closes"},
                       {SCRIPT: new, MEMO: text})
    self.assertEqual(len(calls), 2)
    self.assertEqual((s.files[MEMO], s.files[SCRIPT]), (text, new))
    self.assertEqual(s.final_message, "summary 2")
    self.assertEqual(self.logs(s), [
        "checks: after the work, 3 run, 0 failed",
        "checks: the script changed; for information, its earlier version on the new files:"
        " 3 run, 3 failed",
        "checks: after review, 5 run, 0 failed; kept", "checks: at the end, 5 run, 0 failed"])

  def test_fewer_checks_that_never_failed_bring_no_turn(self):
    _, calls = self.go({SCRIPT: script("ok", "Memo")}, {SCRIPT: script("ok"), MEMO: b"ok"})
    self.assertEqual(len(calls), 2)

  def test_the_new_script_counts_more_failures(self):
    s, calls = self.go({SCRIPT: script("ok")}, {SCRIPT: script("x", "y"), MEMO: b"z"},
                       PLE_MAX_REPAIRS="1")
    self.assertEqual(s.files[MEMO], b"# Memo\nok\n")
    self.assertEqual(s.files[SCRIPT], script("x", "y"))
    self.assertIn("2 of 2 checks failed", calls[2][1])

  def test_a_script_that_stops_working_is_asked_for_once(self):
    s, calls = self.go({SCRIPT: script("ok")}, {SCRIPT: b"1 / 0", MEMO: b"new"})
    self.assertEqual(len(calls), 3)
    self.assertIn("could not use your check script", calls[2][1])
    self.assertEqual(s.files[MEMO], b"new")

  def test_the_soft_budget(self):
    fails = {SCRIPT: script("beam")}
    s, calls = self.go(fails, costs=[5, 13], PLE_REVIEW2="1", PLE_REVIEWER="1")
    self.assertEqual(len(calls), 3)  # work, review, one repair
    self.assertIn("budget: $13.00 spent, over the soft limit of $12.00; a repair turn is left"
                  " out", s.logs)
    for what in ("the second review", "the reviewer"):
      self.assertTrue(any(what in x for x in self.logs(s, "budget")), what)
    s, calls = self.go(fails, costs=[5, 13], PLE_TASK_BUDGET_USD="20.5")
    self.assertEqual((len(calls), self.logs(s, "budget")), (5, []))
    self.assertRaises(ValueError, self.go, PLE_TASK_BUDGET_USD="much")
    # one reread turn and the return of a broken file still run
    s, calls = self.go({SCRIPT: script("ok"), DATA: b"{"}, events=[1, 1], costs=[13])
    self.assertEqual(sum("was compacted while" in c[1] for c in calls), 1)
    self.assertIn("/app/out/data.json", calls[-1][1])
    self.assertEqual(len(calls), 5)
    # possible exemptions are no failure
    _, calls = self.go({SCRIPT: script("ok", more="tol = 1\n")}, costs=[13], PLE_REVIEW="0")
    self.assertEqual(len(calls), 1)

  def test_a_missing_script_is_asked_for_and_never_blocks(self):
    s, calls = self.go()
    self.assertEqual(len(calls), 2)
    self.assertIn("could not use your check script: /tmp/ple/checks.py is missing", calls[1][1])
    self.assertIn("files: 2 of 2 open", s.logs)
    _, calls = self.go(PLE_REVIEW="0")
    self.assertEqual(len(calls), 2)
    self.assertIn("is missing or empty", calls[1][1])
    for bad in (b"import nothing_here_at_all", b"print('CHECKS: 0 run, 0 failed')"):
      _, calls = self.go({SCRIPT: bad})
      self.assertEqual(len(calls), 2)
      self.assertIn("could not use your check script", calls[1][1])

  def test_the_scan(self):
    text = b"""\
for a, b in pairs:  # the tolerance is in the brief
  if a.net == b.net: continue
  if same_net(a, b): pass
  if abs(a - b) < 0.5: ok()
  if gap < need - 0.01: bad()
try:
  go()
except ValueError:
  pass
TOL = 1e-6
ignored = []
print('FAIL | the welds shall be continuous and skip nothing here')
total = 3
"""
    found = checks.scan(text)
    self.assertEqual([int(re.match(r"line (\d+)", x)[1]) for x in found],
                     [2, 3, 4, 5, 8, 10, 11])
    self.assertEqual(checks.scan(script("ok")), [])

  def test_exemptions_are_quoted_back_once(self):
    s, calls = self.go({SCRIPT: script("ok", more="tol = 1\n")})
    self.assertEqual(len(calls), 2)
    self.assertIn("(a tolerance): tol = 1", calls[1][1])
    self.assertIn("sentence of the brief that allows it", calls[1][1])
    _, calls = self.go({SCRIPT: script("ok", more="tol = 1\n")}, PLE_REVIEW="0")
    self.assertEqual(len(calls), 2)
    _, calls = self.go({SCRIPT: script("beam", more="tol = 1\n")})
    self.assertEqual(sum("tol = 1" in c[1] for c in calls), 1)

  def test_a_compaction_turn_is_judged_too(self):
    s, calls = self.go({SCRIPT: script("ok")}, {MEMO: b"lost"}, events=[1])
    self.assertIn("was compacted while", calls[1][1])
    self.assertEqual(s.files[MEMO], b"# Memo\nok\n")

  def test_a_script_of_an_earlier_attempt_is_not_used(self):
    s = Box(TASK, files={SCRIPT: script("ok")})
    self.go(session=s)
    self.assertIn("missing", self.logs(s)[0])

  def test_second_review(self):
    work = {SCRIPT: script("beam")}
    count = lambda calls: sum("Before this job is closed" in c[1] for c in calls)
    self.assertEqual(count(self.go(work)[1]), 1)
    self.assertEqual(count(self.go(work, PLE_REVIEW2="1")[1]), 2)
    self.assertEqual(count(self.go({SCRIPT: script("ok")}, PLE_REVIEW2="1")[1]), 1)


class Reviewer(Base):
  WORK = {SCRIPT: script("ok"), flow.RECORD_FILE: b"my secret reasoning"}

  def test_off_by_default(self):
    s, calls = self.go(self.WORK)
    self.assertEqual({c[0] for c in calls}, {"main"})
    self.assertEqual(self.logs(s, "reviewer"), [])
    self.assertEqual(self.switched, [])

  def test_findings_go_to_the_worker(self):
    seen = {}

    def review(s):
      seen.update(s.files)
      return {flow.REVIEWER_DIR + "/findings.md": b"1. Requirement: name the beam."}
    s, calls = self.go(self.WORK, {}, review, {MEMO: b"ok beam"}, PLE_REVIEWER="1")
    self.assertEqual([c[0] for c in calls], ["main", "main", "reviewer", "main"])
    prompt = calls[2][1]
    self.assertIn(TASK, prompt)
    self.assertIn(MEMO, prompt)
    for worker in ("record.csv", "checks.py", "secret", stages.COMMON, "summary 1"):
      self.assertNotIn(worker, prompt)
    self.assertEqual([p for p in seen if p.startswith("/tmp/ple/")], [])
    self.assertEqual(s.files[flow.RECORD_FILE], b"my secret reasoning")
    self.assertEqual(self.switched, [True, False])
    self.assertIn("name the beam", calls[3][1])
    self.assertIn(b"name the beam", s.files[flow.FINDINGS_FILE])
    self.assertEqual((s.files[MEMO], s.final_message), (b"ok beam", "summary 4"))

  def test_a_worse_answer_to_the_findings_is_undone(self):
    s, _ = self.go(self.WORK, {}, {}, {MEMO: b"gone"}, ends=["", "", "A finding."],
                   PLE_REVIEWER="1")
    self.assertEqual(s.files[MEMO], b"# Memo\nok\n")

  def test_an_edit_by_the_reviewer_is_undone(self):
    s, calls = self.go(self.WORK, {}, {MEMO: b"mine", DATA: None}, ends=["", "", "NO FINDINGS"],
                       PLE_REVIEWER="1")
    self.assertEqual(len(calls), 3)
    self.assertEqual((s.files[MEMO], s.files[DATA]), (b"# Memo\nok\n", b"{}"))
    self.assertIn("reviewer: it changed a deliverable; put it back", s.logs)
    self.assertIn("reviewer: no findings", s.logs)

  def test_a_file_the_reviewer_adds_is_removed(self):
    task = "Save the files that make up your answer under `output/` in this workspace."
    s, _ = self.go({"/app/output/a.md": b"a", SCRIPT: script("ok")}, {},
                   {"/app/output/b.md": b"b"}, session=Box(task), PLE_REVIEWER="1")
    self.assertIn("/app/output/a.md", s.files)
    self.assertNotIn("/app/output/b.md", s.files)

  def test_not_without_time(self):
    s, calls = self.go(self.WORK, lambda s: setattr(s, "left", 1500), PLE_REVIEWER="1")
    self.assertEqual(len(calls), 2)
    self.assertTrue(any("not started" in x for x in self.logs(s, "reviewer")))

  def test_the_relay_refuses_writes(self):
    relay = gate.GateRelay(Session(TASK), gate.Gate(Session(TASK)))
    ask = lambda route, **body: relay.refused(route, json.dumps(body).encode())
    relay.write_only_in = "/tmp/ple-review"
    self.assertIsNone(ask("write_file", path="/tmp/ple-review/a.py"))
    for path in ("/app/out/memo.md", "/tmp/ple-review/../x", "out/memo.md"):
      self.assertIn(b"only in", ask("write_file", path=path))
    call = lambda name, **args: ask("mcp/app/", id=1, method="tools/call", params={
        "name": name, "arguments": args})
    self.assertIsNone(call("get_page", id=1))
    for name, args in (("update_page", {}), ("mail", {"action": "send"}),
                       ("mail", {"request": {"action": "delete"}})):
      self.assertTrue(json.loads(call(name, **args))["result"]["isError"])


class Files(Base):

  def test_a_file_only_in_a_temporary_folder(self):
    s, calls = self.go({DATA: None, "/tmp/ple/data.json": b"{}", SCRIPT: script("ok")},
                       {}, {DATA: b"{}"})
    self.assertEqual(len(calls), 3)
    for call in calls[1:]:
      self.assertIn("MISSING /app/out/data.json: this file exists only in a temporary folder,"
                    " at /tmp/ple/data.json", call[1])
      self.assertEqual(call[1].count("MISSING"), 1)
    self.assertIn("files: 2 of 2 open", s.logs)

  def test_a_file_given_by_name(self):
    f = flow.Flow(Session("x"), gate.Gate(Session("x")), None, None, None)
    f.deliverables = ["/tmp/ple/a.docx", "/app/a.docx", "/tmp/work/b.docx"]
    text = f.drop_temporary()
    self.assertEqual(f.deliverables, ["/app/a.docx", "/tmp/work/b.docx"])
    self.assertEqual(len(text), 1)
    self.assertIn("/tmp/work/b.docx", text[0])
    self.assertIn("/app/b.docx", text[0])
    f.session.workdir = "/tmp/job"
    self.assertFalse(f.temporary("/tmp/job/a.docx"))
    self.assertTrue(f.temporary("/tmp/ple/a.docx"))

  def test_limits(self):
    _, calls = self.go({DATA: b"{", SCRIPT: script("ok")}, PLE_MAX_FILE_RETURNS="1")
    self.assertEqual(len(calls), 3)


class ShellReads(unittest.TestCase):
  PATHS = ["/app/in/a.md", "/app/in/b c.txt", "/app/in/d.pdf", "/app/in/e.zip"]

  def test_commands(self):
    a, full, part = "/app/in/a.md", shellreads.FULL, shellreads.PART
    for command, want in (
        ("cat in/a.md", {a: full}), ("cat /app/in/a.md | head -5", {a: part}),
        ("cd in && head -n 20 a.md", {a: part}), ("sed -n '1,50p' in/a.md", {a: part}),
        ("grep -n load in/a.md", {a: part}), ("cat 'in/b c.txt'", {self.PATHS[1]: full}),
        ("cat in/a.md > /tmp/copy", {}), ("ls -l in/a.md", {}), ("cp in/a.md /tmp", {}),
        ("cat /elsewhere/a.md", {}), ("cat 'in/a.md", {}),
        ("pdftotext in/d.pdf - ", {self.PATHS[2]: full}),
        ("unzip -p in/e.zip x.txt", {self.PATHS[3]: part})):
      self.assertEqual(shellreads.parse(command, "/app", self.PATHS), want, command)
    self.assertIn(a, shellreads.parse(
        "python3 -c \"print(open('/app/in/a.md').read())\"", "/app", self.PATHS))

  def test_files_that_documents_refer_to(self):
    s = Session("Do it.")
    reads = sources.Reads(s, gate.Gate(s), "/tmp/ple")
    reads.sources = {f"/app/in/{n}": 9 for n in (
        "a.md", "Load Table.xlsx", "x.md", "Site_Specification.md")}
    reads.sources.update({f"/app/more/f{n}.md": 9 for n in range(40)})
    reads.mention("in/a.md", "See a.md and LOAD TABLE.xlsx, not max.md.")
    self.assertEqual(reads.referred, {"/app/in/Load Table.xlsx"})
    reads.mention("in/a.md", " ".join(f"f{n}.md" for n in range(40)))  # a listing
    self.assertEqual(len(reads.referred), 1)
    self.assertEqual([reads.rank(f"/app/in/{n}") for n in (
        "Load Table.xlsx", "Site_Specification.md", "x.md")], [1, 2, 3])
    asyncio.run(reads.shell("ls in; cat in/a.md", False, "x.md"))
    self.assertEqual(len(reads.referred), 1)
    asyncio.run(reads.shell("cat in/a.md", False, "as in x.md."))
    self.assertIn("/app/in/x.md", reads.referred)

  def test_recorded_and_ordered(self):
    async def play():
      s = Session("Read limits.md in in/. Save /app/out/m.md.", files={
          f"/app/in/{n}": b"x" * size for n, size in (
              ("big.md", 9000), ("limits.md", 10), ("Design_Specification.md", 20),
              ("all.md", 500), ("some.md", 8000))})

      async def listed(command, timeout_sec=120):
        match = re.search(r"-printf .* > (\S+)$", command)
        if match:
          s.files[match[1]] = "".join(f"{len(d)}\t{p}\n" for p, d in s.files.items()
                                      if p.startswith("/app/in/")).encode()
        return {"exit_code": 0, "output": ""}
      s.exec = listed
      reads = sources.Reads(s, gate.Gate(s), "/tmp/ple")
      await reads.start([])
      seen = reads.routes()["tools/seen"]
      await seen({"path": "", "shell": "cat in/all.md; head in/some.md", "cut": False})
      reads.paused = True
      await seen({"path": "", "shell": "cat in/big.md", "cut": False})
      return await reads.unread()
    gaps = asyncio.run(play())["gaps"]
    self.assertEqual([p.split("/")[-1] for p, _ in gaps],
                     ["limits.md", "Design_Specification.md", "big.md", "some.md"])
    self.assertIn("shell", gaps[3][1])


class Lint(unittest.TestCase):

  def test_two_numbers_in_a_cell(self):
    rows = b"flow,when\n12,2024-01-02\n\"1,200\",2024-01-03\n14 / 16,2024-01-04\n3.5 kPa,x\n"
    self.assertEqual(lint.lint({"/o/a.csv": rows}), [
        "a.csv: row 4, column flow holds more than one number: '14 / 16'"])
    book, out = openpyxl.Workbook(), io.BytesIO()
    for value in ("load", 1, 2, 3, "4; 5"):
      book.active.append([value])
    book.save(out)
    self.assertEqual(len(lint.lint({"/o/a.xlsx": out.getvalue()})), 1)
    self.assertEqual(lint.lint({"/o/b.csv": b"size,n\n2 x 4,1\n3/4 in,2\n1/2 in,3\n7-9,4\n"}), [])

  def test_a_source_without_a_row(self):
    register = b"requirement,source,clause\nKeep dry,Spec_A100.md,3.2.1\n"
    names = ["/app/in/Design_Basis.docx", "/app/in/Spec_A100.md", "/app/in/Never_Used.md"]
    memo = b"By section 4.5.2 and clause 3.2.1 of Spec_A100.md."
    code = ["open('/app/in/Design_Basis.docx')"]
    found = lint.lint({"/o/register.csv": register, "/o/m.md": memo}, code, names)
    self.assertEqual(len(found), 2)
    self.assertIn("Design_Basis.docx is used", found[0])
    self.assertIn("'section 4.5.2' is cited", found[1])
    self.assertEqual(lint.lint({"/o/m.md": memo}, code, names), [])  # no register

  def test_row_numbers(self):
    found = lint.lint({"/o/m.md": b"Loads_List.xlsx, row 14 gives 5 kW.\nSee row 3 below.\n"},
                      (), ["/app/in/Loads_List.xlsx"])
    self.assertEqual(len(found), 1)
    self.assertIn("cite the label", found[0])

  def test_left_over_text(self):
    path = os.path.join(os.path.dirname(__file__), "_lint.docx")
    try:
      _fixtures.make_docx(path, ["Fine.", "[Insert project name]"])
      with open(path, "rb") as f:
        with_word = f.read()
    finally:
      if os.path.exists(path):
        os.remove(path)
    self.assertEqual(len(lint.lint({"/o/a.docx": with_word})), 1)
    for bad in ("Date: TBD", "Lorem ipsum dolor", "Specifier's note: choose one",
                "{{client}}", "Retain this paragraph if used"):
      self.assertEqual(len(lint.lint({"/o/m.md": bad.encode()})), 1, bad)
    for fine in ("Insert the bolt in the sleeve [3].", "[Table 4] applies",
                 "Remove this valve.", "a[0] = b"):
      self.assertEqual(lint.lint({"/o/m.md": fine.encode()}), [], fine)
    many = "\n".join(f"TBD {n}" for n in range(99)).encode()
    self.assertEqual(len(lint.lint({"/o/m.md": many})), lint.MAX_EACH + 1)
    self.assertEqual(lint.lint({"/o/a.xlsx": b"broken"}), [])


class LintInReview(Base):

  def test_the_review_gets_the_findings(self):
    s, calls = self.go({MEMO: b"ok\nDate: TBD\n", SCRIPT: script("ok")})
    self.assertIn("Possible defects", calls[1][1])
    self.assertIn("Verify each one", calls[1][1])
    self.assertIn("'Date: TBD'", calls[1][1])


def tool(name, required=(), **props):
  return {"name": name, "description": "", "inputSchema": {
      "type": "object", "required": list(required),
      "properties": {**{r: {"type": "string"} for r in required}, **props}}}


class Store(Box):
  """A session with one app that holds two pages, one of them with comments."""

  TOOLS = [tool("list_pages", limit={"type": "integer", "maximum": 50}),
           tool("get_page", ["page_id"]), tool("list_comments", ["page_id"]),
           tool("delete_page", ["page_id"]), tool("create_page", ["title"])]

  def __init__(self, tools=None):
    super().__init__(TASK, servers=[{"name": "wiki", "url": "http://127.0.0.1:9/mcp"}])
    self.tools, self.asked = self.TOOLS if tools is None else tools, []

  async def http(self, url, method, headers, body=b"", **_):
    ask = json.loads(body)
    result = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {}}
    if ask["method"] == "tools/list":
      result = {"tools": self.tools}
    if ask["method"] == "tools/call":
      name, args = ask["params"]["name"], ask["params"]["arguments"]
      self.asked.append(name)
      data = {"list_pages": [{"id": 7, "title": "Basis"}, {"id": 8, "title": "Log"}],
              "get_page": {"id": args.get("page_id"), "title": "Basis", "content": "text"},
              "list_comments": [{"id": 1}, {"id": 2}] if str(args.get("page_id")) == "7"
                               else []}[name]
      result = {"content": [{"type": "text", "text": json.dumps(data)}]}
    return {"status": 200, "headers": {"Content-Type": "application/json"}, "truncated": False,
            "body": json.dumps({"jsonrpc": "2.0", "id": ask.get("id"), "result": result}
                               ).encode()}


class Office(Base):

  def test_the_survey_is_in_the_first_prompt(self):
    s, calls = self.go({SCRIPT: script("ok")}, session=Store())
    for text in ("- wiki (5 tools)", "page: 2 (from list_pages)", "Basis", "[2 comments]"):
      self.assertIn(text, calls[0][1])
    self.assertEqual(set(s.asked), {"list_pages", "list_comments"})  # read-only calls
    self.assertTrue(any(x.startswith("apps: 1 of 1 app(s)") for x in s.logs))
    self.assertIn(b"Basis", s.files["/tmp/ple/apps.txt"])

  def test_a_revision_with_apps_counts_checks(self):
    # the survey text once shared a name with the count of held checks: int + str
    # the first turn after the work changes a file, so the counts are compared
    s, _ = self.go({MEMO: b"ok", SCRIPT: script("ok", "beam")}, {MEMO: b"ok beam"},
                   session=Store())
    self.assertTrue(any(x.startswith("apps: 1 of 1 app(s)") for x in s.logs))
    self.assertIn("checks: after review, 2 run, 0 failed; kept", s.logs)

  def test_nothing_to_list(self):
    for store in (Store([tool("do_it")]), Box(TASK, servers=[{"name": "store"}])):
      s, calls = self.go({SCRIPT: script("ok")}, session=store)
      self.assertIn("apps: survey unavailable", s.logs)
      self.assertNotIn("What the task's apps hold", calls[0][1])
    s, _ = self.go()
    self.assertEqual(self.logs(s, "apps"), [])

  def test_counts_with_each_record_read(self):
    s = Store()
    office = apps.Apps(s)

    async def ask(name, noted=True, raw=False, **args):
      relay = taskbridge.Relay(s)
      relay.paged = True
      relay.note = office.note if noted else None
      reply = await relay._mcp("POST", "wiki/", "", {taskbridge.RAW_HEADER: "1"} if raw else {},  # pylint: disable=protected-access
                               json.dumps({"id": 5, "method": "tools/call", "params": {
                                   "name": name, "arguments": args}}).encode())
      return [b["text"] for b in json.loads(reply[2])["result"]["content"]]

    async def play():
      await office.survey()
      return (await ask("get_page", page_id="7"), await ask("get_page", raw=True, page_id="7"),
              await ask("get_page", page_id="8"), await ask("list_pages"),
              await ask("get_page", noted=False, page_id="7"))
    read, raw, none, listing, plain = asyncio.run(play())
    line = "[Attached to this record: 2 comments. Read them with list_comments.]"
    self.assertEqual(read[-1], line)
    self.assertEqual(raw[0], line)
    self.assertEqual(none[-1], "[Attached to this record: 0 comments.]")
    self.assertEqual((len(listing), len(plain)), (1, 1))

  def test_the_note_never_breaks_a_call(self):
    s = Store()
    relay = taskbridge.Relay(s)

    async def broken(*_):
      raise ValueError("x")
    relay.note = broken
    reply = asyncio.run(relay._mcp("POST", "wiki/", "", {}, json.dumps({  # pylint: disable=protected-access
        "id": 5, "method": "tools/call",
        "params": {"name": "list_pages", "arguments": {}}}).encode()))
    self.assertIn(b"Basis", reply[2])


class Prompts(Base):

  def test_rules(self):
    _, calls = self.go()
    self.assertNotIn("Add no margin the brief does not ask for", calls[0][1])
    for text in ("scored on least cost, add no\n  margin beyond the brief's",
                 "before you optimise anything", "opens with the verdict",
                 "met, not met or not on file", "touch a hard requirement"):
      self.assertIn(text, calls[0][1])

  def test_the_installed_tools_are_in_the_first_prompt(self):
    async def told(session, cad=True):
      return f"Installed: ezdxf 1.3, cad {cad}"
    with mock.patch("installed.describe", told):
      _, calls = self.go()
    self.assertIn("Installed: ezdxf 1.3, cad False", calls[0][1])
    self.assertNotIn("Installed:", calls[1][1])


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class Engine(unittest.TestCase):

  def solve(self, costs, **env):
    e = engine
    runs = [([e.init(sid=sid), {**e.result(text), "session_id": sid, "total_cost_usd": cost}], 0)
            for sid, text, cost in costs]
    return e.SolveTest.solve(self, runs, **env)

  def test_cost_per_turn(self):
    sid = engine.SID
    _, _, s = self.solve([(sid, "A", 1.0), (sid, "B", 1.5)], PLE_FLOW="plain3")
    self.assertIn("cost: turn 1 (main), run 0, $1.00; task so far $1.00", s.logs)
    self.assertIn("cost: turn 2 (main), run 1, $0.50; task so far $1.50", s.logs)
    _, _, s = self.solve([(sid, "A", 1.0), (sid, "B", 1.5)], PLE_FLOW="plain2")
    self.assertFalse([x for x in s.logs if x.startswith("cost:")])

  def test_the_reported_cost_reaches_the_budget(self):
    sid = engine.SID
    _, calls, s = self.solve([(sid, "A", 7.0), (sid, "B", 13.5)],
                             session=Box(TASK, files={MEMO: b"ok", DATA: b"{}"}),
                             PLE_FLOW="plain3", PLE_REVIEWER="1")
    self.assertEqual(len(calls), 2)
    self.assertIn("budget: $13.50 spent, over the soft limit of $12.00; the reviewer is left"
                  " out", s.logs)

  def test_the_reviewer_is_a_new_conversation(self):
    sid, other = engine.SID, "0" * 8 + engine.SID[8:]
    answer, calls, s = self.solve([
        (sid, "A", 1.0), (sid, "B", 1.5), (other, "1. A finding.", 0.4), (sid, "C", 2.0)],
                                  session=Box(TASK, files={MEMO: b"ok", DATA: b"{}"}),
                                  PLE_FLOW="plain3", PLE_REVIEWER="1")
    self.assertEqual((answer, len(calls)), ("C", 4))
    self.assertNotIn("--resume", calls[2].argv)
    self.assertNotIn("record.csv", calls[2].stdin.decode())
    self.assertEqual(calls[3].argv[-2:], ["--resume", sid])
    self.assertIn("1. A finding.", calls[3].stdin.decode())
    self.assertIn("cost: turn 3 (reviewer), run 2, $0.40; task so far $1.90", s.logs)


if __name__ == "__main__":
  unittest.main()
