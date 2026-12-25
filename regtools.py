"""Two tools for registers, schedules and lists of requirements (plain5).

`register_rows` writes a CSV with one row for each unit that `list_clauses` finds in a
document, for the agent to fill in. `compare_register` lists the ids, clauses, document
names and figures that the other files hold and the register does not, and the reverse.
Both work on text alone: they report differences, correct nothing and do not know which
of them matter.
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

import documents
import gate
import installed
import lint
import register
import taskbridge

COLUMNS = ("source", "clause", "place", "requirement", "applies", "item", "value", "unit",
           "basis")
MAX_FILES = 60
MAX_BYTES = 40 << 20  # of one file
MAX_SHOWN = 25  # differences of one kind in the tool's answer; the file holds all
MAX_FACTS = 20_000  # of one file

_UNITS = (
    "mm² mm2 cm² cm2 m² m2 ft² ft2 in² in2 sf sq.ft mm³ mm3 cm³ cm3 m³ m3 ft³ ft3 mm cm km µm um"
    " m in ft yd mil gauge ga kg/m³ kg/m3 kg/m kg mg g lb/ft³ lb/ft lbs lb pcf plf psf psi ksi"
    " kip kips klf ksf tonnes tonne tons ton t N/mm² N/mm2 N/mm N/m kN/m² kN/m2 kN/m kNm kN·m"
    " kN-m kN MN Nm N·m N kPa MPa GPa Pa mbar bar mV kV V µA mA kA A mW kW MW W kVA MVA VA kvar"
    " kWh MWh Wh Hz kHz MHz dB dBA lux lx lm °C °F K °/m deg ° % ohm ohms Ω kΩ MΩ mΩ L/s L/min"
    " l/s l/min m³/h m3/h m³/s m3/s m/s² m/s2 m/s mm/s mm/h km/h mph ft/s fpm cfm gpm gal L ml"
    " ms s sec min hours hour hrs hr h days day weeks week months month years year rpm ppm ppb"
    " pH AWG kcmil BTU/h Btu/h BTU Btu W/m²K W/m2K W/mK W/m² W/m2 J kJ MJ GJ").split()
_UNIT = "|".join(re.escape(u) for u in sorted(set(_UNITS), key=len, reverse=True))
_FIGURE = r"(?<![\w.,])[-+±]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_VALUE = re.compile(rf"({_FIGURE})[ \-]?({_UNIT})(?![\w²³/])")
_NUMBER = re.compile(rf"[<>≤≥~]?\s*({_FIGURE})")
_FILE = re.compile(r"[\w\-]+(?:\.[\w\-]+)*\.(?:pdf|docx?|xls[xm]?|csv|tsv|md|txt|eml|pptx?|dxf|dwg"
                   r"|ifc|xml|json)\b", re.I)
_CLAUSE = re.compile(
    r"(?:\b(clause|section|table|figure|annex|appendix|article|schedule|part|condition|item"
    r"|note|cl\.|sec\.|fig\.)\s*|(§+)\s*)"
    r"((?:[A-Z][.\-]?)?\d+(?:[.\-]\d+)*(?:\([a-z0-9]{1,3}\))*|[A-Z]\b(?![\w'’]))", re.I)
_CODE = re.compile(r"(?<![\w.\-])(?=[A-Z0-9.\-]*\d)[A-Z][A-Z0-9]*(?:[.\-][A-Z0-9]+)*(?!\w)")
_SPELLED = {"cl.": "clause", "sec.": "section", "fig.": "figure", "§": "section"}
_SAME_UNIT = {"²": "2", "³": "3", "·": "", "Ω": "ohm", "ohms": "ohm", "lbs": "lb", "kips": "kip",
              "hours": "h", "hour": "h", "hrs": "h", "hr": "h", "sec": "s", "days": "day",
              "weeks": "week", "months": "month", "years": "year", "tonnes": "t", "tonne": "t",
              "tons": "ton", "kN-m": "kNm", "µ": "u", "l/s": "L/s", "l/min": "L/min"}
KINDS = {"document": "document names", "clause": "clauses, tables and sections",
         "id": "ids and codes", "value": "figures with a unit"}


@dataclasses.dataclass
class Fact:
  """Something that a text states and that code can compare."""

  kind: str  # a key of KINDS
  shown: str  # as printed
  where: str
  line: str


def _unit(text: str) -> str:
  if text in _SAME_UNIT:
    return _SAME_UNIT[text]
  for old in ("²", "³", "·", "µ"):
    text = text.replace(old, _SAME_UNIT[old])
  return text


def _value(number: str, unit: str) -> str:
  return f"{float(number.replace(',', '').lstrip('+±')):g} {_unit(unit)}"


def facts(line: str, where: str) -> dict[str, Fact]:
  """What one line of a text states, by a key that does not depend on spelling."""
  out: dict[str, Fact] = {}
  short = " ".join(line.split())[:160]

  def note(kind: str, key: str, shown: str) -> None:
    out.setdefault(f"{kind}:{key}", Fact(kind, " ".join(shown.split()), where, short))

  def named(m: re.Match) -> str:
    note("document", posixpath.splitext(m[0].lower())[0], m[0])
    return " "

  def cited(m: re.Match) -> str:
    word = (m[1] or "§").lower()
    if len(m[3]) == 1 and m[3].islower():
      return m[0]  # "part a", "item s"
    note("clause", f"{_SPELLED.get(word, word)} {m[3].lower()}", m[0])
    return " "

  # each kind is taken out before the next, so that a part of a name is not an id
  line = _CLAUSE.sub(cited, _FILE.sub(named, line))
  for m in _VALUE.finditer(line):
    note("value", _value(m[1], m[2]), m[0])
  for m in _CODE.finditer(line):
    note("id", re.sub(r"[.\-/]", "-", m[0].lower()), m[0])
  return out


def _pages(path: str, data: bytes) -> list[tuple[str, str]]:
  """A file's lines, each with its page, sheet or part."""
  with documents.PDFIUM:
    doc = documents.open_document(path, data)
    try:
      units = [doc.get(n) for n in range(1, doc.count + 1)]
    finally:
      if doc.close is not None:
        doc.close()
  return [(label, x) for label, text in units for x in text.splitlines() if x.strip()]


def of_file(path: str, data: bytes) -> tuple[dict[str, Fact], str]:
  """The facts of a file, and its text for looking up a number.

  Table cells count as one line by row. Where a table has a column for the unit, the plain
  numbers of the row take it; where a column holds clauses, a bare number in it is one.

  Raises:
    documents.Unreadable: If code cannot read it.
  """
  name, out, lines = posixpath.basename(path), {}, []
  if path.lower().endswith((".csv", ".tsv", ".xlsx", ".xlsm")):
    pages = []  # its rows are read as cells below
  else:
    pages = _pages(path, data)
  for where, line in pages:
    lines.append(line)
    for key, fact in facts(line, f"{name}, {where}").items():
      out.setdefault(key, fact)
    if len(out) > MAX_FACTS:
      break
  try:
    text = lint.read(path, data)
  except Exception as exc:  # pylint: disable=broad-exception-caught
    if not pages:
      raise documents.Unreadable(f"it does not open ({str(exc)[:120]})") from None
    text = None
  if text is None and not pages:
    raise documents.Unreadable("it has no text, or is too large")
  for table in text.tables if text else []:
    top = lint._header(table)  # pylint: disable=protected-access
    head = [c.strip().lower() for c in table.rows[top]] if table.rows else []
    units = [i for i, c in enumerate(head) if re.search(r"\bunits?\b|\buom\b", c)]
    numbered = [i for i, c in enumerate(head) if re.search(r"clause|section|provision", c)]
    for n, row in enumerate(table.rows, 1):
      line, where = " | ".join(c for c in row if c), f"{table.where} row {n}"
      lines.append(line)
      for key, fact in facts(line, where).items():
        out.setdefault(key, fact)
      if n <= top + 1 or len(out) > MAX_FACTS:
        continue
      unit = next((row[i].strip() for i in units if i < len(row) and row[i].strip()), "")
      for i, cell in enumerate(row):
        number = _NUMBER.fullmatch(cell.strip())
        if number and unit and re.fullmatch(_UNIT, unit) and i not in numbered:
          out.setdefault("value:" + _value(number[1], unit),
                         Fact("value", f"{cell.strip()} {unit}", where, line[:160]))
        if i in numbered and re.fullmatch(r"(?:[A-Z][.\-]?)?\d+(?:[.\-]\d+)+", cell.strip()):
          out.setdefault("clause:clause " + cell.strip().lower(),
                         Fact("clause", cell.strip(), where, line[:160]))
  return out, "\n".join(lines).lower()


def _holds(key: str, facts_: dict[str, Fact], text: str) -> bool:
  """Whether a file states a fact, in any of the ways it can be written."""
  if key in facts_:
    return True
  kind, _, what = key.partition(":")
  if kind == "clause":  # "4.2" in one, "clause 4.2" or "section 4.2" in the other
    word, _, number = what.partition(" ")
    near = r"\b" + re.escape(word) + r"\s+" if len(number) == 1 or number.isdigit() else ""
    return re.search(rf"(?<![\w.\-]){near}{re.escape(number)}(?![\w]|[.\-]\d)", text) is not None
  if kind == "document":
    return re.search(rf"(?<![\w\-]){re.escape(what)}(?![\w\-])", text) is not None
  if kind == "id":
    loose = re.escape(what).replace(r"\-", r"[.\-/ ]?")
    return re.search(rf"(?<!\w){loose}(?!\w)", text) is not None
  return False


def compare(path: str, held: dict[str, tuple[dict[str, Fact], str]],
            package: list[str]) -> tuple[list[tuple[str, Fact]], list[tuple[str, Fact]]]:
  """What the package has and the register lacks, and what only the register has.

  Args:
    path: The register.
    held: What `of_file` gives, by file.
    package: The files whose facts belong in the register. The other files only show where a
      fact of the register may come from.
  """
  mine, text = held[path]
  lacks: dict[str, Fact] = {}
  own = posixpath.splitext(posixpath.basename(path).lower())[0]
  for other in package:
    for key, fact in held[other][0].items():
      if key != f"document:{own}" and key not in lacks and not _holds(key, mine, text):
        lacks[key] = fact
  others = [v for p, v in held.items() if p != path]
  names = {posixpath.splitext(posixpath.basename(p).lower())[0] for p in held}
  extra = [(key, fact) for key, fact in mine.items() if others
           and not any(_holds(key, f, t) for f, t in others)
           and not (fact.kind == "document" and key.partition(":")[2] in names)]
  return list(lacks.items()), extra


def report(path: str, package: list[str], lacks: list[tuple[str, Fact]],
           extra: list[tuple[str, Fact]], unread: list[str], full: str) -> str:
  """The tool's answer: the first differences of each kind."""
  parts = [f"{path} compared with {len(package)} file(s) of the package: "
           + ", ".join(posixpath.basename(p) for p in package[:12])
           + (" ..." if len(package) > 12 else "")]
  for title, found in (("In the package, not in the register", lacks),
                       ("In the register, not in any other file read", extra)):
    parts.append(f"\n{title}: {len(found)}")
    kinds = collections.defaultdict(list)
    for _, fact in found:
      kinds[fact.kind].append(fact)
    for kind, name in KINDS.items():
      rows = kinds.get(kind, [])
      if rows:
        parts.append(f"{name} ({len(rows)}):")
        parts += [f"- {f.shown[:60]} [{f.where[:70]}] {f.line[:90]}" for f in rows[:MAX_SHOWN]]
        if len(rows) > MAX_SHOWN:
          parts.append(f"- and {len(rows) - MAX_SHOWN} more")
  if unread:
    parts.append("\nNot compared, code could not read them: " + "; ".join(unread[:10]))
  parts.append(f"\nAll differences are in {full}. This compares text only: a value given in"
               " another unit or wording shows up although it agrees, and a picture is not read."
               " Decide on each line; the tool changes nothing.")
  text = "\n".join(parts)
  if len(text) > taskbridge.PAGE_TEXT:
    text = text[: taskbridge.PAGE_TEXT - 200] + f"\n[cut here; the rest is in {full}]"
  return text


def _csv(rows: list[tuple[Any, ...]]) -> bytes:
  out = io.StringIO()
  csv.writer(out, lineterminator="\n").writerows(rows)
  return out.getvalue().encode()


def skeleton(path: str, units: list[register.Unit], parts: str = "") -> list[tuple[str, ...]]:
  """Rows for the units of a document, or of some parts of it, without the header.

  Raises:
    ValueError: If a part is not in the list.
  """
  plain = [{"id": u.id, "text": u.text[:80], "group": int(u.group), "depth": u.depth}
           for u in units]
  wanted = set(range(len(units)))
  if parts.strip():
    wanted = set()
    for part in re.split(r"[;,\n]", parts):
      if part.strip():
        inside = register._within(plain, part)  # pylint: disable=protected-access
        if not inside:
          raise ValueError(f"no listed unit is called {part.strip()[:60]!r}; list_clauses gives"
                           " the ids")
        wanted |= inside
  return [(posixpath.basename(path), u.id, u.place, " ".join(u.text.split()), "", "", "", "", "")
          for i, u in enumerate(units) if i in wanted and not u.group]


def routes(checks: gate.Gate, reads: Any, work: str) -> dict[str, Any]:
  """The relay routes of both tools, for `gate.GateRelay`."""

  async def fetch(path: str) -> bytes:
    data, reason = await checks.fetch(path)
    if data is None:
      raise ValueError(f"{path}: {reason or 'there is no file there'}")
    if len(data) > MAX_BYTES:
      raise ValueError(f"{path}: larger than {MAX_BYTES >> 20} MB")
    return data

  def units_of(path: str, data: bytes) -> tuple[list[register.Unit], list[str]]:
    with documents.PDFIUM:
      return register.units_of(path, data)

  async def rows(fields: dict[str, Any]) -> dict[str, Any]:
    path = str(fields.get("path") or "").strip()
    try:
      if not path:
        raise ValueError("give the path of the document")
      units, notes = await asyncio.to_thread(units_of, path, await fetch(path))
      found = skeleton(path, units, str(fields.get("parts") or ""))
      if not found:
        raise ValueError(f"{path}: no numbered clause or labelled row was found by code. Read it"
                         " and list its requirements yourself")
      stem = re.sub(r"[^\w\-]+", "_", posixpath.splitext(posixpath.basename(path))[0])
      out = f"{work}/register_rows_{stem}.csv"
      await checks.session.write_file(out, _csv([COLUMNS, *found]))
    except Exception as exc:  # pylint: disable=broad-exception-caught
      await installed.log(checks.session, f"register_rows {path}: failed: {exc}"[:500])
      return {"ok": False, "error": str(exc)[:500]}
    await installed.log(checks.session, f"register_rows {path}: {len(found)} row(s)")
    shown = "\n".join(f"{r[1]} | {r[2]} | {r[3][:90]}" for r in found[:15])
    return {"ok": True, "text": (
        f"{len(found)} row(s) written to {out}, with the columns {', '.join(COLUMNS)}."
        " The last five are empty: fill them in by script, one value to a row, and split a"
        " requirement that holds several values. Then write the register in the form that the"
        " task asks for." + "".join(f"\n({n})" for n in notes[:12])
        + f"\nThe first rows (clause | place | requirement):\n{shown}")}

  async def compared(fields: dict[str, Any]) -> dict[str, Any]:
    path = str(fields.get("path") or "").strip()
    asked = fields.get("files") or []
    asked = [asked] if isinstance(asked, str) else [str(f) for f in asked]
    try:
      if not path:
        raise ValueError("give the path of the register")
      known = [p for p in reads.deliverables if p != path]
      package = list(dict.fromkeys(f for f in asked or known if f != path))
      sources = [p for p in reads.sources or {} if p != path and p not in package]
      if not package:
        package, sources = sources, []
      if not package:
        raise ValueError("name in `files` the files to compare the register with")
      held, unread = {}, []
      try:
        held[path] = await asyncio.to_thread(of_file, path, await fetch(path))
      except documents.Unreadable as exc:
        raise ValueError(f"{path}: {exc}") from None
      for other in (package + sources)[:MAX_FILES]:
        try:
          held[other] = await asyncio.to_thread(of_file, other, await fetch(other))
        except (documents.Unreadable, ValueError, KeyError, OSError) as exc:
          unread.append(f"{posixpath.basename(other)} ({str(exc)[-80:]})")
      if len(package) + len(sources) > MAX_FILES:
        unread.append(f"{len(package) + len(sources) - MAX_FILES} further file(s), over the limit")
      package = [p for p in package if p in held]
      if not package:
        raise ValueError("none of the files could be read: " + "; ".join(unread[:5]))
      lacks, extra = await asyncio.to_thread(compare, path, held, package)
      full = f"{work}/register_compare.csv"
      await checks.session.write_file(full, _csv(
          [("only_in", "kind", "text", "where", "line")]
          + [(side, f.kind, f.shown, f.where, f.line)
             for side, found in (("package", lacks), ("register", extra)) for _, f in found]))
    except Exception as exc:  # pylint: disable=broad-exception-caught
      await installed.log(checks.session, f"compare_register {path}: failed: {exc}"[:500])
      return {"ok": False, "error": str(exc)[:500]}
    await installed.log(checks.session, f"compare_register {path}: {len(package)} file(s),"
                        f" {len(lacks)} fact(s) not in it, {len(extra)} only in it")
    return {"ok": True, "text": report(path, package, lacks, extra, unread, full)}

  return {"tools/register_rows": rows, "tools/compare_register": compared}
