"""The lean flow (`PLE_FLOW=lean`): prompts, the sealed list, program checks, defects.

The worker gets the task with a few rules. What the brief asks for is written down by
another conversation, the checker, before the work starts. The harness keeps that list
in its own memory and removes the file, so the worker never sees it. After the work a
program looks for the listed labels in the saved files, the checker compares the files
with its list, and the worker gets one turn on what they found. `flow.py` runs the turns.

Nothing here knows a task, a discipline or a grader. Only text is handled here; the
functions take bytes and return plain data, so each can be tested alone.
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import posixpath
import re
import unicodedata
import zipfile
from typing import Any

import documents

# Added to stages.COMMON in the first prompt. The last rule is that of stages.PLAIN4_RULES.
RULES = """\
- When a tool result ends with a line that says it was SHORTENED, fetch the rest with the
  call it gives before you rely on that source.
- Read drawings with close-up views wherever counts or small labels matter.
- A tolerance or limit in the brief is for checking, never an allowance to design into.
  Parts that join meet exactly, with no overlap and no gap.
  A check for interference between solids tests every pair, joined parts of one run
  included, and counts any overlap above zero as a failure. Fix what it finds; do not
  note it as a risk and deliver."""

SWITCHES = ("AUDIT", "REPAIR")
PREFIX = "PLE_LEAN_"
MAX_POINTS, MAX_DEFECTS = 8, 5
MOST = {"deliverables": 40, "must_appear": 200, "deciding_points": MAX_POINTS, "out_of_scope": 10}
# What an entry of each list must have, and the letter of its ids.
NEEDS = {"deliverables": ("path", "quote"), "must_appear": ("file", "text", "quote"),
         "deciding_points": ("point", "source", "quote"),
         "out_of_scope": ("what", "source", "quote")}
LETTER = {"deliverables": "F", "must_appear": "A", "deciding_points": "Q", "out_of_scope": "S"}
FIELDS = {"deliverables": ("path", "format", "quote"),
          "must_appear": ("file", "place", "text", "source", "quote"),
          "deciding_points": ("point", "source", "at", "quote", "precedence"),
          "out_of_scope": ("what", "source", "at", "quote")}
MAX_FIELD = 500
MAX_LISTED = 150  # source files named in the checker's prompt
MAX_SHOWN = 40  # misses named in a prompt
MAX_MEMBERS, MAX_MEMBER = 200, 50_000_000
# Files whose text is what their reader sees. The text of a program is not.
READ = frozenset(".xlsx .xlsm .xls .csv .tsv .docx .pptx .pdf .txt .md .json .html .htm .xml"
                 " .yaml .yml .eml".split())


def switches() -> frozenset[str]:
  """The parts that are on; `PLE_LEAN_<NAME>=0` turns one off.

  Raises:
    ValueError: For an unknown name or another value.
  """
  for name, value in os.environ.items():
    if name.startswith(PREFIX) and (
        name.removeprefix(PREFIX) not in SWITCHES or value.strip() not in ("", "0", "1")):
      raise ValueError(f"{name}={value!r}: the lean flow has " + " and ".join(
          PREFIX + s for s in SWITCHES) + ", each 0 or 1")
  return frozenset(s for s in SWITCHES if (os.environ.get(PREFIX + s) or "1").strip() != "0")


# --- the sealed list -------------------------------------------------------

FORM = """\
{
 "deliverables": [{"path": "", "format": "", "quote": ""}],
 "must_appear": [{"file": "", "place": "", "text": "", "source": "", "quote": ""}],
 "deciding_points": [{"point": "", "source": "", "at": "", "quote": "", "precedence": ""}],
 "out_of_scope": [{"what": "", "source": "", "at": "", "quote": ""}]
}"""


def list_prompt(instruction: str, sources: dict[str, int] | None, folder: str, path: str,
                minutes: int, apps: str = "") -> str:
  """Asks the checker for the list. It must not begin with the brief (replay.py)."""
  names = list(sources or {})
  files = ("\n".join(f"- {p}" for p in names[:MAX_LISTED])
           or "- not listed: look in the task's folder")
  if len(names) > MAX_LISTED:
    files += f"\n- and {len(names) - MAX_LISTED} more; `find` shows them"
  held = f"\nWhat the task's apps hold:\n{apps}\n" if apps else ""
  return f"""\
Someone else is about to do the job below, and you will check the finished files. Do not do
the job. For now, only write down what it asks for, so that the files can be compared with it.

=== The brief ===
{instruction}
=== End of the brief ===

The source files:
{files}
{held}
Read the brief, then the sources it makes binding and those that change them, such as
addenda, revisions and notes. Your tools only read: the shell takes simple reading commands,
and you can write in {folder}/ only.

Save one JSON file with write_file, at {path}, in this form:
{FORM}

- deliverables: every file the brief asks for, with its path and format.
- must_appear: every place where the brief, or a source it makes binding, says that something
  must appear in a delivered file. One entry for each row, column, heading, field or named
  cell. file is the delivered file; place is the sheet, section or table; text is only the
  label, copied exactly as the source prints it. Where one row is asked for each item of a
  list in a source, give one entry for each item. Leave out what has no fixed label.
- deciding_points: at most {MAX_POINTS}. Each is a question the answer must settle or a hard
  limit it must meet; take those where a misreading would change the answer most. source is
  the file and at the page or sheet and the clause or label. Where sources conflict,
  precedence says which one governs and quotes the words that decide it.
- out_of_scope: what the brief or a source excludes from this job.

quote holds the words of the source, copied exactly and kept short; source is "brief" or the
file. Leave out anything you cannot quote a source for. Do not work out any answer, and give
no advice on design or method.

You have about {minutes} minutes. Save the file early and add to it. End with one line that
says it is saved."""


def load(data: bytes | None, said: str = "") -> Any:
  """JSON from a file, or else from a closing message that holds it."""
  text = (data or b"").decode("utf-8-sig", "replace").strip()
  for part in (text, said or ""):
    for piece in (part, part[part.find("{") : part.rfind("}") + 1]):
      try:
        return json.loads(piece)
      except (ValueError, RecursionError):
        continue
  return None


def _field(value: Any) -> str:
  if isinstance(value, (dict, list)) or value is None:
    return ""
  return " ".join(str(value).split())[:MAX_FIELD]


def validate(data: Any) -> tuple[dict[str, list[dict[str, str]]] | None, list[str]]:
  """The list in its fixed shape, each entry with an id, and what was left out.

  An entry without its fields or its quotation is dropped. The list is None when it
  holds nothing that the finished files could be compared with.
  """
  if not isinstance(data, dict):
    return None, ["there is no JSON object"]
  out, notes = {}, []
  for name, needs in NEEDS.items():
    rows, bad, seen = [], 0, set()
    raw = data.get(name)
    if raw is not None and not isinstance(raw, list):
      notes.append(f"{name} is not a list")
    for entry in raw if isinstance(raw, list) else []:
      row = {f: _field(entry.get(f)) for f in FIELDS[name]} if isinstance(entry, dict) else {}
      if not row or not all(tokens(row[f]) for f in needs):
        bad += 1
        continue
      key = tuple(row[f] for f in needs if f != "quote") + (row.get("place"),)
      if key not in seen:
        seen.add(key)
        rows.append(row)
    if bad:
      notes.append(f"{name}: {bad} without the needed fields or a quotation")
    if len(rows) > MOST[name]:
      notes.append(f"{name}: {len(rows) - MOST[name]} over the limit of {MOST[name]}")
    out[name] = [{"id": f"{LETTER[name]}{n}", **row}
                 for n, row in enumerate(rows[: MOST[name]], 1)]
  if not out["must_appear"] and not out["deciding_points"]:
    return None, [*notes, "it names no place and no deciding point"]
  return out, notes


def size(sealed: dict[str, list[dict[str, str]]]) -> str:
  return ", ".join(f"{len(rows)} {name.replace('_', ' ')}" for name, rows in sealed.items())


def ids(sealed: dict[str, list[dict[str, str]]]) -> set[str]:
  return {row["id"] for rows in sealed.values() for row in rows}


def listing(sealed: dict[str, list[dict[str, str]]]) -> str:
  """The list as text, for the checker's own next turn."""
  out = []
  for name, rows in sealed.items():
    if rows:
      out.append(f"{name}:")
    for row in rows:
      main = " | ".join(row[f] for f in FIELDS[name]
                        if row[f] and f not in ("source", "at", "quote", "precedence"))
      where = ", ".join(row[f] for f in ("source", "at") if row.get(f)) or "brief"
      more = f"; precedence: {row['precedence']}" if row.get("precedence") else ""
      out.append(f'{row["id"]} {main} ({where}: "{row["quote"]}"{more})')
  return "\n".join(out)


# --- the program checks ----------------------------------------------------


def tokens(text: str) -> list[str]:
  """The words of a text in lower case, without punctuation or underscores."""
  return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())


class Text:
  """A text in which labels are looked for, whatever their case, spacing and punctuation."""

  def __init__(self, text: str):
    words = tokens(text)
    self.spaced, self.joined = f" {' '.join(words)} ", "".join(words)

  def holds(self, label: str) -> bool:
    words = tokens(label)
    # a PDF or a cell may break a word; only a longer label is safe to find inside others
    return (f" {' '.join(words)} " in self.spaced
            or len("".join(words)) >= 8 and "".join(words) in self.joined)


@dataclasses.dataclass
class Opened:
  """The text of a delivered file: all of it, by sheet, and whether a page has none."""

  whole: Text
  sheets: dict[str, Text]
  blank: bool = False


def open_text(path: str, data: bytes) -> Opened:
  """Reads a delivered file.

  Raises:
    documents.Unreadable: When it cannot be read here.
  """
  ext = posixpath.splitext(path.lower())[1]
  if ext not in READ:
    raise documents.Unreadable(f"no text is read from {ext or 'such'} files here")
  with documents.PDFIUM:
    doc = documents.open_document(path, data)
    try:
      parts = [doc.get(n) for n in range(1, doc.count + 1)]
    finally:
      if doc.close is not None:
        doc.close()
  text = "\n".join([*doc.names, *(body for _, body in parts)])
  if doc.unit == "part":
    text = "".join(body for _, body in parts)
  if ext == ".json":
    try:  # escapes such as \u00b0 as the characters they stand for
      text = json.dumps(json.loads(text), ensure_ascii=False)
    except (ValueError, RecursionError):
      pass
  if ext in (".html", ".htm"):
    page = documents._HTMLText()  # pylint: disable=protected-access
    page.feed(text)
    text = page.text()
  sheets = {} if doc.unit != "sheet" else {
      name: Text(name + "\n" + body) for name, (_, body) in zip(doc.names, parts)}
  return Opened(Text(text), sheets, any("(no text" in label for label, _ in parts))


def unpack(files: dict[str, bytes]) -> dict[str, bytes]:
  """The files, with the members of any zip archive beside it."""
  out = dict(files)
  for path, data in files.items():
    if not path.lower().endswith(".zip"):
      continue
    try:
      with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist()[:MAX_MEMBERS]:
          if not info.is_dir() and info.file_size < MAX_MEMBER:
            out.setdefault(f"{path}/{info.filename}", z.read(info))
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, ValueError):
      continue
  return out


def match(name: str, files: dict[str, Any]) -> str:
  """The delivered file that a list entry means: its path, else its base name; or ""."""
  want = posixpath.normpath(name.strip("`'\" ")).lstrip("./").lower()
  same = [p for p in files if p.lower() == "/" + want or p.lower().endswith("/" + want)]
  same = same or [p for p in files
                  if posixpath.basename(p).lower() == posixpath.basename(want)]
  return min(same, key=len) if same and want else ""


@dataclasses.dataclass
class Look:
  """What the program found: ids that are missing, one line for each miss, and the rest."""

  missing: list[str] = dataclasses.field(default_factory=list)
  lines: list[str] = dataclasses.field(default_factory=list)
  unchecked: list[str] = dataclasses.field(default_factory=list)
  found: int = 0


def look(sealed: dict[str, list[dict[str, str]]], files: dict[str, bytes],
         elsewhere: bool = False, given: set[str] | frozenset[str] = frozenset()) -> Look:
  """Looks for each listed file and label in the delivered files.

  Args:
    sealed: The list.
    files: The delivered files by path.
    elsewhere: Whether a file may be delivered where it cannot be seen from here (an app).
    given: Base names of the source files, in lower case: one of these may have been changed
      in place.
  """
  out, files = Look(), unpack(files)
  unsure = lambda name: (elsewhere or not posixpath.splitext(name)[1]
                         or posixpath.basename(name).lower() in given)
  opened: dict[str, Opened | str] = {}
  absent: dict[str, list[str]] = {}
  for row in sealed["deliverables"]:
    if match(row["path"], files):
      out.found += 1
    elif unsure(row["path"]):
      out.unchecked.append(f"{row['id']} {row['path']}: not seen among the delivered files")
    else:
      absent.setdefault(row["path"], []).append(row["id"])
  for row in sealed["must_appear"]:
    path = match(row["file"], files)
    name = f"{row['id']} \"{row['text']}\""
    if not path:
      if unsure(row["file"]):
        out.unchecked.append(f"{name}: {row['file']} is not among the delivered files")
      else:
        absent.setdefault(row["file"], []).append(row["id"])
      continue
    if path not in opened:
      try:
        opened[path] = open_text(path, files[path])
      except Exception as exc:  # pylint: disable=broad-exception-caught
        opened[path] = str(exc)[:200] or type(exc).__name__
    text = opened[path]
    if isinstance(text, str):
      out.unchecked.append(f"{name}: {path}: {text}")
      continue
    place = [w for w in tokens(row["place"]) if w not in ("sheet", "tab", "worksheet")]
    sheet = next((s for s in text.sheets if tokens(s) == place), "") if place else ""
    if (text.sheets[sheet] if sheet else text.whole).holds(row["text"]):
      out.found += 1
    elif text.blank:
      out.unchecked.append(f"{name}: {path} has pages without text")
    else:
      out.missing.append(row["id"])
      where = f", sheet {sheet}" if sheet else ""
      asked = f" (asked for in {row['place']})" if row["place"] and not sheet else ""
      out.lines.append(f"\"{row['text']}\" does not stand in {path}{where}{asked}."
                       f" Asked for by: \"{row['quote']}\"")
  for name, named in absent.items():
    # its labels count too, so that a repair which adds the file never raises the count
    out.missing += named
    out.lines.append(f"no file named {name} is among the delivered files")
  return out


# --- the audit -------------------------------------------------------------

AUDIT_FORM = """\
{"defects": [{"requirement": "", "file": "", "location": "", "found": "", "source": "",
              "quote": "", "fix": ""}]}"""


def _bullets(lines: list[str], most: int = MAX_SHOWN) -> str:
  text = "\n".join(f"- {x}" for x in lines[:most])
  return text + (f"\n- and {len(lines) - most} more" if len(lines) > most else "")


def audit_prompt(instruction: str, sealed: dict[str, list[dict[str, str]]], seen: Look,
                 delivered: list[str], folder: str, path: str, avoid: str, minutes: int) -> str:
  """Asks the checker to compare the finished files with its list."""
  missed = ("A program looked for the listed labels as text. These it did not find; the author is"
            f" told of them, so report one only when you can add to it:\n{_bullets(seen.lines)}"
            if seen.lines else "A program looked for the listed labels and missed none.")
  if seen.unchecked:
    missed += ("\nThese it could not check, so look at them yourself:\n"
               + _bullets(seen.unchecked))
  return f"""\
The job is done. Compare the delivered files with your list and find where they fail it.

Your list, as the harness kept it. The author has not seen it:
{listing(sealed)}

The delivered files:
{_bullets(delivered, MAX_LISTED)}

{missed}

Open the delivered files as they are on disk, and the sources again where you need the exact
words. Take the deciding points first, then what the files say about things that are out of
scope, then the places. Your tools still only read. Do not open anything under {avoid}, nor
scripts and notes left by the author.

Report at most {MAX_DEFECTS} defects, the most serious first. A defect is a requirement of your list that a
delivered file does not meet. Do not report style, savings, further checks that could be made,
or anything you cannot quote a source for. No defect is a good answer when the files are right.

Save the report with write_file at {path}, in this form:
{AUDIT_FORM}

requirement is the id in your list; file and location say where in the delivered files; found
is what stands there now, or that nothing does; source and quote are the governing file and its
exact words; fix is the smallest change that meets the requirement. With no defect, save
{{"defects": []}}.

You have about {minutes} minutes. End with one line that says the report is saved.

For reference, the brief again:
{instruction}"""


def defects(data: bytes | None, said: str, sealed: dict[str, list[dict[str, str]]]
            ) -> tuple[list[dict[str, str]] | None, list[str]]:
  """The defects that can be acted on, and why others were dropped; None without a report."""
  raw = load(data, said)
  if isinstance(raw, dict):
    raw = raw.get("defects")
  if not isinstance(raw, list):
    return None, []
  known, kept, dropped = ids(sealed), [], []
  for n, entry in enumerate(raw, 1):
    entry = entry if isinstance(entry, dict) else {}
    row = {k: _field(entry.get(k)) for k in (
        "requirement", "file", "location", "found", "source", "quote", "fix")}
    named = next((x for x in re.findall(r"[A-Z]\d+", row["requirement"]) if x in known), "")
    why = next((f"no {k}" for k in ("quote", "file", "location", "fix")
                if not tokens(row[k])), "" if named else "no requirement of the list")
    if not why and len(kept) == MAX_DEFECTS:
      why = f"over the limit of {MAX_DEFECTS}"
    if why:
      dropped.append(f"entry {n}: {why}: {row['found'] or row['fix']}")
    else:
      kept.append({**row, "requirement": named, "id": f"D{len(kept) + 1}"})
  return kept, dropped


def defect_line(d: dict[str, str]) -> str:
  return (f"{d['id']} [{d['requirement']}] {d['file']}, {d['location']}: {d['found'][:120]}"
          f" -> {d['fix'][:120]} ({d['source'][:80]}: \"{d['quote'][:120]}\")")


# --- the repair ------------------------------------------------------------


def repair_prompt(found: list[dict[str, str]], misses: list[str], problems: list[str],
                  answers: str) -> str:
  """Asks the worker to settle the points, and to change nothing else."""
  parts = []
  if found:
    parts.append("Found by comparing the files with the sources:\n" + "\n".join(
        f"{d['id']}. {d['file']}, {d['location']}\n   There now: {d['found'] or 'nothing'}\n"
        f"   Source: {d['source'] or 'brief'}: \"{d['quote']}\"\n   Smallest change: {d['fix']}"
        for d in found))
  if misses:
    more = len(misses) - MAX_SHOWN
    parts.append(
        "Not found by a text search of the saved files. The search is wrong where the content"
        " stands there in other words:\n" + "\n".join(
            f"M{n}. {x}" for n, x in enumerate(misses[:MAX_SHOWN], 1))
        + (f"\nand {more} more of the same kind; look for them too" if more > 0 else ""))
  if problems:
    parts.append("Found by the file check:\n" + _bullets(problems, 20))
  listed = "\n\n".join(parts)
  example = json.dumps({"D1": "fixed: ..."} if found else {"M1": "fixed: ..."})
  return f"""\
The saved files were checked against the brief and its sources. These points came up:

{listed}

Take each point in turn. Open the source and the saved file and decide whether the point is
right. If it is, make the smallest change that settles it, at the place where the brief wants
it. If you can show from the sources that it is wrong, leave the file as it is. Change nothing
else, except a statement or value elsewhere in the saved files that a correction makes untrue.

Then reopen the files you changed. Save {answers}, a JSON object with one entry for each
lettered point: "fixed: " and what you changed, or "refused: " and the source that shows the
point is wrong. For example {example}.

End with the complete final summary of the task, as the task asks for it, not only this step."""


def answers(data: bytes | None, asked: list[str]) -> dict[str, str]:
  """What the worker did with each point: `fixed: ...`, `refused: ...` or `no answer`."""
  raw = load(data)
  raw = raw if isinstance(raw, dict) else {}
  return {name: _field(raw.get(name)) or "no answer" for name in asked}
