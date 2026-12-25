"""The countable units of a source document, and which of them the record lacks (plain4).

`units_of` lists, by code, what a document numbers or labels: clauses and headings,
list items, table rows by their first column, sheet rows by their id column. The
agent gets the list from its `list_clauses` tool. Its record names the documents that
govern the work and which parts of them apply; `demands` takes from the lists the units
inside those parts, and `missing` finds the ones without a requirement row. No other
document is asked about. Nothing here knows what a document is about.
"""

from __future__ import annotations

import asyncio
import collections
import csv
import dataclasses
import io
import posixpath
import re
from typing import Any

import deliverables
import documents
import dropped
import gate
import installed
import sources
import taskbridge

# pylint: disable=protected-access
_named, _all, _child, _attr = (
    deliverables._named, deliverables._all, deliverables._child, deliverables._attr)

READ = (".docx", ".docm", ".pdf", ".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".md", ".txt")
MAX_UNITS = 3000  # of one document
MAX_LABEL = 80
SHOWN_TEXT = 110

_NUMBER = (r"(?:(?:Table|Figure|Note|Clause|Section|Article|Part|Annex|Appendix|Item|Step"
           r"|Rule|Requirement|Condition|Schedule)\s+)?(?:§+\s*)?"
           r"(?:[A-Z]{1,6}[.\-]?)?\d{1,4}[a-z]?(?:[.\-]\d{1,4}[a-z]?){0,6}")
# "4.2.1 The wall shall ...", "Table 3 - Loads", "R-12: ...", "(a) ...", "3) ..."
_LEAD = re.compile(
    rf"^\s*(?P<id>{_NUMBER}|(?:Annex|Appendix|Part|Schedule|Section)\s+[A-Z]"
    rf"|\((?:[a-z]{{1,2}}|[ivx]{{1,5}}|\d{{1,2}})\)|[a-zA-Z]\))"
    r"(?P<end>[.):]?)(?:\s*[\-–—:]\s+|\s+|$)(?P<text>.*)$")
_TOC = re.compile(r"(?:\.\s?){4,}\s*\d+\s*$|\t\d+\s*$")
_ID_HEAD = re.compile(
    r"(?i)^(?:.*\b(?:id|ref|reference|no|nr|number|tag|item|mark|clause|code|key|label"
    r"|section|step|rule|requirement|check|line)\b\.?|#)(?:\s*(?:no|nr|id|#)?\.?)$")
_UNIT_WORD = re.compile(
    r"^(?:mm|cm|m|km|in|ft|kg|g|t|N|kN|MN|Pa|kPa|MPa|GPa|psi|ksi|V|kV|A|kA|mA|W|kW|MW|VA|kVA"
    r"|MVA|Hz|kHz|h|hr|hrs|s|min|sec|ms|days?|weeks?|months?|years?|hours?|minutes?|°\w*|%"
    r"|x|×|°|to|of|and|or|per)\b(?!\.)")


@dataclasses.dataclass
class Unit:
  """One numbered or labelled piece of a document."""

  id: str
  kind: str  # clause, heading, item, row
  place: str
  text: str
  group: bool = False  # holds further numbered units: those need the rows
  depth: int = 0  # of a heading
  prose: bool = False  # text of its own follows a heading


def _flat(text: str) -> str:
  """Lower case, with one spelling of spaces, dashes and brackets."""
  text = re.sub(r"[§\s]+", " ", str(text).lower())
  return re.sub(r"\s*\(\s*", " (", re.sub(r"[‐-—]", "-", text)).strip()


def _norm(text: str) -> str:
  text = _flat(text)
  text = re.sub(r"^(?:clause|section|article|item|step)\s+(?=\S*\d)", "", text)
  return text.strip(" .:;()[]")


def _lead(line: str) -> tuple[str, str] | None:
  """The number or letter a line starts with, and the rest; None if it is no id."""
  match = _LEAD.match(line)
  if not match or _TOC.search(line):
    return None
  name, text = match["id"].strip(), match["text"].strip()
  bare = re.fullmatch(r"\d+(?:[.\-]\d+)*[a-z]?", name)
  if bare:
    if re.fullmatch(r"\d+", name) and not match["end"] and not (
        len(name) <= 2 and text[:1].isupper()):
      return None  # "250 kPa at the base", "12 bolts"
    if re.fullmatch(r"\d{4}-\d\d-\d\d|\d+-\d+", name) or _UNIT_WORD.match(text):
      return None  # a date, a range, a quantity
    if text and not re.match(r"[A-Z(\"'“‘\[]", text) and len(text.split()) < 4:
      return None
    if not text and not match["end"] and "." not in name:
      return None
  elif re.fullmatch(r"[A-Z]{1,6}[.\-]?\d.*", name) and not text:
    return None
  if not text and re.fullmatch(r"\d+\.\d+", name) and not match["end"]:
    return None  # a lone figure
  return name + (")" if match["end"] == ")" and not name.endswith(")") else ""), text


class _Collect:
  """Gathers units in order; letters and list numbers get their clause in front."""

  def __init__(self):
    self.units: list[Unit] = []
    self.clause = ""
    self.names: dict[str, int] = {}
    self.notes: list[str] = []

  def add(self, name: str, kind: str, place: str, text: str, depth: int = 0) -> None:
    name = " ".join(name.split())[:MAX_LABEL].strip()
    key = _norm(name)
    if not key:
      return
    if key in self.names:  # a page header, or a contents line and its clause
      old = self.units[self.names[key]]
      if kind != "row" and text[:1].isupper() and not old.text[:1].isupper():
        old.text, old.place = text, place
      return
    self.names[key] = len(self.units)
    self.units.append(Unit(name, kind, place, " ".join(text.split())[:400], depth=depth))

  def line(self, line: str, place: str, heading: int = 0, listed: bool = False) -> None:
    """One line of running text; `heading` is the depth of a heading."""
    line = line.strip()
    found = _lead(line)
    if found:
      name, text = found
      small = (re.fullmatch(r"\(?[a-zA-Z]{1,5}\)|\(?\d{1,3}\)", name)
               or listed and re.fullmatch(r"\d{1,3}", name))
      if small and not heading:
        self.add(f"{self.clause} {name}".strip(), "item", place, text)
      else:
        self.clause = name
        self.add(name, "heading" if heading else "clause", place, text, heading)
    elif heading and line:
      self.clause = line[:MAX_LABEL]
      self.add(line, "heading", place, "", heading)
    elif line and self.units and self.units[-1].kind == "heading":
      self.units[-1].prose = True

  def table(self, rows: list[list[str]], place: str, first: int = 1) -> None:
    """A table: one unit for each row under its header, by its id or first column."""
    rows = [[" ".join(str(c).split()) for c in row] for row in rows]
    filled = [(n, r) for n, r in enumerate(rows, first) if sum(map(bool, r)) >= 2]
    if len(filled) < 2:
      return
    # the header is the first row whose cells name columns, else the first row
    head = next((i for i, (_, r) in enumerate(filled[:30])
                 if any(_ID_HEAD.match(c) for c in r if c)
                 and sum(bool(re.search(r"[A-Za-z]", c)) for c in r) >= 2), 0)
    header, body = filled[head][1], filled[head + 1 :]
    width = max(len(r) for _, r in filled)
    cell = lambda r, c: r[c] if c < len(r) else ""

    def ids(c: int) -> float:
      """How well column `c` tells the rows apart; 0 when it holds plain values."""
      got = [cell(r, c) for _, r in body]
      full = [x for x in got if x]
      if not full or len(full) < .6 * len(got):
        return 0
      if sum(bool(re.fullmatch(r"-?\d*[.,]\d+(?:e-?\d+)?|\d{4}-\d\d-\d\d.*", x)) for x in full
             ) > len(full) / 3:
        return 0
      return len(set(full)) / len(full)

    named = [c for c in range(width) if _ID_HEAD.match(cell(header, c)) and ids(c) >= .8]
    column = named[0] if named else next((c for c in range(min(width, 3)) if ids(c) >= .8), None)
    if column is None:
      self.notes.append(f"{place}: {len(body)} rows without a column that identifies them;"
                        " not listed")
      return
    for n, row in body:
      name = cell(row, column)
      if name:
        self.add(name, "row", f"{place}, row {n}", " | ".join(
            c for i, c in enumerate(row) if i != column and c))

  def done(self) -> list[Unit]:
    """The units, with those that only hold others marked."""
    keys = [_norm(u.id) for u in self.units]
    parents = set()
    for key in keys:
      for i, c in enumerate(key):
        if c in ".- " and key[:i]:
          parents.add(key[:i])
    for i, (unit, key) in enumerate(zip(self.units, keys)):
      after = self.units[i + 1] if i + 1 < len(keys) else None
      follows = after and (after.kind != "heading" or after.depth > unit.depth)
      # a clause that says something of its own is not only the title of its parts
      title = not unit.prose and not re.search(r"[.;]$", unit.text) and (
          len(unit.text.split()) < 12)
      unit.group = unit.kind != "row" and title and (
          key in parents
          or unit.kind == "heading" and not unit.text and bool(follows))
    return self.units


# Word: automatic numbers are not in the text, so they are counted here.


def _roman(n: int) -> str:
  out = ""
  for value, sign in ((100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"),
                      (5, "v"), (4, "iv"), (1, "i")):
    while n >= value:
      out, n = out + sign, n - value
  return out


def _figure(n: int, style: str) -> str:
  if style in ("lowerLetter", "upperLetter"):
    text = chr(97 + (n - 1) % 26) * ((n - 1) // 26 + 1)
    return text.upper() if style == "upperLetter" else text
  if style in ("lowerRoman", "upperRoman"):
    return _roman(n).upper() if style == "upperRoman" else _roman(n)
  return f"{n:02d}" if style == "decimalZero" else str(n)


class _Numbers:
  """Word's automatic paragraph numbers."""

  def __init__(self, zf):
    names = set(zf.namelist())
    part = lambda n: (deliverables._xml(deliverables._read(zf, n), n) if n in names
                      else deliverables.ElementTree.Element("none"))
    levels: dict[str, dict[int, tuple[int, str, str]]] = {}
    root = part("word/numbering.xml")
    for a in _all(root, "abstractNum"):
      levels[_attr(a, "abstractNumId")] = {
          int(_attr(lvl, "ilvl") or 0): (
              int(_attr(_child(lvl, "start"), "val") or 1),
              _attr(_child(lvl, "numFmt"), "val") or "decimal",
              _attr(_child(lvl, "lvlText"), "val"))
          for lvl in _all(a, "lvl")}
    self.lists = {_attr(n, "numId"): (_attr(_child(n, "abstractNumId"), "val"), levels.get(
        _attr(_child(n, "abstractNumId"), "val"), {})) for n in _all(root, "num")}
    self.styles, self.based = {}, {}
    for style in _all(part("word/styles.xml"), "style"):
      key = _attr(style, "styleId")
      self.based[key] = _attr(_child(style, "basedOn"), "val")
      numbered = _child(style, "pPr", "numPr")
      if numbered is not None:
        self.styles[key] = (_attr(_child(numbered, "numId"), "val"),
                            _attr(_child(numbered, "ilvl"), "val"))
    self.counts: dict[str, dict[int, int]] = collections.defaultdict(dict)

  def of(self, p) -> str:
    """The number Word prints before a paragraph; "" for none or a bullet."""
    numbered = _child(p, "pPr", "numPr")
    style = _attr(_child(p, "pPr", "pStyle"), "val")
    num, level = "", ""
    for _ in range(12):  # a style may take its number from the one it is based on
      if style in self.styles:
        num, level = self.styles[style]
        break
      style = self.based.get(style, "")
      if not style:
        break
    if numbered is not None:
      num = _attr(_child(numbered, "numId"), "val") or num
      level = _attr(_child(numbered, "ilvl"), "val") or level
    key, levels = self.lists.get(num, ("", {}))
    at = int(level or 0)
    if at not in levels:
      return ""
    counts = self.counts[key]
    start, style, text = levels[at]
    counts[at] = counts.get(at, start - 1) + 1
    for deeper in [x for x in counts if x > at]:
      del counts[deeper]
    if style in ("bullet", "none"):
      return ""
    return re.sub(r"%(\d)", lambda m: _figure(
        counts.get(int(m[1]) - 1, levels.get(int(m[1]) - 1, (1,))[0]),
        levels.get(int(m[1]) - 1, (1, "decimal"))[1]), text).strip()


def _docx(data: bytes, out: _Collect) -> None:
  zf = deliverables._zip(data)
  main = deliverables._office_main(zf, "word/document.xml", "wordprocessingml.document.main")
  body = _child(deliverables._xml(deliverables._read(zf, main), main), "body")
  numbers, tables = _Numbers(zf), 0

  def walk(node) -> None:
    nonlocal tables
    for child in node:
      if _named(child, "p"):
        text, number = documents._para_text(child).strip(), numbers.of(child)
        lead = documents._para_lead(child)
        if text:
          out.line(f"{number} {text}" if number else text, "text", lead.count("#"),
                   bool(number))
      elif _named(child, "tbl"):
        tables += 1
        out.table([[" ".join(t for t in (documents._para_text(p).strip() for p in _all(tc, "p"))
                             if t) for tc in dropped._nearest(tr, "tc")]
                   for tr in dropped._nearest(child, "tr")], f"table {tables}")
      elif not _named(child, "sectPr"):
        walk(child)

  if body is not None:
    walk(body)


def _sheets(name: str, data: bytes, out: _Collect) -> None:
  doc = documents.open_document(name, data)
  try:
    for n in range(1, doc.count + 1):
      label, text = doc.get(n)
      rows = [(int(m[1]), line[m.end() :].split(" | ")) for line in text.split("\n")
              if (m := documents._ROW.match(line))]
      if rows:
        table = [[]] * (rows[-1][0] - rows[0][0] + 1)
        for at, cells in rows:
          table[at - rows[0][0]] = cells
        out.table(table, label, rows[0][0])
  finally:
    if doc.close is not None:
      doc.close()


def _lines(name: str, data: bytes, out: _Collect) -> None:
  """A PDF, Markdown or text file, line by line."""
  doc = documents.open_document(name, data)
  markdown = name.lower().endswith(".md")
  table: list[list[str]] = []
  tables = at = 0
  try:
    for n in range(1, doc.count + 1):
      label, text = doc.get(n)
      fenced = False
      for line in text.split("\n"):
        at += 1
        place = label.split(" (")[0] if doc.unit == "page" else f"line {at}"
        row = line.strip()
        if row.startswith("|") and row.count("|") >= 2:
          if not re.fullmatch(r"[|\s:\-]+", row):
            table.append(row.strip("|").split("|"))
          continue
        if table:
          tables += 1
          out.table(table, f"table {tables}")
          table = []
        fenced ^= markdown and row.startswith("```")
        if fenced:
          continue
        heading = re.match(r"#{1,6}\s+(.*)", row) if markdown else None
        depth = len(row) - len(row.lstrip("#")) if heading else 0
        row = re.sub(r"\*\*|__|`", "", heading[1].rstrip("# ") if heading else row)
        out.line(re.sub(r"^[-*+]\s+", "", row), place, depth,
                 markdown and not heading)
    if table:
      out.table(table, f"table {tables + 1}")
  finally:
    if doc.close is not None:
      doc.close()


def units_of(name: str, data: bytes) -> tuple[list[Unit], list[str]]:
  """The units of a document, and notes on what was not listed.

  The caller holds `documents.PDFIUM`.

  Raises:
    documents.Unreadable: If the file cannot be read.
  """
  out, ext = _Collect(), posixpath.splitext(name.lower())[1]
  kind = dropped.format_of(name, data) if data else ""
  try:
    if kind == "docx":
      _docx(data, out)
    elif kind in ("xlsx", "xls"):
      _sheets(name, data, out)
    elif not kind and ext in (".csv", ".tsv"):
      text = deliverables._decode(data)
      try:
        style: Any = csv.Sniffer().sniff(text[:20_000], ",;\t|")
      except csv.Error:
        style = "excel-tab" if ext == ".tsv" else "excel"
      out.table(list(csv.reader(io.StringIO(text), style)), "file")
    else:
      _lines(name, data, out)
      if kind == "pdf":
        out.notes.append("rows of a PDF table are listed only when they start with a number or"
                         " a code: add the other rows yourself")
  except deliverables.Unreadable as exc:
    raise documents.Unreadable(str(exc)) from None
  units = out.done()
  if len(units) > MAX_UNITS:
    out.notes.append(f"only the first {MAX_UNITS:,} of {len(units):,} units are listed")
  return units[:MAX_UNITS], out.notes


def page(path: str, units: list[Unit], notes: list[str], offset: int = 1) -> tuple[str, int]:
  """The list from unit `offset` on, in one tool result, and the last one shown."""
  most = sum(not u.group for u in units)
  head = (f"{path}: {len(units)} units, {most} besides the groups, which only hold others."
          " In a governing document, those inside the parts that apply need a row in your"
          " record." + "".join(f"\n({x})" for x in notes[:12])
          + "\nid | kind | place | text")
  room, lines, end = taskbridge.PAGE_TEXT - len(head) - 500 - len(path), [], offset - 1
  for unit in units[offset - 1 :]:
    line = " | ".join((unit.id, "group" if unit.group else unit.kind, unit.place,
                       unit.text[:SHOWN_TEXT] + ("..." if len(unit.text) > SHOWN_TEXT else "")))
    if room < len(line) + 1:
      break
    lines.append(line)
    room, end = room - len(line) - 1, end + 1
  body = head + "\n" + "\n".join(lines)
  if not units:
    return (f"{path}: no numbered clause, labelled row or heading was found by code. Read the"
            " document and list its requirements yourself."
            + "".join(f"\n({x})" for x in notes[:12])), 0
  if end < len(units):
    body += taskbridge.shortened(
        f"units {offset}-{end} of {len(units)}",
        taskbridge.next_call("list_clauses", path=path, offset=end + 1))
  return body, end


def routes(checks: gate.Gate, reads: Any) -> dict[str, Any]:
  """The relay route of the `list_clauses` tool, for `gate.GateRelay`."""

  def find(path: str, data: bytes) -> tuple[list[Unit], list[str]]:
    with documents.PDFIUM:
      return units_of(path, data)

  async def clauses(fields: dict[str, Any]) -> dict[str, Any]:
    path = str(fields.get("path") or "").strip()
    offset = taskbridge.positive_int(fields.get("offset") or 1, 1)
    try:
      if not path:
        raise ValueError("give the path of the document")
      data, reason = await checks.fetch(path)
      if data is None:
        raise ValueError(reason or "there is no file there")
      units, notes = await asyncio.to_thread(find, path, data)
      if units and offset > len(units):
        raise ValueError(f"offset {offset} is past the end: there are {len(units)} units")
      text, end = page(path, units, notes, offset)
    except Exception as exc:  # pylint: disable=broad-exception-caught
      await installed.log(checks.session, f"list_clauses {path}: failed: {exc}"[:500])
      return {"ok": False, "error": f"{path}: {exc}"[:500]}
    if not reads.paused:
      reads.clauses(path, [{"id": u.id, "text": u.text[:80], **({"group": 1} if u.group else {}),
                            **({"depth": u.depth} if u.depth else {})}
                           for u in units], offset, end)
      await reads.save()
    await installed.log(checks.session, f"list_clauses {path}: {len(units)} unit(s),"
                        f" shown {offset}-{end}")
    return {"ok": True, "text": text}

  return {"tools/clauses": clauses}


# The comparison with the record.

_NOT = re.compile(r"\b(?:does not apply|do not apply|not applicable|n/?a|not relevant)\b", re.I)


_ALL = re.compile(r"(?:all|whole|entire|everything|\*)(?:\s+(?:of\s+)?(?:it|the|its|parts?"
                  r"|clauses?|sections?|units?|items?|rows?|document))*[\s.]*", re.I)
_PART_ID = re.compile(rf"(?:{_NUMBER}|(?:Annex|Appendix|Part|Schedule|Section)\s+[A-Z]\b)"
                      r"(?:\s*\((?:[a-z]{1,2}|[ivx]{1,5}|\d{1,2})\))*", re.I)


def _within(units: list[dict[str, Any]], part: str) -> set[int]:
  """The positions of the units that a part of the document holds, itself included."""
  keys, out = [_norm(u["id"]) for u in units], set()

  def under(name: str) -> None:
    for i, key in enumerate(keys):
      if key == name:
        out.add(i)
        depth = units[i].get("depth")
        for j in range(i + 1, len(units)) if depth else ():
          if 0 < units[j].get("depth", 0) <= depth:
            break
          out.add(j)
      elif key.startswith(name) and key[len(name)] in ".- ":
        out.add(i)

  found = _PART_ID.match(part.strip())
  names = [_norm(part), _norm(found[0]) if found else ""]
  for name in dict.fromkeys(n for n in names if n):
    under(name)
    # "Part 3" holds 3.1, and "Annex B" holds B.1
    bare = re.fullmatch(r"(?:part|chapter|division) (\d+)|(?:part|annex|appendix) ([a-z])", name)
    if bare:
      under(bare[1] or bare[2])
    if out:
      return out
  title = _flat(part)
  if len(title) > 5:
    for unit in units:
      if _flat(unit.get("text", "")).startswith(title):
        under(_norm(unit["id"]))
  above = _norm(found[0]) if found else ""
  while not out and re.search(r"[. ]", above):
    # a part finer than the list: the unit that holds it
    above = re.sub(r"[. ][^. ]*$", "", above)
    out.update(i for i, key in enumerate(keys) if key == above)
  return out


def named_in(source: str, paths: Any) -> list[str]:
  """The documents that a cell names: by path, else by file name, else without ending."""
  low = _flat(source)
  for name in (lambda p: p, posixpath.basename,
               lambda p: posixpath.splitext(posixpath.basename(p))[0]):
    hits = [p for p in paths if re.search(
        rf"(?<![\w.\-]){re.escape(_flat(name(p)))}(?![\w\-]|\.\w)", low)]
    if hits:
      return hits
  return []


@dataclasses.dataclass
class Demands:
  """What the governing rows of the record ask of its requirement rows."""

  named: int  # governing rows, one that says "none" included
  wanted: dict[str, dict[str, Any]]  # the units that need a row, by document
  whole: set[str]  # documents of which a part was not found, or that apply as a whole
  bare: list[str]  # parts said not to apply, without a reason
  notes: list[str]  # what keeps the comparison from being made


def _has_row(path: str, part: str, rows: list[dict[str, str]]) -> bool:
  """Whether a requirement row for a document names a part, by its number if it has one."""
  number = re.search(r"\d+(?:[.\-]\d+)*[a-z]?", part, re.I)
  key = _norm(number[0] if number else part)
  return bool(key) and any(
      _holds(_flat(" ".join(r.get(k, "") for k in ("source", "id", "clause", "text"))), key)
      for r in rows if re.match(r"req|clause", r.get("kind", "").lower())
      and named_in(r.get("source", ""), [path]))


def demands(listed: dict[str, dict[str, Any]], rows: list[dict[str, str]],
            loose: bool = False) -> Demands:
  """The units inside the parts that the record's governing rows mark as applying.

  A governing row has the document in `source`, the parts in `applies_to` and the reason
  in `basis`. Where parts lie inside each other, the smaller one decides.

  Args:
    listed: As for `missing`.
    rows: The record's rows.
    loose: Leaves out notes that the agent can do nothing about (plain5): a document that
      list_clauses cannot read, and a part whose name code did not find in the list although
      the list was read to its end or a requirement row covers the part.
  """
  mine = [r for r in rows if r.get("kind", "").lower().startswith("govern")]
  out = Demands(len(mine), {}, set(), [], [])
  marks: dict[str, list[tuple[set[int], bool]]] = {}
  for row in mine:
    source, parts = row.get("source", ""), row.get("applies_to", "").strip()
    applies = not _NOT.search(row.get("status", ""))
    if not applies and not re.search(r"\w", row.get("basis", "")):
      out.bare.append(f"{source}: {parts or 'ALL'}")
    if not applies and (not parts or _ALL.fullmatch(parts)):
      continue
    paths = named_in(source, listed)
    if not paths:
      ends = re.search(r"\.\w{2,4}\b", source)
      if applies and ends and not (loose and not any(
          x in READ for x in re.findall(r"\.\w{2,4}\b", source.lower()))):
        out.notes.append(f"{source}: list_clauses was not called for it")
      continue
    if not parts:
      out.notes.append(f"{source}: `applies_to` does not say which parts apply")
      continue
    for path in paths:
      units = listed[path]["units"]
      if _ALL.fullmatch(parts):
        marks.setdefault(path, []).append((set(range(len(units))), True))
        out.whole.add(path)
        continue
      # a heading may itself hold a comma or an "and"
      one = any(_flat(parts) in (_flat(u["id"]), _flat(u.get("text", ""))) for u in units)
      for part in [parts] if one else re.split(r"[;,&\n]|\band\b", parts):
        if not re.search(r"\w", part):
          continue
        held = _within(units, part)
        if held:
          marks.setdefault(path, []).append((held, applies))
        elif applies and loose and (_has_row(path, part, rows) or not sources.gaps(
            listed[path].get("seen") or [], listed[path].get("total") or 1)):
          continue
        elif applies:
          out.whole.add(path)
          out.notes.append(f"{path}: no listed unit is called \"{part.strip()[:60]}\"")
  for path, held in marks.items():
    units = [u for i, u in enumerate(listed[path]["units"]) if any(
        yes for _, yes in sorted((m for m in held if i in m[0]),
                                 key=lambda m: (len(m[0]), not m[1]))[:1])]
    if units:
      out.wanted[path] = {**listed[path], "units": units}
  return out


def _holds(text: str, key: str) -> bool:
  """Whether `text`, normalised, names the unit `key` and not a part of a longer id."""
  return re.search(rf"(?<![\w.\-]){re.escape(key)}(?![\w]|[.\-]\w)", text) is not None


def missing(listed: dict[str, dict[str, Any]], rows: list[dict[str, str]],
            wanted: dict[str, dict[str, Any]] | None = None) -> dict[str, list[dict[str, Any]]]:
  """The units that have no requirement row in the record, by document.

  A row counts for a unit when its source or text names the unit's id. When the row
  names one of the listed documents, it counts for that document alone. A row that
  says that a whole section does not apply covers what the section holds.

  Args:
    listed: For each document, `units` and `seen` as `sources.Reads.clauses` keeps them.
    rows: The record's rows.
    wanted: The units that need a row, as `demands` gives them; all of them if None.
  """
  needs = [r for r in rows if re.match(r"req|clause", r.get("kind", "").lower())]
  names = {path: {_flat(posixpath.basename(path)),
                  _flat(posixpath.splitext(posixpath.basename(path))[0])} for path in listed}
  texts = []
  for row in needs:
    low = _flat(" ".join(row.get(k, "") for k in ("source", "id", "clause")))
    texts.append((
        low, _flat(row.get("text", "")),
        {p for p, both in names.items() if any(n in low for n in both)},
        bool(_NOT.search(" ".join(row.get(k, "") for k in ("status", "applies_to", "basis"))))))
  out = {}
  for path, held in (listed if wanted is None else wanted).items():
    mine = [t for t in texts if not t[2] or path in t[2]]
    # the document's own name must not stand for a number that it happens to hold
    strip = lambda text, p=path: re.sub("|".join(
        re.escape(n) for n in sorted(names[p], key=len, reverse=True)), " ", text)
    mine = [(strip(a), b, no) for a, b, _, no in mine]
    left = []
    for unit in held.get("units") or []:
      if unit.get("group"):
        continue
      key = _norm(unit["id"])
      above = [key[:i] for i, c in enumerate(key) if c in ". " and key[:i]]
      if not any(_holds(a, key) or len(key) > 3 and _holds(b, key)
                 or no and any(_holds(a, up) for up in above) for a, b, no in mine):
        left.append(unit)
    if left:
      out[path] = left
  return out
