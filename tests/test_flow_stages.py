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

  def time_left(self):
    return self.left

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    self.commands.append(command)
    if command.startswith("find ") and "/.start" in command:
      hit = [p for p in self.files if p.startswith("/app/output/")
             or p.endswith("Memo_Of_Record.docx")]
      return {"exit_code": 0, "output": "\n".join(hit)}
    m = re.search(r"tar -P -chf (\S+/kept/\S+) (.*)", command)
    if m:
      self.kept[m[1]] = {p: self.files[p] for p in m[2].split() if p in self.files}
    m = re.search(r"tar -P -xf (\S+/kept/\S+)", command)
    if m:
      self.files.update(self.kept[m[1]])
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

  keys = ("PLE_DRAFT_SAVE_DIR", "PLE_DRAFT_LOAD_DIR", "PLE_FLOW")
  clean = {k: v for k, v in os.environ.items() if k not in keys}
  with mock.patch.dict(os.environ, {**clean, **env}, clear=True):
    f = flow.Flow(session, gate.Gate(session), turn, lambda: tokens)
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
    # with apps it may be only in the app's store: said plainly, not sent back
    s = Session(task, servers=[{"name": "store"}])
    self.assertEqual(len(run(s, noop)), 1)
    self.assertIn("files: NOT CHECKED", s.logs)
    s = Session(task, servers=[{"name": "store"}])
    calls = run(s, lambda s, n, t: s.files.update({"/app/Memo_Of_Record.docx": b"bad"}))
    self.assertIn("/app/Memo_Of_Record.docx", calls[1][1])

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


if __name__ == "__main__":
  unittest.main()
