"""Which parts of the task's source files the agent has been shown (plain3, plain4).

The source files are those that exist when the run starts, so nothing the agent
makes is one of them. The relay's tools report what they delivered, after any
shortening: lines of a text file, characters of a page or rows of a sheet, and
the area of a page or picture that was viewed. A shell command that prints a
source file (shellreads.py) counts too: in full after `cat`, else as a part of
unknown extent.

In the plain4 flow a document counts as shown only when what its text leaves out
(dropped.py) was fetched as well, and the clauses that `list_clauses` returned are
kept here (register.py).

The record is kept in the harness and saved in the work folder, so that a
restarted harness goes on with it.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
import shlex
import time
from typing import Any

import dropped
import shellreads
import taskbridge

MAX_FILES = 3000
MAX_LISTED = 12  # files named in the prompt, unless PLE_MAX_UNREAD says otherwise
MAX_REFERENCES = 20  # a text that names more files is a listing, not a reference
MAX_RANGES = 6  # gaps named for one file
SAVE_SEC = 15
# How much of a document counts as unread while only its comments or the like are.
LOST_SHARE = 0.05
# Folders to look in when the task's own folder is the whole disk.
INPUT_ROOTS = ("/app", "/workspace", "/filesystem", "/data", "/mnt", "/home", "/inputs")
NOT_INPUT = ("/proc", "/sys", "/dev", "/run", "/usr", "/opt", "/lib", "/lib64", "/bin",
             "/sbin", "/boot", "/etc", "/var", "/tmp", "/root")
SKIP = ("*/tools/*", "*/node_modules/*", "*/.*", "*/__pycache__/*", "*/output/*",
        "*/outputs/*")
UNREADABLE = frozenset(
    ".zip .tar .gz .tgz .bz2 .xz .7z .rar .exe .dll .so .o .a .pyc .whl .jar .dwg .rvt .rfa"
    " .nwd .nwc .skp .bin .db .sqlite .sqlite3 .pkl .npy .npz .parquet .h5 .mat .mp3 .mp4"
    " .wav .avi .mov .doc .ppt .msg .mdb .accdb .ttf .otf .woff .woff2".split())
# Words in a path that suggest that the document governs the work.
_GOVERNS = re.compile(
    r"(?<![a-z])(?:basis[ _.\-]*of[ _.\-]*design|bod|specs?|specifications?|codes?"
    r"|standards?|criteria|criterion|requirements?|procedures?|addend(?:um|a)"
    r"|amend(?:ment|ed)s?|rfis?|rev(?:ision|ised)?s?[ _.\-]?[a-z\d]?|supersed\w*"
    r"|errata|bulletins?)(?![a-z])", re.I)
_LISTS = re.compile(r"(?<![\w/.\-])(?:ls|find|tree|du|md5sum|sha256sum|wc|stat|file)\s")
_NAMED = re.compile(r"(?<![\w/.:~\-])/[\w.\-]+(?:/[\w.\-]+)*/?")
_SHOWN = re.compile(r"(?:page|\d+ x \d+ px, frame) (\d+) of (\d+)")
_BOX = re.compile(r"\(x (\d+)%-(\d+)%, y (\d+)%-(\d+)% of the page\)")


def merge(ranges: list[list[int]]) -> list[list[int]]:
  """Ranges (both ends included) sorted, with those that touch joined."""
  out: list[list[int]] = []
  for a, b in sorted(ranges):
    if b < a:
      continue
    if out and a <= out[-1][1] + 1:
      out[-1][1] = max(out[-1][1], b)
    else:
      out.append([a, b])
  return out


def gaps(ranges: list[list[int]], total: int) -> list[list[int]]:
  """What `ranges` leave out of 1..total."""
  out, at = [], 1
  for a, b in merge(ranges):
    if a > at:
      out.append([at, min(a - 1, total)])
    at = max(at, b + 1)
  if at <= total:
    out.append([at, total])
  return [g for g in out if g[0] <= g[1]]


def viewed(boxes: list[list[float]]) -> float:
  """The share of a page that `boxes` cover together, on a 20 x 20 raster."""
  n = 20
  mid = [(i + .5) / n for i in range(n)]
  return sum(any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in boxes)
             for x in mid for y in mid) / n ** 2


def spans(ranges: list[list[int]], most: int = MAX_RANGES) -> str:
  """Ranges as text, e.g. `1-3, 7`, at most `most` of them, the largest."""
  top = sorted(sorted(ranges, key=lambda r: r[0] - r[1])[:most])
  text = ", ".join(f"{a:,}" if a == b else f"{a:,}-{b:,}" for a, b in top)
  return text + (f" and {len(ranges) - most} more" if len(ranges) > most else "")


class Reads:
  """The record for one task."""

  def __init__(self, session: Any, gate: Any, folder: str):
    self.session, self.gate = session, gate
    self.folder, self.path = folder, f"{folder}/reads.json"
    self.listing = f"{folder}/sources.tsv"
    self.key = hashlib.sha256(session.instruction.encode()).hexdigest()[:16]
    self.sources: dict[str, int] | None = None  # path: bytes; None when not listed
    self.cut = False
    self.files: dict[str, dict[str, Any]] = {}
    self.saved_at, self.dirty = 0.0, False
    self.referred: set[str] = set()  # files named in documents the agent has read
    self._names: re.Pattern[str] | None = None
    self.paused = False  # another conversation is reading
    self.tops: dict[str, str] = {}  # top folder: what it is a link to
    self.searches = False  # plain5: a keyword search is noted, but is no read
    self.deliverables: list[str] = []  # plain5: what the flow found, for regtools.py

  # What was delivered.

  def _file(self, path: str) -> dict[str, Any]:
    home = self.session.workdir or "/"
    self.dirty = True
    return self.files.setdefault(posixpath.normpath(posixpath.join(home, path)), {})

  def lines(self, path: str, start: int, end: int, total: int) -> None:
    entry = self._file(path)
    old = entry.get("lines") or {}
    entry["lines"] = {"total": total, "seen": merge(
        (old.get("seen") or [] if old.get("total") == total else []) + [[start, end]])}

  def parts(self, path: str, unit: str, count: int, shown: list[dict[str, Any]],
            view: str = "units") -> None:
    """Notes parts of pages, slides, sheets: `n`, `what`, `start`, `end`, `total`.

    `blank` marks a page without text, which only a view can show. `view` keeps
    the plain text apart from the text with marks, whose parts differ (plain4).
    """
    units = self._units(path, unit, count, view)
    for part in shown:
      old = units["parts"].get(str(part["n"])) or {}
      ranges = old.get("seen") or [] if old.get("total") == part["total"] else []
      units["parts"][str(part["n"])] = {
          "what": part["what"], "total": part["total"], "blank": bool(part.get("blank")),
          "seen": merge(ranges + [[part["start"], part["end"]]])}

  def _units(self, path: str, unit: str, count: int, view: str = "units") -> dict[str, Any]:
    entry = self._file(path)
    units = entry.get(view)
    if not units or units["count"] != count:
      units = entry[view] = {"unit": unit, "count": count, "parts": {}, "boxes": {}}
    return units

  def whole(self, path: str, shown: tuple[str, int, list[dict[str, Any]]], extras: Any,
            kinds: tuple[str, ...], text: str) -> None:
    """Notes a read of the plain4 flow, and which left-out items it showed.

    Args:
      path: The file.
      shown: The unit, how many there are, and the parts shown, as for `parts`.
      extras: What the document holds beside its text (dropped.Extras).
      kinds: The kinds of it that this read was asked for.
      text: What the agent saw.
    """
    self.parts(path, *shown, view="marked" if kinds else "units")
    entry = self._file(path)
    entry["extras"] = {"counts": extras.lost(),
                       "formulas": {str(n): c for n, c in extras.formula_sheets.items()}}
    if "formulas" in kinds:
      self.parts(path, *shown, view="formulas")
    if kinds:
      marks = entry.setdefault("marks", {})
      for kind, numbers in dropped.shown(text).items():
        marks[kind] = merge(marks.get(kind, []) + [[n, n] for n in numbers])

  def clauses(self, path: str, units: list[dict[str, Any]], start: int, end: int) -> None:
    """Notes the units of a document that `list_clauses` returned (plain4)."""
    entry = self._file(path)
    old = entry.get("clauses") or {}
    entry["clauses"] = {"units": units, "seen": merge(
        (old.get("seen") or [] if len(old.get("units") or []) == len(units) else [])
        + ([[start, end]] if end >= start else []))}

  def view(self, path: str, text: str) -> None:
    """Notes a page or picture shown by `view`, from the line that describes it."""
    text = text.removeprefix(f"{path}: ")
    match, box = _SHOWN.match(text), _BOX.search(text)
    unit = "page" if text.startswith("page ") else "picture"
    n, count = (int(match[1]), int(match[2])) if match else (1, 1)
    area = ([int(box[1]) / 100, int(box[3]) / 100, int(box[2]) / 100, int(box[4]) / 100]
            if box else [0, 0, 1, 1])
    self._units(path, unit, count)["boxes"].setdefault(str(n), []).append(area)

  def mention(self, path: str, text: str) -> None:
    """Notes the source files that a document names, from the text just shown.

    Args:
      path: The document; "" when it is not known.
      text: What the agent saw of it.
    """
    if not self.sources:
      return
    by_name: dict[str, list[str]] = {}
    for source in self.sources:
      by_name.setdefault(posixpath.basename(source).lower(), []).append(source)
    if self._names is None:
      self._names = re.compile(r"(?<![\w\-])(?:" + "|".join(
          re.escape(n) for n in sorted(by_name, key=len, reverse=True)) + r")(?![\w\-])")
    found = set(self._names.findall(text.lower()))
    if len(found) <= MAX_REFERENCES:
      home = self.session.workdir or "/"
      own = posixpath.normpath(posixpath.join(home, path)) if path else ""
      new = {p for n in found for p in by_name[n]} - {own}
      self.dirty = self.dirty or not new <= self.referred
      self.referred |= new

  async def shell(self, command: str, cut: bool, text: str = "") -> None:
    """Notes the source files that a shell command printed.

    Args:
      command: The command as the agent wrote it.
      cut: Whether the agent saw only the start of the output.
      text: The output as shown.
    """
    if not self.sources:
      return
    home = posixpath.normpath(self.session.workdir or "/")
    top = lambda p: "/" + p.split("/")[1]
    new = {top(p) for p in (home, *self.sources, *_NAMED.findall(command))} - {
        "/", *self.tops}
    if new:
      self.tops.update(await self.gate.canonical(sorted(new)))
    real = lambda p: self.tops.get(top(p), top(p)) + p[len(top(p)):]
    names = {real(p): p for p in self.sources}
    for link, target in self.tops.items():
      if link != target:
        command = re.sub(rf"(?<![\w/.\-]){re.escape(link)}(?![\w.\-])",
                         lambda _, t=target: t, command)
    read = shellreads.parse(command, real(home), names, self.searches)
    if read and not _LISTS.search(command):  # a listing names files without a reason
      self.mention("", text)
    for path, extent in read.items():
      entry = self._file(names[path])
      if extent == shellreads.SEARCH:
        entry["searched"] = True
      elif entry.get("shell") != shellreads.FULL:
        entry["shell"] = shellreads.PART if cut else extent

  def unreadable(self, path: str, why: str) -> None:
    self._file(path)["unreadable"] = why[:200]

  def routes(self) -> dict[str, Any]:
    """The relay route by which task_mcp.py reports what read_file delivered."""

    async def seen(fields: dict[str, Any]) -> dict[str, Any]:
      path = str(fields.get("path") or "")
      if self.paused:
        return {"ok": True}
      if fields.get("shell"):
        await self.shell(str(fields["shell"]), bool(fields.get("cut")),
                         str(fields.get("text") or ""))
      elif fields.get("image"):
        self.view(path, "")
      elif fields.get("unreadable"):
        self.unreadable(path, str(fields["unreadable"]))
      else:
        self.lines(path, int(fields["start"]), int(fields["end"]), int(fields["total"]))
        self.mention(path, str(fields.get("text") or ""))
      await self.save()
      return {"ok": True}

    return {"tools/seen": seen}

  # Saving, and going on after a restart.

  async def save(self, now: bool = False) -> None:
    """Writes the record when it changed, at most every `SAVE_SEC` seconds."""
    if not self.dirty or not now and time.monotonic() - self.saved_at < SAVE_SEC:
      return
    self.saved_at, self.dirty = time.monotonic(), False
    try:
      await self.session.write_file(self.path, json.dumps({
          "key": self.key, "sources": self.sources, "cut": self.cut,
          "files": self.files, "referred": sorted(self.referred)}).encode())
    except taskbridge.TaskError as exc:
      self.dirty = True
      await self.session.log(f"sources: the record was not saved ({exc})"[:300])

  async def start(self, leave_out: list[str]) -> None:
    """Takes up a saved record, or lists the source files as they are now."""
    data, _ = await self.gate.fetch(self.path)
    try:
      old = json.loads(data or b"")
      if old["key"] == self.key and isinstance(old["sources"], dict):
        self.sources, self.cut, self.files = old["sources"], old["cut"], old["files"]
        self.referred = set(old.get("referred") or [])
        await self.session.log(f"sources: went on with the saved record of"
                               f" {len(self.files)} file(s)")
        return
    except (ValueError, KeyError, TypeError):
      pass
    roots = self.roots(leave_out)
    if roots:
      skip = " ".join(f"-not -path {shlex.quote(p)}" for p in (
          *SKIP, f"{self.folder}/*", f"{posixpath.dirname(taskbridge.APP_OUT_DIR)}/*"))
      await self.session.exec(
          f"timeout 60 find -L {' '.join(map(shlex.quote, roots))} -type f {skip}"
          f" -size +0 -printf '%s\\t%p\\n' 2>/dev/null | sort -u -k2 |"
          f" head -n {MAX_FILES + 1} > {self.listing}", timeout_sec=90)
      data, _ = await self.gate.fetch(self.listing)
      found: dict[str, int] = {}
      for line in (data or b"").decode("utf-8", "replace").splitlines():
        size, _, path = line.partition("\t")
        if size.isdigit() and path.startswith("/") and path not in leave_out:
          found[posixpath.normpath(path)] = int(size)
      if data is not None:
        self.cut = len(found) > MAX_FILES
        self.sources, self.dirty = found, True
    count = "not listed" if self.sources is None else f"{len(self.sources)} file(s)"
    await self.session.log(f"sources: {count} in {' '.join(roots) or 'no folder'}"[:500])
    await self.save(now=True)

  def roots(self, leave_out: list[str]) -> list[str]:
    """The task's folder, and the folders its text names."""
    home = posixpath.normpath(self.session.workdir or "/")
    roots = list(INPUT_ROOTS) if home == "/" else [home]
    for match in _NAMED.finditer(self.session.instruction):
      path = posixpath.normpath(match[0].rstrip("."))
      if posixpath.splitext(path)[1]:
        path = posixpath.dirname(path)
      made = {posixpath.dirname(p) for p in leave_out} | set(leave_out)
      if path != "/" and path not in made and not any(
          path == p or path.startswith(p + "/") for p in NOT_INPUT):
        roots.append(path)
    roots = sorted(set(roots))
    return [r for r in roots
            if not any(r != o and r.startswith(o + "/") for o in roots)]

  # What is left.

  def left(self, entry: dict[str, Any]) -> tuple[float, str]:
    """The share of a file that was never shown, and which part that is."""
    share, what = self.text_left(entry)
    if entry.get("marked"):  # the plain4 reader's view with marks holds the text too
      plain, parts = entry.get("units") or {}, dict(entry["marked"]["parts"])
      if plain.get("count") == entry["marked"]["count"] and plain["unit"] != "part":
        for n, part in plain["parts"].items():  # a page counts by its fuller view
          if n not in parts or not gaps(part["seen"], part["total"]):
            parts[n] = part
      share, what = min((share, what), self.text_left({"units": {
          **entry["marked"], "parts": parts, "boxes": plain.get("boxes") or {}}}))
    lost = self.extras_left(entry)
    if not lost:
      return share, what
    note = "never shown in place: " + ", ".join(
        f"{n} of {k}" for k, n in lost.items()) + (
            f' (read_document with include="{",".join(lost)}")')
    return max(share, LOST_SHARE), f"{what}; {note}" if what else note

  def extras_left(self, entry: dict[str, Any]) -> dict[str, int]:
    """How many left-out items of each kind the agent has not been shown (plain4)."""
    extras, out = entry.get("extras") or {}, {}
    for kind, count in (extras.get("counts") or {}).items():
      if kind == "formulas":
        parts = (entry.get("formulas") or {}).get("parts") or {}
        missing = sum(c for n, c in extras["formulas"].items() if n not in parts
                      or gaps(parts[n]["seen"], parts[n]["total"]))
      else:
        missing = sum(b - a + 1 for a, b in gaps(
            (entry.get("marks") or {}).get(kind) or [], count))
      if missing:
        out[kind] = missing
    return out

  def text_left(self, entry: dict[str, Any]) -> tuple[float, str]:
    """`left` for the plain text alone."""
    shell = entry.get("shell")
    if shell == shellreads.FULL:
      return 0.0, ""
    out = []
    lines = entry.get("lines")
    if lines:
      missing = gaps(lines["seen"], lines["total"])
      share = sum(b - a + 1 for a, b in missing) / max(1, lines["total"])
      out.append((share, f"lines {spans(missing)} of {lines['total']:,} not shown"))
    units = entry.get("units")
    if units:
      share, whole, some = 0.0, [], []
      for n in range(1, units["count"] + 1):
        part = units["parts"].get(str(n))
        area = viewed(units["boxes"].get(str(n)) or [])
        if area >= .95:
          continue
        if part and not part["blank"]:
          missing = gaps(part["seen"], part["total"])
          if missing:
            share += sum(b - a + 1 for a, b in missing) / part["total"]
            some.append(f"{units['unit']} {n}: {part['what']} {spans(missing)} of"
                        f" {part['total']:,} not shown")
        elif part or area:
          share += 1 - area
          some.append(f"{units['unit']} {n}: " + (
              "holds no text and was not viewed" if not area else
              f"only about {area:.0%} of it was viewed"))
        else:
          share += 1
          whole.append([n, n])
      text = [f"{units['unit']} {spans(merge(whole))} of {units['count']} not shown"
              ] if whole else []
      text += some[:MAX_RANGES]
      if len(some) > MAX_RANGES:
        text.append(f"and parts of {len(some) - MAX_RANGES} more")
      out.append((share / max(1, units["count"]), "; ".join(text)))
    # a text file may have been read by line and by part: the fuller one counts
    if shell:
      # how much a grep or a script printed is not known: count it as half
      share, what = min(out) if out else (1.0, "")
      note = "read in part with shell commands"
      return share / 2, f"{what}; {note}" if what else f"{note} only"
    return min(out) if out else (1.0, "only searched by keyword, never read" if entry.get(
        "searched") else "never opened")

  def rank(self, path: str) -> int:
    """0 for a file the task names, 1 for one that a document read by the agent
    names, 2 for one that looks like it governs, else 3."""
    name, text = posixpath.basename(path).lower(), self.session.instruction.lower()
    stem = posixpath.splitext(name)[0]
    if name in text or len(stem) > 5 and re.search(
        rf"(?<![\w\-]){re.escape(stem)}(?![\w\-])", text):
      return 0
    if path in self.referred:
      return 1
    home = posixpath.normpath(self.session.workdir or "/").rstrip("/") + "/"
    return 2 if _GOVERNS.search(path.removeprefix(home).replace("_", " ")) else 3

  async def opened(self) -> set[str]:
    """The source files of which something was shown, a keyword search apart (plain5)."""
    return await self._with(("lines", "units", "marked", "shell", "boxes"))

  async def searched(self) -> set[str]:
    """The source files of which only matching lines were shown (plain5)."""
    return await self._with(("searched",)) - await self.opened()

  async def _with(self, keys: tuple[str, ...]) -> set[str]:
    was = [p for p, e in self.files.items() if any(e.get(k) for k in keys)]
    names, real = list(dict.fromkeys([*(self.sources or {}), *was])), {}
    for i in range(0, len(names), 400):
      real.update(await self.gate.canonical(names[i : i + 400]))
    held = {real.get(p, p) for p in was}
    return {p for p in self.sources or {} if p in was or real.get(p, p) in held}

  async def unread(self) -> dict[str, Any] | None:
    """What was not shown: `gaps`, `unreadable`, `tracked`, `cut`; None if unknown.

    Gaps are in the order of `rank`, the largest first within each rank.
    """
    if self.sources is None:
      return None
    names = list(dict.fromkeys([*self.sources, *self.files]))
    real: dict[str, str] = {}
    for i in range(0, len(names), 400):
      real.update(await self.gate.canonical(names[i : i + 400]))
    known = {}
    for path, entry in self.files.items():
      known.setdefault(real[path], entry)
      known[path] = entry
    rows, unreadable, done = [], [], set()
    for path, size in self.sources.items():
      if real[path] in done:
        continue
      done.add(real[path])
      entry = known.get(path) or known.get(real[path]) or {}
      opened = (entry.get("lines") or entry.get("units") or entry.get("marked")
                or entry.get("shell"))
      if not opened and (entry.get("unreadable")
                         or posixpath.splitext(path.lower())[1] in UNREADABLE):
        unreadable.append(path)
        continue
      share, what = self.left(entry)
      if share > 0:
        rows.append((share * size, path, what))
    rows.sort(key=lambda r: (self.rank(r[1]), -r[0], r[1]))
    return {"gaps": [(p, w) for _, p, w in rows], "unreadable": unreadable,
            "tracked": len(done), "cut": self.cut}
