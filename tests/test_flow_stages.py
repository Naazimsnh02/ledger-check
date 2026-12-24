"""The stages in flow.py, with a fake session and a scripted agent."""
import asyncio
import base64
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
    self.logs, self.commands = [], []

  def time_left(self):
    return self.left

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    self.commands.append(command)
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


def run(session, script, tokens=0, **env):
  calls = []

  async def turn(prompt, thread="main", budget_sec=None):
    calls.append((thread, prompt, budget_sec))
    script(session, len(calls), thread)

  keys = ("PLE_STAGES", "PLE_DRAFT_SAVE_DIR", "PLE_DRAFT_LOAD_DIR")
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

  def test_draft_then_closing_in_a_fresh_thread(self):
    s = Session(TASK)
    calls = run(s, good)
    self.assertEqual([c[0] for c in calls], ["main", flow.CLOSING_THREAD])
    self.assertIn(TASK, calls[0][1])
    self.assertIn(TASK, calls[1][1])
    self.assertIn("summary 1", calls[1][1])
    self.assertIn("/app/out/memo.md", calls[1][1])
    self.assertEqual(s.final_message, "summary 2")

  def test_missing_file_is_sent_back_at_most_twice(self):
    def script(session, n, thread):
      session.files["/app/out/memo.md"] = b"x"
      session.final_message = "s"
    calls = run(Session(TASK), script)
    self.assertEqual([c[0] for c in calls],
                     ["main"] * 3 + [flow.CLOSING_THREAD] * 2)
    self.assertIn("/app/out/data.json", calls[1][1])
    self.assertNotIn("memo.md:", calls[1][1])

  def test_broken_json_is_sent_back(self):
    def script(session, n, thread):
      good(session, n, thread)
      if n == 1:
        session.files["/app/out/data.json"] = b"{"
    self.assertEqual([c[0] for c in run(Session(TASK), script)],
                     ["main", "main", flow.CLOSING_THREAD])

  def test_no_closing_without_time_or_tokens(self):
    self.assertEqual(len(run(Session(TASK, left=1000), good)), 1)
    self.assertEqual(len(run(Session(TASK), good, tokens=61_000_000)), 1)

  def test_draft_only(self):
    self.assertEqual(len(run(Session(TASK), good, PLE_STAGES="draft")), 1)
    with self.assertRaises(ValueError):
      run(Session(TASK), good, PLE_STAGES="drfat")

  def test_failed_closing_keeps_the_draft_summary(self):
    def script(session, n, thread):
      if thread != "main":
        session.final_message = "half"
        raise RuntimeError("model down")
      good(session, n, thread)
    s = Session(TASK)
    run(s, script)
    self.assertEqual(s.final_message, "summary 1")

  def test_apps_rule_only_with_apps(self):
    one = run(Session(TASK), good)[1][1]
    two = run(Session(TASK, servers=[{"name": "mail"}]), good)[1][1]
    self.assertNotIn("same thing twice", one)
    self.assertIn("same thing twice", two)

  def test_fallback_message(self):
    s = Session(TASK)
    run(s, lambda *_: None, PLE_STAGES="draft")
    self.assertIn("/app/out/memo.md", s.final_message)

  def test_save_and_replay(self):
    with tempfile.TemporaryDirectory() as tmp:
      run(Session(TASK), good, PLE_STAGES="draft", PLE_DRAFT_SAVE_DIR=tmp)
      saved = list(pathlib.Path(tmp).glob("*/draft.tar"))
      self.assertEqual(len(saved), 1)
      s = Session(TASK, files={"/app/out/memo.md": b"x", "/app/out/data.json": b"{}"})
      calls = run(s, good, PLE_DRAFT_LOAD_DIR=tmp)
      self.assertEqual([c[0] for c in calls], [flow.CLOSING_THREAD])
      self.assertIn("summary 1", calls[0][1])


class Rules(unittest.TestCase):

  def test_paths(self):
    self.assertEqual(flow.deliverable_paths(TASK, "/app"),
                     ["/app/out/memo.md", "/app/out/data.json"])
    self.assertEqual(
        flow.deliverable_paths("Use /app/in/loads.csv to size the beam.", "/app"), [])


if __name__ == "__main__":
  unittest.main()
