"""PLE_FLOW=plain5: switches, rule blocks, quotations, earlier checks, register tools."""
import asyncio
import csv
import hashlib
import io
import json
import os
import unittest
from unittest import mock

import openpyxl

os.environ.setdefault("TASK_RELAY_URL", "http://127.0.0.1:1")

# pylint: disable=wrong-import-position
import doubts
import flow
import gate
import plain5
import quotes
import register
import regtools
import shellreads
import sources
import stages
import task_mcp
from tests.test_flow_stages import TASK, Session
from tests.test_plain3 import Container
from tests.test_plain3_checks import DATA, MEMO, SCRIPT, Base, script
from tests.test_plain4 import (
    FINE, NO_DOUBT, RECORD, docx, doubt, engine, governs, para, pdf, record, run_)

ALL = frozenset(plain5.SWITCHES)
SPEC = "/app/spec.md"
CLAUSE = "The cover shall be at least 50 mm, except in\ndry rooms, where 30 mm is enough."


def off(*names):
  return {plain5.PREFIX + n.upper(): "0" for n in names}


def prompt(mode="plain5", **env):
  clean = {k: v for k, v in os.environ.items() if not k.startswith("PLE_")}
  with mock.patch.dict(os.environ, {**clean, "PLE_FLOW": mode, **env}, clear=True):
    return flow.draft_prompt("TASK", "/app", "FOUND")


class Unchanged(unittest.TestCase):
  """Digests taken from the code before plain5 was added."""

  def test_earlier_modes(self):
    digest = lambda t: hashlib.sha256(t.encode()).hexdigest()
    for mode, want in (
        ("v2", "089f0c8a0e70abfd428914d8157e30a3f9c2fcbe9a812433993db1f678b7203d"),
        ("plain", "089f0c8a0e70abfd428914d8157e30a3f9c2fcbe9a812433993db1f678b7203d"),
        ("plain2", "08049c89fd3163ea674a4b9f41121348b5e2879e7a412765751729d116fe5949"),
        ("plain3", "b331423c6c4380e9ab38ed13877472d54e64479b8c26ca9756334cd9a6de07e4"),
        ("plain4", "002644605bf1b9e8f367eef4410c60dd60925b865c690c766e787db197e2a7f0")):
      self.assertEqual(digest(prompt(mode)), want, mode)
      self.assertEqual(digest(prompt(mode, PLE_P5_SETTLED="0")), want, mode)
    self.assertEqual(digest(stages.gate_prompt(["a"], "reg", ["o"], "/w", "/b", "/r", "/s", 9)),
                     "0bbfd810e603cf0e8ad5006e8ee22c3bbb466c039e0e682d058d53e75dad32ce")
    self.assertEqual(digest(stages.repair_prompt("f", "/w", "/b", "/s", 9)),
                     "3f8c92c9ad2db2f7f1f25740ae268461dfa31819d10bb03791f2f1d62be4d9dc")
    self.assertEqual(digest(stages.check_findings(
        "C", "S", why="w", total=3, failed=1, lines=["a"], scan=["b"], removed=["c"],
        undone="u", epsilon=True)),
                     "8b76806c98d2a42589049799b4aefe2ba4dbc95199725413bf5dd03d0f6286e1")
    with mock.patch.object(task_mcp, "PAGED", True), mock.patch.object(
        task_mcp, "WHOLE", True), mock.patch.object(task_mcp, "INDIRECT_SERVERS", {}):
      self.assertEqual(digest(json.dumps(task_mcp.available_tools())),
                       "57069860ac5aa22dc63b8e47b9b89ab60c6f904a251ae8db777e5bacb4b10842")

  def test_all_off_sends_what_plain4_sends(self):
    self.assertEqual(prompt(**off(*ALL)), prompt("plain4"))


class Switches(unittest.TestCase):

  def test_each_switch_changes_exactly_its_text(self):
    base, none = stages.PLAIN4_RULES, frozenset()
    self.assertEqual(plain5.rules(base, none), base)
    for name in plain5.SWITCHES:
      text = plain5.rules(base, frozenset((name,)))
      want = plain5.edit(base, plain5.RULES, frozenset((name,)))
      if name in plain5.BLOCKS:
        title = next(t for t, names in plain5.GROUPS if name in names)
        want += f"\n\n{title}\n{plain5.BLOCKS[name]}"
      self.assertEqual(text, want, name)
      # turning one off leaves every other block in place
      rest = plain5.rules(base, ALL - {name})
      for other, block in plain5.BLOCKS.items():
        self.assertEqual(block in rest, other != name, (name, other))

  def test_every_edit_finds_its_text_once(self):
    for name, old, _ in plain5.RULES:
      self.assertEqual(stages.PLAIN4_RULES.count(old), 1, name)
    text = stages.gate_prompt(["a"], "", [], "/w", "/b", "/r", "/s", 9)
    for name, old, new in plain5.GATE:
      self.assertEqual(text.count(old), 1, name)
      edited = plain5.edit(text, plain5.GATE, frozenset((name,)))
      self.assertEqual(edited, text.replace(old, new))
    self.assertNotIn("out of the deliverable, conditional ones", plain5.edit(
        text, plain5.GATE, ALL))

  def test_blocks_stand_alone(self):
    self.assertEqual(set(stages.P5_NAMES), ALL - {"regress", "triggers"})
    self.assertEqual({n for _, names in plain5.GROUPS for n in names}, set(stages.P5_NAMES))
    for name in stages.P5_NAMES:
      block = stages.p5_block(name)
      self.assertTrue(block.startswith("- ") and block.endswith("."), name)
      self.assertNotIn("{", block)
      self.assertLessEqual(max(map(len, block.splitlines())), 95)
    self.assertRaises(ValueError, stages.p5_block, "regress")

  def test_bad_switches_stop_the_run(self):
    self.assertEqual(plain5.switches({}), ALL)
    self.assertEqual(plain5.switches(off("stage")), ALL - {"stage"})
    self.assertRaises(ValueError, plain5.switches, {"PLE_P5_STAGE": "no"})
    self.assertRaises(ValueError, plain5.switches, {"PLE_P5_STAGES": "0"})


class Quotations(unittest.TestCase):

  def judge(self, cell, opened=(SPEC,), searched=(), files=None, brief="", apps=False):
    files = {SPEC: CLAUSE.encode(), "/app/other.md": b"Nothing of use stands here at all.",
             **(files or {})}

    async def play():
      shelf = quotes.Shelf(gate.Gate(Session("x", files)), files)
      return await quotes.judge(cell, shelf, set(opened), set(searched), brief, apps)
    return asyncio.run(play())

  def test_found(self):
    for cell in ('spec.md: "the cover SHALL be at least 50 mm, except in dry rooms"',
                 "spec.md 'The cover shall be ... where 30 mm is enough'",
                 "spec.md: The cover shall be at least 50 mm, except in dry rooms",
                 '"The cover shall be at least 50 mm" (no file named)'):
      self.assertEqual(self.judge(cell), ("ok", ""), cell)
    self.assertEqual(self.judge('brief: "use the larger of both"', brief="Use the larger of both.")[0],
                     "ok")
    self.assertEqual(self.judge("computation: 12 x 4.5 = 54 mm")[0], "ok")
    word = docx(para(run_("The cover shall be "), run_("at least 50 mm.")))
    for name, data in (("/app/a.docx", word), ("/app/a.pdf", pdf(["The cover shall be",
                                                                  "at least 50 mm."]))):
      self.assertEqual(self.judge('a: "cover shall be at least 50 mm"', (name,), files={name: data}),
                       ("ok", ""), name)

  def test_not_found(self):
    state, why = self.judge('spec.md: "beams must always be painted in red"')
    self.assertEqual(state, "fail")
    self.assertIn("are not in spec.md", why)
    # a number that differs is not the clause
    self.assertNotEqual(self.judge('spec.md: "cover shall be at least 40 mm"')[0], "ok")
    state, why = self.judge("spec.md, clause 4")
    self.assertEqual(state, "fail")
    self.assertIn("quotes none", why)
    self.assertEqual(self.judge("RFI-017: use the thicker plate")[0], "fail")
    self.assertEqual(self.judge("RFI-017: use the thicker plate", apps=True)[0], "unknown")

  def test_only_searched(self):
    cell = 'spec.md: "The cover shall be at least 50 mm"'
    state, why = self.judge(cell, opened=(), searched=(SPEC,))
    self.assertEqual(state, "fail")
    self.assertIn("only searched by keyword", why)
    # no trace of a read, by a script for instance, proves nothing
    state, why = self.judge(cell, opened=())
    self.assertEqual(state, "unknown")
    self.assertIn("no read of that file is on record", why)

  def test_cannot_verify(self):
    scan = {"/app/scan.png": b"\x89PNG....."}
    for cell, more in (('scan.png: "beams must always be painted in red"', {"files": scan}),
                       ('gone.pdf: "beams must always be painted in red"', {}),
                       ('the mail app: "beams must always be painted in red"',
                        {"apps": True, "opened": ()})):
      state, why = self.judge(cell, **more)
      self.assertEqual(state, "unknown", cell)
      self.assertIn("could not be looked up", why)


class Gate(Base):

  def go5(self, *turns, **kw):
    return self.go(*turns, PLE_FLOW="plain5", **kw)

  def turn(self, cell, opened=True, text=CLAUSE):
    def work(s):
      s.files[SPEC] = text.encode()
      self.flow.reads.sources = {SPEC: len(text)}
      if opened:
        self.flow.reads.lines(SPEC, 1, 9, 9)
      return {RECORD: record(governs("none"), doubt(settled_by=cell)), SCRIPT: script("done"),
              MEMO: b"done"}
    return work

  def test_a_quotation_that_holds_passes(self):
    s, calls = self.go5(self.turn('spec.md: "cover shall be at least 50 mm"'))
    self.assertEqual(len(calls), 1)
    self.assertIn("gate: passed", s.logs)

  def test_a_made_up_quotation_is_sent_back(self):
    bad = self.turn('spec.md: "beams must always be painted in red"')
    _, calls = self.go5(bad, self.turn('spec.md: "cover shall be at least 50 mm"'))
    self.assertEqual(len(calls), 2)
    self.assertIn("row 3: Which load case governs? -- the quoted words", calls[1][1])
    for env in (off("settled"), {"PLE_FLOW": "plain4"}):
      _, calls = self.go(bad, **{"PLE_FLOW": "plain5", **env})
      self.assertEqual(len(calls), 1)

  def test_what_cannot_be_verified_is_said_and_does_not_block(self):
    s, calls = self.go5(self.turn('spec.md: "cover shall be at least 50 mm"', opened=False))
    self.assertEqual(len(calls), 1)
    self.assertTrue([x for x in s.logs if x.startswith("quotes: not verified: row 3")])

    def work(s):
      out = self.turn('spec.md: "cover shall be at least 50 mm"', opened=False)(s)
      return {**out, RECORD: record(governs("none"), doubt(
          settled_by='spec.md: "cover shall be at least 50 mm"'), doubt(status="open"))}
    _, calls = self.go5(work, {RECORD: FINE})
    self.assertIn("could not verify what these settled doubts quote", calls[1][1])
    # a lookup that breaks is said too
    with mock.patch.object(quotes, "check", side_effect=ValueError("x")):
      _, calls = self.go5(work, {RECORD: FINE})
    self.assertIn("the lookup itself failed", calls[1][1])

  def test_the_gate_says_what_the_rules_say(self):
    work = {RECORD: record(doubt(status="open")), SCRIPT: script("done"), MEMO: b"done"}
    _, calls = self.go5(work, {RECORD: FINE})
    self.assertIn("never take a part, row or component out", calls[1][1])
    _, calls = self.go5(work, {RECORD: FINE}, **off("onfile"))
    self.assertIn("Take every value from a substitute", calls[1][1])


class Triggers(unittest.TestCase):

  def test_sources_that_have_no_file_name(self):
    for cell in ("RFI-017: use the thicker plate", "A-102 door schedule", "computation: 308 links"):
      data = record(doubt(settled_by=cell))
      self.assertEqual(len(doubts.failures(data)), 1, cell)
      self.assertEqual(doubts.failures(data, loose=True), [], cell)
    for cell in ("we assume it is fine", "engineering judgement"):
      self.assertEqual(len(doubts.failures(record(doubt(settled_by=cell)), loose=True)), 1)

  def test_not_on_file(self):
    gone = doubt(id="D1", status="not on file", settled_by='spec.md: "a test report is required"',
                 needed="the report, by the maker", redone="")
    number = {"kind": "number", "text": "capacity 5 kN", "status": "used", "depends_on": "D1"}
    self.assertIn("`redone`", doubts.failures(record(gone))[0].why)
    self.assertEqual(doubts.failures(record(gone), withhold=True), [])
    self.assertIn("still used", doubts.failures(record(gone, number), withhold=True)[0].why)
    filed = {**number, "source": "loads.xlsx"}
    self.assertEqual(doubts.failures(record(gone, filed), withhold=True), [])
    held = {**number, "text": "capacity: not issued"}
    self.assertIn("still used", doubts.failures(record(gone, held), withhold=True)[0].why)
    self.assertEqual(doubts.failures(record(gone, held), loose=True, withhold=True), [])

  def test_register_notes(self):
    units = [{"id": "4.1", "text": "a"}, {"id": "4.2", "text": "b"}]
    whole = {SPEC: {"units": units, "seen": [[1, 2]], "total": 2}}
    part = {SPEC: {"units": units, "seen": [[1, 2]], "total": 9}}
    rows = doubts.rows_of(record(governs("spec.md", "Condition 8")))
    self.assertEqual(len(register.demands(whole, rows).notes), 1)
    self.assertEqual(register.demands(whole, rows, loose=True).notes, [])
    self.assertEqual(len(register.demands(part, rows, loose=True).notes), 1)
    covered = rows + [{"kind": "requirement", "source": "spec.md Condition 8", "text": "x"}]
    self.assertEqual(register.demands(part, covered, loose=True).notes, [])
    for name, left in (("plan.png", 0), ("model.ifc", 0), ("code.pdf", 1)):
      rows = [governs(name)]
      self.assertEqual(len(register.demands(whole, rows).notes), 1)
      self.assertEqual(len(register.demands(whole, rows, loose=True).notes), left, name)
    # what is demanded stays the same
    rows = [governs("spec.md", "4.1")]
    self.assertEqual(register.demands(whole, rows, loose=True), register.demands(whole, rows))


class Regress(Base):
  """Checks of the earlier script that newly fail (item: old checks after an edit)."""

  first = {RECORD: record(doubt(status="open")), SCRIPT: script("ok", "beam"), MEMO: b"ok beam"}
  lost = {RECORD: FINE, SCRIPT: script("ok"), MEMO: b"ok"}  # the gate turn loses the beam

  def go5(self, *turns, **kw):
    return self.go(*turns, PLE_FLOW="plain5", **kw)

  def test_one_repair_turn(self):
    s, calls = self.go5(self.first, self.lost, {MEMO: b"ok beam"})
    self.assertEqual(len(calls), 3)
    self.assertIn("passed before your last change", calls[2][1])
    self.assertIn("FAIL | beam", calls[2][1])
    self.assertEqual(s.files[MEMO], b"ok beam")
    # when nothing comes of it, it is not said twice
    _, calls = self.go5(self.first, self.lost)
    self.assertEqual(len(calls), 3)

  def test_off_and_plain4_only_log(self):
    for env in (off("regress"), {"PLE_FLOW": "plain4"}):
      s, calls = self.go(self.first, self.lost, **{"PLE_FLOW": "plain5", **env})
      self.assertEqual(len(calls), 2)
      self.assertIn("for information, its earlier version on the new files: 2 run, 1 failed",
                    "\n".join(s.logs))

  def test_a_worse_answer_is_undone(self):
    s, calls = self.go5(self.first, self.lost,
                        {SCRIPT: script("ok", "beam", "x", "y"), MEMO: b"nothing"},
                        PLE_MAX_REPAIRS="0")
    self.assertEqual(len(calls), 3)
    self.assertEqual(s.files[MEMO], b"ok")
    self.assertIn("restored", "\n".join(self.logs(s)))

  def test_the_check_put_back_does_not_undo_the_turn(self):
    s, _ = self.go5(self.first, self.lost, {SCRIPT: script("ok", "beam"), MEMO: b"ok, better"},
                    PLE_MAX_REPAIRS="0")
    self.assertEqual(s.files[MEMO], b"ok, better")

  def test_at_most_one_turn_above_the_maximum(self):
    first = {**self.first, SCRIPT: script("ok", "beam", "slab"), MEMO: b"ok beam"}
    lost = {RECORD: FINE, SCRIPT: script("ok", "slab"), MEMO: b"ok"}
    again = {SCRIPT: script("slab"), MEMO: b"none"}  # loses "ok" in its turn
    _, calls = self.go5(first, lost, again, *[{}] * 5)
    kinds = [("gate" if "The job is not closed yet" in p else "repair") for _, p, _ in calls[1:]]
    self.assertEqual(kinds, ["gate", "repair", "repair"][: len(kinds)])
    self.assertLessEqual(kinds.count("repair"), flow.MAX_REPAIRS4 + 1)

  def test_a_quota_or_no_time_stops_it(self):
    with mock.patch.object(flow.Flow, "may_start", return_value="no time is left"):
      _, calls = self.go5({**self.first, RECORD: FINE})
    self.assertEqual(len(calls), 1)


class Reading(Base):

  def test_commands(self):
    parse = lambda c, on=True: shellreads.parse(c, "/app", [SPEC], on).get(SPEC)
    for command in ("grep -n cover spec.md", "cat spec.md | grep cover", "rg cover spec.md | head",
                    "sed -n '/cover/p' spec.md", "awk '/cover/ {print $1}' spec.md"):
      self.assertEqual(parse(command), "search", command)
      self.assertEqual(parse(command, False), "part", command)
    for command, want in (("cat spec.md", "full"), ("sed -n '1,9p' spec.md", "part"),
                          ("head spec.md", "part"), ("grep x spec.md; head spec.md", "part"),
                          ("cat spec.md; grep x spec.md", "full"),
                          ("sed '/^#/d' spec.md", "part")):
      self.assertEqual(parse(command), want, command)

  def test_a_search_is_no_read(self):
    async def play(on):
      reads = sources.Reads(Session("x"), gate.Gate(Session("x")), "/tmp/ple")
      reads.sources, reads.searches = {"/app/spec.md": 9}, on
      await reads.shell("grep cover spec.md", False, "")
      return (await reads.unread())["gaps"], await reads.opened(), await reads.searched()
    gaps, opened, searched = asyncio.run(play(True))
    self.assertEqual(gaps, [(SPEC, "only searched by keyword, never read")])
    self.assertEqual((opened, searched), (set(), {SPEC}))
    gaps, opened, searched = asyncio.run(play(False))
    self.assertIn("shell", gaps[0][1])
    self.assertEqual((opened, searched), ({SPEC}, set()))

  def test_the_switch(self):
    for env, on in (({"PLE_FLOW": "plain4"}, False), ({"PLE_FLOW": "plain5"}, True),
                    ({"PLE_FLOW": "plain5", **off("reading")}, False)):
      self.go({RECORD: FINE, SCRIPT: script("ok")}, **env)
      self.assertEqual(self.flow.reads.searches, on)


def book(*rows):
  out, made = io.BytesIO(), openpyxl.Workbook()
  for row in rows:
    made.active.append(row)
  made.save(out)
  return out.getvalue()


REGISTER = [("Source", "Clause", "Requirement", "Value", "Unit"),
            ("spec.md", "4.1", "Cover of slab", 50, "mm"),
            ("spec.md", "4.2", "Load of tank T-101", 12.5, "kN"),
            ("spec.md", "4.9", "Speed of pump P-7", 900, "rpm")]
NOTE = ("Clause 4.1 asks for a cover of 50mm.\nTank T-101 weighs 12.5 kN by clause 4.2.\n"
        "Clause 4.3 limits the drift to 1,200 mm; see Table 2 of loads.xlsx for T-102.\n")


class RegisterTools(unittest.TestCase):

  def setUp(self):
    text = "4 Rules\n4.1 The cover shall be 50 mm.\n4.2 The load shall be 12.5 kN.\n"
    self.box = Container({"/app/spec.md": text.encode()})
    self.box.routes.update(regtools.routes(gate.Gate(self.box.session), self.box.reads, "/tmp/ple"))
    patch = mock.patch.object(task_mcp, "relay", self.box.relay)
    patch.start()
    self.addCleanup(patch.stop)

  def test_rows(self):
    said = task_mcp.register_rows("spec.md" if task_mcp.WORKDIR == "/app" else "/app/spec.md")
    self.assertIn("/tmp/ple/register_rows_spec.csv", said[0]["text"])
    data = self.box.session.files["/tmp/ple/register_rows_spec.csv"].decode()
    rows = list(csv.DictReader(io.StringIO(data)))
    self.assertEqual(tuple(rows[0]), regtools.COLUMNS)
    self.assertEqual([r["clause"] for r in rows if r["clause"] != "4"], ["4.1", "4.2"])
    self.assertIn("cover shall be 50 mm", " ".join(r["requirement"] for r in rows))
    self.assertEqual({r["value"] for r in rows}, {""})
    task_mcp.register_rows("/app/spec.md", parts="4.2")
    data = self.box.session.files["/tmp/ple/register_rows_spec.csv"].decode()
    self.assertEqual([r["clause"] for r in csv.DictReader(io.StringIO(data))], ["4.2"])
    self.assertRaises(ValueError, task_mcp.register_rows, "/app/spec.md", "9.9")
    self.assertRaises(ValueError, task_mcp.register_rows, "/app/none.md")

  def differences(self, path):
    said = task_mcp.compare_register(path, ["/app/out/note.docx"])[0]["text"]
    rows = list(csv.DictReader(io.StringIO(
        self.box.session.files["/tmp/ple/register_compare.csv"].decode())))
    return said, {(r["only_in"], r["text"]) for r in rows}

  def test_compare(self):
    files = self.box.session.files
    files["/app/out/note.docx"] = docx("".join(para(run_(x)) for x in NOTE.splitlines()))
    text = io.StringIO()
    csv.writer(text).writerows(REGISTER)
    files["/app/out/reg.csv"] = text.getvalue().encode()
    files["/app/out/reg.xlsx"] = book(*REGISTER)
    files["/app/out/reg.docx"] = docx("<w:tbl>" + "".join(
        "<w:tr>" + "".join(f"<w:tc>{para(run_(str(c)))}</w:tc>" for c in row) + "</w:tr>"
        for row in REGISTER) + "</w:tbl>")
    before = dict(files)
    for name in ("reg.csv", "reg.xlsx", "reg.docx"):
      said, found = self.differences(f"/app/out/{name}")
      lacks = {t for side, t in found if side == "package"}
      extra = {t for side, t in found if side == "register"}
      self.assertEqual(lacks, {"Clause 4.3", "1,200 mm", "Table 2", "loads.xlsx", "T-102"}, name)
      self.assertEqual({t for t in extra if "rpm" in t or t in ("4.9", "P-7")},
                       {"900 rpm", "4.9", "P-7"}, name)
      self.assertFalse([t for t in extra if "50" in t or "T-101" in t], name)
      self.assertIn("changes nothing", said)
    for path, data in before.items():  # it reports and does not edit
      self.assertEqual(files[path], data)

  def test_what_it_compares_with(self):
    files = self.box.session.files
    files["/app/out/reg.csv"] = b"Source,Clause\nspec.md,4.1\n"
    self.assertRaises(ValueError, task_mcp.compare_register, "/app/out/reg.csv")
    files["/app/out/note.md"] = NOTE.encode()
    files["/app/out/plan.png"] = b"\x89PNG"
    self.box.reads.deliverables = ["/app/out/reg.csv", "/app/out/note.md", "/app/out/plan.png"]
    said = task_mcp.compare_register("/app/out/reg.csv")[0]["text"]
    self.assertIn("compared with 1 file(s) of the package: note.md", said)
    self.assertIn("could not read them: plan.png", said)
    self.assertRaises(ValueError, task_mcp.compare_register, "/app/out/plan.png")

  def test_spelling_does_not_matter(self):
    keys = lambda x: set(regtools.facts(x, ""))
    self.assertEqual(keys("50 mm"), keys("50.0mm"))
    self.assertEqual(keys("1,200 kN/m²"), keys("1200 kN/m2"))
    self.assertNotEqual(keys("5 mW"), keys("5 MW"))
    self.assertEqual(keys("cl. 4.2"), keys("Clause 4.2"))
    self.assertEqual(keys("T-101/T-102"), {"id:t-101", "id:t-102"})
    self.assertEqual(keys("the part a and 3 of them"), set())


class Whole(Base):

  def test_a_clean_run_is_one_turn(self):
    _, calls = self.go({RECORD: FINE, SCRIPT: script("done"), MEMO: b"done"}, PLE_FLOW="plain5")
    self.assertEqual(len(calls), 1)

  def test_the_turn_maxima_are_those_of_plain4(self):
    work = {RECORD: record(doubt(status="open")), SCRIPT: script("done"), MEMO: b"x", DATA: b"{"}
    count = [len(self.go(work, *[{}] * 9, events=(1,), PLE_FLOW=m)[1])
             for m in ("plain4", "plain5")]
    self.assertEqual(count[0], count[1])


@unittest.skipIf(engine is None, "serve.py needs its packages")
class Serve(unittest.TestCase):

  def test_the_tools(self):
    helper, e = engine.SolveTest(), engine
    for env, there in (({"PLE_FLOW": "plain4"}, False), ({"PLE_FLOW": "plain5"}, True),
                       ({"PLE_FLOW": "plain5", **off("register")}, False)):
      _, calls, _ = helper.solve([([e.init(), e.result("Done.")], 0)] * 4, **env)
      server = json.loads(calls[0].files["mcp.json"])["mcpServers"]["task"]
      self.assertEqual((server["env"]["TASK_PAGED"], server["env"]["TASK_WHOLE"]), ("1", "1"))
      self.assertEqual("TASK_REGISTER" in server["env"], there)
      note = calls[0].files["system.md"]
      self.assertIn("list_clauses", note)
      self.assertEqual("compare_register" in note, there)

  def test_the_bridge(self):
    names = lambda: [t["name"] for t in task_mcp.available_tools()]
    before = names()
    with mock.patch.object(task_mcp, "REGISTER", True):
      self.assertEqual(names(), before + ["register_rows", "compare_register"])


if __name__ == "__main__":
  unittest.main()
