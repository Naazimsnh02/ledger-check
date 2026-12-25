"""Looks up the words that the record quotes for a settled doubt (plain5).

A doubt is settled by a clause quoted from a source file that the agent opened, or by a
calculation. Code can test the first: the words occur in such a file or they do not. White
space, case, punctuation and line breaks are left out of the comparison. What code cannot
read, such as a scan, a picture or a record in an app, is reported as not verified and never
counts against the agent. Whether the clause answers the question is not tested.
"""

from __future__ import annotations

import asyncio
import posixpath
import re
import unicodedata
from typing import Any, Iterable

import clauses
import documents
import doubts
import dropped
import register
import taskbridge

MAX_BYTES = 80 << 20  # of one file
MAX_FILES = 80  # searched for one record
SECONDS = 150  # for one record
MIN_WORDS = 4  # a shorter quotation that is not found may be a term of the agent's own
RUN = 5  # words in a row that must be found for an unmarked quotation
PARTLY = .6  # share of such runs above which a quotation counts as garbled

_QUOTED = re.compile(r"[\"“«]([^\"“”«»]{8,}?)[\"”»]|(?<!\w)['‘]([^‘]{8,}?)['’](?!\w)")
_GAP = re.compile(r"\s*(?:\[\s*(?:\.{3,}|…)\s*\]|\.{3,}|…)\s*")


def squash(text: str) -> str:
  """Letters, digits, decimal points and limit signs alone, in one case."""
  text = unicodedata.normalize("NFKC", text).casefold()
  text = re.sub(r"(?<!\d)\.|\.(?!\d)", "", text)
  return re.sub(r"[^\w.<>≤≥%°]|_", "", text)


def quoted(cell: str) -> list[str]:
  """The quotations in a cell."""
  found = (a or b for a, b in _QUOTED.findall(cell))
  return [q.strip() for q in found]


def look(text: str, quote: str) -> str:
  """`found`, `partly` or `missing`: whether a squashed text holds a quotation."""
  parts = [s for s in map(squash, _GAP.split(quote)) if s]
  at = 0
  for part in parts:
    hit = text.find(part, at)
    if hit < 0:
      break
    at = hit + len(part)
  else:
    return "found" if parts else "missing"
  words = [w for w in map(squash, quote.split()) if w]
  runs = ["".join(words[i : i + RUN]) for i in range(max(1, len(words) - RUN + 1))]
  return "partly" if sum(r in text for r in runs) >= PARTLY * len(runs) else "missing"


def text_of(path: str, data: bytes) -> tuple[str, bool]:
  """A file's squashed text, and whether a part of it could not be read.

  Raises:
    documents.Unreadable: If it has no text that code can read.
  """
  if path.lower().endswith(".dxf"):
    return squash("\n".join(clauses.lines_of(path, data))), False
  out, blind = [], False
  with documents.PDFIUM:
    kinds = tuple(dropped.KINDS)
    for opened in (documents.open_document, lambda p, d: dropped.open_marked(p, d, kinds)):
      try:
        doc = opened(path, data)
      except documents.Unreadable:
        if not out:
          raise
        continue
      try:
        for n in range(1, doc.count + 1):
          label, text = doc.get(n)
          blind = blind or "(no text" in label
          out.append(text)
      finally:
        if doc.close is not None:
          doc.close()
  return squash("\n".join(out)), blind


class Shelf:
  """The source files as text, read when first asked for and kept for the task."""

  def __init__(self, gate: Any, sources: Iterable[str]):
    self.gate, self.sources = gate, list(sources)
    self.held: dict[str, tuple[str, bool] | None] = {}  # None: not readable by code

  async def text(self, path: str) -> tuple[str, bool] | None:
    if path not in self.held:
      self.held[path] = None
      try:
        data, _ = await self.gate.fetch(path)
        if data and len(data) <= MAX_BYTES:
          self.held[path] = await asyncio.to_thread(text_of, path, data)
      except (documents.Unreadable, taskbridge.TaskError, ValueError, KeyError, OSError):
        pass
    return self.held[path]


async def _search(shelf: Shelf, paths: Iterable[str], quote: str) -> tuple[str, str, bool]:
  """How well any of the files holds a quotation, which one, and whether one was unreadable."""
  best, where, blind = "missing", "", False
  for path in paths:
    held = await shelf.text(path)
    if held is None:
      blind = True
      continue
    how = look(held[0], quote)
    if how == "found":
      return how, path, blind
    if how == "partly":
      best, where = how, path
    blind = blind or held[1]
  return best, where, blind


async def judge(cell: str, shelf: Shelf, opened: set[str], searched: set[str], brief: str,
                apps: bool) -> tuple[str, str]:
  """What the lookup says of one `settled_by`: `ok`, `fail` or `unknown`, and why.

  Args:
    cell: The cell.
    shelf: The source files.
    opened: Those of them that the agent opened.
    searched: Those of them that it only searched by keyword.
    brief: The task's text, which counts as opened.
    apps: Whether the task has apps, whose records are not looked up.
  """
  named = register.named_in(cell, shelf.sources)
  quotes = quoted(cell)
  if not quotes:
    if doubts.computed(cell):
      return "ok", ""
    # a clause copied without quotation marks is a quotation all the same
    quotes = [s for s in re.split(r"[:;\n]", cell) if len(s.split()) > RUN]
    for part in quotes:
      if squash(part) in squash(brief):
        return "ok", ""
      how, _, _ = await _search(shelf, [p for p in named or sorted(opened)[:MAX_FILES]
                                        if p in opened], part)
      if how == "found":
        return "ok", ""
    dark = [p for p in named if await shelf.text(p) is None]
    if dark:
      return "unknown", f"code cannot read {posixpath.basename(dark[0])}"
    if not named and apps:
      return "unknown", "it names no file; an app record is not looked up"
    return "fail", ("it names a source but quotes none of its words in quotation marks, and"
                    " shows no calculation")
  body = squash(brief)
  others = [p for p in shelf.sources if p in opened and p not in named][:MAX_FILES]
  first, closed = [p for p in named if p in opened], [p for p in named if p not in opened]
  found, unsure, lost = 0, [], []
  for quote in quotes:
    if look(body, quote) == "found":
      found += 1
      continue
    how, where, blind = await _search(shelf, first + others, quote)
    if how == "found":
      found += 1
      continue
    short = " ".join(quote.split())[:80]
    unread, at, dark = await _search(shelf, closed, quote)
    if unread == "found":
      if at in searched:
        return "fail", (f'"{short}" stands in {at}, which was only searched by keyword. Open it'
                        " and read the clause to its end")
      unsure.append(f'"{short}" stands in {at}, but no read of that file is on record')
      continue
    foreign = doubts.FILE.search(cell) and not named  # a file that is not on the list
    if len(quote.split()) < MIN_WORDS:
      unsure.append(f'"{short}" was not found, and is too short to be judged')
    elif how == "partly":
      unsure.append(f'"{short}" is close to words in {where}, but not the same')
    elif unread == "partly" or dark or foreign or not shelf.sources or (
        not first and (blind or apps)) or first and any(
            shelf.held.get(p) is None or shelf.held[p][1] for p in first):
      unsure.append(f'"{short}" could not be looked up: its source is an app record, a picture,'
                    " a scan or a file that is not on the list")
    else:
      lost.append(short)
  if lost and not found and not unsure:
    where = ", ".join(posixpath.basename(p) for p in (first + closed)[:3])
    return "fail", (f'the quoted words "{lost[0]}" are not in '
                    + (f"{where} or " if where else "")
                    + "any source file that you opened. Quote the clause as printed")
  if unsure or lost:
    return "unknown", (unsure or [f'"{lost[0]}" was not found, another quotation was'])[0]
  return "ok", ""


async def check(rows: list[dict[str, str]], shelf: Shelf, opened: set[str],
                searched: set[str], brief: str, apps: bool) -> tuple[dict[int, str], list[str]]:
  """Looks up every settled doubt that matters.

  Returns:
    Why a row fails, by its row number in the file, and a line for each row that could not
    be verified.
  """
  failed: dict[int, str] = {}
  notes: list[str] = []
  ends = asyncio.get_running_loop().time() + SECONDS
  for n, row in enumerate(rows, 2):
    if not doubts.is_settled(row):
      continue
    text = " ".join(row.get("text", "").split())[:120]
    left = ends - asyncio.get_running_loop().time()
    try:
      if left <= 0:
        raise asyncio.TimeoutError
      state, why = await asyncio.wait_for(
          judge(row.get("settled_by", ""), shelf, opened, searched, brief, apps), left)
    except asyncio.TimeoutError:
      state, why = "unknown", "there was no time to look it up"
    if state == "fail":
      failed[n] = why
    elif state == "unknown":
      notes.append(f"row {n}: {text} -- {why}")
  return failed, notes
