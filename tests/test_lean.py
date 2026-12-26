"""PLE_FLOW=lean: the sealed list, the program checks, the audit and the repair."""
import asyncio
import io
import json
import os
import pathlib
import tempfile
import unittest
import zipfile
from unittest import mock

import docx
import openpyxl

import flow
import gate
import lean
import readonly
import stages
from tests.test_flow_stages import TASK, good
from tests.test_plain3_checks import Box

os.environ.setdefault("TASK_RELAY_URL", "http://127.0.0.1:9")  # never called
try:
  import serve
  from tests import test_engine_claude as engine
except ImportError:
  serve = engine = None

MEMO, DATA = "/app/out/memo.md", "/app/out/data.json"
LIST_FILE, DEFECT_FILE = (f"{flow.REVIEWER_DIR}/{n}.json" for n in ("requirements", "defects"))
ANSWERS = f"{flow.WORK_DIR}/repair.json"
LIST = {
    "deliverables": [{"path": MEMO, "format": "md", "quote": "Write your memo"}],
    "must_appear": [{"file": MEMO, "place": "summary", "text": "Net load", "source": "brief",
                     "quote": "give the net load"}],
    "deciding_points": [{"point": "Which edition governs?", "source": "/app/in/a.pdf",
                         "at": "p. 2", "quote": "the 2019 edition applies", "precedence": ""}],
    "out_of_scope": [{"what": "The roof", "source": "brief", "at": "", "quote": "not the roof"}]}
DEFECT = {"requirement": "Q1", "file": MEMO, "location": "line 2", "found": "2012 edition",
          "source": "/app/in/a.pdf", "quote": "the 2019 edition applies", "fix": "say 2019"}


def put(path, data):
  return lambda s: s.files.__setitem__(path, data if isinstance(data, bytes)
                                       else json.dumps(data).encode())


class LeanBox(Box):

  async def exec(self, command, timeout_sec=120):
    if command.startswith("rm -rf "):
      self.commands.append(command)
      folder = command.split()[2]
      for path in [p for p in self.files if p.startswith(folder + "/")]:
        del self.files[path]
      return {"exit_code": 0, "output": ""}
    return await super().exec(command, timeout_sec)


class Run(unittest.TestCase):

  def go(self, listed=put(LIST_FILE, LIST), work=None, audit=put(DEFECT_FILE, {"defects": []}),
         repair=None, session=None, tokens=0, spent=0, **env):
    """Runs the flow; each step is a function of the session that plays that turn."""
    s, self.calls, self.switched = session or LeanBox(TASK), [], []
    self.seen = {}  # the container's files when each turn starts

    async def turn(prompt, thread="main", budget_sec=None):
      name = ("list" if "Do not do\nthe job" in prompt else "audit") if thread == "checker" else (
          "work" if prompt.startswith(TASK) else
          "repair" if "were checked against the brief" in prompt else "files")
      self.calls.append((name, thread, prompt, budget_sec))
      self.seen[name] = dict(s.files)
      if name == "work":
        good(s, 1, thread)
      step = {"list": listed, "work": work, "audit": audit, "repair": repair}.get(name)
      if thread == "main":
        s.final_message = f"summary of {name}"
      if step:
        return step(s)
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PLE_")}
    with mock.patch.dict(os.environ, {**clean, "PLE_FLOW": "lean", **env}, clear=True):
      self.flow = flow.Flow(s, gate.Gate(s), turn, lambda: tokens, lambda: s.exhausted, None,
                            None, None, self.switched.append, lambda: spent)
      asyncio.run(self.flow.run())
    self.names = [c[0] for c in self.calls]
    self.log = "\n".join(x for x in s.logs if x.startswith("lean:"))
    return s

  def prompt(self, name):
    return next(c[2] for c in self.calls if c[0] == name)


class Sequence(Run):

  def test_the_whole_flow(self):
    def repair(s):
      s.files[MEMO] = b"# Memo\nNet load 5\n2019 edition\n"
      put(ANSWERS, {"D1": "fixed: edition", "M1": "refused: brief says so"})(s)
    with tempfile.TemporaryDirectory() as saved:
      s = self.go(audit=put(DEFECT_FILE, {"defects": [DEFECT]}), repair=repair,
                  PLE_DRAFT_SAVE_DIR=saved)
      kept = [json.loads(p.read_text("utf-8"))
              for p in pathlib.Path(saved).glob("*/lean_list.json")]
    self.assertEqual(self.names, ["list", "work", "audit", "repair"])
    self.assertEqual([c[1] for c in self.calls], ["checker", "main", "checker", "main"])
    self.assertEqual(self.switched, ["strict", False, "strict", False])
    self.assertEqual(kept, [self.flow.sealed])  # the copy outside the container
    self.assertEqual(self.flow.sealed["must_appear"][0]["id"], "A1")
    # the worker sees neither the file nor a word of the list before the repair turn
    self.assertNotIn(MEMO, self.seen["list"])
    self.assertNotIn(LIST_FILE, self.seen["work"])
    self.assertFalse([p for p in s.files if p.startswith(flow.REVIEWER_DIR)])
    self.assertFalse([p for p, d in s.files.items() if b"must_appear" in d])
    self.assertNotIn("2019 edition", self.prompt("work"))
    self.assertIn(f"rm -rf {flow.SHELL_OUT_DIR}", s.commands)
    self.assertIn("Q1", self.prompt("audit"))
    self.assertIn('"Net load" does not stand in', self.prompt("audit"))
    for text in ("D1. " + MEMO, "say 2019", 'M1. "Net load"'):
      self.assertIn(text, self.prompt("repair"))
    for text in ("list sealed, 1 deliverables, 1 must appear", "1 found, 1 missing",
                 "audit: 1 defect(s), 0 dropped", "D1 [Q1]", "repair D1: fixed: edition",
                 "repair M1: refused: brief says so", "repair kept, files changed, 0 missing now"):
      self.assertIn(text, self.log)
    self.assertIn(b"2019", s.files[MEMO])

  def test_the_work_prompt_is_short_and_keeps_the_geometry_rules(self):
    with mock.patch.dict(os.environ, {"PLE_FLOW": "plain"}):
      plain = flow.draft_prompt(TASK)
    with mock.patch.dict(os.environ, {"PLE_FLOW": "lean"}):
      text = flow.draft_prompt(TASK)
    self.assertLess(len(text) - len(plain), 1000)
    self.assertIn(lean.RULES[lean.RULES.index("- A tolerance"):], stages.PLAIN4_RULES)
    self.assertNotIn("record.csv", text)
    self.assertNotIn("checks.py", text)

  def test_nothing_found_sends_nothing(self):
    self.go(work=put(MEMO, b"NET  LOAD: 5"))
    self.assertEqual(self.names, ["list", "work", "audit"])
    self.assertIn("no repair turn, nothing was found", self.log)

  def test_switches(self):
    self.go(PLE_LEAN_AUDIT="0")
    self.assertEqual(self.names, ["work"])
    self.assertEqual(self.log, "")
    s = self.go(audit=put(DEFECT_FILE, {"defects": [DEFECT]}), PLE_LEAN_REPAIR="0")
    self.assertEqual(self.names, ["list", "work", "audit"])
    self.assertIn("D1 [Q1]", self.log)
    self.assertIn("it is switched off", self.log)
    self.assertEqual(s.files[MEMO], b"# Memo\nok\n")
    for env in ({"PLE_LEAN_AUDIT": "yes"}, {"PLE_LEAN_AUDITS": "0"}):
      with mock.patch.dict(os.environ, env), self.assertRaisesRegex(ValueError, "PLE_LEAN_"):
        lean.switches()

  def test_without_a_list_it_is_plain(self):
    def fails(s):
      raise RuntimeError("the turn failed")
    for step in (None, fails, put(LIST_FILE, b"{not json"), put(LIST_FILE, []),
                 put(LIST_FILE, {"must_appear": [{"file": "a"}]})):
      s = self.go(listed=step)
      self.assertEqual(self.names, ["list", "work"])
      self.assertEqual(self.calls[1][3], 20000 * flow.PLAIN_SHARE)
      self.assertIn("no usable list", self.log)
      self.assertEqual(s.final_message, "summary of work")
      self.assertEqual(self.switched, ["strict", False])
      self.assertNotIn(LIST_FILE, s.files)

  def test_a_failed_audit_still_sends_the_misses(self):
    def fails(s):
      s.files[MEMO] = b"spoilt"
      raise RuntimeError("the turn failed")
    self.go(audit=fails)
    self.assertEqual(self.names, ["list", "work", "audit", "repair"])
    self.assertIn("put it back", self.log)
    self.assertEqual(self.seen["repair"][MEMO], b"# Memo\nok\n")
    self.assertNotIn("D1", self.prompt("repair"))

  def test_limits(self):
    self.assertEqual(self.go(session=LeanBox(TASK, left=2000)) and self.names, ["work"])
    self.go(spent=99)
    self.assertEqual(self.names, ["work"])
    self.go(tokens=flow.TOKEN_GUARD + 1)
    self.assertEqual(self.names, ["work"])
    self.go(session=LeanBox(TASK, left=20000))
    self.assertEqual(self.calls[0][3], flow.LIST_MAX_SEC)
    self.go(session=LeanBox(TASK, left=8000))
    self.assertEqual(self.calls[0][3], 800)
    self.go(session=LeanBox(TASK, left=None))
    self.assertEqual(self.calls[0][3], flow.LIST_MAX_SEC)

  def test_a_file_only_in_a_temporary_folder_is_sent_back(self):
    def work(s):
      s.files["/tmp/memo.md"] = s.files.pop(MEMO)
    self.go(work=work, PLE_LEAN_AUDIT="0")
    self.assertEqual(self.names[:2], ["work", "files"])
    self.assertIn("/tmp/memo.md", self.prompt("files"))


class Restore(Run):

  def undone(self, repair, why):
    s = self.go(work=put(MEMO, b"Net load"), audit=put(DEFECT_FILE, {"defects": [DEFECT]}),
                repair=repair)
    self.assertEqual((s.files[MEMO], s.files[DATA]), (b"Net load", b"{}"))
    self.assertEqual(s.final_message, "summary of work")
    self.assertIn("repair restored, " + why, self.log)
    self.assertIn("files unchanged", self.log)
    self.assertEqual(self.names.count("repair"), 1)

  def test_a_lost_file(self):
    self.undone(lambda s: s.files.pop(DATA), "1 file(s) lost or broken")

  def test_a_lost_file_puts_the_others_back_too(self):
    def repair(s):
      s.files[MEMO] = b"Net load, changed"
      s.files.pop(DATA)
    self.undone(repair, "1 file(s) lost or broken")

  def test_more_misses(self):
    self.undone(put(MEMO, b"Other"), "1 label(s) or file(s) missing, 0 before")

  def test_a_change_without_loss_is_kept(self):
    s = self.go(work=put(MEMO, b"Net load"), audit=put(DEFECT_FILE, {"defects": [DEFECT]}),
                repair=put(MEMO, b"Net load, 2019"))
    self.assertEqual(s.files[MEMO], b"Net load, 2019")
    self.assertIn("repair D1: no answer", self.log)
    self.assertEqual(s.final_message, "summary of repair")


class Parsing(unittest.TestCase):

  def test_load(self):
    self.assertEqual(lean.load(b'```json\n{"a": 1}\n```'), {"a": 1})
    self.assertEqual(lean.load(None, 'Saved: {"a": 1} done'), {"a": 1})
    self.assertIsNone(lean.load(b"\xff\x00", "nothing"))

  def test_validate(self):
    row = LIST["must_appear"][0]
    sealed, notes = lean.validate({
        "deliverables": "memo", "must_appear": [row, row, {**row, "quote": " "}, "x",
                                                {**row, "text": ["a"]}, {**row, "text": "Uplift"}],
        "deciding_points": LIST["deciding_points"] + [
            {"point": f"p{n}", "source": "s", "quote": "q"} for n in range(9)]})
    self.assertEqual([r["text"] for r in sealed["must_appear"]], ["Net load", "Uplift"])
    self.assertEqual([r["id"] for r in sealed["must_appear"]], ["A1", "A2"])
    self.assertEqual(len(sealed["deciding_points"]), 8)
    self.assertEqual((sealed["deliverables"], sealed["out_of_scope"]), ([], []))
    self.assertEqual(notes, [
        "deliverables is not a list",
        "must_appear: 3 without the needed fields or a quotation",
        "deciding_points: 2 over the limit of 8"])
    self.assertIsNone(lean.validate([])[0])
    self.assertIsNone(lean.validate({"deliverables": LIST["deliverables"]})[0])

  def test_defects(self):
    sealed = lean.validate(LIST)[0]
    kept, dropped = lean.defects(json.dumps({"defects": [
        DEFECT, {**DEFECT, "quote": ""}, {**DEFECT, "location": " "}, {**DEFECT, "fix": None},
        {**DEFECT, "requirement": "Q7"}, {**DEFECT, "requirement": "see A1"}, "x",
        *[DEFECT] * 4]}).encode(), "", sealed)
    self.assertEqual([(d["id"], d["requirement"]) for d in kept],
                     [("D1", "Q1"), ("D2", "A1"), ("D3", "Q1"), ("D4", "Q1"), ("D5", "Q1")])
    self.assertEqual([d.split(": ")[1] for d in dropped], [
        "no quote", "no location", "no fix", "no requirement of the list", "no quote",
        "over the limit of 5"])
    self.assertEqual(lean.defects(b'{"defects": []}', "", sealed), ([], []))
    self.assertEqual(lean.defects(b"", "no defects", sealed), (None, []))

  def test_answers(self):
    self.assertEqual(lean.answers(b'{"D1": "fixed: x"}', ["D1", "M1"]),
                     {"D1": "fixed: x", "M1": "no answer"})
    self.assertEqual(lean.answers(b"[1]", ["D1"]), {"D1": "no answer"})


class Look(unittest.TestCase):

  def look(self, files, *rows, **kw):
    sealed, _ = lean.validate({"must_appear": [
        {"file": f, "place": p, "text": t, "quote": "q"} for f, p, t in rows]})
    return lean.look(sealed, files, **kw)

  def test_a_workbook_by_sheet(self):
    book, out = openpyxl.Workbook(), io.BytesIO()
    book.active.title = "Loads"
    book.active["A1"] = "Net  Load\n(kN)"
    book.create_sheet("Other")["B2"] = "Uplift"
    book.save(out)
    got = self.look({"/app/out/r.xlsx": out.getvalue()},
                    ("r.xlsx", "Loads sheet", "NET LOAD (kN)"), ("r.xlsx", "Loads", "Uplift"),
                    ("r.xlsx", "the summary", "Uplift"), ("out/r.xlsx", "", "Shear"))
    self.assertEqual((got.found, got.missing), (2, ["A2", "A4"]))
    self.assertIn("sheet Loads", got.lines[0])

  def test_other_formats(self):
    doc, word, packed = docx.Document(), io.BytesIO(), io.BytesIO()
    doc.add_table(1, 1).cell(0, 0).text = "Design basis"
    doc.save(word)
    with zipfile.ZipFile(packed, "w") as z:
      z.writestr("inner/notes.txt", "Uplift check")
    files = {"/app/a.docx": word.getvalue(), "/app/b.csv": b"tag,net_load\n",
             "/app/c.json": b'{"temp_\\u00b0C": 1}', "/app/d.zip": packed.getvalue(),
             "/app/e.py": b"x = 1", "/app/f.pdf": b"broken"}
    got = self.look(files, ("a.docx", "", "design BASIS"), ("b.csv", "", "Net load"),
                    ("c.json", "", "temp °C"), ("notes.txt", "", "uplift"),
                    ("e.py", "", "y"), ("f.pdf", "", "y"), ("b.csv", "", "load n"))
    self.assertEqual((got.found, got.missing), (4, ["A7"]))
    self.assertEqual([x[:2] for x in got.unchecked], ["A5", "A6"])

  def test_absent_files(self):
    rows = ("g.csv", "", "Tag"), ("g.csv", "", "Load"), ("a table", "", "Tag")
    got = self.look({}, *rows)
    self.assertEqual((got.missing, len(got.lines), len(got.unchecked)), (["A1", "A2"], 1, 1))
    self.assertEqual(self.look({}, *rows, elsewhere=True).missing, [])
    self.assertEqual(self.look({}, *rows, given={"g.csv"}).missing, [])


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class Engines(unittest.TestCase):
  """`solve` with each CLI faked: the same turns, the checker in its own conversation."""

  def check(self, runs, name, prompts):
    box = LeanBox(TASK)
    box.files.update({MEMO: b"# Memo\n", DATA: b"{}"})
    answer, calls, s = engine.SolveTest().solve(runs, engine=name, session=box, PLE_FLOW="lean")
    self.assertEqual((answer, len(calls)), ("Repaired.", 4))
    texts = prompts(calls)
    self.assertIn("Do not do\nthe job", texts[0])
    self.assertTrue(texts[1].startswith(TASK))
    self.assertIn("The job is done", texts[2])
    self.assertIn("D1. " + MEMO, texts[3])
    self.assertIn("lean: repair kept", "\n".join(s.logs))
    return calls

  # the closing message holds the JSON, as when the file was not saved
  SAID = json.dumps(LIST), "First.", json.dumps({"defects": [DEFECT]}), "Repaired."

  def test_claude(self):
    runs = [([engine.init(sid=sid), engine.result(text)], 0)
            for sid, text in zip(("c", "w", "c", "w"), self.SAID)]
    calls = self.check(runs, "claude", lambda calls: [c.stdin.decode() for c in calls])
    self.assertNotIn("--resume", calls[1].argv)
    for n, sid in ((2, "c"), (3, "w")):
      self.assertEqual(calls[n].argv[calls[n].argv.index("--resume") + 1], sid)
    self.assertIn("TASK_PAGED", calls[1].files["mcp.json"])
    self.assertNotIn("list_clauses", calls[1].files["system.md"])

  def test_agy(self):
    runs = [([{"event": "init", "conversation_id": cid},
              {"event": "result", "result": {"status": "SUCCESS", "response": text}}], 0)
            for cid, text in zip(("c", "w", "c", "w"), self.SAID)]
    calls = self.check(runs, "agy", lambda calls: [c.argv[2] for c in calls])
    self.assertNotIn("--conversation", calls[1].argv)
    self.assertEqual([c.argv[-1] for c in calls[2:]], ["c", "w"])


class ReadOnly(unittest.TestCase):

  def test_commands(self):
    for command in ("ls -la /app", "find / -name '*.pdf' 2>/dev/null | head", "cat a; echo hi",
                    "grep -n 'a > b' f", "unzip -l x.zip && pdftotext a.pdf - | grep x"):
      self.assertEqual(readonly.refusal(command), "", command)
    for command in ("python3 -c 1", "echo a > f", "cat $(ls)", "find . -delete", "sort -o f f",
                    "ls & rm f", "ls\nrm f", "cat <<X\nX", "A=1 rm f", "(rm f)", "ls #'\nrm f #'",
                    "tee f", "pdftotext a.pdf", "cat 'a", "ls `rm f`", "awk 1 f"):
      self.assertNotEqual(readonly.refusal(command), "", command)

  def test_the_command_inside_the_real_script(self):
    import task_mcp
    sent = []
    with mock.patch.object(task_mcp, "relay",
                           lambda route, **kw: sent.append(kw["command"]) or {"exit_code": 0}):
      for command in ("ls 'a b'", "cat a\nrm b", "x) > /y 2>&1\nrc=$?"):
        task_mcp.shell(command)
        self.assertEqual(readonly.agent_command(sent[-1]), command)
    self.assertIsNone(readonly.agent_command("rm f"))
    relay = gate.GateRelay.__new__(gate.GateRelay)
    relay.session, relay.write_only_in, relay.read_shell = Box(TASK), flow.REVIEWER_DIR, False
    body = json.dumps({"command": sent[1]}).encode()
    self.assertIsNone(relay.refused("exec", body))  # the reviewer of plain3 as before
    relay.read_shell = True
    self.assertIn(b"`rm` may not run", relay.refused("exec", body))
    self.assertIsNone(relay.refused("exec", json.dumps({"command": sent[0]}).encode()))


if __name__ == "__main__":
  unittest.main()
