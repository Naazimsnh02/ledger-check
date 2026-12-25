"""What the plain-text view of a document leaves out, counted and shown (plain4).

`look` counts, by code, what a reader of `documents.open_document` would miss:
comments, tracked changes, hidden text, embedded files and so on. `line` turns
the counts into the line that ends every read, with the call that shows them, and
`open_marked` opens the document again with the asked-for kinds in place, each as
`[[comment 3, by A, on "...": text]]`. The numbers in these marks are the same in
every view, so the harness knows which of them the agent has been shown.

A kind that cannot be detected in a format is named as not checked, never passed
over. Nothing here depends on what a document is about.
"""

from __future__ import annotations

import collections
import dataclasses
import hashlib
import io
import posixpath
import re
import threading
from typing import Any
from xml.etree import ElementTree

import deliverables
import documents

try:
  import pypdf  # pylint: disable=g-import-not-at-top
except ImportError:
  pypdf = None

# pylint: disable=protected-access
_named, _all, _child, _attr = (
    deliverables._named, deliverables._all, deliverables._child, deliverables._attr)

# Each kind as `include` takes it, and as a mark and a count call it.
KINDS = {
    "comments": "comment", "tracked": "tracked change", "footnotes": "footnote",
    "endnotes": "endnote", "headers": "header or footer", "hidden": "hidden item",
    "textboxes": "text box", "notes": "speaker note", "formulas": "formula",
    "embedded": "embedded file", "annotations": "annotation", "fields": "form field",
}
MARK = re.compile(r"\[\[(" + "|".join(v for v in KINDS.values() if v != "formula")
                  + r") (\d+)(?=[,:\]])")
_KIND_OF = {label: kind for kind, label in KINDS.items()}
MAX_EMBEDDED = 20_000  # characters of one embedded file's text
MAX_ITEM = 4_000
MAX_ANCHOR = 160


@dataclasses.dataclass
class Extras:
  """What a document holds beside its plain text."""

  counts: dict[str, int] = dataclasses.field(default_factory=dict)  # every kind checked
  # kinds whose text the plain view does give, but without its place or its mark
  loose: frozenset[str] = frozenset()
  unchecked: list[str] = dataclasses.field(default_factory=list)
  # (kind, page, slide or sheet, text), for the formats without marks in the text
  items: list[tuple[str, int, str]] = dataclasses.field(default_factory=list)
  formula_sheets: dict[int, int] = dataclasses.field(default_factory=dict)

  def lost(self) -> dict[str, int]:
    """The kinds, with their numbers, that only a view with marks shows."""
    return {k: n for k, n in self.counts.items() if n and k not in self.loose}


def shown(text: str) -> dict[str, set[int]]:
  """The numbers of the marks in a text, by kind."""
  out: dict[str, set[int]] = collections.defaultdict(set)
  for label, n in MARK.findall(text):
    out[_KIND_OF[label]].add(int(n))
  return dict(out)


def kinds_of(include: Any) -> tuple[str, ...]:
  """The kinds that an `include` option asks for.

  Raises:
    ValueError: If it names an unknown kind.
  """
  words = [w for w in re.split(r"[\s,;]+", str(include or "").lower()) if w]
  if "all" in words:
    return tuple(KINDS)
  unknown = [w for w in words if w not in KINDS]
  if unknown:
    raise ValueError(f'include "{", ".join(unknown)}" is not known: give "all" or any of '
                     + ",".join(KINDS))
  return tuple(k for k in KINDS if k in words)


def _short(text: str, most: int) -> str:
  text = " ".join(str(text or "").split())
  return text if len(text) <= most else text[: most - 4] + " ..."


def mark(kind: str, n: int, text: str = "", where: str = "") -> str:
  return (f"[[{KINDS[kind]} {n}" + (f", {where}" if where else "")
          + (f": {text}" if text else "") + "]]")


class _Marks:
  """Numbers the items of each kind in the order they are met."""

  def __init__(self, checked: tuple[str, ...]):
    self.counts = dict.fromkeys(checked, 0)
    self.items: list[tuple[str, int, str]] = []

  def next(self, kind: str) -> int:
    self.counts[kind] += 1
    return self.counts[kind]

  def add(self, kind: str, unit: int, text: str = "", where: str = "") -> None:
    self.items.append((kind, unit, mark(kind, self.next(kind), text, where)))


def _embedded(name: str, data: bytes) -> str:
  """The text of a file inside another one, when this can open it."""
  size = deliverables._size(len(data))
  try:
    doc = documents.open_document(name, data)
    try:
      text = "\n".join(f"--- {label} ---\n{body.strip()}" for label, body in (
          doc.get(n) for n in range(1, doc.count + 1)))
    finally:
      if doc.close is not None:
        doc.close()
  except Exception as exc:  # pylint: disable=broad-exception-caught
    return f"{size}, not shown here ({exc}); extract it with Python"[:400]
  more = f"\n(cut at {MAX_EMBEDDED:,} characters)" if len(text) > MAX_EMBEDDED else ""
  return f"{size}, its text follows\n{text[:MAX_EMBEDDED]}{more}\nend of the embedded file"


def _embeddings(zf, folder: str, marks: _Marks, unit: int) -> None:
  for name in sorted(zf.namelist()):
    if name.startswith(f"{folder}/embeddings/") and not name.endswith("/"):
      marks.add("embedded", unit, _embedded(name, deliverables._read(zf, name)),
                f"member {name} of the file")


# Word.

_OFF = frozenset(("0", "false", "off"))
_WORD_KINDS = ("comments", "tracked", "footnotes", "endnotes", "headers", "hidden",
               "textboxes", "embedded")


def _nearest(node, name: str) -> list[Any]:
  """The elements called `name` below `node`, not those inside another one."""
  out = []
  for child in node:
    out += [child] if _named(child, name) else _nearest(child, name)
  return out


def _on(node) -> bool:
  return node is not None and _attr(node, "val").lower() not in _OFF


class _Word:
  """A Word document's text with the asked-for kinds marked where they stand.

  Every item is numbered, asked for or not, so the numbers never change.
  """

  def __init__(self, data: bytes, kinds: tuple[str, ...]):
    self.zf, self.kinds = deliverables._zip(data), kinds
    self.names = set(self.zf.namelist())
    self.marks = _Marks(_WORD_KINDS)
    self.anchors: dict[str, list[str]] = {}
    self.open: dict[str, list[str]] = {}
    self.comments: dict[str, tuple[str, str]] = {}
    self.placed: set[str] = set()
    self.notes: dict[str, dict[str, Any]] = {"footnotes": {}, "endnotes": {}}
    self.used: dict[str, set[str]] = {"footnotes": set(), "endnotes": set()}
    self.vanish: set[str] = set()
    self.main = deliverables._office_main(
        self.zf, "word/document.xml", "wordprocessingml.document.main")
    for style in _all(self.part("word/styles.xml"), "style"):
      if _on(_child(style, "rPr", "vanish")):
        self.vanish.add(_attr(style, "styleId"))
    for kind in self.notes:
      for note in _all(self.part(f"word/{kind}.xml"), kind[:-1]):
        if "eparator" not in _attr(note, "type") and _attr(note, "type") != "continuationNotice":
          self.notes[kind][_attr(note, "id")] = note
    for c in _all(self.part("word/comments.xml"), "comment"):
      who = ", ".join(x for x in (_attr(c, "author"), _attr(c, "date")[:10]) if x)
      self.comments[_attr(c, "id")] = (who, self.lines(c))
    blocks: list[str] = []
    body = _child(self.part(self.main), "body")
    if body is not None:
      self.blocks(body, blocks)
    self.tail(blocks)
    _embeddings(self.zf, "word", self.marks, 1)
    if "embedded" in kinds:
      blocks += [text for kind, _, text in self.marks.items if kind == "embedded"]
    self.text = "\n".join(blocks).strip()

  def part(self, name: str):
    if name not in self.names:
      return ElementTree.Element("none")
    return deliverables._xml(deliverables._read(self.zf, name), name)

  def mark(self, kind: str, text: str, where: str = "", plain: str = "") -> str:
    """The marked text, or `plain` when this kind was not asked for."""
    n = self.marks.next(kind)
    return mark(kind, n, text, where) if kind in self.kinds else plain

  def lines(self, node) -> str:
    """The paragraphs under `node` that are not inside another paragraph."""
    out: list[str] = []

    def walk(at):
      for child in at:
        if _named(child, "p"):
          text = self.runs(child).strip()
          if text:
            out.append(text)
        else:
          walk(child)

    walk(node)
    return " / ".join(out)

  def runs(self, node, hidden: bool = False) -> str:
    """The text under a paragraph or a run, with its marks."""
    bits: list[str] = []
    said = ""  # hidden text of neighbouring runs is one item

    def flush():
      nonlocal said
      if said.strip():
        bits.append(self.mark("hidden", said.strip(), plain=said))
      elif said:
        bits.append(said)
      said = ""

    for child in node:
      name = child.tag.rpartition("}")[2] if isinstance(child.tag, str) else ""
      if name == "r" and not hidden and self.is_hidden(child):
        said += self.runs(child, True)
        continue
      if name not in ("proofErr", "bookmarkStart", "bookmarkEnd", "pPr"):
        flush()
      if name in ("t", "delText"):
        text = child.text or ""
        for held in self.open.values():
          held.append(text)
        bits.append(text)
      elif name in ("tab", "ptab"):
        bits.append("\t")
      elif name in ("br", "cr"):
        bits.append("\n")
      elif name == "noBreakHyphen":
        bits.append("-")
      elif name in ("ins", "moveTo", "del", "moveFrom"):
        text = self.runs(child, hidden)
        if text.strip():
          gone = name in ("del", "moveFrom")
          what = {"ins": "inserted", "moveTo": "moved here", "del": "deleted",
                  "moveFrom": "moved away from here"}[name]
          who = _attr(child, "author")
          # the plain view leaves out deletions and shows the rest as it stands
          bits.append(self.mark("tracked", text, what + (f" by {who}" if who else ""),
                                "" if gone else text))
      elif name in ("commentRangeStart", "commentRangeEnd"):
        self.range(child)
      elif name == "commentReference":
        bits.append(self.comment(_attr(child, "id")))
      elif name in ("footnoteReference", "endnoteReference"):
        kind, key = name.removesuffix("Reference") + "s", _attr(child, "id")
        if key in self.notes[kind] and key not in self.used[kind]:
          self.used[kind].add(key)
          bits.append(self.mark(kind, self.lines(self.notes[kind][key])))
      elif name == "AlternateContent":  # the same content twice, for two versions
        best = _child(child, "Choice")
        best = best if best is not None else _child(child, "Fallback")
        if best is not None:
          bits.append(self.runs(best, hidden))
      elif name == "txbxContent":
        text = self.lines(child)
        if text:
          bits.append(self.mark("textboxes", text, plain=f" {text} "))
      elif name not in ("pPr", "rPr", "instrText", "delInstrText", "sdtPr", "tblPr"):
        bits.append(self.runs(child, hidden))
    flush()
    return "".join(bits)

  def is_hidden(self, run) -> bool:
    own = _child(run, "rPr", "vanish")
    if own is not None:
      return _on(own)
    return _attr(_child(run, "rPr", "rStyle"), "val") in self.vanish

  def range(self, node) -> None:
    """Notes where the passage that a comment is about starts or ends."""
    key = _attr(node, "id")
    if _named(node, "commentRangeStart"):
      self.open[key] = []
    else:
      self.anchors[key] = self.open.pop(key, [])

  def comment(self, key: str) -> str:
    if key not in self.comments or key in self.placed:
      return ""
    self.placed.add(key)
    who, text = self.comments[key]
    held = self.anchors.get(key) or self.open.get(key) or []
    anchor = _short("".join(held), MAX_ANCHOR)
    return self.mark("comments", text, ", ".join(x for x in (
        f"by {who}" if who else "", f'on "{anchor}"' if anchor else "") if x))

  def blocks(self, node, out: list[str]) -> None:
    """`documents._word_blocks` with marks."""
    for child in node:
      if _named(child, "p"):
        style = _attr(_child(child, "pPr", "pStyle"), "val")
        text = self.runs(child, style in self.vanish).strip()
        if text and style in self.vanish:
          text = self.mark("hidden", text, plain=text)
        lead = documents._para_lead(child) if text else ""
        if text:
          out.append(lead + text)
      elif _named(child, "tbl"):
        rows = []
        for tr in _nearest(child, "tr"):
          rows += self.row(tr)
        if rows:
          out += [""] + rows + [""]
      elif _named(child, "commentRangeStart") or _named(child, "commentRangeEnd"):
        self.range(child)
      elif not _named(child, "sectPr"):
        self.blocks(child, out)  # content controls, block-level changes

  def row(self, tr) -> list[str]:
    cells = [self.lines(tc) for tc in _nearest(tr, "tc")]
    if not any(cells):
      return []
    line = "| " + " | ".join(cells) + " |"
    for name, what in (("ins", "row inserted"), ("del", "row deleted")):
      change = _child(tr, "trPr", name)
      if change is not None:
        who = _attr(change, "author")
        line = self.mark("tracked", line, what + (f" by {who}" if who else ""), line)
    return [line]

  def tail(self, out: list[str]) -> None:
    """Headers and footers, then what the text itself has no place for."""
    seen: list[str] = []
    for name in sorted(self.names):
      if re.fullmatch(r"word/(?:header|footer)\d*\.xml", name):
        text = self.lines(self.part(name))
        if text and text not in seen:
          seen.append(text)
          label = posixpath.basename(name)
          out.append(self.mark("headers", text, label, f"[{label}] {text}"))
    for kind, notes in self.notes.items():
      left = [k for k in notes if k not in self.used[kind]]
      out += [self.mark(kind, self.lines(notes[k]), "not referred to in the text")
              for k in left]
      if notes and kind not in self.kinds:
        out += ["", f"[{kind.capitalize()}]"] + [
            t for t in (documents._note_text(n) for n in notes.values()) if t]
    for key in self.comments:
      if key not in self.placed:
        out.append(self.comment(key))
    if self.comments and "comments" not in self.kinds:
      out += ["", "[Comments]"] + [f"{w}: {t}" if w else t for w, t in self.comments.values()]
    out[:] = [x for i, x in enumerate(out) if x or i and out[i - 1]]


def _docx(data: bytes) -> Extras:
  word = _Word(data, ())
  return Extras(word.marks.counts, frozenset(("footnotes", "endnotes", "headers", "hidden",
                                              "textboxes")),
                ["formatting-only tracked changes", "text inside pictures"])


# Excel.


def _sheet_parts(zf) -> dict[str, str]:
  """Sheet name to the path of its XML part."""
  main = deliverables._office_main(zf, "xl/workbook.xml", "sheet.main")
  rels = documents._rels(zf, main)
  book = deliverables._xml(deliverables._read(zf, main), main)
  return {_attr(s, "name"): rels[_attr(s, "id")] for s in _all(book, "sheet")
          if _attr(s, "id") in rels}


def _runs_of(numbers: list[int]) -> str:
  return documents._ranges(sorted(set(numbers)))


def _xlsx(data: bytes) -> Extras:
  zf = deliverables._zip(data)
  doc = documents.open_document("x.xlsx", data)
  parts, names = _sheet_parts(zf), zf.namelist()
  marks = _Marks(("comments", "hidden", "formulas", "headers", "textboxes", "embedded"))
  formulas: dict[int, int] = {}
  states = {_attr(s, "name"): _attr(s, "state") for s in _all(
      deliverables._xml(deliverables._read(zf, "xl/workbook.xml"), "xl/workbook.xml"), "sheet")
            } if "xl/workbook.xml" in names else {}
  for n, title in enumerate(doc.names, 1):
    if states.get(title) in ("hidden", "veryHidden"):
      marks.add("hidden", n, where=f'the whole sheet "{title}"')
    part = parts.get(title)
    if part not in names:
      continue
    rows, count, banner = [], 0, []
    with zf.open(part) as file:
      for _, node in ElementTree.iterparse(file):
        tag = node.tag.rpartition("}")[2]
        if tag == "row":
          if _attr(node, "hidden") in ("1", "true"):
            rows.append(int(_attr(node, "r") or 0))
          count += len(_all(node, "f"))
          node.clear()
        elif tag == "col" and _attr(node, "hidden") in ("1", "true"):
          first, last = int(_attr(node, "min")), int(_attr(node, "max"))
          marks.add("hidden", n, where="column" + (
              f" {documents._column(first)}" if first == last else
              f"s {documents._column(first)}-{documents._column(last)}"))
        elif tag == "headerFooter":
          banner = [f"{c.tag.rpartition('}')[2]}: {c.text}" for c in node if c.text]
    if any(rows):
      marks.add("hidden", n, where=f"row(s) {_runs_of([r for r in rows if r])}")
    if count:
      formulas[n] = count
    if banner:
      marks.add("headers", n, "; ".join(banner))
    for target in documents._rels(zf, part).values():
      if target not in names:
        continue
      if re.search(r"/comments?\d*\.xml$", target):
        root = deliverables._xml(deliverables._read(zf, target), target)
        authors = [a.text or "" for a in _all(root, "author")]
        for c in _all(root, "comment"):
          who = _attr(c, "authorId")
          who = authors[int(who)] if who.isdigit() and int(who) < len(authors) else ""
          marks.add("comments", n, "".join(t.text or "" for t in _all(c, "t")).strip(),
                    f"cell {_attr(c, 'ref')}" + (f", by {who}" if who else ""))
      elif "/drawings/" in target and target.endswith(".xml"):
        root = deliverables._xml(deliverables._read(zf, target), target)
        for shape in _all(root, "sp"):
          text = _short("".join(t.text or "" for t in _all(shape, "t")), MAX_ITEM)
          if text:
            marks.add("textboxes", n, text)
  _embeddings(zf, "xl", marks, max(1, doc.count))
  marks.counts["formulas"] = sum(formulas.values())
  return Extras(marks.counts, frozenset(), ["charts", "data validation lists"],
                marks.items, formulas)


def _xls(data: bytes) -> Extras:
  book = documents.xlrd.open_workbook(file_contents=data)
  marks = _Marks(("comments", "hidden"))
  for n, sheet in enumerate(book.sheets(), 1):
    if sheet.visibility:
      marks.add("hidden", n, where=f'the whole sheet "{sheet.name}"')
    for (row, col), note in sorted((getattr(sheet, "cell_note_map", None) or {}).items()):
      marks.add("comments", n, note.text, f"cell {documents._column(col + 1)}{row + 1}"
                + (f", by {note.author}" if note.author else ""))
  return Extras(marks.counts, frozenset(), [
      "hidden rows and columns", "formulas", "text boxes", "headers and footers",
      "embedded files"], marks.items)


# PowerPoint.


def _pptx(data: bytes) -> Extras:
  zf = deliverables._zip(data)
  marks = _Marks(("comments", "notes", "hidden", "embedded"))
  names = set(zf.namelist())
  slides = documents._slides(zf)
  people: dict[str, str] = {}
  for name in names:
    if re.fullmatch(r"ppt/(?:commentAuthors|authors)\.xml", name):
      for a in deliverables._xml(deliverables._read(zf, name), name):
        people[_attr(a, "id")] = _attr(a, "name")
  for n, part in enumerate(slides, 1):
    root = deliverables._xml(deliverables._read(zf, part), part)
    if _attr(root, "show") in ("0", "false"):
      marks.add("hidden", n, where="the whole slide")
    for target in documents._rels(zf, part).values():
      if target not in names:
        continue
      if "notesSlide" in target:
        text = "\n".join(t for t in documents._slide_lines(zf, target) if not t.isdigit())
        if text:
          marks.add("notes", n, text)
      elif "/comments/" in target:
        for c in _all(deliverables._xml(deliverables._read(zf, target), target), "cm"):
          text = " ".join(x.text for x in c.iter() if x.text and x.text.strip() and (
              _named(x, "t") or _named(x, "text")))
          who = people.get(_attr(c, "authorId"), "")
          marks.add("comments", n, text, f"by {who}" if who else "")
  _embeddings(zf, "ppt", marks, max(1, len(slides)))
  return Extras(marks.counts, frozenset(("notes",)), ["charts", "text inside pictures"],
                marks.items)


# PDF.


def _value(node: Any, key: str) -> Any:
  """A form field's own or inherited entry."""
  for _ in range(20):
    if node is None:
      return None
    if key in node:
      return node[key]
    node = node["/Parent"].get_object() if "/Parent" in node else None
  return None


def _under(pdf: Any, page: int, box: list[float]) -> str:
  """The page's text inside a rectangle."""
  if pdf is None:
    return ""
  text = pdf[page - 1].get_textpage()
  try:
    return _short(text.get_text_bounded(*box), MAX_ANCHOR)
  finally:
    text.close()


def _pdf(data: bytes) -> Extras:
  if pypdf is None:
    return Extras(unchecked=["annotations", "form fields", "embedded files", "hidden layers"])
  reader = pypdf.PdfReader(io.BytesIO(data), strict=False)
  if reader.is_encrypted:
    reader.decrypt("")
  marks = _Marks(("annotations", "fields", "embedded"))
  pdf = documents.pypdfium2.PdfDocument(data) if documents.pypdfium2 else None
  failed, unchecked = 0, ["hidden layers", "text inside pictures"]
  try:
    for n, page in enumerate(reader.pages, 1):
      held = page.get("/Annots")
      for ref in (held.get_object() if held is not None else None) or []:
        try:
          note = ref.get_object()
          kind = str(note.get("/Subtype", "")).lstrip("/")
          if kind in ("Link", "Popup", ""):
            continue
          box = [float(x) for x in note.get("/Rect", [0, 0, 0, 0])]
          box = [min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]),
                 max(box[1], box[3])]
          if kind == "Widget":
            name, value = _value(note, "/T"), _value(note, "/V")
            value = "" if value is None else str(value).lstrip("/")
            marks.add("fields", n, _short(value, MAX_ITEM) or "(empty)",
                      f'"{_short(name or "", 80)}"')
            continue
          if kind == "FileAttachment":
            spec = note["/FS"].get_object()
            name = str(spec.get("/UF") or spec.get("/F") or "file")
            stream = spec["/EF"].get_object()["/F"].get_object()
            marks.add("embedded", n, _embedded(name, stream.get_data()), f'"{name}"')
            continue
          anchor = _under(pdf, n, box) if kind in (
              "Highlight", "Underline", "StrikeOut", "Squiggly", "Caret") else ""
          who = str(note.get("/T") or "")
          marks.add("annotations", n, _short(str(note.get("/Contents") or ""), MAX_ITEM)
                    or "(no text)", ", ".join(x for x in (
                        kind, f"by {who}" if who else "", f'on "{anchor}"' if anchor else
                        f"at {box[0]:.0f},{box[1]:.0f} pt") if x))
        except Exception:  # pylint: disable=broad-exception-caught
          failed += 1  # one damaged entry must not hide the others
    try:
      for name, versions in (reader.attachments or {}).items():
        for one in versions:
          marks.add("embedded", max(1, len(reader.pages)), _embedded(name, one), f'"{name}"')
    except Exception:  # pylint: disable=broad-exception-caught
      unchecked.append("files attached to the document")
  finally:
    if pdf is not None:
      pdf.close()
  return Extras(marks.counts, frozenset(), unchecked + (
      [f"{failed} damaged annotation(s)"] if failed else []), marks.items)


# Email.


def _eml(data: bytes) -> Extras:
  import email  # pylint: disable=g-import-not-at-top
  import email.policy  # pylint: disable=g-import-not-at-top

  marks = _Marks(("embedded",))
  last = documents.open_document("x.eml", data).count
  msg = email.message_from_bytes(data, policy=email.policy.default)
  for item in msg.iter_attachments():
    name = item.get_filename() or "(no name)"
    inner = item.get_payload(decode=True)
    if inner is None:  # a forwarded message
      inner, name = b"".join(p.as_bytes() for p in item.get_payload()), name + ".eml"
    marks.add("embedded", last, _embedded(name, inner), f'"{name}"')
  return Extras(marks.counts, frozenset(), ["mail headers other than the main ones"],
                marks.items)


# All formats.


def format_of(name: str, data: bytes) -> str:
  """docx, xlsx, pptx, pdf, xls, eml, or "" for plain text."""
  ext = posixpath.splitext(name.lower())[1]
  if ext == ".pdf" or data[:5] == b"%PDF-":
    return "pdf"
  if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" or ext == ".xls":
    return "xls"
  if data[:2] == b"PK":
    names = set(deliverables._zip(data).namelist())
    for kind, exts, main in (
        ("docx", (".docx", ".docm", ".dotx"), "word/document.xml"),
        ("xlsx", (".xlsx", ".xlsm", ".xltx"), "xl/workbook.xml"),
        ("pptx", (".pptx", ".pptm"), "ppt/presentation.xml")):
      if ext in exts or main in names:
        return kind
  return "eml" if ext == ".eml" else ""


_LOOK = {"docx": _docx, "xlsx": _xlsx, "pptx": _pptx, "pdf": _pdf, "xls": _xls, "eml": _eml}
_cache: collections.OrderedDict[str, Extras] = collections.OrderedDict()
_cache_lock = threading.Lock()


def look(name: str, data: bytes) -> Extras:
  """Counts what the plain view of a document leaves out; never raises.

  The caller holds `documents.PDFIUM`.
  """
  key = hashlib.sha256(data).hexdigest() + posixpath.splitext(name.lower())[1]
  with _cache_lock:
    if key in _cache:
      _cache.move_to_end(key)
      return _cache[key]
  try:
    kind = format_of(name, data)
    found = _LOOK[kind](data) if kind else Extras()
  except Exception as exc:  # pylint: disable=broad-exception-caught
    found = Extras(unchecked=[f"every kind of content beside the text ({exc})"[:200]])
  with _cache_lock:
    _cache[key] = found
    while len(_cache) > 64:
      _cache.popitem(last=False)
  return found


def open_marked(name: str, data: bytes, kinds: tuple[str, ...],
                formulas: bool = False) -> documents.Document:
  """`documents.open_document` with the asked-for kinds in place."""
  formulas = formulas or "formulas" in kinds
  if format_of(name, data) == "docx":
    text = _Word(data, kinds).text
    if not text:
      raise documents.Unreadable("the document holds no text")
    return documents.text_document("Word document", text)
  extras = look(name, data)
  doc = documents.open_document(name, data, formulas=formulas)
  plain, held = doc.get, collections.defaultdict(list)
  for kind, n, text in extras.items:
    if kind in kinds:
      held[n].append(text)

  def get(n: int) -> tuple[str, str]:
    label, text = plain(n)
    if held.get(n):
      text = "\n".join([text.rstrip()] + held[n]).strip("\n")
    return label, text

  doc.get = get
  return doc


def _count(kind: str, n: int) -> str:
  label = KINDS[kind]
  if n == 1:
    return f"1 {label}"
  return f"{n} " + ("headers or footers" if kind == "headers" else f"{label}s")


def line(path: str, extras: Extras, kinds: tuple[str, ...], tool: str) -> str:
  """The line that ends a read: what it does not show, and the call that does.

  Args:
    path: The file, as the agent gave it.
    extras: What `look` found.
    kinds: The kinds that this read does show.
    tool: The start of the call, e.g. `read_document(path="a.docx", include=`.
  """
  lost = {k: n for k, n in extras.lost().items() if k not in kinds}
  loose = {k: n for k, n in extras.counts.items()
           if n and k in extras.loose and k not in kinds}
  parts = []
  if lost:
    parts.append("NOT SHOWN IN PLACE: " + ", ".join(_count(k, n) for k, n in lost.items())
                 + f'. To read them in place: {tool}"{",".join(lost)}")')
  if loose:
    parts.append(("shown without a mark or their place: " + ", ".join(
        _count(k, n) for k, n in loose.items())
                  + ("" if lost else f'. To see them in place: {tool}"{",".join(loose)}")')))
  if not parts:
    if not extras.counts and not extras.unchecked:
      parts.append("nothing is left out of this view: a plain text file")
    elif extras.counts:
      parts.append("nothing found that this view leaves out")
  if extras.unchecked:
    parts.append("not checked: " + ", ".join(extras.unchecked))
  return "\n[" + "; ".join(parts) + "]"
