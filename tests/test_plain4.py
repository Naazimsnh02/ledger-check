"""PLE_FLOW=plain4: the doubt gate, list_clauses, the reader's count, turn order."""
import asyncio
import csv
import hashlib
import io
import json
import os
import unittest
import zipfile
from unittest import mock

import openpyxl
import openpyxl.comments
import pypdf
from pypdf import generic

os.environ.setdefault("TASK_RELAY_URL", "http://127.0.0.1:1")

# pylint: disable=wrong-import-position
import checks
import documents
import doubts
import dropped
import flow
import gate
import register
import stages
import task_mcp
import taskbridge
from tests.test_flow_stages import TASK
from tests.test_plain3 import Container
from tests.test_plain3_checks import DATA, MEMO, SCRIPT, Base, Box, script

try:
  from tests import test_engine_claude as engine
except ImportError:
  engine = None

RECORD = flow.RECORD_FILE
COLUMNS = ("kind", "text", "source", "applies_to", "basis", "status", *doubts.COLUMNS)
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
TYPES = '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'


def record(*rows):
  """The record file, one dict for each row."""
  out = io.StringIO()
  writer = csv.DictWriter(out, COLUMNS, restval="")
  writer.writeheader()
  writer.writerows(rows)
  return out.getvalue().encode()


def doubt(**fields):
  return {"kind": "doubt", "text": "Which load case governs?", "touches": "hard requirement",
          "status": "settled", "settled_by": 'spec.docx: "case B shall govern the design"',
          "redone": "all demands", **fields}


NO_DOUBT = doubt(text="no doubt arose", touches="neither", settled_by="", redone="")
FINE = record({"kind": "requirement", "text": "x", "source": "brief"}, NO_DOUBT)


def governs(source, parts="ALL", **fields):
  return {"kind": "governing", "source": source, "applies_to": parts, "status": "applies",
          "basis": "the deliverable must satisfy it", **fields}


def docx(body, **parts):
  """A Word file from its body and further parts, all as XML inside the root."""
  out = io.BytesIO()
  with zipfile.ZipFile(out, "w") as z:
    z.writestr("[Content_Types].xml", TYPES)
    z.writestr("word/document.xml",
               f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
    for name, xml in parts.items():
      z.writestr(f"word/{name}.xml", f'<w:{name} xmlns:w="{W}">{xml}</w:{name}>')
  return out.getvalue()


def run_(text, props=""):
  return f"<w:r>{f'<w:rPr>{props}</w:rPr>' if props else ''}<w:t>{text}</w:t></w:r>"


def para(*runs, style="", number=None):
  props = (f'<w:pStyle w:val="{style}"/>' if style else "") + (
      f'<w:numPr><w:ilvl w:val="{number}"/><w:numId w:val="1"/></w:numPr>'
      if number is not None else "")
  return f"<w:p><w:pPr>{props}</w:pPr>{''.join(runs)}</w:p>"


EDITED = docx(
    para(run_("The cover is "), '<w:ins w:id="1" w:author="Ann">' + run_("50 mm") + "</w:ins>",
         '<w:del w:id="2" w:author="Ann"><w:r><w:delText>40 mm</w:delText></w:r></w:del>',
         run_(" everywhere."), '<w:r><w:footnoteReference w:id="2"/></w:r>')
    + para('<w:commentRangeStart w:id="7"/>', run_("Use grade C30."),
           '<w:commentRangeEnd w:id="7"/><w:r><w:commentReference w:id="7"/></w:r>')
    + para(run_("Shown. "), run_("Secret ", "<w:vanish/>"), run_("value", "<w:vanish/>")),
    footnotes='<w:footnote w:id="0" w:type="separator"/><w:footnote w:id="2">'
              + para(run_("Except in pits.")) + "</w:footnote>",
    comments='<w:comment w:id="7" w:author="Bo">' + para(run_("Should be C40.")) + "</w:comment>")


def workbook():
  book = openpyxl.Workbook()
  sheet = book.active
  sheet.title = "Loads"
  for row in (["Item", "Load"], ["L-1", 5], ["L-2", "=B2*2"], ["L-3", 7]):
    sheet.append(row)
  sheet["B2"].comment = openpyxl.comments.Comment("Superseded by rev C", "Bo")
  sheet.row_dimensions[4].hidden = True
  hidden = book.create_sheet("Old")
  hidden.append(["Item", "Load"])
  hidden.append(["L-9", 1])
  hidden.sheet_state = "hidden"
  out = io.BytesIO()
  book.save(out)
  return out.getvalue()


def pdf(lines, note=""):
  """A one-page PDF that prints `lines`, with a text annotation."""
  body = b"BT /F1 10 Tf 14 TL 50 780 Td " + b" ".join(
      b"(" + x.encode().replace(b"(", rb"\(").replace(b")", rb"\)") + b") Tj T*"
      for x in lines) + b" ET"
  writer = pypdf.PdfWriter()
  page = writer.add_blank_page(600, 800)
  stream = generic.StreamObject()
  stream.set_data(body)
  name = generic.NameObject
  page[name("/Contents")] = writer._add_object(stream)  # pylint: disable=protected-access
  page[name("/Resources")] = generic.DictionaryObject({name("/Font"): generic.DictionaryObject({
      name("/F1"): generic.DictionaryObject({
          name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"),
          name("/BaseFont"): name("/Helvetica")})})})
  if note:
    page[name("/Annots")] = generic.ArrayObject([generic.DictionaryObject({
        name("/Type"): name("/Annot"), name("/Subtype"): name("/Text"),
        name("/Rect"): generic.ArrayObject([generic.FloatObject(x) for x in (50, 700, 70, 720)]),
        name("/Contents"): generic.TextStringObject(note)})])
    writer.add_attachment("extra.txt", b"attached words")
  out = io.BytesIO()
  writer.write(out)
  return out.getvalue()


class Unchanged(unittest.TestCase):

  def test_plain3_prompts_tools_and_scan(self):
    digest = lambda t: hashlib.sha256(t.encode()).hexdigest()
    with mock.patch.dict(os.environ, {"PLE_FLOW": "plain3"}):
      self.assertEqual(digest(flow.draft_prompt("TASK", "/app", "FOUND")), "b331423c6c4380e9ab38ed13877472d54e64479b8c26ca9756334cd9a6de07e4")
      with mock.patch.object(task_mcp, "PAGED", True), mock.patch.object(
          task_mcp, "INDIRECT_SERVERS", {}):
        self.assertEqual(digest(json.dumps(task_mcp.available_tools())), "99f350dbce4dc215eface1be3cd877afd0c56dce016f45718fc30f4783ea1841")
    self.assertEqual(digest(stages.check_findings(
        "C", "S", why="w", total=3, failed=1, lines=["a"], scan=["b"], removed=["c"])), "bc3b991d73a20e4fb821932ab2d7af6447121813af5a950ffaae31e7f3fb17b1")
    self.assertEqual(len(checks.scan(b"TOL = 1e-6\nx <= y + 1e-9\nabs(a-b) < 1e-9\n")), 3)

  def test_modes(self):
    for mode in ("v2", "plain", "plain2", "plain3", "plain4", "plain5"):
      with mock.patch.dict(os.environ, {"PLE_FLOW": mode}):
        self.assertEqual(flow.flow_mode(), mode)
    with mock.patch.dict(os.environ, {"PLE_FLOW": ""}):
      self.assertEqual(flow.flow_mode(), "plain4")  # the default
    with mock.patch.dict(os.environ, {"PLE_FLOW": "plain6"}):
      self.assertRaises(ValueError, flow.flow_mode)


class Rules(unittest.TestCase):

  def test_the_first_prompt(self):
    with mock.patch.dict(os.environ, {"PLE_FLOW": "plain4"}):
      text = " ".join(flow.draft_prompt("TASK", "/app").split())
    for words in ("never an allowance to design into", "no overlap and no gap", "about 1-2%",
                  "against every limit again", "void everything computed from it",
                  "no governing rule decides the case", "the requirement is NOT MET",
                  "not even conditionally or provisionally", "own rule of precedence",
                  "is itself the finding", "State plainly what the records do establish",
                  "build it by script from the output of list_clauses", "by which instrument", "what it covers",
                  "Report values unrounded", "Call list_clauses", *COLUMNS[6:],
                  "at most 1e-6, relative", RECORD, flow.BRIEF_FILE):
      self.assertIn(words, text)
    for words in ("no exemption, tolerance or skip", "pass, fail or inconclusive", "{",
                  "review.csv", "both ways", "stated_in"):
      self.assertNotIn(words, text)

  def test_an_epsilon_is_no_exemption(self):
    fine = (b"EPS = 1e-9\ndef near(a, b, tol=1e-9):\n  return abs(a - b) <= tol\n"
            b"ok = math.isclose(a, b, rel_tol=1e-9)\nok = x <= limit * (1 + 1e-6)\n"
            b"ok = x <= limit + EPS\n")
    self.assertEqual(checks.scan(fine, epsilon=True), [])
    self.assertGreater(len(checks.scan(fine)), 4)
    loose = (b"TOL = 0.05\nok = abs(a - b) < TOL\nok = x <= limit + 0.01\n"
             b"ok = math.isclose(a, b, rel_tol=0.01)\nok = np.isclose(a, b)\n"
             b"if item in skip:\n  continue\n")
    self.assertEqual(len(checks.scan(loose, epsilon=True)), 7)


class Doubts(unittest.TestCase):

  def why(self, *rows, ask=True):
    return [f.why for f in doubts.failures(record(*rows), ask)]

  def test_each_kind_of_failure(self):
    for row, words in (
        (doubt(status="open"), "still open"),
        (doubt(status=""), "still open"),
        (doubt(status="not settled"), "still open"),
        (doubt(status="unresolved"), "still open"),
        (doubt(settled_by=""), "is empty"),
        (doubt(settled_by="n/a", touches="final decision"), "is empty"),
        (doubt(settled_by="", touches=""), "is empty"),
        (doubt(settled_by="provisional value kept"), "by an assumption"),
        (doubt(settled_by="assumed, typical practice"), "by an assumption"),
        (doubt(settled_by="conservative reading"), "by an assumption"),
        (doubt(settled_by="the engineer said so"), "names no source"),
        (doubt(status="open", touches=""), "still open"),
        (doubt(status="open", needed="a test, by the laboratory"), "still open"),
        (doubt(status="not on file"), "`needed` does not name"),
        (doubt(status="not on file", needed="a test, by the lab", redone=""), "`redone`"),
        (doubt(status="Not on file", needed="a test, by the lab", settled_by="none"),
         "does not quote the rule"),
        (doubt(status="conflict", settled_by="spec.docx 1.2"), "precedence"),
        (dict(kind="number", text="limit 4", status="conditional"), "used or it is void"),
        (dict(kind="assumption", text="Fy is 250", status="contradicted"), "contradicts it"),
        (dict(kind="assumption", text="Fy is 250", status="contradicted by S-1",
              redone="none"), "contradicts it")):
      found = self.why(row, ask=False)
      self.assertEqual(len(found), 1, row)
      self.assertIn(words, found[0])

  def test_a_clean_record_passes(self):
    self.assertEqual(self.why(
        doubt(), NO_DOUBT,
        doubt(settled_by="assumed in clause 4.2 of the standard"),
        doubt(settled_by="computed: 4.2 kN/m2 * 3 m = 12.6 kN/m"),
        doubt(settled_by="", touches="neither"),
        doubt(settled_by="spec p. 4"),
        doubt(status="open", touches="neither", settled_by="", redone=""),
        doubt(status="conflict", settled_by='spec.docx: "the drawings take precedence"'),
        doubt(status="not on file", needed="a test on this item, by the laboratory"),
        dict(kind="number", text="limit 4", status="used"),
        dict(kind="assumption", status="holds"),
        dict(kind="assumption", status="not contradicted"),
        dict(kind="assumption", status="contradicted", redone="table 2 and the verdict")), [])

  def test_a_record_that_is_not_on_file(self):
    """Five open doubts, each with its missing fact named and disclosed, do not pass."""
    old = io.StringIO()
    names = ("kind", "text", "status", "touches", "settled_by", "redone", "missing", "stated_in")
    writer = csv.DictWriter(old, names, restval="")
    writer.writeheader()
    for n in range(5):
      writer.writerow({"kind": "doubt", "text": f"Which test governs lift {n}?",
                       "status": "open", "touches": "final decision",
                       "missing": "no test of this material", "stated_in": "memo, both cases"})
    found = doubts.failures(old.getvalue().encode())
    self.assertEqual([f.why for f in found], ["still open: it touches final decision"] * 5)

    held = [doubt(id=f"D{n}", text=f"Which test governs lift {n}?", status="not on file",
                  settled_by='spec.pdf 2.1: "a test of each material is required"',
                  needed="a test of the placed material, by the laboratory",
                  redone="the borrowed limits were taken out of the memo") for n in range(5)]
    number = {"kind": "number", "text": "limit 121.98 from the earlier test", "depends_on": "D3"}
    why = self.why(*held, {**number, "status": "used"})
    self.assertEqual(len(why), 1)
    self.assertIn("still used: limit 121.98", why[0])
    self.assertEqual(len(self.why(*held, number)), 1)
    self.assertEqual(self.why(*held, {**number, "status": "void"}), [])
    self.assertEqual(self.why(*held, {**number, "depends_on": "D33"}), [])
    self.assertEqual(self.why(*held), [])

  def test_no_doubt_at_all_is_asked_once(self):
    row = {"kind": "requirement", "text": "x"}
    self.assertIn("holds no doubt", self.why(row)[0])
    self.assertEqual(self.why(row, ask=False), [])
    self.assertEqual(len(doubts.failures(None)), 1)
    self.assertEqual(doubts.failures(b"\xff\x00,", ask=False), [])
    self.assertIn("row 2: Which load", doubts.failures(record(doubt(status="open")))[0].line())


class Clauses(unittest.TestCase):

  def ids(self, name, data):
    units, _ = register.units_of(name, data)
    return [u.id for u in units if not u.group]

  def test_docx(self):
    levels = "".join(
        f'<w:lvl w:ilvl="{n}"><w:start w:val="1"/><w:numFmt w:val="{kind}"/>'
        f'<w:lvlText w:val="{text}"/></w:lvl>'
        for n, kind, text in ((0, "decimal", "%1"), (1, "decimal", "%1.%2"),
                              (2, "lowerLetter", "(%3)")))
    cell = lambda t: f"<w:tc>{para(run_(t))}</w:tc>"
    data = docx(
        para(run_("General"), style="Heading1", number=0)
        + para(run_("The slab shall be level."), number=1)
        + para(run_("The slab shall be dry:"), number=1)
        + para(run_("at the edge"), number=2) + para(run_("in the middle"), number=2)
        + para(run_("Tests"), style="Heading1", number=0)
        + para(run_("Each pile shall be tested."), number=1)
        + "<w:tbl>" + "".join(f"<w:tr>{cell(a)}{cell(b)}</w:tr>" for a, b in (
            ("Property", "Limit"), ("Slump", "100"), ("Strength", "30"))) + "</w:tbl>",
        numbering=f'<w:abstractNum w:abstractNumId="0">{levels}</w:abstractNum>'
                  '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>')
    self.assertEqual(self.ids("p.docx", data), [
        "1.1", "1.2 (a)", "1.2 (b)", "2.1", "Slump", "Strength"])

  def test_pdf(self):
    data = pdf(["Procedure 7", "3.1 The bolt shall be tight.", "12 bolts were used",
                "2.5 mm thick plate", "(a) before noon", "R-12 Check the seal"])
    self.assertEqual(self.ids("p.pdf", data), ["3.1", "3.1 (a)", "R-12"])

  def test_sheets_and_text(self):
    self.assertEqual(self.ids("b.xlsx", workbook()), ["L-1", "L-2", "L-3", "L-9"])
    table = b"Title,,\nArea,Tag,Size\nA,P-1,3\nA,P-2,3\nB,P-3,4\n"
    self.assertEqual(self.ids("b.csv", table), ["P-1", "P-2", "P-3"])
    _, notes = register.units_of("t.csv", b"t,v\n0.1,2\n0.2,2\n0.3,2\n")
    self.assertIn("without a column that identifies", notes[0])
    text = b"# Plan\n## 1 Scope\n1.1 It shall fit.\n## Fire\nWalls resist fire.\n\n" \
           b"| ID | Need |\n|---|---|\n| R-1 | one |\n| R-2 | two |\n"
    self.assertEqual(self.ids("p.md", text), ["1.1", "Fire", "R-1", "R-2"])

  def test_the_tool_pages_and_is_noted(self):
    many = "".join(f"4.{n} The part number {n} shall be fitted with care.\n" for n in range(1, 600))
    box = Container({"/app/spec.txt": many.encode()})
    box.routes.update(register.routes(gate.Gate(box.session), box.reads))
    with mock.patch.object(task_mcp, "relay", box.relay):
      first = task_mcp.list_clauses("/app/spec.txt")[0]["text"]
      self.assertLess(len(first), taskbridge.LOG_CHARS)
      self.assertIn('Next part: list_clauses(path="/app/spec.txt", offset=', first)
      offset = int(first.rpartition("offset=")[2].rstrip(")]"))
      held = box.reads.files["/app/spec.txt"]["clauses"]
      self.assertEqual((len(held["units"]), held["seen"]), (599, [[1, offset - 1]]))
      while "SHORTENED" in first:
        first = task_mcp.list_clauses("/app/spec.txt", int(
            first.rpartition("offset=")[2].rstrip(")]")))[0]["text"]
      self.assertEqual(held["seen"], [[1, offset - 1]])
      self.assertEqual(box.reads.files["/app/spec.txt"]["clauses"]["seen"], [[1, 599]])
      self.assertRaises(ValueError, task_mcp.list_clauses, "/app/none.txt")

  def test_missing_rows(self):
    listed = {"/app/spec.docx": {"units": [
        {"id": "4", "text": "", "group": 1}, *({"id": x, "text": ""} for x in (
            "4.2", "4.2.1", "4.3 (a)", "5.1", "5.2", "Slump"))]},
              "/app/plan.md": {"units": [{"id": "4.2", "text": ""}]}}
    need = lambda **f: {"kind": "requirement", **f}
    rows = [need(source="spec.docx 4.2.1"), need(source="spec.docx, cl. 4.3(a)"),
            need(source="spec.docx section 5", status="does not apply"),
            need(source="spec", text="Slump at most 100"), {"kind": "number", "source": "4.2"}]
    left = register.missing(listed, rows)
    self.assertEqual({p: [u["id"] for u in us] for p, us in left.items()},
                     {"/app/spec.docx": ["4.2"], "/app/plan.md": ["4.2"]})
    self.assertEqual(register.missing(listed, rows + [need(source="clause 4.2")]), {})


  def test_only_applying_parts_are_demanded(self):
    unit = lambda x, **f: {"id": x, "text": "", **f}
    spec = [unit("PART 2"), unit("2.1", text="Walls, floors and roofs"), unit("PART 3"), unit("3.1"), unit("3.4"),
            unit("3.4 (a)"), unit("3.4 (b)"), unit("30.1"), unit("Table 3")]
    guide = [unit("Scope", depth=1), unit("Walls", depth=1), unit("Doors", depth=2),
             unit("R-1"), unit("Roof", depth=1), unit("R-2")]
    listed = {"/a/spec.pdf": {"units": spec}, "/a/guide.md": {"units": guide}}

    def ids(*rows):
      found = register.demands(listed, list(rows))
      return {p: [u["id"] for u in held["units"]] for p, held in found.wanted.items()}, found
    self.assertEqual(ids({"kind": "requirement", "source": "spec.pdf 3.1"})[0], {})
    for parts, want in (
        ("3.4", ["3.4", "3.4 (a)", "3.4 (b)"]), ("Section 3.4 (a); 2.1", ["2.1", "3.4 (a)"]),
        ("3.4 Field tests and Table 3", ["3.4", "3.4 (a)", "3.4 (b)", "Table 3"]),
        ("Walls, floors and roofs", ["2.1"]), ("Part 3", ["PART 3", "3.1", "3.4", "3.4 (a)", "3.4 (b)"]),
        ("3.1.B", ["3.1"]), ("ALL", [u["id"] for u in spec])):
      self.assertEqual(ids(governs("/a/spec.pdf", parts))[0], {"/a/spec.pdf": want}, parts)
    self.assertEqual(ids(governs("guide.md", "Walls"))[0],
                     {"/a/guide.md": ["Walls", "Doors", "R-1"]})
    out = governs("spec.pdf", "3.4", status="does not apply", basis="no such tests")
    self.assertEqual(ids(governs("spec.pdf", "Part 3"), out)[0],
                     {"/a/spec.pdf": ["PART 3", "3.1"]})
    self.assertEqual(ids(governs("spec.pdf"), out)[1].bare, [])
    self.assertEqual(ids(out | {"basis": ""})[1].bare, ["spec.pdf: 3.4"])
    self.assertEqual(ids(governs("spec.pdf", "3.4"), out | {"applies_to": "Part 3"})[0],
                     {"/a/spec.pdf": ["3.4", "3.4 (a)", "3.4 (b)"]})
    for row, words in ((governs("code.pdf"), "was not called"), (governs("spec.pdf", ""), "say"),
                       (governs("spec.pdf", "9.9"), "no listed unit")):
      wanted, found = ids(row)
      self.assertEqual(wanted, {})
      self.assertIn(words, found.notes[0])
    self.assertEqual(ids(governs("none"))[1].notes, [])


class Reader(unittest.TestCase):

  def setUp(self):
    self.box = Container({"/app/a.docx": EDITED, "/app/b.xlsx": workbook(), "/app/n.txt": b"hi\n",
                          "/app/c.pdf": pdf(["One line of text."], "Check this")})
    self.box.routes = {**self.box.routes, **documents.routes(
        gate.Gate(self.box.session), self.box.reads, True)}
    for target in (mock.patch.object(task_mcp, "PAGED", True),
                   mock.patch.object(task_mcp, "WHOLE", True),
                   mock.patch.object(task_mcp, "relay", self.box.relay)):
      target.start()
      self.addCleanup(target.stop)

  def read(self, path, **args):
    return task_mcp.read_document_paged(path, **args)[0]["text"]

  def left(self, path):
    return self.box.reads.left(self.box.reads.files[path])

  def test_word(self):
    text = self.read("/app/a.docx")
    last = text.splitlines()[-1]
    self.assertIn("1 comment, 2 tracked changes", last)
    self.assertIn('include="comments,tracked"', last)
    self.assertIn("1 footnote, 1 hidden item", last)
    self.assertIn("not checked: ", last)
    self.assertNotIn("40 mm", text)
    self.assertIn("1 of comments, 2 of tracked", self.left("/app/a.docx")[1])
    text = self.read("/app/a.docx", include="all")
    for words in ("The cover is [[tracked change 1, inserted by Ann: 50 mm]]"
                  "[[tracked change 2, deleted by Ann: 40 mm]] everywhere."
                  "[[footnote 1: Except in pits.]]",
                  'Use grade C30.[[comment 1, by Bo, on "Use grade C30.": Should be C40.]]',
                  "[[hidden item 1: Secret value]]"):
      self.assertIn(words, text)
    self.assertNotIn("NOT SHOWN", text)
    self.assertEqual(self.left("/app/a.docx"), (0.0, ""))

  def test_one_kind_does_not_stand_for_the_others(self):
    self.read("/app/a.docx", include="comments")
    share, what = self.left("/app/a.docx")
    self.assertGreater(share, 0)
    self.assertIn("2 of tracked", what)
    self.assertNotIn("comments", what)
    self.read("/app/a.docx", include="tracked")
    self.assertEqual(self.left("/app/a.docx")[0], 0)
    self.assertRaises(ValueError, self.read, "/app/a.docx", include="colours")

  def test_excel(self):
    last = self.read("/app/b.xlsx").splitlines()[-1]
    self.assertIn("1 comment, 2 hidden items, 1 formula", last)
    text = self.read("/app/b.xlsx", include="all")
    for words in ("[[comment 1, cell B2, by Bo: Superseded by rev C]]",
                  "[[hidden item 1, row(s) 4]]", '[[hidden item 2, the whole sheet "Old"]]'):
      self.assertIn(words, text)
    self.assertIn("=B2*2", text)
    self.assertEqual(self.left("/app/b.xlsx"), (0.0, ""))

  def test_pdf_and_text(self):
    self.assertIn("1 embedded file, 1 annotation", self.read("/app/c.pdf").splitlines()[-1]
                  .replace("1 annotation, 1 embedded file", "1 embedded file, 1 annotation"))
    text = self.read("/app/c.pdf", include="all")
    self.assertIn("Check this", text)
    self.assertIn("attached words", text)
    self.assertEqual(self.left("/app/c.pdf"), (0.0, ""))
    self.assertIn("nothing is left out", task_mcp.read_file_paged("/app/n.txt")[0]["text"])
    self.assertIn("NOT SHOWN", task_mcp.read_file_paged("/app/a.docx")[0]["text"])

  def test_what_cannot_be_read_is_said(self):
    with mock.patch.dict(dropped._LOOK, {"docx": mock.Mock(side_effect=KeyError("x"))}):  # pylint: disable=protected-access
      found = dropped.look("z.docx", EDITED + b" ")
    self.assertIn("not checked: every kind", dropped.line("z.docx", found, (), "r("))

  def test_tools(self):
    with mock.patch.object(task_mcp, "INDIRECT_SERVERS", {}):
      tools = {t["name"]: t for t in task_mcp.available_tools()}
    self.assertEqual(len(tools), len(task_mcp.TOOLS) + 1)
    self.assertIn("include", tools["read_document"]["inputSchema"]["properties"])
    self.assertIn("list_clauses", tools)


class Turns(Base):

  def go4(self, *turns, **kw):
    return self.go(*turns, PLE_FLOW="plain4", **kw)

  def kinds(self, calls):
    """What each prompt after the first is."""
    return ["gate" if "The job is not closed yet" in p else
            "compaction" if "conversation was compacted while" in p else
            "review" if "review it once against the brief" in p else
            "files" if "The harness opened the files the task asks for" in p else
            "repair" for _, p, _ in calls[1:]]

  def test_clean_work_is_one_turn(self):
    s, calls = self.go4({RECORD: FINE, SCRIPT: script()+b"", MEMO: b"done"}, session=Box(TASK))
    self.assertEqual(self.kinds(calls), ["repair"])  # a script without checks
    s, calls = self.go4({RECORD: FINE, SCRIPT: script("done"), MEMO: b"done"})
    self.assertEqual(len(calls), 1)
    self.assertIn("gate: passed", s.logs)

  def test_an_open_doubt_gets_one_turn(self):
    s, calls = self.go4(
        {RECORD: record(doubt(status="open")), SCRIPT: script("done"), MEMO: b"done"},
        {RECORD: record(doubt()), MEMO: b"done, redone"})
    self.assertEqual(self.kinds(calls), ["gate"])
    self.assertIn("row 2: Which load case governs? -- still open", calls[1][1])
    self.assertIn("redo every number", calls[1][1].lower())
    self.assertIn("gate: passed", s.logs)
    self.assertEqual(s.files[MEMO], b"done, redone")

  def test_at_most_two_gate_turns(self):
    bad = {RECORD: record(doubt(status="open")), SCRIPT: script("done"), MEMO: b"done"}
    s, calls = self.go4(bad)
    self.assertEqual(self.kinds(calls), ["gate", "gate"])
    self.assertIn("2 gate turn(s) were already sent", "\n".join(s.logs))
    _, calls = self.go4(bad, PLE_MAX_GATE_TURNS="1")
    self.assertEqual(self.kinds(calls), ["gate"])
    # the first runs over the budget, the second does not
    s, calls = self.go4(bad, costs=(50,))
    self.assertEqual(self.kinds(calls), ["gate"])
    self.assertIn("a further gate turn is left out", "\n".join(s.logs))

  def test_a_missing_doubt_section_is_asked_once(self):
    s, calls = self.go4({RECORD: record({"kind": "requirement", "text": "x"}),
                         SCRIPT: script("done"), MEMO: b"done"})
    self.assertEqual(self.kinds(calls), ["gate"])
    self.assertIn("holds no doubt", calls[1][1])

  def test_the_whole_order(self):
    fail = {RECORD: record(doubt(status="open")), SCRIPT: script("done"), MEMO: b"x"}
    broken = {**fail, DATA: b"{"}  # never a JSON file
    s, calls = self.go4(broken, *[{}] * 9, events=(1,))
    self.assertEqual(self.kinds(calls),
                     ["compaction", "gate", "gate", "repair", "files", "files"])
    self.assertIn("FAIL | done", calls[2][1])  # failing checks go with the gate
    self.assertIn("checks: after the work", "\n".join(s.logs))

  def test_the_reread_turn_after_the_first_needs_budget(self):
    s, calls = self.go4({RECORD: record(doubt(status="open")), SCRIPT: script("done"),
                         MEMO: b"done"}, {}, {}, events=(1, 0, 1), costs=(50,))
    self.assertEqual(self.kinds(calls), ["compaction", "gate"])
    self.assertIn("a further reread turn is left out", "\n".join(s.logs))

  def test_review_only_on_request(self):
    work = {RECORD: FINE, SCRIPT: script("done"), MEMO: b"done"}
    self.assertEqual(self.kinds(self.go4(work, PLE_REVIEW="1")[1]), ["review"])

  def test_register(self):
    units = [{"id": f"4.{n}", "text": "shall"} for n in range(1, 61)]

    def work(s):
      self.flow.reads.sources = {"/app/spec.docx": 9}
      self.flow.reads.clauses("/app/spec.docx", units, 1, 50)
      return {RECORD: record(governs("/app/spec.docx"), NO_DOUBT,
                             {"kind": "requirement", "source": "spec.docx 4.1"}),
              SCRIPT: script("done"), MEMO: b"done"}

    def fixed(s):
      self.flow.reads.clauses("/app/spec.docx", units, 51, 60)
      return {RECORD: record(governs("/app/spec.docx"), *({"kind": "requirement", "source": f"spec.docx {u['id']}"}
                               for u in units), NO_DOUBT)}
    s, calls = self.go4(work, fixed)
    self.assertEqual(self.kinds(calls), ["gate"])
    self.assertIn("49 unit(s) from list_clauses", calls[1][1])
    self.assertIn("- /app/spec.docx: 4.2 (shall)", calls[1][1])
    self.assertNotIn("spec.docx: 4.1 ", calls[1][1])
    self.assertIn("- and 24 more", calls[1][1])
    self.assertIn("units 51-60 of 60 not shown", calls[1][1])
    self.assertIn("gate: passed", s.logs)

  def test_documents_that_do_not_govern_are_not_demanded(self):
    units = [{"id": f"4.{n}", "text": "shall"} for n in range(1, 223)]

    def work(row):
      def turn(s):
        self.flow.reads.sources = {"/app/guide.pdf": 9, "/app/spec.docx": 9}
        self.flow.reads.clauses("/app/guide.pdf", units, 1, 150)
        self.flow.reads.clauses("/app/spec.docx", units, 1, 222)
        return {RECORD: record(row, NO_DOUBT, {"kind": "requirement", "source": "spec.docx 4.7"}),
                SCRIPT: script("done"), MEMO: b"done"}
      return turn
    for row in (governs("spec.docx", "4.7"), governs("none")):
      s, calls = self.go4(work(row))
      self.assertEqual(len(calls), 1)
      self.assertIn("gate: passed", s.logs)
    s, calls = self.go4(work(governs("spec.docx", "4.7; 4.8")))
    self.assertEqual(self.kinds(calls), ["gate", "gate"])
    self.assertIn("1 unit(s) from", calls[1][1])
    # a governing document that was never listed is mentioned, but is no reason for a turn
    s, calls = self.go4(work(governs("other.pdf", "2")))
    self.assertEqual(len(calls), 1)
    self.assertIn("list_clauses was not called for it", "\n".join(s.logs))

  def test_possible_exemptions_only_go_along(self):
    odd = script("done", head="near = abs(4 - 4.01) < 0.05\n")
    self.assertTrue(checks.scan(odd, epsilon=True))
    work = {RECORD: FINE, SCRIPT: odd, MEMO: b"done"}
    self.assertEqual(len(self.go4(work)[1]), 1)
    self.assertEqual(self.kinds(self.go(work, PLE_FLOW="plain3", PLE_REVIEW="0")[1]), ["repair"])
    _, calls = self.go4({**work, RECORD: record(doubt(status="open"))}, {RECORD: FINE})
    self.assertEqual(self.kinds(calls), ["gate"])
    self.assertIn("near = abs(4", calls[1][1])

  def test_no_governing_row_is_asked_once(self):
    def work(s):
      self.flow.reads.sources = {"/app/spec.docx": 9}
      return {RECORD: FINE, SCRIPT: script("done"), MEMO: b"done"}
    _, calls = self.go4(work)
    self.assertEqual(self.kinds(calls), ["gate"])
    self.assertIn("has no governing row", calls[1][1])
    self.assertIn("/app/spec.docx: never opened", calls[1][1])

  def test_lint_goes_with_the_gate(self):
    with mock.patch.object(flow.lint, "lint", return_value=["memo.md: odd"]):
      _, calls = self.go4({RECORD: record(doubt(status="open")), SCRIPT: script("done"),
                           MEMO: b"done"}, {RECORD: FINE})
    self.assertIn("- memo.md: odd", calls[1][1])

  def test_a_worse_gate_turn_is_undone_with_its_record(self):
    first = record(doubt(status="open"))
    s, calls = self.go4(
        {RECORD: first, SCRIPT: script("done"), MEMO: b"done"},
        {RECORD: FINE, MEMO: b"worse"}, {RECORD: FINE, MEMO: b"done well"})
    self.assertEqual(self.kinds(calls), ["gate", "gate"])
    self.assertIn("put the earlier files back", calls[2][1])
    self.assertIn("gate: the files were put back, and the record with them", s.logs)
    self.assertEqual(s.files[MEMO], b"done well")


@unittest.skipIf(engine is None, "serve.py needs its packages")
class Serve(unittest.TestCase):

  def test_the_switches(self):
    helper = engine.SolveTest()
    e = engine
    for mode, there in (("plain3", False), ("plain4", True)):
      _, calls, _ = helper.solve([([e.init(), e.result("Done.")], 0)] * 4, PLE_FLOW=mode)
      server = json.loads(calls[0].files["mcp.json"])["mcpServers"]["task"]
      self.assertEqual(server["env"]["TASK_PAGED"], "1")
      self.assertEqual("TASK_WHOLE" in server["env"], there)
      self.assertEqual("list_clauses" in calls[0].files["system.md"], there)


if __name__ == "__main__":
  unittest.main()
