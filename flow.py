"""The stages around the agent: the work, then a check of the saved files.

`serve.py` gives this module the task session, the file gate and one coroutine,
`turn(prompt, thread="main", budget_sec=None)`, which sends a prompt to the
agent and returns when it stops. Prompts with the same `thread` share one
conversation.

  1. work   The agent does the task under `BASIC_RULES`, which end with its own
            check of the saved files.
  2. files  The harness opens every file the task asks for and sends the agent
            back, at most twice, when one is missing or unreadable.

A second conversation that re-derived the decisions and corrected the draft was
measured and removed: on six tasks it added 73% to cost and no reliable gain.

Everything here is general: no task is named, and no grader or reference
answer is ever read.

The deliverable path rules (`deliverable_paths` and the expressions above it)
come from ple-agy-harness by kuotunyu (Apache-2.0); see NOTICE.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import pathlib
import posixpath
import re
import shlex
import tarfile
from typing import Any, Awaitable, Callable

# An absolute path, or a relative one with at least one folder
# (output/solution.py), ending in a file extension.
_PATH = re.compile(
    r"(?<![\w/.\-:])(/?(?:[\w.\-]+/)+[\w.\-]+\.[A-Za-z][A-Za-z0-9]{0,4}|"
    r"/[\w.\-]+\.[A-Za-z][A-Za-z0-9]{0,4})(?![\w/])"
)
# Standalone filename without a folder (e.g. report.xlsx), matched only next to
# a write verb and restricted to known file extensions.
_BARE_FILE = re.compile(
    r"(?<![\w/.\-:@])([A-Za-z0-9][\w.\-]*\.([A-Za-z][A-Za-z0-9]{1,5}))(?![\w/])"
)
_BARE_EXTS = frozenset((
    "md", "txt", "pdf", "docx", "doc", "rtf", "odt", "tex", "html", "htm",
    "xlsx", "xls", "xlsm", "csv", "tsv", "ods", "pptx", "ppt", "odp",
    "json", "jsonl", "yaml", "yml", "xml", "toml", "ini", "sql", "db",
    "sqlite", "zip", "tar", "gz", "tgz", "py", "sh", "js", "ts", "cpp",
    "ipynb", "dxf", "dwg", "ifc", "step", "stp", "iges", "igs", "stl", "obj",
    "vtk", "vtu", "msh", "inp", "fds", "png", "jpg", "jpeg", "svg", "tif",
    "tiff", "webp", "gif", "bmp", "eps", "eml", "msg",
))
_BARE_VERB_MAX_GAP = 120
_WRITE = re.compile(
    r"\b(?:write|save|deliver|output|produce|submit|export|create|store|"
    r"place)\w*\b",
    re.IGNORECASE,
)

_SENTENCE_END = re.compile(r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)\.(?:\s)|\n\s*\n", re.I)
# Words between the verb and the path that make the path an input
# ("write a note based on /data/loads.csv").
_INPUT_LEAD = re.compile(
    r"\b(?:from|using|based on|according to|per|see|read|given in|listed in|"
    r"provided in|found in|described in|in accordance with)\b",
    re.IGNORECASE,
)
# "One self-contained Python script at output/solution.py that builds ..."
_MADE_AT = re.compile(r"\b(?:one|a|an)\s+[\w\- ]{0,60}\b(?:script|file|model|report|"
                      r"memo|document|workbook)\s+(?:at|in)\s+`?$", re.IGNORECASE)
_OPTIONAL = re.compile(r"\b(?:optional(?:ly)?|you may|if you wish|may also)\b",
                       re.IGNORECASE)
# A heading or label line that introduces a list of outputs.
_OUTPUT_HEADING = re.compile(
    r"^\s*(?:#+\s*)?(?:\*\*)?[^\n]{0,60}\b(?:deliverables?|outputs?|"
    r"submissions?|submit|files? to (?:produce|write|deliver))\b[^\n]{0,60}$",
    re.IGNORECASE | re.MULTILINE,
)
_HEADING_LINE = re.compile(r"^\s*(?:#+\s|\*\*[^*\n]+\*\*\s*:?\s*$|[^\n]{1,80}:\s*$)",
                           re.MULTILINE)


def _under_output_heading(instruction: str, pos: int) -> bool:
  """Says whether the nearest heading or label above `pos` names outputs."""
  above = instruction[max(0, pos - 2000) : pos]
  headings = list(_HEADING_LINE.finditer(above))
  if not headings:
    return False
  line = above[headings[-1].start() :].split("\n", 1)[0]
  return bool(_OUTPUT_HEADING.search(line))


def deliverable_paths(instruction: str, workdir: str = "") -> list[str]:
  """Returns the absolute file paths the instruction asks to be written.

  A path counts when the same sentence, before the path, has a verb such as
  write, save or deliver and no input word ("from", "based on") sits between
  that verb and the path, or when the path is listed under a heading such as
  "Deliverables" or "Outputs:". Bare filenames without a folder (such as
  "report.xlsx") count only when `workdir` is a non-root folder and a write
  verb sits nearby in the same sentence.
  """
  found: list[str] = []
  relative: list[str] = []
  path_spans: list[tuple[int, int]] = []
  for match in _PATH.finditer(instruction):
    path_spans.append((match.start(), match.end()))
    path = match.group(1)
    bucket = found
    if not path.startswith("/"):
      if not workdir or workdir == "/" or path.startswith("../"):
        continue  # a relative path needs the task folder to be checked
      path = posixpath.normpath(posixpath.join(workdir, path))
      bucket = relative
    if path in bucket:
      continue
    before = instruction[max(0, match.start() - 300) : match.start()]
    ends = list(_SENTENCE_END.finditer(before))
    sentence = before[ends[-1].end() :] if ends else before
    line = instruction[instruction.rfind("\n", 0, match.start()) + 1 : match.start()]
    if _OPTIONAL.search(sentence) or _OPTIONAL.search(line):
      continue  # an optional side file must not be required by the gate
    verbs = list(_WRITE.finditer(sentence))
    if verbs and not _INPUT_LEAD.search(sentence[verbs[-1].end() :]):
      bucket.append(path)
    elif _under_output_heading(instruction, match.start()) or _MADE_AT.search(before):
      bucket.append(path)
  if workdir and workdir != "/":
    for match in _BARE_FILE.finditer(instruction):
      if any(s <= match.start() and match.end() <= e for s, e in path_spans):
        continue
      name = match.group(1)
      ext = match.group(2).lower()
      if ext not in _BARE_EXTS:
        continue
      stem = name[: -(len(ext) + 1)]
      if stem.endswith(".") or not re.search(r"[A-Za-z]", stem):
        continue
      follows = _IN_FOLDER.match(instruction, match.end())
      folder = follows.group(1) if follows else output_folder(instruction, workdir)
      path = posixpath.normpath(posixpath.join(workdir, folder, name))
      if path in relative or path in found:
        continue
      before = instruction[max(0, match.start() - 300) : match.start()]
      ends = list(_SENTENCE_END.finditer(before))
      sentence = before[ends[-1].end() :] if ends else before
      line = instruction[instruction.rfind("\n", 0, match.start()) + 1 : match.start()]
      if _OPTIONAL.search(sentence) or _OPTIONAL.search(line):
        continue
      verbs = list(_WRITE.finditer(sentence))
      if (
          verbs
          and len(sentence) - verbs[-1].end() <= _BARE_VERB_MAX_GAP
          and not _INPUT_LEAD.search(sentence[verbs[-1].end() :])
      ):
        relative.append(path)
  # Absolute paths are exact. Beside them, a relative one counts only when it
  # falls in the same folder as an absolute one: otherwise the task folder may
  # not be where it is rooted, and a file that is not asked for would send the
  # agent back for nothing.
  if not found:
    return relative
  folders = {posixpath.dirname(p) for p in found}
  return found + [p for p in relative
                  if p not in found and posixpath.dirname(p) in folders]


# "Save the files that make up your answer under `output/`".
_FOLDER = re.compile(
    r"\b(?:save|write|put|place|store|deliver)\b[^.\n]{0,120}?"
    r"\b(?:under|in|into|to)\s+(?:the\s+)?`?((?:/|\./)?(?:[\w\-]+/)+)`?(?=[\s.,;)]|$)",
    re.IGNORECASE,
)
# "Return your work as a single Word document named Memo.docx".
_NAMED = re.compile(
    r"\b(?:named|called|titled)\s+[`\"']?([A-Za-z0-9][\w\-]*(?:\.[\w\-]+)*"
    r"\.([A-Za-z][A-Za-z0-9]{1,5}))\b",
    re.IGNORECASE,
)
_HAND_OVER = re.compile(
    r"\b(?:return|deliver|submit|provide|issue|produce|write|save)\b", re.IGNORECASE
)
# "report.xlsx in output/": the folder that follows a bare name.
_IN_FOLDER = re.compile(
    r"[`\"']?\s+(?:in|under|into|inside|to)\s+(?:the\s+)?`?"
    r"((?:/|\./)?(?:[\w\-]+/)+)`?(?=[\s.,;)]|$)",
    re.IGNORECASE,
)


def output_folder(instruction: str, workdir: str = "") -> str:
  """The folder the answer goes in, when the task names one but no file."""
  match = _FOLDER.search(instruction)
  if not match:
    return ""
  folder = match.group(1)
  if not folder.startswith("/"):
    if not workdir or workdir == "/":
      return ""
    folder = posixpath.join(workdir, folder)
  return posixpath.normpath(folder)


def named_files(instruction: str) -> list[str]:
  """Deliverables given by file name only, with no folder."""
  names = []
  for match in _NAMED.finditer(instruction):
    if match.group(2).lower() not in _BARE_EXTS:
      continue
    before = instruction[max(0, match.start() - 300) : match.start()]
    ends = list(_SENTENCE_END.finditer(before))
    sentence = before[ends[-1].end() :] if ends else before
    verbs = list(_HAND_OVER.finditer(sentence))
    if verbs and not _INPUT_LEAD.search(sentence[verbs[-1].end() :]):
      names.append(match.group(1))
  return list(dict.fromkeys(names))


BASIC_RULES = """\
- Follow the requested format, paths and file names exactly. Where the task gives
  a verbatim output format, emit it as given, with no decoration. Otherwise answer
  each question separately and plainly, near the start.
- Check what the request and the project's own documents take for granted against
  the governing source: current revision, drawings, raw data, applicable limits. A
  statement in a record is a claim until its source supports it.
- Decide every point the evidence settles, and say so firmly. A design, calculation
  or file the task orders is always delivered complete, with the assumptions it
  needed stated. Only a claim that something exists, was tested, is available or is
  approved may be withheld, and only when the record that would prove it is missing,
  outdated or contradicted. Then give no number or approval in its place: say what
  is missing, what that prevents and who must supply it, and settle everything that
  does not depend on it.
- Give every check, screen or question its own explicit result. When the data a
  check needs is not on file, its result is inconclusive: do not work out a pass from
  indirect evidence or put a similar record in its place. Name the missing record, and
  apply what the governing procedure says for that case.
- Where the task sets a schema, template or hard limits, meet all of them exactly
  before improving anything else, and add no text a strict format does not allow.
- Where a file lists the requirements you applied with their sources, treat a
  requirement you met but did not list as missed. Go through every governing
  document, drawing note, model property and table, clause by clause. One row is one
  document, one clause and one quantity, with the value printed there and its unit,
  never your own result. Record the whole chain of each check: loads, coefficients
  by zone or direction, factors, every capacity compared and not only the governing
  one, and the limit. Requirements stated in words count too. Never cite a
  superseded document. If rows are limited, drop repeats and results first.
- Give each conclusion with its evidence: source and place in it, the values with
  units, the limit it is compared with, and what the records do not contain when
  that matters. Keep verified facts, calculations and assumptions apart.
- Open every input file, drawings and images included, before you decide anything.
  Read every value taken from a drawing or image twice, the second time zoomed in,
  and compare it with the schedule, table or other sheet that also gives it. One
  misread size can fail a whole design.
- A failed check is answered by changing the work, never by loosening or replacing
  the check. When two checks disagree, the stricter one stands until you can show
  from the source why it is wrong. Before trusting a check you wrote or a library
  gives you, confirm that it catches a case you know is bad.
- After the last change to a design, recalculate from the final version, so that
  drawings, schedules, calculations and reports all give the same values.
- Before you finish, reopen the saved files as the reader will get them. Go through
  the task line by line: every question answered, every limit tested against the
  saved file with a script where possible, the same value everywhere it is
  repeated, and work in apps saved once and not duplicated.
- Write Python to script files and run those. Keep helper modules silent on import.
  Change existing files with `edit_file` rather than rewriting them.
"""


WORK_DIR = "/tmp/ple"
MARKER = WORK_DIR + "/.start"
# A turn that sends the agent back needs at least this much time.
MIN_TURN_SEC = 600
# Time the work leaves for the file check and its repairs.
RESERVE_SEC = 1800
# The evaluator stops a task at 100M tokens, cached ones included. No new
# turn starts above this.
TOKEN_GUARD = 60_000_000
MAX_FILE_RETURNS = 2
MAX_SNAPSHOT = 200 << 20


def draft_prompt(instruction: str) -> str:
  """The task, then the general working rules."""
  return f"{instruction}\n\n---\nWorking rules:\n{BASIC_RULES}"


def files_prompt(problems: list[str]) -> str:
  """Sends the agent back for files that are missing or do not open."""
  listed = "\n".join(f"- {p}" for p in problems)
  return (
      "The harness opened the files the task asks for and found these"
      f" problems:\n{listed}\n\n"
      "Fix each one at the exact path and in the format the task asks for,"
      " then check that the file opens. If a listed path is not something the"
      " task asks you to deliver, leave it alone and say so in one line. End"
      " with the complete final summary of the task, not only this fix."
  )


class Flow:
  """Runs one task through its stages."""

  def __init__(
      self,
      session: Any,
      gate: Any,
      turn: Callable[..., Awaitable[None]],
      tokens: Callable[[], int] = lambda: 0,
  ):
    self.session, self.gate, self.turn = session, gate, turn
    self.tokens = tokens
    self.deliverables = deliverable_paths(
        session.instruction, session.workdir or ""
    )
    # Used only when the instruction gives no exact path.
    self.folder = "" if self.deliverables else output_folder(
        session.instruction, session.workdir or ""
    )
    self.names = [] if self.deliverables else named_files(session.instruction)
    self.key = hashlib.sha256(session.instruction.encode()).hexdigest()[:16]
    # Developer runs only: where the draft is saved, and where one is read back
    # so that it can be judged again without running the model.
    self.save_dir = os.environ.get("PLE_DRAFT_SAVE_DIR")
    self.load_dir = os.environ.get("PLE_DRAFT_LOAD_DIR")

  async def run(self) -> None:
    session = self.session
    await session.log(
        f"flow: {len(self.deliverables)} file(s) asked for"
        + (f"; answer folder {self.folder}" if self.folder else "")
        + (f"; by name {', '.join(self.names)}" if self.names else "")
    )
    await self.quiet(f"mkdir -p {WORK_DIR} && touch {MARKER}")
    if self.load_dir:
      await self.load_draft()
    else:
      left = session.time_left()
      budget = None if left is None else max(left * 0.8, left - RESERVE_SEC)
      await self.turn(draft_prompt(session.instruction), budget_sec=budget)
      await self.file_rounds("main", MAX_FILE_RETURNS)
      await self.save_draft()
    if not (session.final_message or "").strip():
      session.final_message = await self.fallback()
      await session.log("flow: the agent gave no final message; wrote one")

  async def fallback(self) -> str:
    """A final message that claims only what is really on disk."""
    there = []
    for path in self.deliverables:
      try:
        data, reason = await self.gate.fetch(path)
      except Exception as exc:  # pylint: disable=broad-exception-caught
        if type(exc).__name__ == "Cancelled":
          raise
        continue
      if data or reason.startswith("too large"):
        there.append(path)
    if there:
      return f"Files saved: {', '.join(there)}. No closing summary was written."
    return "The work stopped before a deliverable or a summary was written."

  async def quiet(self, command: str, timeout_sec: int = 60) -> dict[str, Any]:
    """Runs a housekeeping command whose failure must not end the task."""
    try:
      return await self.session.exec(command, timeout_sec=timeout_sec)
    except Exception as exc:  # pylint: disable=broad-exception-caught
      if type(exc).__name__ == "Cancelled":
        raise
      await self.session.log(f"flow: housekeeping failed ({exc})"[:300])
      return {}

  def may_start(self, need_sec: float) -> str:
    """Returns why another turn may not start, or an empty string."""
    left = self.session.time_left()
    if left is not None and left < need_sec:
      return f"only {int(left)} s are left"
    if self.tokens() > TOKEN_GUARD:
      return f"{self.tokens():,} tokens are used"
    return ""

  # The file check.

  async def locate(self) -> list[str]:
    """Finds the answer files when the task gives a folder or a name only."""
    if self.folder:
      where = f"{shlex.quote(self.folder)} -type f"
    elif self.names:
      match = " -o ".join(f"-name {shlex.quote(n)}" for n in self.names)
      where = f"/ -xdev -type f \\( {match} \\) -not -path '/proc/*'"
    else:
      return []
    done = await self.quiet(
        f"find {where} -newer {MARKER} -print 2>/dev/null | head -n 40"
    )
    return [p for p in str(done.get("output") or "").splitlines()
            if p.startswith("/")]

  async def file_problems(self) -> list[str] | None:
    """Opens every file asked for; returns what is wrong, for the agent.

    `None` means that nothing was checked, which is not the same as no problem.
    """
    if self.folder or self.names:
      self.deliverables = await self.locate()
      if self.folder and not self.deliverables:
        return [f"MISSING {self.folder}/: the answer folder holds no file"]
      seen = {posixpath.basename(p) for p in self.deliverables}
      absent = [n for n in self.names if n not in seen]
      # with apps, the file may exist only in the app's document store
      if self.names and absent and not self.session.mcp_servers:
        return [f"MISSING {n}: no file with this name was written" for n in absent]
    if not self.deliverables:
      return None
    self.gate.items = [
        self.gate_item(path) for path in self.deliverables
    ]
    for attempt in (1, 2):
      try:
        results = await self.gate.check()
        break
      except Exception as exc:  # pylint: disable=broad-exception-caught
        if type(exc).__name__ == "Cancelled":
          raise
        await self.session.log(
            f"files: the check itself failed, try {attempt} ({exc})"[:300]
        )
    else:
      return None
    return [r.line() for r in results if r.status != "PASS"]

  @staticmethod
  def gate_item(path: str) -> Any:
    import gate  # pylint: disable=g-import-not-at-top

    return gate.Deliverable(path, "", [])

  async def file_rounds(self, thread: str, returns: int) -> None:
    for n in range(returns + 1):
      problems = await self.file_problems()
      if problems is None:
        await self.session.log("files: NOT CHECKED")
        return
      await self.session.log(
          f"files: {max(0, len(self.deliverables) - len(problems))} of"
          f" {len(self.deliverables)} open"
      )
      if not problems or n == returns:
        return
      why = self.may_start(MIN_TURN_SEC)
      if why:
        await self.session.log(f"files: not sent back, {why}")
        return
      await self.turn(files_prompt(problems[:20]), thread=thread)

  # Developer runs: save a draft, or start from a saved one.

  def draft_folder(self, root: str) -> pathlib.Path:
    return pathlib.Path(root) / self.key

  async def save_draft(self) -> None:
    """Saves the files changed so far and the summary (developer runs only)."""
    if not self.save_dir:
      return
    tar = f"{WORK_DIR}-draft.tar"
    paths = " ".join(shlex.quote(p) for p in self.deliverables)
    work = shlex.quote(self.session.workdir or "/app")
    await self.quiet(
        f"{{ find -L {work} -type f -newer {MARKER} -size -50M"
        " -not -path '*/__pycache__/*' -print0 2>/dev/null;"
        f" for p in {paths}; do [ -f \"$p\" ] && printf '%s\\0' \"$p\"; done; }}"
        f" | sort -zu | tar --null -P -chf {tar} -T - 2>/dev/null; ls -l {tar}",
        300,
    )
    data, reason = await self.gate.fetch(tar)
    await self.quiet(f"rm -f {tar}")
    if data is None:
      await self.session.log(f"draft: not saved ({reason})")
      return
    folder = self.draft_folder(self.save_dir)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "draft.tar").write_bytes(data)
    (folder / "meta.json").write_text(
        json.dumps(
            {
                "final_message": self.session.final_message or "",
                "deliverables": self.deliverables,
                "first_line": self.session.instruction.strip()[:120],
                "tokens": self.tokens(),
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    await self.session.log(f"draft: saved, {len(data):,} bytes, {self.key}")

  async def load_draft(self) -> None:
    """Puts a saved draft back into a fresh task container."""
    folder = self.draft_folder(self.load_dir)
    data = (folder / "draft.tar").read_bytes()
    if len(data) > MAX_SNAPSHOT:
      raise RuntimeError("the saved draft is too large")
    names = tarfile.open(fileobj=io.BytesIO(data)).getnames()
    tar = f"{WORK_DIR}/draft.tar"
    await self.session.write_file(tar, data)
    done = await self.session.exec(f"tar -P -xf {tar} && rm {tar}", timeout_sec=300)
    if done.get("exit_code") != 0:
      raise RuntimeError(f"the draft was not restored: {done.get('output')}"[:300])
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    self.session.final_message = meta["final_message"]
    await self.session.log(f"draft: restored {len(names)} file(s), {self.key}")
