"""A clause index of the task's input files, made by code before the agent starts.

Every numbered clause, table row, note, sheet row and drawing text becomes one
row: file, place, text, and whether the file looks superseded. The agent gets
the index as a CSV in the task container and is told which files could not be
read. Nothing here knows any task.
"""

from __future__ import annotations

import csv
import io
import posixpath
import re

import documents

READ = (".pdf", ".docx", ".docm", ".xlsx", ".xlsm", ".xls", ".pptx", ".dxf",
        ".csv", ".tsv", ".md", ".txt", ".json", ".xml", ".sec", ".eml", ".html", ".htm")
LOOK = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".dwg", ".ifc", ".rvt",
        ".step", ".stp", ".zip")
MAX_TEXT = 1500
MAX_ROWS = 60_000
_HEAD = re.compile(
    r"^\s*((?:(?:Table|Figure|Note|Clause|Section|Article|Part|Annex|Appendix|Item|"
    r"Eq(?:uation)?)\.?\s+[A-Z]?[\w.\-]*\d[\w.\-]*)|(?:§+\s*)?\d{1,4}(?:[.\-]\d+){1,5}[a-z]?|"
    r"(?:[A-Z]|\d{1,2})[.)]|\([a-z0-9]{1,3}\)|[A-Z]\.?\d+(?:\.\d+)*)[\s:.\-–—]+(\S.*)?$", re.I)
_OLD = re.compile(
    r"supersed|cancel+ed|obsolete|withdrawn|archive|not.?for.?construction|(?<![a-z])void(?![a-z])",
    re.I)
_REV = re.compile(r"[_\s\-]*rev[_.\s]*([a-z]|\d+)(?![a-z0-9])", re.I)


def _dxf_lines(data: bytes) -> list[str]:
  """TEXT, MTEXT and ATTRIB strings of an ASCII DXF, in file order."""
  lines = data.decode("utf-8", "replace").splitlines()
  out, kind, held = [], "", ""
  for i in range(0, len(lines) - 1, 2):
    code, value = lines[i].strip(), lines[i + 1]
    if code == "0":
      if held:
        out.append(held)
      kind, held = value.strip(), ""
    elif kind in ("TEXT", "MTEXT", "ATTRIB") and code in ("1", "3"):
      held += value
  if held:
    out.append(held)
  return [re.sub(r"\\[A-Za-z][^;\\{}]*;|[{}]", "", t.replace("\\P", " ")) for t in out]


def lines_of(path: str, data: bytes) -> list[str]:
  if path.lower().endswith(".dxf"):
    return _dxf_lines(data)
  doc = documents.open_document(path, data)
  try:
    return [line for n in range(1, doc.count + 1) for line in doc.get(n)[1].splitlines()]
  finally:
    if doc.close:
      doc.close()


def superseded(paths: list[str]) -> set[str]:
  """Files named as old, or with a later revision of the same name beside them."""
  key = lambda p: _REV.sub("", _OLD.sub("", posixpath.basename(p))).lower().replace("_", "")
  latest: dict[str, str] = {}
  for p in paths:
    if m := _REV.search(posixpath.splitext(posixpath.basename(p))[0]):
      latest[key(p)] = max(latest.get(key(p), ""), m.group(1).upper().zfill(3))
  old = set()
  for p in paths:
    m = _REV.search(posixpath.splitext(posixpath.basename(p))[0])
    if _OLD.search(p) or (m and latest[key(p)] > m.group(1).upper().zfill(3)):
      old.add(p)
  return old


def index_file(path: str, data: bytes) -> list[tuple[str, str]]:
  """(place, text) rows of one file."""
  rows, place, section, text = [], "", "", ""

  def flush():
    if text.strip():
      rows.append((place, re.sub(r"\s+", " ", text).strip()[:MAX_TEXT]))

  for line in lines_of(path, data):
    line = line.strip()
    if not line:
      continue
    match = _HEAD.match(line)
    if match or "|" in line or "\t" in line or len(text) > 1200 or line.startswith("#"):
      flush()
      text = ""
      if match:
        tag = match.group(1).strip(" .:")
        if len(tag) > 2 and not tag.startswith("("):
          section = tag
        place = tag if tag == section else f"{section} {tag}".strip()
      elif line.startswith("#"):
        section = place = line.lstrip("# ")[:80]
    text += " " + line
  flush()
  return rows


def to_csv(files: dict[str, list[tuple[str, str]]], old: set[str]) -> bytes:
  out = io.StringIO()
  writer = csv.writer(out)
  writer.writerow(["file", "place", "superseded", "text"])
  for n, (path, place, text) in enumerate(
      (p, a, t) for p, rows in files.items() for a, t in rows):
    if n >= MAX_ROWS:
      break
    writer.writerow([path, place, "yes" if path in old else "", text])
  return out.getvalue().encode("utf-8")
