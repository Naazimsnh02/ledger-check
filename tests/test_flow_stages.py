"""The stages in flow.py, with a fake session and a scripted agent."""
import json
import asyncio
import base64
import re
import os
import pathlib
import tarfile
import io
import tempfile
import unittest
from unittest import mock

import flow
import gate


class Session:
  def __init__(self, instruction, files=None, left=20000, servers=()):
    self.instruction, self.workdir = instruction, "/app"
    self.files, self.left = dict(files or {}), left
    self.mcp_servers, self.final_message = list(servers), ""
    self.logs, self.commands, self.kept = [], [], {}
    self.slow, self.exhausted = False, ""  # searches time out; the quota is used up

  def time_left(self):
    return self.left

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    self.commands.append(command)
    if " timeout -k 2 " in command and "/.start" in command:
      whole = "find / " in command
      hit = [p for p in self.files if p.startswith("/app/output/")
             or p.endswith("Memo_Of_Record.docx")
             and whole == (not p.startswith(("/app/", "/tmp/")))]
      return {"exit_code": 124 if self.slow else 0, "output": "\n".join(hit)}
    m = re.search(r"tar -P -chf (\S+/kept/\S+) (.*)", command)
    if m:
      self.kept[m[1]] = {p: self.files[p] for p in m[2].split() if p in self.files}
    m = re.search(r"tar -P -xf (\S+/kept/\S+) ?(.*)", command)
    if m:
      self.files.update({p: d for p, d in self.kept[m[1]].items()
                         if not m[2] or p in m[2].split()})
    if command.startswith("rm -f "):
      self.files.pop(command.split()[2], None)
    if command.startswith("find -L"):
      return {"exit_code": 0, "output": "\n".join(
          f"{len(d)}\t{p}" for p, d in self.files.items() if p.startswith("/app/in/"))}
    if "tar --null" in command:
      out = io.BytesIO()
      with tarfile.open(fileobj=out, mode="w") as t:
        for name, data in self.files.items():
          info = tarfile.TarInfo(name)
          info.size = len(data)
          t.addfile(info, io.BytesIO(data))
      self.files["/tmp/ple-draft.tar"] = out.getvalue()
    return {"exit_code": 0, "output": ""}

  async def read_result(self, path):
    if path not in self.files:
      return {"ok": False, "error": "no such file"}
    data = self.files[path]
    return {"ok": True, "content_b64": base64.b64encode(data).decode(),
            "size": len(data), "truncated": False}

  async def write_file(self, path, data, append=False):
    self.files[path] = data
    return len(data)


TASK = "Check the slab. Write your memo to /app/out/memo.md and the data to /app/out/data.json."


MEMO = {"route": "memo", "questions": ["q"], "files": [
    {"path": "/app/out/memo.md"}, {"path": "/app/out/data.json"}]}
DECIDED = (b"question,governing_record,facts,conflicts,missing,conclusion,result,who_acts\n"
           b"q,log,1,,,yes,SETTLED,\n")


def run(session, script, tokens=0, contract=MEMO, **env):
  """Runs the flow; `script` sees the turns after the contract."""
  calls = []

  async def turn(prompt, thread="main", budget_sec=None):
    if "Step 1 only" in prompt:
      session.contract_prompt = prompt
      session.files["/tmp/ple/contract.json"] = json.dumps(contract).encode()
      if contract["route"] == "memo":
        session.files["/tmp/ple/decisions.csv"] = DECIDED
        session.files["/tmp/ple/compare.csv"] = b"quantity,agree\n" + b"date,yes\n" * 5
      return
    if "contract.json does not match" in prompt:
      return
    calls.append((thread, prompt, budget_sec))
    script(session, len(calls), thread)

  keys = ("PLE_DRAFT_SAVE_DIR", "PLE_DRAFT_LOAD_DIR", "PLE_FLOW", "PLE_REVIEW")
  clean = {k: v for k, v in os.environ.items() if k not in keys}
  with mock.patch.dict(os.environ, {**clean, "PLE_FLOW": "v2", **env}, clear=True):
    f = flow.Flow(session, gate.Gate(session), turn, lambda: tokens,
                  lambda: session.exhausted)
    asyncio.run(f.run())
  return calls


def good(session, n, thread):
  session.files["/app/out/memo.md"] = b"# Memo\nok\n"
  session.files["/app/out/data.json"] = b"{}"
  session.final_message = f"summary {n}"


class Stages(unittest.TestCase):

  def test_one_turn_when_the_files_open(self):
    s = Session(TASK)
    calls = run(s, good)
    self.assertEqual([c[0] for c in calls], ["main"])
    self.assertIn(TASK, s.contract_prompt)
    self.assertIn("decisions.csv", calls[0][1])
    self.assertEqual(s.final_message, "summary 1")
    self.assertIn("files: 2 of 2 open", s.logs)

  def test_time_is_kept_for_repairs(self):
    self.assertEqual(run(Session(TASK, left=20000), good)[0][2], 12000)
    self.assertEqual(run(Session(TASK, left=1000), good)[0][2], 400)

  def test_missing_file_is_sent_back_at_most_twice(self):
    def script(session, n, thread):
      session.files["/app/out/memo.md"] = b"x"
      session.final_message = "s"
    calls = run(Session(TASK), script)
    self.assertEqual([c[0] for c in calls], ["main"] * 3)
    self.assertIn("/app/out/data.json", calls[1][1])
    self.assertNotIn("memo.md:", calls[1][1])
    self.assertEqual(len(run(Session(TASK, left=500), script)), 1)
    self.assertEqual(len(run(Session(TASK), script, tokens=61_000_000)), 1)

  def test_broken_json_is_sent_back(self):
    def script(session, n, thread):
      good(session, n, thread)
      if n == 1:
        session.files["/app/out/data.json"] = b"{"
    self.assertEqual(len(run(Session(TASK), script)), 2)

  def test_a_failing_checker_is_retried_and_never_reported_as_open(self):
    for failures, line in ((1, "files: 2 of 2 open"), (2, "files: NOT CHECKED")):
      s, left = Session(TASK), [failures]
      real = gate.Gate.check

      async def check(self):
        if left[0]:
          left[0] -= 1
          raise ValueError("broken")
        return await real(self)

      with mock.patch.object(gate.Gate, "check", check):
        run(s, good)
      self.assertIn(line, s.logs)
      self.assertEqual("files: 2 of 2 open" in s.logs, failures == 1)

  def test_answer_folder(self):
    task = "Write the memo. Save the files that make up your answer under `output/` in this workspace."
    calls = run(Session(task), lambda s, n, t: setattr(s, "final_message", "x"))
    self.assertEqual(len(calls), 3)
    self.assertIn("/app/output/: the answer folder holds no file", calls[1][1])
    s = Session(task)
    run(s, lambda s, n, t: s.files.update({"/app/output/a.json": b"{"}))
    self.assertIn("files: 0 of 1 open", s.logs)

  def test_file_given_by_name_only(self):
    task = "Return your work as a single Word document named Memo_Of_Record.docx, giving each call."
    self.assertEqual(flow.named_files(task), ["Memo_Of_Record.docx"])
    noop = lambda s, n, t: None
    self.assertEqual(len(run(Session(task), noop)), 3)
    # with apps it may be only in the app's store: asked for once, not twice
    for mode in ("v2", "plain", "plain2"):
      s = Session(task, servers=[{"name": "store"}])
      calls = run(s, noop, PLE_FLOW=mode, PLE_REVIEW="0")
      self.assertEqual(len(calls), 2, mode)
      self.assertIn("MISSING Memo_Of_Record.docx", calls[1][1])
      self.assertIn("even if it is also filed in an app", calls[1][1])
      self.assertIn("files: 0 of 1 open", s.logs)
    s = Session(task, servers=[{"name": "store"}])
    calls = run(s, lambda s, n, t: s.files.update({"/app/Memo_Of_Record.docx": b"bad"}))
    self.assertIn("/app/Memo_Of_Record.docx", calls[1][1])

  def test_a_missing_app_file_does_not_hide_a_broken_one(self):
    task = ("Return a document named Memo_Of_Record.docx and a spreadsheet named Data.xlsx.")
    s = Session(task, servers=[{"name": "store"}])
    calls = run(s, lambda s, n, t: s.files.update({"/app/Memo_Of_Record.docx": b"bad"}))
    self.assertIn("MISSING Data.xlsx", calls[1][1])
    self.assertIn("FAIL /app/Memo_Of_Record.docx", calls[1][1])

  def test_the_search_stops_in_time_and_tries_likely_folders_first(self):
    task = "Return your work as a single Word document named Memo_Of_Record.docx, giving each call."
    searches = lambda s: [c for c in s.commands if " timeout -k 2 " in c]
    s = Session(task, files={"/app/Memo_Of_Record.docx": b"x"})
    run(s, lambda *_: None, PLE_FLOW="plain")
    self.assertTrue(searches(s))
    self.assertFalse([c for c in searches(s) if "find / " in c])
    self.assertIn("timeout -k 2 40 find /app /workspace ", searches(s)[0])
    # not in a likely folder: the disk is searched, without the system folders
    s = Session(task, files={"/srv/x/Memo_Of_Record.docx": b"x"})
    calls = run(s, lambda *_: None, PLE_FLOW="plain")
    self.assertIn("timeout -k 2 60 find / -xdev \\( -path /proc -o", searches(s)[1])
    self.assertIn("/srv/x/Memo_Of_Record.docx", calls[1][1])
    # a search that was cut short proves nothing: asked for once, and logged
    s = Session(task)
    s.slow = True
    calls = run(s, lambda *_: None, PLE_FLOW="plain")
    self.assertEqual(len(calls), 2)
    self.assertIn("files: a search was stopped after 60 s", s.logs)
    s = Session("Save the files that make up your answer under `output/`.")
    s.slow = True
    self.assertEqual(len(run(s, lambda *_: None, PLE_FLOW="plain")), 1)
    self.assertIn("files: NOT CHECKED", s.logs)

  def test_relative_file_beside_an_absolute_one_counts(self):
    text = "Save the script at output/run.py. Save the model to /app/output/m.ifc."
    self.assertEqual(flow.deliverable_paths(text, "/app"),
                     ["/app/output/m.ifc", "/app/output/run.py"])
    text = "Save the script at other/run.py. Save the model to /app/output/m.ifc."
    self.assertEqual(flow.deliverable_paths(text, "/app"), ["/app/output/m.ifc"])

  def test_a_script_asked_for_at_a_path(self):
    text = ("One self-contained Python script at output/run.py that builds it."
            " Write the model to /app/output/m.ifc.")
    self.assertEqual(flow.deliverable_paths(text, "/app"),
                     ["/app/output/m.ifc", "/app/output/run.py"])

  def test_names_and_folders_together(self):
    paths = lambda t: flow.deliverable_paths(t, "/app")
    self.assertEqual(paths("Save a document named Memo.docx in output/"),
                     ["/app/output/Memo.docx"])
    self.assertEqual(paths("Save your files under `output/`. Write Memo.docx."),
                     ["/app/output/Memo.docx"])
    self.assertEqual(paths("Write Memo.docx and stop."), ["/app/Memo.docx"])
    self.assertEqual(flow.named_files(
        "Return a document named Memo.docx and a spreadsheet named Data.xlsx."),
        ["Memo.docx", "Data.xlsx"])
    self.assertEqual(flow.named_files(
        "Return a memo based on the file named Data.xlsx."), [])

  def test_a_folder_is_not_reported_as_saved(self):
    s = Session(TASK)
    async def read(path):
      return {"ok": False, "error": "it is a directory"}
    s.read_result = read
    run(s, lambda *_: None)
    self.assertNotIn("Files saved", s.final_message)

  def test_fallback_claims_only_what_exists(self):
    s = Session(TASK)
    run(s, lambda *_: None)
    self.assertNotIn("memo.md", s.final_message)
    s = Session(TASK)
    run(s, lambda s, n, t: s.files.update({"/app/out/memo.md": b"# M\n"}))
    self.assertIn("/app/out/memo.md", s.final_message)
    self.assertNotIn("data.json", s.final_message)

  def test_save_and_restore(self):
    with tempfile.TemporaryDirectory() as tmp:
      run(Session(TASK), good, PLE_DRAFT_SAVE_DIR=tmp)
      self.assertEqual(len(list(pathlib.Path(tmp).glob("*/draft.tar"))), 1)
      s = Session(TASK)
      self.assertEqual(run(s, good, PLE_DRAFT_LOAD_DIR=tmp), [])
      self.assertEqual(s.final_message, "summary 1")


class Plain(unittest.TestCase):
  """PLE_FLOW=plain: the work, then the file check, and nothing else."""

  def test_one_turn_when_the_files_open(self):
    s = Session(TASK, files={"/app/in/spec.md": b"3.2 Copper 1.0 mg/L\n"})
    calls = run(s, good, PLE_FLOW="plain")
    with mock.patch.dict(os.environ, {"PLE_FLOW": "plain"}):
      self.assertEqual(calls, [("main", flow.draft_prompt(TASK), 18000)])
    self.assertFalse(hasattr(s, "contract_prompt"))
    self.assertNotIn("/tmp/ple/clauses.csv", s.files)
    self.assertEqual(s.final_message, "summary 1")

  def test_missing_files_are_sent_back_at_most_twice(self):
    calls = run(Session(TASK), lambda s, n, t: None, PLE_FLOW="plain")
    self.assertEqual([c[0] for c in calls], ["main"] * 3)
    self.assertIn("/app/out/data.json", calls[1][1])
    self.assertNotIn("record", calls[1][1])

  def test_unknown_flow_is_refused(self):
    self.assertRaises(ValueError, run, Session(TASK), good, PLE_FLOW="simple")


class Plain2(unittest.TestCase):
  """PLE_FLOW=plain2: working rules, the work, the finish review, the file check."""

  MEMO, DATA = "/app/out/memo.md", "/app/out/data.json"

  def go(self, review=lambda s: None, session=None, tokens=0, **env):
    s = session or Session(TASK)

    def script(session, n, thread):
      if n == 1:
        return good(session, n, thread)
      session.final_message = f"summary {n}"
      return review(session)
    return s, run(s, script, tokens, PLE_FLOW="plain2", **env)

  def reviews(self, s):
    return [x for x in s.logs if x.startswith("review:")]

  def test_work_then_review_in_the_same_conversation(self):
    s, calls = self.go(lambda s: s.files.update({self.MEMO: b"# Better\n"}))
    self.assertEqual([c[0] for c in calls], ["main", "main"])
    self.assertIn(flow.stages.PLAIN2_RULES, calls[0][1])
    self.assertIn(flow.stages.COMMON, calls[0][1])
    self.assertEqual((calls[0][2], calls[1][2]), (16000, 12000))
    self.assertIn("every doubt, assumption, risk, caveat", calls[1][1])
    self.assertIn("/tmp/ple/review.csv", calls[1][1])
    self.assertIn("about 200 minutes", calls[1][1])
    self.assertEqual(s.files[self.MEMO], b"# Better\n")
    self.assertEqual(s.final_message, "summary 2")
    self.assertEqual(self.reviews(s), [
        "review: started, 2 file(s) kept, 0 problem(s) passed on",
        "review: done, files changed, 0 put back"])
    self.assertIn("files: 2 of 2 open", s.logs)

  def test_the_other_flows_get_no_new_rules(self):
    for mode in ("plain", "v2"):
      s = Session(TASK)
      calls = run(s, good, PLE_FLOW=mode)
      self.assertEqual(len(calls), 1)
      self.assertNotIn(flow.stages.PLAIN2_RULES[:60], calls[0][1])
      self.assertEqual(self.reviews(s), [])

  def test_lost_empty_and_broken_files_are_put_back(self):
    def lose(s):
      del s.files[self.MEMO]
    for damage in (lose, lambda s: s.files.update({self.MEMO: b""})):
      def review(s, damage=damage):
        damage(s)
        s.files[self.DATA] = b'{"a": 1}'
      s, calls = self.go(review)
      self.assertEqual(len(calls), 2)
      self.assertEqual(s.files[self.MEMO], b"# Memo\nok\n")
      self.assertEqual(s.files[self.DATA], b'{"a": 1}')  # the good change stays
      self.assertEqual(s.final_message, "summary 2")
      self.assertIn("review: done, files changed, 1 put back", s.logs)
    s, _ = self.go(lambda s: s.files.update({self.DATA: b"{"}))
    self.assertEqual(s.files[self.DATA], b"{}")
    self.assertTrue(any(self.DATA in x and "putting it back" in x for x in self.reviews(s)))

  def test_all_files_lost_brings_back_their_summary_too(self):
    s, _ = self.go(lambda s: [s.files.pop(p) for p in (self.MEMO, self.DATA)])
    self.assertEqual((s.files[self.DATA], s.final_message), (b"{}", "summary 1"))
    self.assertIn("review: done, files unchanged, 2 put back", s.logs)

  def test_files_are_put_back_when_the_turn_fails(self):
    def review(s):
      del s.files[self.MEMO]
      raise RuntimeError("engine died")
    s, _ = self.go(review)
    self.assertIn(self.MEMO, s.files)
    self.assertIn("review: stopped (RuntimeError: engine died)", s.logs)
    self.assertIn("files: 2 of 2 open", s.logs)

  def test_a_failed_check_is_no_reason_to_put_a_file_back(self):
    def review(s):
      s.files[self.MEMO] = b"# New\n"
      real, left = s.read_result, [1]

      async def read(path):
        if left[0] and path == self.MEMO:
          left[0] = 0
          raise gate.taskbridge.TaskError("busy")
        return await real(path)
      s.read_result = read
    s, _ = self.go(review)
    self.assertEqual(s.files[self.MEMO], b"# New\n")
    self.assertTrue(any("could not be checked" in x for x in self.reviews(s)))

  def test_missing_files_are_passed_on_to_the_review(self):
    def script(s, n, thread):
      s.files[self.MEMO] = b"# Memo\n"
      if n == 2:
        s.files[self.DATA] = b"{}"
    s = Session(TASK)
    calls = run(s, script, PLE_FLOW="plain2")
    self.assertEqual(len(calls), 2)
    self.assertIn(f"MISSING {self.DATA}", calls[1][1])

  def test_the_answer_folder_is_kept_too(self):
    s = Session("Save the files that make up your answer under `output/`.")
    path = "/app/output/a.json"

    def script(s, n, thread):
      if n == 1:
        s.files[path] = b"{}"
      else:
        del s.files[path]
    run(s, script, PLE_FLOW="plain2")
    self.assertEqual(s.files[path], b"{}")

  def test_no_review_without_a_copy(self):
    s = Session(TASK)

    async def keep(self, name, files=None):
      raise RuntimeError("disk full")
    with mock.patch.object(flow.Flow, "keep", keep):
      _, calls = self.go(session=s)
    self.assertEqual(len(calls), 1)
    self.assertIn("review: stopped (RuntimeError: disk full)", s.logs)

  def test_when_the_review_is_left_out(self):
    s, calls = self.go(PLE_REVIEW="0")
    self.assertEqual((len(calls), calls[0][2], self.reviews(s)), (1, 18000, []))
    self.assertIn(flow.stages.PLAIN2_RULES, calls[0][1])
    s, calls = self.go(session=Session(TASK, left=1199))
    self.assertEqual((len(calls), self.reviews(s)),
                     (1, ["review: not started, only 1199 s are left"]))
    self.assertEqual(self.go(session=Session(TASK, left=1200))[1][1][2], 600)
    self.assertEqual(len(self.go(tokens=61_000_000)[1]), 1)
    s = Session(TASK)
    s.exhausted = "limit"
    s, calls = self.go(session=s)
    self.assertEqual((len(calls), self.reviews(s)),
                     (1, ["review: not started, the quota is used up"]))


if __name__ == "__main__":
  unittest.main()
