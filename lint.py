"""Small text checks on the saved deliverables, passed to the plain3 review
and the plain4 gate.

Each one looks for a defect that shows in the text alone. A hit is only a
possible defect: the agent verifies it before it changes anything.
"""

from __future__ import annotations

import csv
import dataclasses
import io
import posixpath
import re
import zipfile
from typing import Iterable
from xml.etree import ElementTree

READ = (".csv", ".tsv", ".xlsx", ".xlsm", ".docx", ".md", ".txt")
MAX_EACH = 8  # findings of one kind
MAX_ALL = 30
MAX_BYTES = 20 << 20
MAX_CELLS = 200_000

_UNIT = r"(?:\s?(?:[A-Za-z%°µΩ][\w%°µΩ/²³·.\-]{0,9}|[\"']))?"
_NUMBER = r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d+|(?<=\d))(?:[eE][-+]?\d+)?"
_ONE = re.compile(rf"\s*[<>≤≥~$€£]?\s*{_NUMBER}{_UNIT}\s*")
_SEVERAL = re.compile(rf"\s*{_NUMBER}{_UNIT}"
                      r"(?:\s*(?:/|;|,|\||&|\+|\n|\band\b|\bor\b|\bto\b|–|-)\s*"
                      rf"{_NUMBER}{_UNIT})+\s*", re.I)
_DATE = re.compile(r"\s*(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4})\b.*", re.S)
_LABEL = re.compile(r"(?:\b(?:clause|section|sec\.|article|table)|§)\s*"
                    r"([A-Z]?\d+(?:\.\d+)+[a-z]?)", re.I)
_ROW = re.compile(r"\b(?:rows?|lines?)\s*#?\s*\d+(?:\s*(?:-|–|to|and|,)\s*\d+)*\b", re.I)
_HEAD_NEED = re.compile(r"requirement|clause|provision|obligation", re.I)
_HEAD_SOURCE = re.compile(r"source|document|reference|clause|section|citation|\bref\b", re.I)
_REGISTER = re.compile(r"register|requirement|compliance|traceab", re.I)
_LEFT = (
    re.compile(r"\[\s*(?:insert|enter|add|type|select|choose|specify|your|name|date|title|author"
               r"|company|client|project|address|number|value|tbd|tbc|xx+|_+)\b[^\]\n]{0,80}\]",
               re.I),
    re.compile(r"<\s*(?:insert|enter|your|select|specify|name of|date of)\b[^>\n]{0,80}>", re.I),
    re.compile(r"\{\{[^}\n]{1,80}\}\}"),
    re.compile(r"\b(?:TBD|TBC|TODO|FIXME|XXX+)\b"),
    re.compile(r"\blorem ipsum\b", re.I),
    re.compile(r"\binsert\s+(?:(?:the|your|a|an)\s+)?(?:name|date|title|value|number|project"
               r"|text|address|company|logo|here)\b", re.I),
    re.compile(r"\bclick (?:or tap )?(?:here )?to (?:enter|add)\b", re.I),
    re.compile(r"\b(?:editor|specifier|author|writer|drafter)(?:'s|’s|s)?\s+notes?\b"
               r"|\bnotes?\s+to\s+(?:the\s+)?(?:editor|specifier|author|writer|drafter)\b"
               r"|\bguidance\s+(?:note|text)\b", re.I),
    re.compile(r"\b(?:delete|retain|keep|remove|edit|revise)\s+(?:this|the following|either|one of)"
               r"\s+(?:\w+\s+){0,2}(?:paragraph|article|section|subparagraph|clause|option|note"
               r"|text|sentence)s?\b", re.I),
)


@dataclasses.dataclass
class Table:
  """Rows of cells: a CSV file, a sheet or a table in a Word file."""

  where: str
  rows: list[list[str]]


@dataclasses.dataclass
class Text:
  """What one deliverable holds."""

  tables: list[Table]
  lines: list[str]


def _docx(name: str, data: bytes) -> Text:
  w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
  with zipfile.ZipFile(io.BytesIO(data)) as z:
    if z.getinfo("word/document.xml").file_size > 50 << 20:
      raise ValueError("too large")
    raw = z.read("word/document.xml")
  if b"<!DOCTYPE" in raw[:2000]:
    raise ValueError("a document type declaration")
  body = ElementTree.fromstring(raw)

  def text(node) -> str:
    return "".join((x.text or "") if x.tag == w + "t" else " " for x in node.iter()
                   if x.tag in (w + "t", w + "tab", w + "br"))
  tables = [Table(f"{name}, table {n}", [
      ["\n".join(text(p) for p in cell.iter(w + "p")).strip() for cell in row.findall(w + "tc")]
      for row in table.findall(w + "tr")]) for n, table in enumerate(body.iter(w + "tbl"), 1)]
  return Text(tables, [t for p in body.iter(w + "p") if (t := text(p).strip())])


def _xlsx(name: str, data: bytes) -> Text:
  import openpyxl  # pylint: disable=g-import-not-at-top

  book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
  tables, cells = [], 0
  try:
    for sheet in book.worksheets:
      rows = []
      for row in sheet.iter_rows(values_only=True):
        rows.append(["" if v is None else str(v) for v in row])
        cells += len(row)
        if cells > MAX_CELLS:
          break
      tables.append(Table(f"{name}, sheet {sheet.title}", rows))
  finally:
    book.close()
  return Text(tables, [c for t in tables for r in t.rows for c in r if c])


def read(path: str, data: bytes) -> Text | None:
  """A deliverable's tables and lines; None for a type that is not looked at."""
  name, ext = posixpath.basename(path), posixpath.splitext(path.lower())[1]
  if ext not in READ or len(data) > MAX_BYTES:
    return None
  if ext == ".docx":
    return _docx(name, data)
  if ext in (".xlsx", ".xlsm"):
    return _xlsx(name, data)
  text = data.decode("utf-8-sig", "replace")
  if ext in (".csv", ".tsv"):
    rows = list(csv.reader(io.StringIO(text), delimiter="\t" if ext == ".tsv" else ","))
    return Text([Table(name, rows)], [c for r in rows for c in r if c])
  return Text([], [x for x in text.splitlines() if x.strip()])


def _short(text: str, most: int = 90) -> str:
  text = " ".join(text.split())
  return text if len(text) <= most else text[: most - 3] + "..."


def _header(table: Table) -> int:
  """The index of the first row with most of its cells filled."""
  width = max((sum(bool(c.strip()) for c in r) for r in table.rows), default=0)
  return next((n for n, r in enumerate(table.rows)
               if width and sum(bool(c.strip()) for c in r) >= max(2, width * .6)), 0)


def numbers(table: Table) -> list[str]:
  """Cells with several numbers in a column of single numbers."""
  out, top = [], _header(table)
  body = table.rows[top + 1 :]
  for col in range(max(map(len, table.rows), default=0)):
    cells = [(top + 2 + n, r[col].strip()) for n, r in enumerate(body)
             if col < len(r) and r[col].strip()]
    single = sum(len(c) < 80 and bool(_ONE.fullmatch(c)) for _, c in cells)
    if single < 3 or single < .7 * len(cells):
      continue
    head = table.rows[top][col] if col < len(table.rows[top]) else ""
    out += [f"{table.where}: row {n}, column {_short(head, 40) or col + 1} holds more than"
            f" one number: {_short(c, 50)!r}" for n, c in cells
            if len(c) < 80 and _SEVERAL.fullmatch(c)
            and not _ONE.fullmatch(c) and not _DATE.fullmatch(c)]
  return out


def is_register(table: Table) -> bool:
  """Whether a table lists requirements with their sources."""
  if len(table.rows) < 2:
    return False
  head = table.rows[_header(table)]
  need = [c for c in head if _HEAD_NEED.search(c)]
  source = [c for c in head if _HEAD_SOURCE.search(c)]
  return bool(need and source and (len(set(need) | set(source)) > 1
                                   or _REGISTER.search(table.where)))


def _plain(text: str) -> str:
  return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def unlisted(registers: list[Table], texts: Iterable[str], names: Iterable[str]) -> list[str]:
  """Sources used in `texts` that no row of the registers names."""
  cells = "\n".join(c for t in registers for r in t.rows for c in r)
  listed, whole = f" {_plain(cells)} ", "\n".join(texts)
  used, out = f" {_plain(whole)} ", []
  for name in dict.fromkeys(names):
    stem = _plain(posixpath.splitext(name)[0])
    if len(stem) < 6 or f" {stem} " not in used or f" {stem} " in listed:
      continue
    # a register often gives the document's number, not its file name
    codes = [w for w in stem.split() if len(w) > 2 and re.search(r"\d", w)]
    if not any(f" {c} " in listed for c in codes):
      out.append(f"{name} is used in the work, but no row of the requirement list names it")
  held = {x.lower() for x in re.findall(r"[A-Za-z]?\d+(?:\.\d+)+[a-z]?", cells)}
  labels = dict.fromkeys(m[0] for m in _LABEL.finditer(whole) if m[1].lower() not in held)
  seen = set()
  for label in labels:
    key = _plain(label)
    if key not in seen:
      seen.add(key)
      out.append(f"{_short(label, 40)!r} is cited in the work, but no row of the requirement"
                 " list has it")
  return out


def row_citations(name: str, text: Text, sources: Iterable[str]) -> list[str]:
  """References to a source by row number, which a changed file makes wrong."""
  stems = [s for s in (_plain(posixpath.splitext(n)[0]) for n in set(sources)) if len(s) > 5]
  hits = []
  for table in text.tables:
    if not table.rows:
      continue
    head = table.rows[_header(table)]
    cols = [n for n, c in enumerate(head) if _HEAD_SOURCE.search(c)]
    hits += [r[c] for r in table.rows for c in cols if c < len(r) and _ROW.search(r[c])]
  for line in text.lines:
    match = _ROW.search(line)
    if match:
      near = f" {_plain(line[max(0, match.start() - 90) : match.end() + 90])} "
      if any(f" {s} " in near for s in stems):
        hits.append(line)
  return [f"{name}: cites a row number, {_short(h)!r}; if the source prints a label there, cite"
          " the label" for h in dict.fromkeys(hits)]


def leftovers(name: str, text: Text) -> list[str]:
  """Placeholders and guidance to the author."""
  out = []
  for line in dict.fromkeys(text.lines):
    match = next((m for p in _LEFT if (m := p.search(line))), None)
    if match:
      start = max(0, match.start() - 30)
      out.append(f"{name}: template or guidance text left in, {_short(line[start:])!r}")
  return out


def _cap(found: list[str]) -> list[str]:
  found = list(dict.fromkeys(found))
  more = len(found) - MAX_EACH
  return found[:MAX_EACH] + ([f"and {more} more of the same kind"] if more > 0 else [])


def lint(files: dict[str, bytes], scripts: Iterable[str] = (),
         sources: Iterable[str] = ()) -> list[str]:
  """Possible defects in the deliverables.

  Args:
    files: The deliverables, by path.
    scripts: The text of the scripts the agent wrote.
    sources: The paths of the task's source files.
  """
  names = [posixpath.basename(p) for p in sources]
  texts: dict[str, Text] = {}
  for path, data in files.items():
    try:
      text = read(path, data)
    except Exception:  # pylint: disable=broad-exception-caught
      continue  # the file check reports a file that does not open
    if text:
      texts[posixpath.basename(path)] = text
  several, rows, left, registers, prose = [], [], [], [], list(scripts)
  for name, text in texts.items():
    listing = [t for t in text.tables if is_register(t)]
    registers += listing
    several += [x for t in text.tables for x in numbers(t)]
    rows += row_citations(name, text, names)
    left += leftovers(name, text)
    inside = {c for t in listing for r in t.rows for c in r}
    prose += [x for x in text.lines if x not in inside]
  missing = unlisted(registers, prose, names) if registers else []
  return (_cap(several) + _cap(missing) + _cap(rows) + _cap(left))[:MAX_ALL]
