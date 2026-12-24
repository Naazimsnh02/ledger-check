"""The code checks between stages, and the challenge, close and accept loop."""
import io
import json
import os
import pathlib
import unittest
import zipfile

import clauses
import flow
import stages
from tests.test_flow_stages import Session, run

BRIEF = """Write the plan to /app/out/plan.csv. Columns:
`item` , `stage`, `route_code` (`SEWER` or `HAUL`), `set_point_f`."""
CONTRACT = {"route": "calculation", "items": ["A"], "stages": ["FLUSH", "RINSE"],
            "objective": {"name": "cost", "direction": "min"},
            "files": [{"path": "/app/out/plan.csv",
                       "fields": ["item", "stage", "route_code", "set_point_f"],
                       "decisions": {"route_code": ["SEWER", "HAUL"], "set_point_f": []}}]}
PLAN = b"item,stage,route_code,set_point_f\nA,RINSE,HAUL,70\n"
CHECKS = b"limit,item,stage,result,note\ncopper,A,FLUSH,PASS,\ncopper,A,RINSE,PASS,\n"
SEARCH = b"field,tried,chosen,why_fixed\nroute_code,SEWER;HAUL,HAUL,\nset_point_f,68;70;72,70,\n"


def report(fail=0, better=0, cost=100, planted=3):
  row = lambda r: {"result": r, "item": "A", "stage": "RINSE", "limit": "copper"}
  return json.dumps({
      "planted": [{"error": "x", "caught": True}] * planted,
      "objective": {"value": cost},
      "findings": [row("FAIL")] * fail + [row("BETTER")] * better}).encode()


def scripted(reports, plans=(), checks=CHECKS):
  """An agent whose checker returns `reports` and whose closing turns save `plans`."""
  reports, plans = list(reports), list(plans)

  def script(s, n, thread):
    if thread == "check":
      s.files["/tmp/ple/challenge.json"] = reports.pop(0)
      return
    s.files.update({"/tmp/ple/checks.csv": checks, "/tmp/ple/search.csv": SEARCH})
    s.files["/app/out/plan.csv"] = PLAN if n == 1 or not plans else plans.pop(0)
    s.final_message = f"summary {n}"
  return script


class Contract(unittest.TestCase):

  def test_right_contract(self):
    self.assertEqual(stages.contract_problems(CONTRACT, BRIEF), [])

  def test_invented_and_forgotten_names(self):
    bad = json.loads(json.dumps(CONTRACT))
    bad["files"][0]["fields"] = ["item", "stage", "route_code", "volume"]
    said = " ".join(stages.contract_problems(bad, BRIEF))
    self.assertIn("does not print a field volume", said)
    self.assertIn("decision set_point_f is not one of its fields", said)
    bad["files"][0]["decisions"] = {}
    self.assertIn("set_point_f", " ".join(stages.contract_problems(bad, BRIEF)))
    self.assertTrue(stages.contract_problems(None, BRIEF))
    self.assertTrue(stages.contract_problems({"route": "calculation", "files": "x"}, BRIEF))


class Files(unittest.TestCase):

  def test_decision_in_an_extra_column_is_pointed_out(self):
    plan = b"item,stage,route_code,set_point_f,haul_gal\nA,RINSE,SEWER,70,500\n"
    problems, notices = stages.file_problems(CONTRACT, {"/app/out/plan.csv": plan})
    self.assertEqual(problems, [])
    self.assertIn("haul_gal", notices[0])

  def test_values_fields_and_archives(self):
    box = io.BytesIO()
    with zipfile.ZipFile(box, "w") as z:
      z.writestr("output/plan.csv", "item,stage,route_code\nA,RINSE,PARTIAL\n")
    c = json.loads(json.dumps(CONTRACT))
    c["files"][0].update(path="/app/out/s.zip", inside="plan.csv")
    said = " ".join(stages.file_problems(c, {"/app/out/s.zip": box.getvalue()})[0])
    self.assertIn("PARTIAL", said)
    self.assertIn("set_point_f", said)
    self.assertIn("MISSING plan.csv", stages.file_problems(c, {})[0])


  def test_a_sheet_name_counts_as_present(self):
    import openpyxl
    book, out = openpyxl.Workbook(), io.BytesIO()
    book.active.title = "cost_ledger"
    book.save(out)
    c = {"files": [{"path": "b.xlsx", "fields": ["cost_ledger", "total"]}]}
    said = " ".join(stages.file_problems(c, {"b.xlsx": out.getvalue()})[0])
    self.assertIn("total", said)
    self.assertNotIn("cost_ledger", said)


class Record(unittest.TestCase):

  def problems(self, checks=CHECKS, search=SEARCH):
    return " ".join(stages.record_problems(
        CONTRACT, {"checks.csv": checks, "search.csv": search}))

  def test_clean(self):
    self.assertEqual(self.problems(), "")

  def test_open_doubt_unchecked_stage_and_unsearched_field(self):
    self.assertIn("OPEN: copper / A / RINSE confirm on site", self.problems(
        CHECKS.replace(b"RINSE,PASS,", b"RINSE,OPEN,confirm on site")))
    self.assertIn("RINSE", self.problems(CHECKS.split(b"copper,A,RINSE")[0]))
    self.assertIn("set_point_f", self.problems(
        search=SEARCH.replace(b"68;70;72", b"70")))
    self.assertEqual(self.problems(
        search=SEARCH.replace(b"68;70;72,70,", b"70,70,fixed by DC-1 clause 2")), "")

  def test_memo(self):
    c = {"route": "memo", "questions": ["a", "b"]}
    row = b"question,governing_record,missing,result,who_acts\na,log,,WITHHELD,\n"
    said = " ".join(stages.record_problems(c, {"decisions.csv": row}))
    self.assertIn("needs the missing record", said)
    self.assertIn("1 rows for 2 questions", said)
    self.assertIn("compare.csv is missing", said)


class Loop(unittest.TestCase):

  def go(self, script, **kw):
    s = Session(BRIEF, **kw)
    calls = run(s, script, contract=CONTRACT)
    return s, [c[0] for c in calls]

  def test_clean_first_version(self):
    s, threads = self.go(scripted([report()]))
    self.assertEqual(threads, ["main", "check"])
    self.assertEqual(s.final_message, "summary 1")

  def test_an_unsettled_finding_is_sent_back_once(self):
    s, threads = self.go(scripted([report()], checks=CHECKS.replace(b"RINSE,PASS", b"RINSE,OPEN")))
    self.assertEqual(threads, ["main", "main", "check"])

  def test_a_fix_is_kept(self):
    better = PLAN.replace(b"70", b"72")
    s, threads = self.go(scripted([report(fail=1), report()], [better]))
    self.assertEqual(threads, ["main", "check", "main", "check"])
    self.assertEqual(s.files["/app/out/plan.csv"], better)
    self.assertEqual(s.final_message, "summary 3")

  def test_a_worse_version_is_put_back(self):
    # the foundation case: findings answered with a cheaper design that is no sounder
    for second in (report(fail=1, cost=90), report(fail=2, cost=90)):
      s, _ = self.go(scripted([report(fail=1), second], [PLAN.replace(b"70", b"72")]))
      self.assertEqual(s.files["/app/out/plan.csv"], PLAN)
      self.assertEqual(s.final_message, "summary 1")

  def test_a_saving_alone_starts_no_change(self):
    _, threads = self.go(scripted([report(better=1)]))
    self.assertEqual(threads, ["main", "check"])

  def test_a_broken_checker_loses_nothing(self):
    s, threads = self.go(scripted([b"{", b"{"]))
    self.assertEqual(threads, ["main", "check", "check"])
    self.assertEqual((s.files["/app/out/plan.csv"], s.final_message), (PLAN, "summary 1"))
    def dies(s, n, thread):
      if thread == "check":
        s.files["/app/out/plan.csv"] = b"broken"
        raise RuntimeError("agy")
      scripted([])(s, n, thread)
    s, _ = self.go(dies)
    self.assertEqual(s.files["/app/out/plan.csv"], PLAN)

  def test_a_checker_that_edits_the_answer_is_undone(self):
    base = scripted([report()])
    def script(s, n, thread):
      base(s, n, thread)
      if thread == "check":
        s.files["/app/out/plan.csv"] = b"item\nchanged\n"
    s, _ = self.go(script)
    self.assertEqual(s.files["/app/out/plan.csv"], PLAN)

  def test_no_challenge_without_time(self):
    s, threads = self.go(scripted([]), left=900)
    self.assertEqual(threads, ["main"])


class Index(unittest.TestCase):

  def test_clauses_and_revisions(self):
    text = b"# Spec\n3.2 Copper shall not exceed 1.0 mg/L.\n3.3 Heat stays under 104 F.\n"
    rows = clauses.index_file("/app/in/spec_rev2.md", text)
    self.assertIn(("3.2", "3.2 Copper shall not exceed 1.0 mg/L."), rows)
    self.assertEqual(clauses.superseded(["a/spec_rev2.md", "a/spec_rev1.md", "a/x_SUPERSEDED.md"]),
                     {"a/spec_rev1.md", "a/x_SUPERSEDED.md"})

  def test_the_agent_is_told(self):
    s = Session(BRIEF, files={"/app/in/spec.md": b"3.2 Copper 1.0 mg/L\n", "/app/in/p.png": b"x"})
    run(s, scripted([report()]), contract=CONTRACT)
    self.assertIn(b"3.2 Copper", s.files["/tmp/ple/clauses.csv"])
    self.assertIn("/app/in/p.png", s.contract_prompt)


REPLAY = os.environ.get("PLE_REPLAY_DIR")


@unittest.skipUnless(REPLAY, "needs the saved packages of 24 Dec")
class Replay(unittest.TestCase):
  """The real packages that went wrong on 24 December."""

  def test_cooling_split_outside_the_named_field(self):
    data = (pathlib.Path(REPLAY) / "cooling-water-flush-plan/final2.zip").read_bytes()
    brief = (pathlib.Path(REPLAY) / "cooling-water-flush-plan/BRIEF.md").read_text(encoding="utf-8")
    block = brief.split("`flush_plan.csv`")[1].split("`chemistry_plan.csv`")[0]
    import re
    names = [w for w in re.findall(r"`([a-z][a-z0-9_]+)`", block)]
    c = {"files": [{"path": "submission.zip", "inside": "flush_plan.csv", "fields": names,
                    "decisions": {"discharge_route": ["SEWER", "HAUL", "NONE"]}}]}
    _, notices = stages.file_problems(c, {"submission.zip": data})
    self.assertIn("haul_volume_gal", " ".join(notices))


if __name__ == "__main__":
  unittest.main()
