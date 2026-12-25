"""The doubt gate of the plain4 flow: which rows of the record block the finish.

The agent keeps its doubts and assumptions as rows with fixed columns. `failures`
reads them and lists those that were written down and then shipped anyway. A doubt that
touches a hard requirement or the final decision must end in one of three positions, which
its `status` names:

  settled      A quoted source or a computation decides it.
  not on file  The governing document requires a record that does not exist for this item.
               The requirement is not met, and no number from a substitute is used.
  conflict     Two sources differ, and the quoted rule of precedence decides.

An assumption that a source contradicted must say what was redone. Only the record's
columns are read; no text of the deliverables or of the agent is searched.

The plain5 flow asks for less where a wording alone caused a finding (`loose`) and where
nothing had to be taken out for a missing record (`withhold`), and looks up what a settled
row quotes (quotes.py).
"""

from __future__ import annotations

import csv
import dataclasses
import re

import stages

# Columns that the record of plain4 has beside those of plain3.
COLUMNS = ("touches", "settled_by", "redone", "needed", "id", "depends_on")

_EMPTY = re.compile(r"[\s\-–—_.?]*(?:none|nothing|n/?a|not applicable|no|nil|null|tbd|tbc|todo"
                    r"|unknown|pending|open|later|not yet)?[\s\-–—_.?]*", re.I)
_DOUBT = re.compile(r"doubt|question|uncertain|open point|open item|risk", re.I)
_SETTLED = re.compile(r"\s*(?:settled|closed|resolved|answered)\b", re.I)
_ABSENT = re.compile(r"\s*(?:settled\W+)?(?:not (?:on|in) (?:file|record)|absent|not met)\b", re.I)
_CONFLICT = re.compile(r"\s*(?:settled\W+)?conflict", re.I)
_VOID = re.compile(r"\s*(?:void|removed|withdrawn|not used|unused|deleted|dropped)\b", re.I)
_CONDITIONAL = re.compile(r"\bconditional|\bprovisional|\btentative", re.I)
_CONTRADICTED = re.compile(
    r"(?<!not )(?<!never )(?:\bcontradict|\bdisproved|\brefuted|\boverturned|\bfalse\b|\bwrong\b"
    r"|\bsuperseded|\bincorrect|\binvalid|\bdoes not hold|\bnot (?:true|correct|valid)\b)", re.I)
_NEITHER = re.compile(r"\s*(?:neither|none|no|nothing|n/?a)\b", re.I)
# Words by which a doubt is declared settled without having been looked up.
_WEAK = re.compile(
    r"\bprovisional|\bassum|\bconservative|\bpresum|\bjudg|\btypical|\breasonabl|\bprobabl"
    r"|\blikely|\bbelie|\bexperience|\bstandard practice|\bcommon practice|\bplacehold"
    r"|\bto be confirmed|\bto be verified|\bsafe side|\bflagged|\bnoted\b|\bdisclosed|\bcaveat",
    re.I)
FILE = re.compile(r"[\w\-)]\.(?:pdf|docx?|xlsx?|xlsm|csv|tsv|md|txt|eml|msg|pptx?|dxf|dwg|png|jpe?g"
                   r"|tiff?|json|xml|html?|ifc|py)\b", re.I)
_QUOTE = re.compile(r"[\"“«][^\"”»]{8,}[\"”»]|(?<!\w)['‘][^'’]{8,}['’](?!\w)")
_CLAUSE = re.compile(r"§\s*\w|\b(?:(?:clause|section|table|figure|sheet|article|note|page|item)\s+"
                     r"|(?:cl|sec|art|fig|pp?)\.\s*)[A-Z]?\d", re.I)
_COMPUTED = re.compile(r"\d[^=<>≤≥]*[=<>≤≥]\s*[-+]?\d|[=<>≤≥]\s*[-+]?\d[^=<>≤≥]*\d")
# plain5: "RFI-017", "A-102", "RFI 79" name a record; "computation: 308 links" is one
_CODE = re.compile(r"(?<![\w\-])(?:[A-Z]{1,6}-\d{1,5}(?:[.\-]\d+)*|RFI\s*(?:No\.?\s*|#\s*)?\d+)"
                   r"(?![\w\-])")
_SAYS_COMPUTED = re.compile(r"\b(?:comput|calculat)\w*\b", re.I)
_WITHHELD = re.compile(r"\bnot (?:issued|stated|given|used|computed|determined)\b"
                       r"|\bwithheld\b|^\s*do not\b", re.I)


@dataclasses.dataclass
class Failure:
  """One row of the record that must be dealt with before the job is finished."""

  row: int  # in the file, the header being row 1; 0 for the record as a whole
  text: str
  why: str

  def line(self) -> str:
    where = f"row {self.row}: " if self.row else ""
    return f"{where}{self.text[:300]} -- {self.why}" if self.text else self.why


def empty(value: str | None) -> bool:
  """Whether a cell says nothing."""
  return _EMPTY.fullmatch(value or "") is not None


def sourced(text: str) -> bool:
  """Whether a cell names a source, quotes one or shows a computation."""
  return any(p.search(text) for p in (FILE, _QUOTE, _CLAUSE, _COMPUTED))


def computed(text: str) -> bool:
  """Whether a cell shows a computation, or says that it is one and gives figures (plain5)."""
  return bool(_COMPUTED.search(text) or _SAYS_COMPUTED.search(text) and re.search(r"\d", text))


def is_settled(row: dict[str, str]) -> bool:
  """Whether a row is a doubt that matters and that a source is said to settle (plain5)."""
  status = row.get("status", "")
  return bool(_DOUBT.search(row.get("kind", "")) and not _NEITHER.match(row.get("touches", ""))
              and _SETTLED.match(status) and not _ABSENT.match(status)
              and not _CONFLICT.match(status) and not empty(row.get("settled_by")))


def rows_of(data: bytes | None) -> list[dict[str, str]]:
  """The record's rows, by lower-case column; [] when it cannot be read."""
  try:
    return stages.table(data) if data else []
  except (csv.Error, UnicodeDecodeError):
    return []


def _doubt(row: dict[str, str], used: list[str], loose: bool = False,
           withhold: bool = False) -> str:
  """Why a doubt still blocks the finish, or "".

  Args:
    row: The doubt.
    used: The numbers in the record that depend on it and are not void.
    loose, withhold: As for `failures`.
  """
  status, settled_by = row.get("status", ""), row.get("settled_by", "")
  if _NEITHER.match(row.get("touches", "")):
    return ""
  if _ABSENT.match(status):
    lacks = []
    if not sourced(settled_by):
      lacks.append("`settled_by` does not quote the rule that requires the record")
    if empty(row.get("needed")):
      lacks.append("`needed` does not name the one thing to be produced and by whom")
    if not row.get("redone") and not withhold:
      lacks.append("`redone` does not say what was taken out because of it")
    if used:
      lacks.append("numbers that depend on it are still used: " + "; ".join(used[:5])
                   + (f" and {len(used) - 5} more" if len(used) > 5 else ""))
    return "not on file, but " + ", and ".join(lacks) if lacks else ""
  if _CONFLICT.match(status):
    return "" if _QUOTE.search(settled_by) else (
        "a conflict of sources, but `settled_by` does not quote the rule of precedence that"
        " decides it")
  if not _SETTLED.match(status):
    return "still open: it touches " + (row.get("touches") or "(not said what)")
  if empty(settled_by):
    return ("called settled, but `settled_by` is empty: it touches "
            + (row.get("touches") or "(not said what)"))
  if not sourced(settled_by) and not (
      loose and (_CODE.search(settled_by) or computed(settled_by))):
    return (f'"settled" by an assumption ("{settled_by[:120]}"), with no source or computation'
            if _WEAK.search(settled_by) else
            f'"settled" by "{settled_by[:120]}", which names no source and shows no computation')
  return ""


def _depends(row: dict[str, str], doubt: dict[str, str]) -> bool:
  """Whether a row says that it depends on a doubt, by the doubt's id or its text."""
  on = " ".join(row.get("depends_on", "").lower().split())
  name, text = (" ".join(doubt.get(k, "").lower().split()) for k in ("id", "text"))
  return bool(on) and bool(
      name and re.search(rf"(?<![\w.\-]){re.escape(name)}(?![\w\-]|\.\w)", on)
      or len(on) > 11 and on in text or len(text) > 11 and text in on)


def failures(data: bytes | None, ask: bool = True, loose: bool = False,
             withhold: bool = False) -> list[Failure]:
  """The rows that block the finish, in the order of the record.

  Args:
    data: The record file.
    ask: Whether a record without any doubt is itself a failure: once in a task.
    loose: Whether a record's number or a declared computation counts as a source, and a
      number row that says that nothing is issued as void (plain5).
    withhold: Whether a missing record takes nothing out of the work by itself (plain5).
  """
  rows = rows_of(data)
  if not rows or "kind" not in rows[0]:
    return [Failure(0, "", "the record file is missing, empty or not a CSV with the columns"
                           " it should have, so no doubt can be checked")] if ask else []
  out, found = [], False
  live = [r for r in rows if not _DOUBT.search(r.get("kind", ""))
          and not _VOID.match(r.get("status", ""))
          and not (loose and _WITHHELD.search(r.get("text", "")))
          # a number that a file supplies stands without the missing record
          and not (withhold and FILE.search(r.get("source", "")))]
  for n, row in enumerate(rows, 2):
    kind = row.get("kind", "")
    if _DOUBT.search(kind):
      found = True
      why = _doubt(row, [" ".join(r.get("text", "").split())[:80] for r in live
                         if _depends(r, row)], loose, withhold)
    elif re.search(r"assum", kind, re.I):
      found = True
      contradicted = _CONTRADICTED.search(row.get("status", ""))
      why = ("a source contradicts it, and `redone` does not say what was recomputed or"
             " rewritten because of that") if contradicted and empty(row.get("redone")) else ""
    elif re.match(r"number", kind, re.I):
      why = ("a number is used or it is void: settle what it depends on, or take it out"
             ) if _CONDITIONAL.search(row.get("status", "")) else ""
    else:
      continue
    if why:
      out.append(Failure(n, " ".join(row.get("text", "").split()), why))
  if not found and ask:
    out.append(Failure(0, "", "the record holds no doubt and no assumption. Go through your"
                              " work and add a row for each one you had; if there truly was"
                              " none, add one doubt row that says so, settled, touching"
                              " neither"))
  return out
