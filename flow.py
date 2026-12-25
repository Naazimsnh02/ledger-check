"""The stages around the agent. Code runs the job; the agent does one step at a time.

`serve.py` gives this module the task session, the file gate and one coroutine,
`turn(prompt, thread="main", budget_sec=None)`, which sends a prompt to the
agent and returns when it stops. Prompts with the same `thread` share one
conversation.

  1. read       Code indexes every input file by clause, table row and note.
  2. contract   The agent states what must be handed over; code compares it with
                the brief's own words.
  3. work       The agent does the job by the rules of its route and leaves a
                record: values, checks, search, or a decision table for a memo.
                Code opens the files, compares them with the contract and reads
                the record, and sends the agent back at most twice.
  4. challenge  A second conversation recomputes the saved files from the source
                documents, without the first one's reasoning (not for memos).
  5. close      The first conversation settles what was found, at most twice.
  6. accept     Code keeps the version with fewest failures and puts it back
                when a later one is worse, or when a stage breaks.

`PLE_FLOW=plain` runs one work turn and the check that the files asked for are
there and open (at most two returns), without contract, record and challenge.
`PLE_FLOW=plain2` adds the working rules `stages.PLAIN2_RULES` to that turn and, before
the file check, one turn in the same conversation in which the agent settles its
own open points and checks the saved files against the brief. A file that this
turn loses or breaks is put back. `PLE_REVIEW=0` leaves the turn out.
`PLE_FLOW=plain3` is plain2 with `stages.PLAIN3_RULES` (a record file kept on disk), tool
results that say what was cut, a list of unread source files (sources.py) and a check
against the record in the review, and a turn that has the agent reread the record after
the engine compacted the conversation.

Everything here is general: no task is named, and no grader or reference
answer is ever read.

The deliverable path rules (`deliverable_paths` and the expressions above it)
come from ple-agy-harness by kuotunyu (Apache-2.0); see NOTICE.
"""

from __future__ import annotations

import asyncio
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

import clauses
import sources
import stages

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


WORK_DIR = os.environ.get("PLE_WORK_DIR") or "/tmp/ple"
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
MAX_CLOSE = 2
# A challenge needs at least this much time to be worth starting.
MIN_CHALLENGE_SEC = 1500
# Share of the time left that each stage may use.
WORK_SHARE, CHALLENGE_SHARE, CLOSE_SHARE = 0.6, 0.5, 0.6
# In the plain flow only the file check follows the work.
PLAIN_SHARE = 0.9
# In plain2 the review follows the work as well.
PLAIN2_SHARE = 0.8
# A review needs one turn's time and must leave another for a file return.
MIN_REVIEW_SEC = 2 * MIN_TURN_SEC
# plain3: the agent's record, the task's text, and at most this many turns that
# follow a compaction, each with this share of the time left.
RECORD_FILE, BRIEF_FILE = WORK_DIR + "/record.csv", WORK_DIR + "/brief.md"
MAX_COMPACT_TURNS, COMPACT_SHARE = 2, 0.5
# Searching for a file given by name only: the likely folders, then the disk.
FIND_LIKELY_SEC, FIND_DISK_SEC = 40, 60
LIKELY_ROOTS = ("/app", "/workspace", "/output", "/outputs", "/filesystem", "/data",
                "/mnt", "/home", "/root", "/tmp")
SKIP_ROOTS = ("/proc", "/sys", "/dev", "/run", "/usr", "/opt", "/lib", "/lib64",
              "/bin", "/sbin", "/boot", "/etc")
# Input files read for the clause index.
MAX_INPUTS, MAX_INPUT_BYTES, MAX_ALL_BYTES = 400, 80 << 20, 300 << 20
INDEX_SEC = 420
SKIP_INPUT = ("*/tools/*", "*/node_modules/*", "*/.*", "*/__pycache__/*", "*/output/*")
RECORD = ("checks.csv", "search.csv", "decisions.csv", "compare.csv")


def flow_mode() -> str:
  mode = os.environ.get("PLE_FLOW") or "v2"
  if mode not in ("v2", "plain", "plain2", "plain3"):
    raise ValueError(f"PLE_FLOW must be v2, plain, plain2 or plain3, not {mode!r}")
  return mode


def draft_prompt(instruction: str) -> str:
  """The task with the general rules, for a conversation that starts (over)."""
  rules = stages.COMMON
  mode = flow_mode()
  if mode in ("plain2", "plain3"):
    rules += "\n" + stages.PLAIN2_RULES
  if mode == "plain3":
    rules += "\n" + stages.PLAIN3_RULES.format(record=RECORD_FILE, brief=BRIEF_FILE)
  return f"{instruction}\n\n---\nThroughout:\n{rules}"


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
      exhausted: Callable[[], str] = lambda: "",
      reads: Any = None,
      compactions: Callable[[], int] = lambda: 0,
  ):
    self.session, self.gate, self.turn = session, gate, turn
    self.tokens = tokens
    # Why no turn can start any more (the account's quota is used up), or "".
    self.exhausted = exhausted
    mode = flow_mode()
    self.plain = mode != "v2"
    self.reviewed = (mode in ("plain2", "plain3")
                     and os.environ.get("PLE_REVIEW") != "0")
    # plain3: what the agent was shown, and how often the engine compacted its
    # conversation so far.
    self.recorded = mode == "plain3"
    self.reads = (reads or sources.Reads(session, gate, WORK_DIR)) if self.recorded else None
    self.compactions = compactions
    self.compactions_met = self.compact_turns = 0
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
    self.brief = session.instruction
    self.index = self.index_note = ""
    self.contract: dict[str, Any] = {}
    self.contract_asked = False
    self.route = "calculation"
    self.unopened = False
    self.absent = 0  # named files not found that may be elsewhere
    self.search_cut = False
    self.best: dict[str, Any] | None = None
    self.best_stamp = self.best_message = ""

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
    elif self.plain:
      if self.recorded:
        await self.guarded("sources", self.prepare())
      await self.turn(draft_prompt(session.instruction),
                      budget_sec=self.share(PLAIN2_SHARE if self.reviewed else PLAIN_SHARE))
      if self.recorded:
        await self.guarded("record", self.record("after the work"))
        # with little time left the review, which checks the record too, goes first
        need = 2 * MIN_REVIEW_SEC if self.reviewed else MIN_REVIEW_SEC
        await self.guarded("compaction", self.after_compaction(need, guard=True))
      if self.reviewed:
        await self.guarded("review", self.review())
      await self.work_rounds()
      await self.save_draft()
    else:
      await self.guarded("read", self.read_inputs())
      await self.guarded("contract", self.make_contract())
      await self.turn(
          self.opening() + stages.work_prompt(self.route, WORK_DIR),
          budget_sec=self.share(WORK_SHARE),
      )
      await self.work_rounds()
      await self.save_draft()
      if self.route != "memo" and self.deliverables:
        await self.guarded("challenge", self.challenge_rounds())
        await self.guarded("restore", self.put_best_back())
    if not (session.final_message or "").strip():
      session.final_message = await self.fallback()
      await session.log("flow: the agent gave no final message; wrote one")

  async def guarded(self, name: str, step: Awaitable[Any]) -> Any:
    """Runs a stage whose failure must not lose the work already saved."""
    try:
      return await step
    except Exception as exc:  # pylint: disable=broad-exception-caught
      if type(exc).__name__ == "Cancelled":
        raise
      await self.session.log(f"{name}: stopped ({type(exc).__name__}: {exc})"[:400])
      return None

  def share(self, part: float) -> float | None:
    """Seconds this stage may use, keeping time for the file check."""
    left = self.session.time_left()
    return None if left is None else max(60, min(left * part, left - RESERVE_SEC / 3))

  def opening(self) -> str:
    """The task itself, unless the contract turn has already given it."""
    return "" if self.contract_asked else f"{self.session.instruction}\n\n---\n"

  # 1. Reading the inputs.

  async def read_inputs(self) -> None:
    work = self.session.workdir or "/app"
    if posixpath.normpath(work) == "/":
      return
    skip = " ".join(f"-not -path {shlex.quote(p)}" for p in SKIP_INPUT)
    done = await self.session.exec(
        f"find -L {shlex.quote(work)} -type f {skip} -size +0 -printf '%s\\t%p\\n'"
        f" 2>/dev/null | sort -n | head -n {MAX_INPUTS}", timeout_sec=120)
    sized = []
    for line in str(done.get("output") or "").splitlines():
      size, _, path = line.partition("\t")
      if size.isdigit() and path.startswith("/") and path not in self.deliverables:
        sized.append((int(size), path))
    paths = [p for _, p in sized]
    loop, rows, unread, total = asyncio.get_running_loop(), {}, [], 0
    ends = loop.time() + INDEX_SEC
    for size, path in sized:
      ext = posixpath.splitext(path.lower())[1]
      if ext == ".md" and posixpath.basename(path).lower() in self.session.instruction.lower():
        data, _ = await self.gate.fetch(path)
        self.brief += "\n" + (data or b"").decode("utf-8", "replace")
      if ext not in clauses.READ:
        if ext in clauses.LOOK:
          unread.append(path)
        continue
      total += size
      if size > MAX_INPUT_BYTES or total > MAX_ALL_BYTES or loop.time() > ends:
        unread.append(path)
        continue
      data, _ = await self.gate.fetch(path)
      try:
        rows[path] = await asyncio.wait_for(
            asyncio.to_thread(clauses.index_file, path, data or b""), 120)
      except Exception:  # pylint: disable=broad-exception-caught
        unread.append(path)
        continue
      if not rows[path]:
        unread.append(path)
    if not rows:
      return
    old = clauses.superseded(paths)
    self.index = f"{WORK_DIR}/clauses.csv"
    await self.session.write_file(self.index, clauses.to_csv(rows, old))
    count = sum(map(len, rows.values()))
    self.index_note = (
        f"{self.index} holds the text of the {len(rows)} readable input files by clause,"
        " table row and note (file, place, superseded, text); search it to find"
        " requirements, and open the document itself before you rely on one."
        + (" No text could be read from: " + ", ".join(unread[:30])
           + ". Look at those yourself." if unread else ""))
    await self.session.log(
        f"read: {len(rows)} files, {count} clauses, {len(old)} superseded,"
        f" {len(unread)} to look at")

  # 2. The contract.

  async def make_contract(self) -> None:
    self.contract_asked = True
    path = f"{WORK_DIR}/contract.json"
    prompt = stages.contract_prompt(
        self.session.instruction, WORK_DIR, self.index_note)
    for n in range(2):
      await self.turn(prompt, budget_sec=self.share(0.1))
      data, _ = await self.gate.fetch(path)
      self.contract = stages.load_json(data)
      problems = stages.contract_problems(self.contract, self.brief)
      if not problems:
        break
      prompt = stages.contract_fix_prompt(problems, WORK_DIR)
    await self.session.log(
        f"contract: {len(problems)} problem(s) left" + "".join(f"; {p}" for p in problems)[:600])
    if not isinstance(self.contract, dict) or not isinstance(self.contract.get("files"), list):
      self.contract = {}
    self.contract["files"] = [f for f in self.contract.get("files", [])
                              if isinstance(f, dict) and f.get("path")]
    if self.contract.get("route") in stages.ROUTES:
      self.route = self.contract["route"]
    await self.session.log(f"contract: route {self.route}, {len(self.contract['files'])} file(s)")

  # 3. The checks after the work.

  async def saved_files(self) -> dict[str, bytes]:
    out = {}
    for path in self.deliverables:
      data, _ = await self.gate.fetch(path)
      if data:
        out[path] = data
    return out

  async def work_problems(self) -> tuple[list[str], list[str]]:
    """What code finds in the files and in the record: (problems, notices)."""
    opened = await self.file_problems()
    # A named file that may be in an app only is asked for once, not twice.
    self.unopened = len(opened or []) > self.absent
    if opened is None:
      await self.session.log("files: NOT CHECKED")
    else:
      total = len(self.deliverables) + self.absent
      await self.session.log(
          f"files: {max(0, total - len(opened))} of {total} open")
    problems, notices = list(opened or []), []
    if self.contract.get("files") and self.deliverables:
      found, notices = await asyncio.to_thread(
          stages.file_problems, self.contract, await self.saved_files())
      problems += found
    if self.contract:
      record = {}
      for name in RECORD:
        record[name], _ = await self.gate.fetch(f"{WORK_DIR}/{name}")
      problems += stages.record_problems(self.contract, record)
    return problems, notices

  async def work_rounds(self) -> None:
    told: set[str] = set()
    last: list[str] = []
    for n in range(MAX_FILE_RETURNS + 1):
      problems, notices = await self.work_problems()
      notices = [x for x in notices if x not in told]
      told.update(notices)
      for p in problems + notices:
        await self.session.log(f"work check {n + 1}: {p}"[:300])
      if not problems and not notices or n == MAX_FILE_RETURNS:
        return
      if n and problems == last and not notices and not self.unopened:
        await self.session.log("work: the same findings again, not sent back twice")
        return
      last = problems
      why = self.may_start(MIN_TURN_SEC)
      if why:
        await self.session.log(f"work: not sent back, {why}")
        return
      await self.turn(
          files_prompt(problems[:20]) if self.plain else
          stages.return_prompt(problems, notices) if problems else
          stages.return_prompt(["no failure, but see below"], notices),
          budget_sec=self.share(CLOSE_SHARE))
      await self.guarded("compaction", self.after_compaction(guard=True))

  # The record, the unread sources and compactions (plain3).

  async def prepare(self) -> None:
    """Saves the task's text and notes which source files there are."""
    await self.session.write_file(BRIEF_FILE, self.session.instruction.encode())
    await self.reads.start([*self.deliverables, *([self.folder] if self.folder else [])])

  async def record(self, when: str) -> bool:
    """Logs what the record file holds; true when it is too thin to use."""
    data, _ = await self.gate.fetch(RECORD_FILE)
    state, thin = stages.record_state(data)
    await self.session.log(f"record: {when}, {RECORD_FILE} {state}")
    return thin

  async def after_compaction(self, need: float = MIN_REVIEW_SEC,
                             guard: bool = False) -> None:
    """Has the agent reread its record when the last turn was compacted.

    The engine reads one prompt per run, so nothing can be said to it while it
    works; this is the first moment at which the harness can speak.

    Args:
      need: Seconds that must be left for a turn to start.
      guard: Puts back a file that this turn loses or breaks. The review has its
        own guard around both turns.
    """
    log = self.session.log
    while self.recorded and self.compactions() > self.compactions_met:
      if self.compact_turns >= MAX_COMPACT_TURNS:
        why = f"{MAX_COMPACT_TURNS} such turns were already sent"
      else:
        why = "the quota is used up" if self.exhausted() else self.may_start(need)
      new, self.compactions_met = (
          self.compactions() - self.compactions_met, self.compactions())
      if why:
        await log(f"compaction: {new} in the last turn, no reread turn sent, {why}")
        return
      self.compact_turns += 1
      thin = await self.record("after a compaction")
      await log(f"compaction: {new} in the last turn, sending reread turn"
                f" {self.compact_turns} of at most {MAX_COMPACT_TURNS}")
      budget = self.share(COMPACT_SHARE)
      step = self.turn(stages.compacted_prompt(
          self.session.instruction, WORK_DIR, RECORD_FILE, thin,
          budget and int(budget // 60)), budget_sec=budget)
      if guard:
        await self.guarded_files("compaction", step)
      else:
        await step

  async def review_parts(self) -> dict[str, str]:
    """The steps that plain3 adds to the review prompt."""
    unread = None
    try:
      unread = await self.reads.unread()
      await self.reads.save(now=True)
    except Exception as exc:  # pylint: disable=broad-exception-caught
      if type(exc).__name__ == "Cancelled":
        raise
      await self.session.log(f"sources: the gaps are not known ({exc})"[:300])
    if unread is None:
      await self.session.log("sources: not listed, the agent is asked to")
    else:
      await self.session.log(
          f"sources: {len(unread['gaps'])} of {unread['tracked']} file(s) not shown in"
          f" full, {len(unread['unreadable'])} not readable with these tools")
      for path, what in unread["gaps"][: sources.MAX_LISTED]:
        await self.session.log(f"sources: {path}: {what}"[:300])
    thin = await self.record("before the review")
    return {"sources": stages.sources_step(WORK_DIR, unread, sources.MAX_LISTED),
            "record": stages.record_step(RECORD_FILE, thin), "brief": BRIEF_FILE}

  async def guarded_files(self, name: str, step: Awaitable[Any]) -> None:
    """Runs a turn on finished files and puts back any that it loses or breaks."""
    try:
      await self.file_problems()  # finds the files when only a folder or name is given
      before = await self.states(self.deliverables)
      there = [p for p, state in before.items() if state != "missing"]
      if there:
        await self.keep(name, there)
    except BaseException:
      step.close()  # never started
      raise
    message = self.session.final_message or ""
    await self.guarded(name, step)
    await self.put_back(name, before, there, message)

  # The finish review (plain2, plain3).

  async def states(self, paths: list[str]) -> dict[str, str]:
    """Each file's state: open, missing, unknown (not checked), or why it fails."""
    out = {}
    for path in paths:
      try:
        done = await self.gate.check_one(self.gate_item(path))
      except Exception as exc:  # pylint: disable=broad-exception-caught
        if type(exc).__name__ == "Cancelled":
          raise
        out[path] = "unknown"
        continue
      if done.status == "PASS":
        out[path] = "open"
      elif done.status == "MISSING":
        out[path] = "missing"
      else:
        reason = "; ".join(done.problems)
        # a failed request says nothing about the file
        out[path] = "unknown" if reason.startswith("the harness could not") else reason
    return out

  async def review(self) -> None:
    """One turn in which the agent settles its open points; loses no file."""
    log = self.session.log
    why = ("the quota is used up" if self.exhausted() else self.may_start(MIN_REVIEW_SEC))
    if why:
      await log(f"review: not started, {why}")
      return
    problems = await self.file_problems() or []
    before = await self.states(self.deliverables)
    there = [p for p, state in before.items() if state != "missing"]
    if there:
      await self.keep("review", there)
    stamp, message = await self.stamp(), self.session.final_message or ""
    await log(f"review: started, {len(there)} file(s) kept, {len(problems)} problem(s) passed on")
    more = await self.review_parts() if self.recorded else {}
    budget = self.share(CLOSE_SHARE)
    await self.guarded("review", self.turn(
        stages.review_prompt(WORK_DIR, problems[:20], budget and int(budget // 60), **more),
        budget_sec=budget))
    if self.exhausted():
      await log("review: cut short, the quota is used up")
    if self.recorded:
      await self.guarded("compaction", self.after_compaction())
      await self.guarded("record", self.record("after the review"))
    back = await self.put_back("review", before, there, message)
    changed = await self.stamp() != stamp
    await log(f"review: done, files {'changed' if changed else 'unchanged'},"
              f" {len(back)} put back")

  async def put_back(self, name: str, before: dict[str, str], there: list[str],
                     message: str) -> list[str]:
    """Restores the files kept as `name` that are now lost or broken."""
    log = self.session.log
    after, back = await self.states(there), []
    for path, state in after.items():
      if state == "unknown":
        await log(f"{name}: {path} could not be checked, left as it is"[:300])
      elif state == "missing" or state != "open" and before[path] == "open":
        await log(f"{name}: {path} was lost or broken ({state}); putting it back"[:300])
        back.append(path)
    if back:
      await self.restore(name, back)
      if len(back) == len(there) and message:
        self.session.final_message = message  # it describes these files
    return back

  # 4-6. Challenge, close and accept.

  async def stamp(self) -> str:
    """A fingerprint of the saved deliverables."""
    files = await self.saved_files()
    return hashlib.sha256(b"".join(
        k.encode() + hashlib.sha256(v).digest() for k, v in sorted(files.items())
    )).hexdigest() if files else ""

  async def keep(self, name: str, files: list[str] | None = None) -> None:
    paths = " ".join(shlex.quote(p) for p in files or self.deliverables)
    done = await self.session.exec(
        f"mkdir -p {WORK_DIR}/kept && tar -P -chf {WORK_DIR}/kept/{name}.tar {paths}",
        timeout_sec=300)
    if done.get("exit_code") != 0:
      raise RuntimeError(f"the version was not kept: {done.get('output')}"[:300])

  async def restore(self, name: str, files: list[str] | None = None) -> None:
    done = await self.session.exec(
        " ".join([f"tar -P -xf {WORK_DIR}/kept/{name}.tar", *map(shlex.quote, files or [])]),
        timeout_sec=300)
    if done.get("exit_code") != 0:
      raise RuntimeError(f"the version was not put back: {done.get('output')}"[:300])

  async def ask_checker(self, again: bool) -> dict[str, Any] | None:
    path = f"{WORK_DIR}/challenge.json"
    await self.quiet(f"rm -f {path}")
    before = await self.stamp()
    await self.keep("under_check")
    result = None
    try:
      for few in (False, True):
        await self.turn(
            stages.challenge_prompt(self.session.instruction, WORK_DIR, self.index, again, few),
            thread="check", budget_sec=self.share(CHALLENGE_SHARE))
        data, _ = await self.gate.fetch(path)
        result = stages.challenge_result(data)
        if result and (again or result["caught"] >= 3):
          break
        if self.may_start(MIN_TURN_SEC):
          break
    finally:
      if await self.stamp() != before:
        await self.restore("under_check")
        await self.session.log("challenge: the checker changed a deliverable; put it back")
    if result:
      await self.session.log(
          f"challenge: {len(result['fail'])} failed or open,"
          f" objective {result['objective']}, {result['caught']} planted errors caught")
      for f in result["fail"]:
        await self.session.log("challenge: " + stages.finding_line(f)[:300])
    else:
      await self.session.log("challenge: no usable report")
    return result

  async def challenge_rounds(self) -> None:
    for n in range(MAX_CLOSE + 1):
      why = self.may_start(MIN_CHALLENGE_SEC)
      if why:
        await self.session.log(f"challenge: not started, {why}")
        return
      result = await self.ask_checker(again=n > 0)
      if result is None:
        return
      ok, reason = stages.accept(self.best, result)
      if ok:
        await self.keep("best")
        self.best, self.best_stamp = result, await self.stamp()
        self.best_message = self.session.final_message or ""
      await self.session.log(f"accept: {'kept' if ok else 'rejected'}, {reason}")
      findings = result["fail"]
      if not findings or n == MAX_CLOSE or not ok:
        return
      why = self.may_start(MIN_CHALLENGE_SEC)
      if why:
        await self.session.log(f"close: not started, {why}")
        return
      before = await self.stamp()
      await self.turn(stages.close_prompt(findings, WORK_DIR),
                      budget_sec=self.share(CLOSE_SHARE))
      problems, _ = await self.work_problems()
      # files that no longer open are repaired once before they are judged
      broken = await self.file_problems()
      if broken:
        await self.turn(files_prompt(broken[:20]), budget_sec=self.share(CLOSE_SHARE))
      for p in problems:
        await self.session.log(f"close check: {p}"[:300])
      if await self.stamp() == before:
        await self.session.log("close: the files did not change")
        return

  async def put_best_back(self) -> None:
    """Delivers the best checked version if the files now on disk are not it."""
    if self.best is None or await self.stamp() == self.best_stamp:
      return
    await self.restore("best")
    self.session.final_message = self.best_message
    await self.session.log("accept: the best checked version was put back")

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

  async def search(self, command: str, seconds: int) -> list[str]:
    """Runs a `find` that stops itself in time; notes when it was cut short."""
    # -exec prints each match at once, so those found before the limit are kept
    done = await self.quiet(
        f"set -o pipefail; timeout -k 2 {seconds} {command}"
        " -exec printf '%s\\n' {} \\; 2>/dev/null | head -n 40", seconds + 15)
    if done.get("exit_code") in (124, 137, None) or done.get("timed_out"):
      self.search_cut = True
      await self.session.log(f"files: a search was stopped after {seconds} s")
    return [p for p in str(done.get("output") or "").splitlines()
            if p.startswith("/")]

  async def locate(self) -> list[str]:
    """Finds the answer files when the task gives a folder or a name only."""
    self.search_cut = False
    if self.folder:
      return await self.search(
          f"find {shlex.quote(self.folder)} -type f -newer {MARKER}", FIND_DISK_SEC)
    if not self.names:
      return []
    named = " -o ".join(f"-name {shlex.quote(n)}" for n in self.names)
    match = f"-type f \\( {named} \\) -newer {MARKER}"
    work = posixpath.normpath(self.session.workdir or "/app")
    roots = [r for r in dict.fromkeys((work, *LIKELY_ROOTS)) if r != "/"]
    found = await self.search(
        f"find {' '.join(map(shlex.quote, roots))} -xdev {match}", FIND_LIKELY_SEC)
    if not set(self.names) <= {posixpath.basename(p) for p in found}:
      skip = " -o ".join(f"-path {p}" for p in SKIP_ROOTS + LIKELY_ROOTS)
      found += await self.search(
          f"find / -xdev \\( {skip} \\) -prune -o {match}", FIND_DISK_SEC)
    return list(dict.fromkeys(found))

  async def file_problems(self) -> list[str] | None:
    """Opens every file asked for; returns what is wrong, for the agent.

    `None` means that nothing was checked, which is not the same as no problem.
    """
    missing: list[str] = []
    self.absent = 0
    if self.folder or self.names:
      self.deliverables = await self.locate()
      if self.folder and not self.deliverables:
        if self.search_cut:
          return None
        return [f"MISSING {self.folder}/: the answer folder holds no file"]
      seen = {posixpath.basename(p) for p in self.deliverables}
      absent = [n for n in self.names if n not in seen]
      if absent and not self.session.mcp_servers and not self.search_cut:
        return [f"MISSING {n}: no file with this name was written" for n in absent]
      # It may exist only in an app's document store, or where a search that ran
      # out of time did not look, so the agent is asked, and only once.
      home = self.session.workdir or "the working folder"
      missing = [f"MISSING {n}: no file with this name was found in the container. Save"
                 f" the final file in {home}, even if it is also filed in an app"
                 for n in absent]
      self.absent = len(missing)
    if not self.deliverables:
      return missing or None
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
      self.absent = 0
      return None
    return missing + [r.line() for r in results if r.status != "PASS"]

  @staticmethod
  def gate_item(path: str) -> Any:
    import gate  # pylint: disable=g-import-not-at-top

    return gate.Deliverable(path, "", [])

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
