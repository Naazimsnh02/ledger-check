"""The stages around the agent. Code runs the job; the agent does one step at a time.

`PLE_FLOW` picks the flow; unset it is `plain4`. The numbered stages are those of `v2`.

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
the engine compacted the conversation. The agent also writes one script that tests every
hard requirement on the saved files (checks.py). The harness runs it after every turn that
changed something, sends the agent back while it fails (`PLE_MAX_REPAIRS`), and undoes a
turn after which more checks fail. Above `PLE_TASK_BUDGET_USD` no optional turn starts.
The first prompt lists the installed tools and what the
task's apps hold (apps.py); the review gets the findings of lint.py.
`PLE_FLOW=plain4` keeps the tools, the record and the check script of plain3 and replaces
the finish review with a gate that code decides. The rules are `stages.PLAIN4_RULES`. After
the work the harness reads the record's doubts (doubts.py). It also takes the documents and
parts that the record lists as governing, and compares the ids that the `list_clauses` tool
returned for them with the requirement rows (register.py). While a doubt that matters has
no firm position, or a unit in those parts has no row, the agent is sent back, at most
`PLE_MAX_GATE_TURNS` times; the second time only within the budget. Reads also count what
a document's plain text leaves out (dropped.py). `PLE_REVIEW=1` puts the review back.
`PLE_FLOW=plain5` is plain4 with further rules and checks, each behind a switch
`PLE_P5_<NAME>` that is on unless it is 0 (plain5.py). What the settled doubts quote is
looked up in the files that were opened (quotes.py). Checks of an earlier script that newly
fail after a change go back once. Two tools help with registers (regtools.py).
`PLE_FLOW=lean` is the work turn of `plain` with a few rules (lean.py), the survey of
tools and apps and the paged reads of plain3. Before it a second conversation, the
checker, writes down what the brief asks for; the harness keeps that list and removes the
file. After it a program looks for the listed labels in the saved files, the checker
compares the files with its list, and the agent gets at most one turn on what was found,
undone when it loses a file or a label. `PLE_LEAN_AUDIT=0` leaves all of that out,
`PLE_LEAN_REPAIR=0` only the last turn.
In plain3 `PLE_REVIEW2=1` adds a second review when checks still fail after the first.
`PLE_REVIEWER=1` adds a reviewer in a new conversation, whose findings go to the agent.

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

import apps
import checks
import clauses
import doubts
import installed
import lean
import lint
import plain5
import quotes
import register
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
# In plain4 the gate follows, which is shorter than a review.
PLAIN4_SHARE = 0.85
# In lean an audit and one repair follow. Before the work the checker's list may take
# this share of the time, within these limits; it is left out of a shorter task.
LEAN_SHARE = 0.8
LIST_SHARE, LIST_MIN_SEC, LIST_MAX_SEC = 0.1, 300, 1800
MIN_LIST_LEFT = 3000
AUDIT_SHARE, AUDIT_MAX_SEC = 0.35, 2400
LOOK_SEC = 240
# A review needs one turn's time and must leave another for a file return.
MIN_REVIEW_SEC = 2 * MIN_TURN_SEC
# plain3: the agent's record, the task's text, and at most this many turns that
# follow a compaction, each with this share of the time left.
RECORD_FILE, BRIEF_FILE = WORK_DIR + "/record.csv", WORK_DIR + "/brief.md"
MAX_COMPACT_TURNS, COMPACT_SHARE = 2, 0.5
# plain3: the check script, the previous version of it, what it printed, and how
# often the agent is sent back when it fails.
CHECK_FILE = WORK_DIR + "/checks.py"
OLD_CHECK_FILE, CHECK_OUT = WORK_DIR + "/checks_previous.py", WORK_DIR + "/checks.out"
MAX_REPAIRS = 3
# plain4: repairs, and turns sent because the record leaves something unsettled.
MAX_REPAIRS4, MAX_GATE_TURNS = 1, 2
# plain3: above this cost, in dollars, no further optional turn starts.
TASK_BUDGET_USD = 12.0
# plain3 with PLE_REVIEWER=1: where the reviewer may write, its report as sent to the
# agent, and where the agent's working files are while the reviewer reads.
SHELL_OUT_DIR = "/tmp/plekit-out/shell"  # as in task_mcp.py: long outputs of the shell tool
REVIEWER_DIR, FINDINGS_FILE = "/tmp/ple-review", WORK_DIR + "/findings.md"
ASIDE_DIR = "/tmp/.ple-aside"
MAX_REPORT = 20_000
# The agent's own scripts, read by the text checks.
MAX_SCRIPTS, MAX_SCRIPT_BYTES = 30, 200_000
TEMP_ROOTS = ("/tmp", "/var/tmp", "/dev/shm")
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
  mode = os.environ.get("PLE_FLOW") or "plain4"
  if mode not in ("v2", "plain", "plain2", "plain3", "plain4", "plain5", "lean"):
    raise ValueError("PLE_FLOW must be v2, plain, plain2, plain3, plain4, plain5 or lean,"
                     f" not {mode!r}")
  return mode


def paged_mode() -> bool:
  """Whether reads are paged and noted, the apps surveyed and the cost counted."""
  return flow_mode() in ("plain3", "plain4", "plain5", "lean")


def p5() -> frozenset[str]:
  """The switches of plain5 that are on; none in any other mode."""
  return plain5.switches() if flow_mode() == "plain5" else frozenset()


def limit(name: str, default: int) -> int:
  """A maximum number of turns, from the environment (plain3, plain4)."""
  raw = (os.environ.get(name) or "").strip()
  if raw and not raw.isdigit():
    raise ValueError(f"{name} must be a whole number, not {raw!r}")
  return int(raw) if raw else default


def task_budget() -> float:
  """The task's soft limit in dollars, from the environment (plain3)."""
  raw = (os.environ.get("PLE_TASK_BUDGET_USD") or "").strip()
  if raw and not re.fullmatch(r"\d+(?:\.\d+)?", raw):
    raise ValueError(f"PLE_TASK_BUDGET_USD must be an amount in dollars, not {raw!r}")
  return float(raw) if raw else TASK_BUDGET_USD


def contract(workdir: str = "") -> str:
  """What the check script must do, for the prompts."""
  text = checks.CONTRACT4 if flow_mode() in ("plain4", "plain5") else checks.CONTRACT
  return text.format(script=CHECK_FILE, home=workdir or "the task's folder")


def draft_prompt(instruction: str, workdir: str = "", found: str = "") -> str:
  """The task with the general rules, for a conversation that starts (over).

  Args:
    instruction: The task's text.
    workdir: The folder the check script runs in (plain3).
    found: What the harness found before the work: tools and apps (plain3).
  """
  rules = stages.COMMON
  mode = flow_mode()
  if mode == "plain2":
    rules += "\n" + stages.PLAIN2_RULES
  if mode == "plain3":
    rules += "\n" + stages.PLAIN3_BASE + "\n" + stages.PLAIN3_RULES.format(
        record=RECORD_FILE, brief=BRIEF_FILE, contract=contract(workdir))
  if mode in ("plain4", "plain5"):
    rules += "\n\n" + plain5.rules(stages.PLAIN4_RULES, p5()).format(
        record=RECORD_FILE, brief=BRIEF_FILE, contract=contract(workdir))
  if mode == "lean":
    rules += "\n" + lean.RULES
  return f"{instruction}\n\n---\nThroughout:\n{rules}" + (f"\n\n{found}" if found else "")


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
      office: Any = None,
      read_only: Callable[[bool | str], None] = lambda on: None,
      spent: Callable[[], float] = lambda: 0.0,
  ):
    self.session, self.gate, self.turn = session, gate, turn
    self.tokens = tokens
    # Why no turn can start any more (the account's quota is used up), or "".
    self.exhausted = exhausted
    mode = flow_mode()
    self.plain = mode != "v2"
    self.gated = mode in ("plain4", "plain5")
    self.p5 = p5()
    self.reviewed = (os.environ.get("PLE_REVIEW") == "1" if self.gated else
                     mode in ("plain2", "plain3") and os.environ.get("PLE_REVIEW") != "0")
    # plain3: what the agent was shown, and how often the engine compacted its
    # conversation so far.
    self.recorded = mode in ("plain3", "plain4", "plain5")
    self.lean = mode == "lean"
    self.paged = paged_mode()
    self.reads = (reads or sources.Reads(session, gate, WORK_DIR)) if self.paged else None
    # lean: the checker's list, out of the agent's reach, what the apps hold, and how far
    # the audit got (for replay.py).
    self.sealed: dict[str, list[dict[str, str]]] | None = None
    self.apps_held = ""  # what the apps hold, as surveyed at the start
    self.held = 0  # failing checks a new script dropped; a count, never the survey text
    self.steps: dict[str, str] = {}
    self.compactions = compactions
    self.compactions_met = self.compact_turns = 0
    self.max_returns, self.max_compact = MAX_FILE_RETURNS, MAX_COMPACT_TURNS
    if self.paged:
      self.max_returns = limit("PLE_MAX_FILE_RETURNS", MAX_FILE_RETURNS)
      self.office = office or apps.Apps(session)
      # Has the relay refuse writes by the reviewer's tools; "strict" also refuses shell
      # commands that do more than read.
      self.read_only = read_only
      self.budget, self.spent = task_budget(), spent
    if self.recorded:
      self.reads.searches = "reading" in self.p5
      self.shelf: quotes.Shelf | None = None  # plain5: the source files as text
      # plain5: checks of the earlier script that passed before the last change and fail
      # now, to quote back, and whether a repair turn was sent for them.
      self.broken: list[str] = []
      self.broken_sent = False
      self.max_repairs = limit("PLE_MAX_REPAIRS", MAX_REPAIRS4 if self.gated else MAX_REPAIRS)
      self.max_gates, self.gates = limit("PLE_MAX_GATE_TURNS", MAX_GATE_TURNS), 0
      self.gate_asked = False  # what is asked only once in a task was asked
      self.max_compact = limit("PLE_MAX_COMPACT_TURNS", MAX_COMPACT_TURNS)
      self.checked = checks.Run(why="it was never run")  # on the files as they are now
      self.repairs = 0
      self.scanned = self.script_turn = False
      # Failing checks that a new version of the script dropped, to quote back,
      # and how many of them the files count as failing.
      self.gone: list[str] = []
      self.held = 0
      self.max_unread = limit("PLE_MAX_UNREAD", sources.MAX_LISTED)
      self.undone = ""  # what was put back after the last turn, for the next prompt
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
      found = ""
      if self.recorded:
        await self.guarded("sources", self.prepare())
        found = await self.look_around()
      if self.lean:
        await self.guarded("sources", self.start_reads())
        found = await self.look_around()
        if "AUDIT" in lean.switches():
          await self.guarded("lean", self.seal_list())
      await self.turn(draft_prompt(session.instruction, session.workdir or "", found),
                      budget_sec=self.share(PLAIN2_SHARE if self.reviewed else
                                            PLAIN4_SHARE if self.gated else
                                            LEAN_SHARE if self.sealed else PLAIN_SHARE))
      if self.sealed:
        await self.guarded("lean", self.check_and_repair())
      if self.recorded:
        await self.guarded("record", self.record("after the work"))
        await self.guarded("checks", self.first_check())
        # with little time left the review, which checks the record too, goes first
        need = 2 * MIN_REVIEW_SEC if self.reviewed or self.gated else MIN_REVIEW_SEC
        await self.guarded("compaction", self.after_compaction(need))
      if self.reviewed:
        await self.guarded("review", self.review())
        if (self.recorded and os.environ.get("PLE_REVIEW2") == "1" and self.checked.failed
            and not await self.over_budget("the second review")):
          await self.guarded("review", self.review())
      if self.gated:
        await self.guarded("gate", self.gate_rounds())
      if self.recorded:
        await self.guarded("checks", self.repair_rounds())
      await self.work_rounds()
      if self.recorded:
        await self.guarded("checks", self.repair_rounds())
        if os.environ.get("PLE_REVIEWER") == "1":
          await self.guarded("reviewer", self.fresh_review())
        await self.log_checks("at the end")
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
    if left is None:
      return None
    # a short task (the evaluator's smoke test allows 600 s) keeps a quarter of
    # its time for the file check, not the full reserve, or no turn could start
    keep = RESERVE_SEC / 3 if left - RESERVE_SEC / 3 >= 120 else left / 4
    return max(90, min(left * part, left - keep))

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
    for n in range(self.max_returns + 1):
      problems, notices = await self.work_problems()
      notices = [x for x in notices if x not in told]
      told.update(notices)
      for p in problems + notices:
        await self.session.log(f"work check {n + 1}: {p}"[:300])
      if not problems and not notices or n == self.max_returns:
        return
      if n and problems == last and not notices and not self.unopened:
        await self.session.log("work: the same findings again, not sent back twice")
        return
      last = problems
      why = self.may_start(MIN_TURN_SEC)
      if why:
        await self.session.log(f"work: not sent back, {why}")
        return
      step = self.turn(
          files_prompt(problems[:20]) if self.plain else
          stages.return_prompt(problems, notices) if problems else
          stages.return_prompt(["no failure, but see below"], notices),
          budget_sec=self.share(CLOSE_SHARE))
      if self.recorded:
        await self.revise("files", step)
      else:
        await step
      await self.guarded("compaction", self.after_compaction())

  # The record, the unread sources and compactions (plain3).

  async def prepare(self) -> None:
    """Saves the task's text and notes which source files there are."""
    await self.session.write_file(BRIEF_FILE, self.session.instruction.encode())
    # a script from an earlier attempt says nothing about this one
    await self.quiet(f"rm -f {CHECK_FILE} {OLD_CHECK_FILE} {CHECK_OUT} {FINDINGS_FILE}")
    await self.start_reads()

  async def start_reads(self) -> None:
    await self.reads.start([*self.deliverables, *([self.folder] if self.folder else [])])
    self.reads.deliverables = list(self.deliverables)

  async def record(self, when: str) -> bool:
    """Logs what the record file holds; true when it is too thin to use."""
    data, _ = await self.gate.fetch(RECORD_FILE)
    state, thin = stages.record_state(data)
    await self.session.log(f"record: {when}, {RECORD_FILE} {state}")
    return thin

  async def look_around(self) -> str:
    """What the first prompt says about the container's tools and the task's apps."""
    parts = [await self.guarded("installed", installed.describe(self.session, cad=False))]
    if self.session.mcp_servers:
      held = await self.guarded("apps", self.office.survey())
      if held:
        self.apps_held = held
        path = f"{WORK_DIR}/apps.txt"
        await self.guarded("apps", self.session.write_file(
            path, self.office.text(room=None).encode()))
        parts.append(
            "What the task's apps hold, as the harness listed it at the start (the full list"
            f" is in {path}). A comment, attachment or later revision can change what a"
            " record says: open every one on the records you use. The list may lack records"
            f" that need a search.\n{held}")
    return "\n\n".join(p for p in parts if p)

  async def after_compaction(self, need: float = MIN_REVIEW_SEC) -> None:
    """Has the agent reread its record when the last turn was compacted.

    The engine reads one prompt per run, so nothing can be said to it while it
    works; this is the first moment at which the harness can speak.

    Args:
      need: Seconds that must be left for a turn to start.
    """
    log = self.session.log
    while self.recorded and self.compactions() > self.compactions_met:
      if self.compact_turns >= self.max_compact:
        why = f"{self.max_compact} such turns were already sent"
      else:
        why = "the quota is used up" if self.exhausted() else self.may_start(need)
        if not why and self.compact_turns:
          why = await self.over_budget("a further reread turn")
      new, self.compactions_met = (
          self.compactions() - self.compactions_met, self.compactions())
      if why:
        await log(f"compaction: {new} in the last turn, no reread turn sent, {why}")
        return
      self.compact_turns += 1
      thin = await self.record("after a compaction")
      await log(f"compaction: {new} in the last turn, sending reread turn"
                f" {self.compact_turns} of at most {self.max_compact}")
      budget = self.share(COMPACT_SHARE)
      await self.revise("compaction", self.turn(stages.compacted_prompt(
          self.session.instruction, WORK_DIR, RECORD_FILE, thin,
          budget and int(budget // 60)), budget_sec=budget))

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
      for path, what in unread["gaps"][: self.max_unread]:
        await self.session.log(f"sources: {path}: {what}"[:300])
    thin = await self.record("before the review")
    return {"sources": stages.sources_step(WORK_DIR, unread, self.max_unread),
            "record": stages.record_step(RECORD_FILE, thin), "brief": BRIEF_FILE,
            "findings": await self.review_findings()}

  async def review_findings(self) -> str:
    """What the check script and the text checks found, for the review prompt."""
    self.script_turn = self.script_turn or not self.checked.usable
    found = await self.guarded("lint", self.lint()) or []
    return "".join(f"\n\n{x}" for x in (self.check_findings(), stages.lint_findings(found)) if x)

  async def lint(self) -> list[str]:
    """Text checks on the saved deliverables."""
    files = await self.saved_files()
    home = posixpath.normpath(self.session.workdir or "/app")
    roots = " ".join(shlex.quote(r) for r in dict.fromkeys(
        (WORK_DIR, *([home] if home != "/" else []))))
    done = await self.quiet(
        f"timeout 20 find {roots} -xdev -type f -name '*.py' -newer {MARKER}"
        f" -size -{MAX_SCRIPT_BYTES // 1024}k -print 2>/dev/null | head -n {MAX_SCRIPTS}")
    scripts = []
    for path in str(done.get("output") or "").splitlines():
      if path.startswith("/") and path not in (CHECK_FILE, OLD_CHECK_FILE):
        data, _ = await self.gate.fetch(path)
        scripts.append((data or b"").decode("utf-8", "replace"))
    found = await asyncio.wait_for(asyncio.to_thread(
        lint.lint, files, scripts, list(self.reads.sources or [])), 120)
    await self.session.log(f"lint: {len(files)} file(s), {len(scripts)} script(s),"
                           f" {len(found)} possible defect(s)")
    for line in found:
      await self.session.log(f"lint: {line}"[:300])
    return found

  async def over_budget(self, what: str) -> str:
    """Why an optional turn may not start because of the task's cost, or ""."""
    spent = self.spent()
    if spent <= self.budget:
      return ""
    await self.session.log(f"budget: ${spent:.2f} spent, over the soft limit of"
                           f" ${self.budget:.2f}; {what} is left out")
    return "the task's soft budget is spent"

  # The gate on the record (plain4).

  def listed(self) -> tuple[dict[str, Any], dict[str, str]]:
    """The units `list_clauses` returned, by document, and which lists were cut."""
    shown, cut = {}, {}
    for path, entry in self.reads.files.items():
      held = entry.get("clauses")
      if not held or path in self.deliverables or path.startswith(WORK_DIR + "/"):
        continue
      units = held["units"]
      shown[path] = {"units": [u for a, b in held["seen"] for u in units[a - 1 : b]],
                     "seen": held["seen"], "total": len(units)}
      gaps = sources.gaps(held["seen"], len(units))
      if gaps:
        cut[path] = f"units {sources.spans(gaps)} of {len(units)} not shown"
    return shown, cut

  async def gate_points(self) -> tuple[list[str], str, str]:
    """What blocks the finish: rows of the record, and the text on its register.

    The third text does not block it, and goes along when a turn is sent.
    """
    log, ask = self.session.log, not self.gate_asked
    data, _ = await self.gate.fetch(RECORD_FILE)
    loose = "triggers" in self.p5
    failed = doubts.failures(data, ask, loose, "onfile" in self.p5)
    record = doubts.rows_of(data)
    unsure = await self.look_up(record, failed) if "settled" in self.p5 else ""
    rows = [f.line() for f in failed]
    shown, cut = self.listed()
    asked = register.demands(shown, record, loose)
    if loose:  # the task's text is a working file, which list_clauses is not for
      asked.notes = [n for n in asked.notes if WORK_DIR + "/" not in n
                     and not n.startswith(posixpath.basename(BRIEF_FILE))]
    missing = register.missing(shown, record, asked.wanted)
    cut = {path: what for path, what in cut.items() if path in asked.whole}
    text = stages.register_findings(missing, cut, bare=asked.bare)
    readable = any(posixpath.splitext(p.lower())[1] in register.READ
                   for p in self.reads.sources or {})
    if ask and readable and not asked.named:
      text = stages.NO_GOVERNING
    await log(f"gate: {len(rows)} doubt row(s) not settled, "
              + (f"{sum(map(len, missing.values()))} unit(s) without a row in the applying"
                 f" parts of {len(asked.wanted)} governing document(s)" if asked.named else
                 "no governing row in the record")
              + (f", {len(cut)} list(s) not read to the end" if cut else ""))
    for line in rows[:10]:
      await log(f"gate: {line}"[:300])
    for path, units in missing.items():
      await log(f"gate: {path}: no row for {', '.join(u['id'] for u in units[:12])}"
                f"{' ...' if len(units) > 12 else ''}"[:300])
    for line in asked.notes[:5]:
      await log(f"gate: not compared: {line}"[:300])
    notes = (stages.governing_notes(asked.notes), unsure)
    return rows, text, "\n\n".join(x for x in notes if x)

  async def look_up(self, record: list[dict[str, str]], failed: list[doubts.Failure]) -> str:
    """Looks up what the settled doubts quote (plain5).

    Args:
      record: The record's rows.
      failed: The rows that block the finish; those whose quotation is not there are added.

    Returns:
      What could not be verified, for a turn that is sent anyway.
    """
    log = self.session.log
    if self.shelf is None:
      self.shelf = quotes.Shelf(self.gate, self.reads.sources or {})
    found = await self.guarded("quotes", self.compare_quotes(record))
    if found is None:
      return plain5.unverified(["the lookup itself failed, so no quotation was verified"])
    wrong, unsure = found
    for n, why in wrong.items():
      if all(f.row != n for f in failed):
        failed.append(doubts.Failure(n, record[n - 2].get("text", ""), why))
    failed.sort(key=lambda f: f.row)
    await log(f"quotes: {len(wrong)} settled row(s) without a quotation that holds,"
              f" {len(unsure)} not verified")
    for line in unsure[:10]:
      await log(f"quotes: not verified: {line}"[:300])
    return plain5.unverified(unsure)

  async def compare_quotes(self, record: list[dict[str, str]]) -> tuple[dict[int, str], list[str]]:
    return await quotes.check(
        record, self.shelf, await self.reads.opened(), await self.reads.searched(),
        self.session.instruction, bool(self.session.mcp_servers))

  async def gate_rounds(self) -> None:
    """Sends the agent back while its record leaves something unsettled."""
    log = self.session.log
    while True:
      rows, listing, notes = await self.gate_points()
      if not rows and not listing:
        await log("gate: passed")
        return
      why = (f"{self.gates} gate turn(s) were already sent" if self.gates >= self.max_gates
             else "the quota is used up" if self.exhausted() else self.may_start(MIN_TURN_SEC))
      if not why and self.gates:
        why = await self.over_budget("a further gate turn")
      if why:
        await log(f"gate: points left, not sent back, {why}")
        return
      others = [notes]
      if not self.gates:
        others.append(stages.lint_findings(await self.guarded("lint", self.lint()) or []))
        unread = await self.guarded("sources", self.reads.unread())
        others.append(stages.unread_findings(unread, self.max_unread))
      self.gates, self.gate_asked = self.gates + 1, True
      self.script_turn = self.script_turn or not self.checked.usable
      record, _ = await self.gate.fetch(RECORD_FILE)
      budget = self.share(CLOSE_SHARE)
      await log(f"gate: sending turn {self.gates} of at most {self.max_gates}")
      await self.revise("gate", self.turn(plain5.edit(stages.gate_prompt(
          rows, listing, [self.check_findings(), *others], WORK_DIR, BRIEF_FILE, RECORD_FILE,
          CHECK_FILE, budget and int(budget // 60)), plain5.GATE, self.p5), budget_sec=budget))
      if self.undone and record:
        # the files are the earlier ones again, so what was settled in them is not
        await self.session.write_file(RECORD_FILE, record)
        await log("gate: the files were put back, and the record with them")
      await self.guarded("compaction", self.after_compaction())
      await self.record("after the gate")

  # The sealed list, the audit and the repair (lean). Nothing here needs the mode itself,
  # so replay.py can run these steps on a saved run of another one.

  def optional(self, need_sec: float) -> str:
    """Why an optional turn may not start for want of quota, time or tokens, or ""."""
    return "the quota is used up" if self.exhausted() else self.may_start(need_sec)

  async def ask_reader(self, prompt: str, own: str, budget: float | None
                       ) -> tuple[bytes | None, str]:
    """One turn of the checker, whose tools only read; removes the file it wrote.

    Args:
      prompt: What it is asked.
      own: The file it saves its answer in, inside `REVIEWER_DIR`.
      budget: Seconds the turn may take.

    Returns:
      The file's bytes, if any, and the closing message.
    """
    await self.quiet(f"rm -rf {REVIEWER_DIR} && mkdir -p {REVIEWER_DIR}")
    said, data = None, None
    self.reads.paused = True
    self.read_only("strict")
    try:
      said = await self.guarded("lean", self.turn(prompt, thread="checker", budget_sec=budget))
      data, _ = await self.gate.fetch(own)
    finally:
      self.read_only(False)
      self.reads.paused = False
      await self.quiet(f"rm -rf {REVIEWER_DIR}")
      left, _ = await self.gate.fetch(own)
      if left:
        await self.session.write_file(own, b"")
        await self.session.log("lean: the checker's file could not be removed; emptied it")
    return data, str(said or "")

  async def seal_list(self) -> None:
    """Has the checker write down what the brief asks for, before any work is done."""
    log, left = self.session.log, self.session.time_left()
    why = self.optional(MIN_LIST_LEFT) or await self.over_budget("the checker's list")
    if why:
      await log(f"lean: no list, {why}; going on without the audit")
      return
    budget = LIST_MAX_SEC if left is None else min(
        LIST_MAX_SEC, max(LIST_MIN_SEC, left * LIST_SHARE))
    own = f"{REVIEWER_DIR}/requirements.json"
    data, said = await self.ask_reader(lean.list_prompt(
        self.session.instruction, self.reads.sources, REVIEWER_DIR, own, int(budget // 60),
        self.apps_held), own, budget)
    # an output kept there may show the list; nobody else has run a command yet
    await self.quiet(f"rm -rf {SHELL_OUT_DIR}")
    self.sealed, notes = lean.validate(lean.load(data, said))
    for note in notes:
      await log(f"lean: list: {note}"[:300])
    if not self.sealed:
      await log("lean: no usable list; going on without the audit")
      return
    await log(f"lean: list sealed, {lean.size(self.sealed)}")
    await self.keep_copy("lean_list.json", self.sealed)

  async def keep_copy(self, name: str, held: Any) -> None:
    """Puts data in the run's log and, in developer runs, beside the saved draft."""
    text = json.dumps(held, ensure_ascii=False)
    for at in range(0, len(text), 15000):
      await self.session.log(f"lean: {name} from {at}: {text[at : at + 15000]}")
    if self.save_dir:
      try:
        folder = self.draft_folder(self.save_dir)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(json.dumps(held, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
      except OSError as exc:
        await self.session.log(f"lean: {name} was not saved ({exc})"[:300])

  async def look_for(self) -> lean.Look:
    """Looks for the listed files and labels in the delivered files as they are now."""
    files = await self.listed_files(await self.saved_files())
    return await asyncio.wait_for(asyncio.to_thread(
        lean.look, self.sealed, files, bool(self.session.mcp_servers),
        {posixpath.basename(p).lower() for p in self.reads.sources or {}}), LOOK_SEC)

  async def listed_files(self, files: dict[str, bytes]) -> dict[str, bytes]:
    """`files` with those that the list names and that exist beside them."""
    home, files = self.session.workdir or "/", dict(files)
    for name in {r[k] for rows, k in ((self.sealed["deliverables"], "path"),
                                      (self.sealed["must_appear"], "file")) for r in rows}:
      if not lean.match(name, files) and posixpath.splitext(name)[1]:
        path = posixpath.normpath(posixpath.join(home, name))
        # a source of the same name is not a delivered file
        if path not in (self.reads.sources or {}) and not self.temporary(path):
          data, _ = await self.gate.fetch(path)
          if data:
            files[path] = data
    return files

  async def check_and_repair(self) -> None:
    """The program checks, the audit, and one turn on what they found."""
    log = self.session.log
    problems = await self.file_problems() or []
    if not (self.deliverables or self.folder or self.names):
      # the task's text gave code no path; the checker's list may name files that exist
      self.deliverables = sorted(await self.listed_files({}))
    before = await self.states(self.deliverables)
    there = [p for p, state in before.items() if state != "missing"]
    if not there:
      await log("lean: no audit, there is no deliverable")
      return
    seen = await self.guarded("lean", self.look_for())
    if seen is None:
      await log("lean: the program checks failed; going on without them")
    else:
      await log(f"lean: program checks: {seen.found} found, {len(seen.missing)} missing,"
                f" {len(seen.unchecked)} not checked")
      for n, line in enumerate(seen.lines, 1):
        await log(f"lean: M{n}: {line}"[:300])
      for line in seen.unchecked[:20]:
        await log(f"lean: not checked: {line}"[:300])
    found = await self.guarded("lean", self.audit(seen or lean.Look(), there)) or []
    await self.repair_once(found, seen, problems, before, there)

  async def audit(self, seen: lean.Look, there: list[str]) -> list[dict[str, str]] | None:
    """Has the checker compare the files with its list; None without a report."""
    log = self.session.log
    why = self.optional(2 * MIN_TURN_SEC) or await self.over_budget("the audit")
    if why:
      self.steps["audit"] = f"not started, {why}"
      await log(f"lean: no audit, {why}")
      return None
    budget = self.share(AUDIT_SHARE)
    budget = AUDIT_MAX_SEC if budget is None else min(AUDIT_MAX_SEC, budget)
    own, stamp = f"{REVIEWER_DIR}/defects.json", await self.stamp()
    await self.keep("audit", there)
    try:
      data, said = await self.ask_reader(lean.audit_prompt(
          self.session.instruction, self.sealed, seen, there, REVIEWER_DIR, own, WORK_DIR,
          int(budget // 60)), own, budget)
    finally:
      if await self.stamp() != stamp:
        await self.restore("audit", there)
        await log("lean: a deliverable changed during the audit; put it back")
    found, dropped = lean.defects(data, said, self.sealed)
    if found is None:
      self.steps["audit"] = "no usable report"
      await log("lean: audit: no usable report")
      return None
    self.steps["audit"] = "done"
    await log(f"lean: audit: {len(found)} defect(s), {len(dropped)} dropped")
    for d in found:
      await log(f"lean: {lean.defect_line(d)}")
    for line in dropped:
      await log(f"lean: dropped: {line}"[:300])
    await self.keep_copy("lean_audit.json", found)
    return found

  async def repair_once(self, found: list[dict[str, str]], seen: lean.Look | None,
                        problems: list[str], before: dict[str, str], there: list[str]) -> None:
    """One turn of the agent on the points; undone when a file or a label is lost."""
    log, misses = self.session.log, seen.lines if seen else []
    if not found and not misses:
      why = "nothing was found"
    elif "REPAIR" not in lean.switches():
      why = "it is switched off"
    else:
      why = self.optional(MIN_TURN_SEC) or await self.over_budget("the repair turn")
    self.steps["repair"] = f"not sent, {why}" if why else "sent"
    if why:
      await log(f"lean: no repair turn, {why}")
      return
    path = f"{WORK_DIR}/repair.json"
    await self.quiet(f"rm -f {path}")
    await self.keep("lean", there)
    stamp, message = await self.stamp(), self.session.final_message or ""
    await log(f"lean: repair turn on {len(found)} defect(s), {len(misses)} miss(es)"
              f" and {len(problems)} file problem(s)")
    await self.guarded("lean", self.turn(
        lean.repair_prompt(found, misses, problems, path), budget_sec=self.share(CLOSE_SHARE)))
    data, _ = await self.gate.fetch(path)
    asked = [d["id"] for d in found] + [f"M{n}" for n in range(
        1, min(len(misses), lean.MAX_SHOWN) + 1)]
    for name, said in lean.answers(data, asked).items():
      await log(f"lean: repair {name}: {said}"[:400])
    await self.file_problems()  # finds the files when only a folder or name is given
    back = await self.put_back("lean", before, there, message)
    now = await self.guarded("lean", self.look_for()) if seen else None
    worse = ""
    if back:
      worse = f"{len(back)} file(s) lost or broken"
    elif seen and now and len(now.missing) > len(seen.missing):
      worse = f"{len(now.missing)} label(s) or file(s) missing, {len(seen.missing)} before"
    if worse:
      await self.restore("lean", there)
      if message:
        self.session.final_message = message
      if self.folder:  # one version of the answer folder, not a mixture
        for path in [p for p in self.deliverables if p not in there]:
          await self.quiet(f"rm -f {shlex.quote(path)}")
      await self.file_problems()
    changed = "changed" if await self.stamp() != stamp else "unchanged"
    self.steps["repair"] = "restored" if worse else "kept"
    await log(f"lean: repair {self.steps['repair']}" + (f", {worse}" if worse else "")
              + f", files {changed}"
              + (f", {len(now.missing)} missing now, {len(seen.missing)} before"
                 if seen and now and not worse else ""))

  # The check script (plain3).

  async def log_checks(self, when: str, more: str = "") -> None:
    await self.session.log(f"checks: {when}, {self.checked.text()}{more}"[:500])

  async def run_checks(self, script: bytes | None = None) -> checks.Run:
    """Runs the check script on the files as they are, or another version of it."""
    path = CHECK_FILE
    if script is None:
      data, reason = await self.gate.fetch(CHECK_FILE)
      if not data:
        return checks.Run(why=f"{CHECK_FILE} " + (
            f"could not be read ({reason})"[:300] if reason else "is missing or empty"))
      script = data
    else:
      path = OLD_CHECK_FILE
      await self.session.write_file(path, script)
    left = self.session.time_left()
    seconds = checks.RUN_SEC if left is None else int(min(checks.RUN_SEC, left / 4))
    if seconds < checks.MIN_RUN_SEC:
      return checks.Run(script, "there was no time left to run it")
    try:
      return await checks.run(self.session, self.gate, script, path, CHECK_OUT, seconds)
    finally:
      if path != CHECK_FILE:
        await self.quiet(f"rm -f {path}")

  async def first_check(self) -> None:
    self.checked = await self.run_checks()
    await self.log_checks("after the work")
    for line in self.checked.lines[:5]:
      await self.session.log(f"checks: {line}")

  def new_scan(self) -> list[str]:
    """Lines of the script that may be exemptions; quoted back once in a task."""
    if self.scanned or not self.checked.usable:
      return []
    return checks.scan(self.checked.script, epsilon=self.gated)[: checks.MAX_SCAN]

  def check_findings(self) -> str:
    """What the next prompt says about the check script; counts it as said."""
    scan, run = self.new_scan(), self.checked
    self.scanned = self.scanned or run.usable
    text = stages.check_findings(
        contract(self.session.workdir or ""), CHECK_FILE, why=run.why, total=run.total,
        failed=run.failed, lines=run.lines, removed=self.gone, scan=scan,
        undone=self.undone, most=checks.MAX_LINES, epsilon=self.gated, broken=self.broken)
    # `held` keeps their number until the next turn is judged
    self.gone, self.undone, self.broken = [], "", []
    return text

  async def repair_rounds(self) -> None:
    """Sends the agent back while its own checks fail."""
    log = self.session.log
    while True:
      run = self.checked
      ask = not run.usable and not self.script_turn
      # possible exemptions that no prompt has quoted yet are worth one turn, except in
      # plain4: there they only go along with a turn that has another reason
      scan = [] if self.gated else self.new_scan()
      if not (run.failed or self.gone or ask or scan or self.broken):
        return
      # plain5: one turn more than the maximum, once, for checks that passed before
      extra = bool(self.broken) and not self.broken_sent
      why = (f"{self.repairs} repair turn(s) were already sent"
             if self.repairs >= self.max_repairs and not extra else
             "the quota is used up" if self.exhausted() else self.may_start(MIN_TURN_SEC))
      if not why and (self.repairs or not (run.failed or self.gone or self.broken)):
        why = await self.over_budget("a repair turn")  # the first on a failure still runs
      if why:
        await self.log_checks("not sent back", f"; {why}")
        return
      self.repairs += 1
      self.broken_sent = self.broken_sent or bool(self.broken)
      self.script_turn = self.script_turn or ask
      budget = self.share(CLOSE_SHARE)
      await log(f"checks: sending repair turn {self.repairs} of at most {self.max_repairs}"
                f" ({run.text()}, {len(self.gone)} failing check(s) dropped"
                f"{f', {len(self.broken)} earlier check(s) newly fail' if self.broken else ''})"
                [:400])
      await self.revise("repair", self.turn(stages.repair_prompt(
          self.check_findings(), WORK_DIR, BRIEF_FILE, CHECK_FILE,
          budget and int(budget // 60)), budget_sec=budget))
      await self.guarded("compaction", self.after_compaction())

  async def judge(self, name: str, there: list[str], stamp: str, message: str,
                  lost: bool) -> None:
    """Keeps a revision unless a file is lost or the script counts more failures.

    Only the script as it is now decides. A revision may reword both the text of a
    deliverable and the checks on that text, so an earlier version of the script
    says nothing certain about the new files.

    Args:
      name: The snapshot from before the revision.
      there: The files in it.
      stamp: The fingerprint of the files then.
      message: The final message then.
      lost: Whether the revision lost or broke a file; the snapshot is back then.
    """
    old, held = self.checked, self.held
    pending = self.gone  # not yet quoted: this turn was sent for something else
    broken = self.broken  # the same
    new = await self.run_checks() if await self.changed(old, stamp) else old
    worse = "a file was lost or broken" if lost else ""
    if new is not old and not lost and there and old.usable and new.usable and (
        new.failed > old.failed + held):
      worse = f"{new.failed} checks fail, {old.failed + held} before"
      await self.restore(name, there)
      if message:
        self.session.final_message = message
    if worse:
      self.undone = ("After your last change the harness put the earlier files back:"
                     f" {worse}. The saved files are again those from before that change."
                     " The check script is as you left it.")
    if new is old:
      self.held = len(pending) + len(broken)
      await self.log_checks(f"after {name}", f"; restored, {worse}" if worse
                            else ", nothing changed")
      return
    if worse:
      self.checked = old if new.script == old.script else await self.run_checks()
    else:
      self.checked = new
      if old.usable and new.usable and new.script != old.script:
        before = await self.run_checks(old.script)
        await self.session.log("checks: the script changed; for information, its earlier"
                               f" version on the new files: {before.text()}"[:300])
        pending = [x for x in pending if not checks.names(new.script, x)
                   ] + checks.dropped(old, new, before)
        if "regress" in self.p5:
          broken = [x for x in broken if not checks.names(new.script, x)]
          broken += [x for x in checks.newly_failing(old, new, before) if x not in broken]
          if broken:
            await self.session.log(f"checks: {len(broken)} check(s) of the earlier version"
                                   " passed before the change and fail now")
    self.gone, self.broken = pending, broken
    self.held = len(pending) + len(broken)
    await self.log_checks(f"after {name}", (f"; restored, {worse}" if worse else "; kept") + (
        f", not passed: {self.held} failing check(s) dropped" if self.held else ""))
    for line in self.checked.lines[:5]:
      await self.session.log(f"checks: {line}")

  async def changed(self, old: checks.Run, stamp: str) -> bool:
    if await self.stamp() != stamp:
      return True
    data, _ = await self.gate.fetch(CHECK_FILE)
    return (data or None) != old.script

  # The reviewer in a new conversation (plain3 with PLE_REVIEWER=1).

  async def fresh_review(self) -> None:
    """Has a reviewer who knows nothing of the work look for failures."""
    log = self.session.log
    why = ("the quota is used up" if self.exhausted() else self.may_start(2 * MIN_REVIEW_SEC)
           or await self.over_budget("the reviewer"))
    if why:
      await log(f"reviewer: not started, {why}")
      return
    await self.file_problems()
    before = await self.states(self.deliverables)
    there = [p for p, state in before.items() if state != "missing"]
    if not there:
      await log("reviewer: not started, there is no deliverable")
      return
    await self.keep("reviewer", there)
    stamp, own = await self.stamp(), f"{REVIEWER_DIR}/findings.md"
    await self.quiet(f"rm -rf {REVIEWER_DIR} && mkdir -p {REVIEWER_DIR}")
    await log(f"reviewer: started, {len(there)} file(s) kept")
    said = None
    try:
      # out of the way, so that the record and the checks do not steer the reviewer
      await self.quiet(
          f"mkdir -p {ASIDE_DIR} && find {WORK_DIR} -mindepth 1 -maxdepth 1 ! -name kept"
          f" ! -name .start -exec mv -f -t {ASIDE_DIR} {{}} +")
      self.reads.paused = True
      self.read_only(True)
      said = await self.guarded("reviewer", self.turn(
          stages.reviewer_prompt(self.session.instruction, there, REVIEWER_DIR, own,
                                 avoid=WORK_DIR),
          thread="reviewer", budget_sec=self.share(COMPACT_SHARE)))
    finally:
      self.read_only(False)
      self.reads.paused = False
      await self.quiet(f"mkdir -p {WORK_DIR} && find {ASIDE_DIR} -mindepth 1 -maxdepth 1"
                       f" -exec mv -f -t {WORK_DIR} {{}} + ; rmdir {ASIDE_DIR}")
      await self.file_problems()  # an answer folder may hold more files now
      if await self.stamp() != stamp:
        for path, state in (await self.states(self.deliverables)).items():
          if state != "missing" and path not in there:
            await self.quiet(f"rm -f {shlex.quote(path)}")
        await self.restore("reviewer", there)
        await self.file_problems()
        await log("reviewer: it changed a deliverable; put it back")
    data, _ = await self.gate.fetch(own)
    report = ((data or b"").decode("utf-8", "replace").strip()
              or str(said or "").strip())[:MAX_REPORT]
    if not report:
      await log("reviewer: no usable report")
      return
    await self.session.write_file(FINDINGS_FILE, report.encode())
    if re.match(rf"[\s#*`]*{stages.NO_FINDINGS}\b", report):
      await log("reviewer: no findings")
      return
    await log(f"reviewer: {len(report):,} characters of findings, saved in {FINDINGS_FILE}")
    why = ("the quota is used up" if self.exhausted() else self.may_start(MIN_TURN_SEC)
           or await self.over_budget("the turn on the reviewer's findings"))
    if why:
      await log(f"reviewer: findings not passed on, {why}")
      return
    budget = self.share(CLOSE_SHARE)
    await self.revise("findings", self.turn(stages.repair_prompt(
        "\n\n".join(filter(None, (
            stages.findings_prompt(report, FINDINGS_FILE, BRIEF_FILE), self.check_findings()))),
        WORK_DIR, BRIEF_FILE, CHECK_FILE, budget and int(budget // 60)), budget_sec=budget))
    await self.guarded("compaction", self.after_compaction())
    await self.repair_rounds()

  async def revise(self, name: str, step: Awaitable[Any]) -> list[str]:
    """Runs a turn on finished files and undoes it when it makes them worse.

    Returns:
      The files that the turn lost or broke, which are put back.
    """
    try:
      await self.file_problems()  # finds the files when only a folder or name is given
      before = await self.states(self.deliverables)
      there = [p for p, state in before.items() if state != "missing"]
      if there:
        await self.keep(name, there)
      stamp = await self.stamp()
    except BaseException:
      step.close()  # never started
      raise
    message = self.session.final_message or ""
    await self.guarded(name, step)
    back = await self.put_back(name, before, there, message)
    if back and len(back) < len(there):
      # one version of all files, not a mixture
      await self.restore(name, there)
      if message:
        self.session.final_message = message
    await self.file_problems()  # a turn can add files to an answer folder
    await self.judge(name, there, stamp, message, bool(back))
    return back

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
    if self.recorded:
      await self.checked_review(problems)
      return
    before = await self.states(self.deliverables)
    there = [p for p, state in before.items() if state != "missing"]
    if there:
      await self.keep("review", there)
    stamp, message = await self.stamp(), self.session.final_message or ""
    await log(f"review: started, {len(there)} file(s) kept, {len(problems)} problem(s) passed on")
    budget = self.share(CLOSE_SHARE)
    await self.guarded("review", self.turn(
        stages.review_prompt(WORK_DIR, problems[:20], budget and int(budget // 60)),
        budget_sec=budget))
    if self.exhausted():
      await log("review: cut short, the quota is used up")
    back = await self.put_back("review", before, there, message)
    changed = await self.stamp() != stamp
    await log(f"review: done, files {'changed' if changed else 'unchanged'},"
              f" {len(back)} put back")

  async def checked_review(self, problems: list[str]) -> None:
    """The review of plain3, undone when more checks fail after it."""
    log, stamp = self.session.log, await self.stamp()
    more = await self.review_parts()
    await log(f"review: started, {len(problems)} problem(s) passed on")
    budget = self.share(CLOSE_SHARE)
    back = await self.revise("review", self.turn(
        stages.review_prompt(WORK_DIR, problems[:20], budget and int(budget // 60), **more),
        budget_sec=budget))
    if self.exhausted():
      await log("review: cut short, the quota is used up")
    await self.guarded("compaction", self.after_compaction())
    await self.guarded("record", self.record("after the review"))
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
    misplaced: list[str] = []
    self.absent = 0
    if self.folder or self.names:
      self.deliverables = await self.locate()
      if self.paged and self.names:
        misplaced = self.drop_temporary()
      if self.folder and not self.deliverables:
        if self.search_cut:
          return None
        return [f"MISSING {self.folder}/: the answer folder holds no file"]
      seen = {posixpath.basename(p) for p in self.deliverables}
      absent = [n for n in self.names if n not in seen]
      if absent and not self.session.mcp_servers and not self.search_cut:
        return misplaced + [f"MISSING {n}: no file with this name was written" for n in absent]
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
    if self.paged and not self.names and not self.folder:
      misplaced = await self.find_misplaced(
          [r.item.path for r in results if r.status == "MISSING"])
    return misplaced + missing + [
        r.line() for r in results if r.status != "PASS"
        and not (r.status == "MISSING" and any(f" {r.item.path}:" in m for m in misplaced))]

  def temporary(self, path: str) -> bool:
    """Whether a file is in a temporary folder or among the working files."""
    inside = lambda root: path.startswith(root.rstrip("/") + "/")
    home = posixpath.normpath(self.session.workdir or "/app")
    if inside(WORK_DIR):
      return True
    return any(inside(r) for r in TEMP_ROOTS) and (home == "/" or not inside(home))

  def drop_temporary(self) -> list[str]:
    """Problems for files, given by name only, that exist in a temporary folder alone.

    A temporary copy of a file that is also elsewhere is no deliverable.
    """
    good = [p for p in self.deliverables if not self.temporary(p)]
    placed = {posixpath.basename(p) for p in good}
    alone = [p for p in self.deliverables if posixpath.basename(p) not in placed]
    self.deliverables = good + alone
    home = (self.session.workdir or "the working folder").rstrip("/")
    return [f"MISSING {home}/{posixpath.basename(p)}: this file exists only in a temporary"
            f" folder, at {p}, where nobody will find it. Save the final version at"
            f" {home}/{posixpath.basename(p)}" for p in alone]

  async def find_misplaced(self, paths: list[str]) -> list[str]:
    """Problems for files that are in a temporary folder and not where they belong."""
    if not paths:
      return []
    named = " -o ".join(f"-name {shlex.quote(posixpath.basename(p))}" for p in paths)
    found = await self.search(
        f"find {' '.join(TEMP_ROOTS)} {WORK_DIR} -xdev -type f \\( {named} \\)"
        f" -newer {MARKER}", FIND_LIKELY_SEC)
    out = []
    for path in paths:
      there = next((p for p in dict.fromkeys(found) if self.temporary(p)
                    and posixpath.basename(p) == posixpath.basename(path)), "")
      if there:
        out.append(f"MISSING {path}: this file exists only in a temporary folder, at {there}."
                   f" Save the final version at {path}")
    return out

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
