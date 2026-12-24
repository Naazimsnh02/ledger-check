"""The stages around the agent: draft, file check, closing check.

`serve.py` gives this module the task session, the file gate and one coroutine,
`turn(prompt, thread="main", budget_sec=None)`, which sends a prompt to the
agent and returns when it stops. Prompts with the same `thread` share one
conversation; a new thread is a fresh one.

  1. draft    The agent does the task.
  2. files    The harness opens every file the instruction asks for and sends
              the agent back, at most twice, when one is missing or unreadable.
  3. closing  A fresh conversation first settles the task's decisions from the
              source documents in a ledger, before it opens the draft; then it
              opens the saved deliverables, compares them with the ledger and
              corrects what the evidence does not support.
  4. files    The same file check once more, one return at most.

Everything here is general: no task is named, and no grader or reference
answer is ever read.

The deliverable path rules (`deliverable_paths` and the expressions above it)
and `BASIC_RULES` come from ple-agy-harness by kuotunyu (Apache-2.0); see
NOTICE.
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
import time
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
    elif _under_output_heading(instruction, match.start()):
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
      path = posixpath.normpath(posixpath.join(workdir, name))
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
  # Absolute paths are exact. Relative ones are used only when there are none:
  # the task folder may not be where they are rooted, and a deliverable that
  # does not exist would block the gate for nothing.
  return found or relative


BASIC_RULES = (
    "- In helper modules, put `print` calls under"
    ' `if __name__ == "__main__":` so importing a module produces no'
    " output.\n"
    "- Modify existing files with `edit_file`; do not rewrite a large file"
    " from scratch.\n"
    "- Write Python scripts to files (e.g. via a heredoc) and run them,"
    " rather than passing multi-line code or nested quotes to"
    " `python3 -c`.\n"
    "- If the task asks questions, open the deliverable with a"
    " direct-answer table: one row per question, one plain-language"
    " conclusion, no hedging.\n"
    "- If the specification gives a verbatim output format, emit one entry"
    " per line as specified, with no markdown decoration."
)


WORK_DIR = "/tmp/ple"
LEDGER = WORK_DIR + "/ledger.md"
MARKER = WORK_DIR + "/.start"
# A turn that sends the agent back needs at least this much time.
MIN_TURN_SEC = 600
# The closing stage needs this much; it gets at most this share of what is
# left, and never more than MAX_CLOSING_SEC.
MIN_CLOSING_SEC = 1500
CLOSING_SHARE = 0.6
MAX_CLOSING_SEC = 5400
# Time the draft leaves for the closing stage.
DRAFT_RESERVE_SEC = 3600
# The evaluator stops a task at 100M tokens, cached ones included. No new
# stage starts above this.
TOKEN_GUARD = 60_000_000
MAX_FILE_RETURNS = 2
MAX_SNAPSHOT = 200 << 20

CLOSING_THREAD = "main-closing"
STAGES = ("full", "draft")
# What runs in the evaluation, which sets no environment variables of its own.
DEFAULT_STAGES = "full"


def stages() -> str:
  """Returns `full` or `draft` (no closing stage), from `PLE_STAGES`."""
  value = os.environ.get("PLE_STAGES", DEFAULT_STAGES).strip().lower()
  if value not in STAGES:
    raise ValueError(f"PLE_STAGES must be one of {', '.join(STAGES)}")
  return value


def draft_prompt(instruction: str) -> str:
  """The task, then the general working rules."""
  return f"{instruction}\n\n---\nWorking rules:\n{BASIC_RULES}\n"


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


def closing_prompt(
    instruction: str,
    deliverables: list[str],
    summary: str,
    has_apps: bool,
    minutes: int | None,
) -> str:
  """The closing check, for a fresh conversation."""
  files = (
      "\n".join(f"- {p}" for p in deliverables)
      or "- (no path could be read from the instruction; find them in it)"
  )
  apps = (
      "\n- Work in the task's apps counts as done. Look at what is already"
      " there (sent mail, saved documents, records) before acting. Never send,"
      " submit or create the same thing twice; correct a saved item in place."
      if has_apps
      else ""
  )
  clock = f" You have about {minutes} minutes for it." if minutes else ""
  return f"""\
Another engineer has drafted the task below. You are the checking engineer: you
make the final corrections and your version is the one delivered.{clock}

<task>
{instruction}
</task>

Work in this order.

Step 1. Settle the decisions yourself, BEFORE you open the draft.
List every question, decision, required value and hard limit in the task. Read
the source documents that govern them, and write `{LEDGER}` with one entry each:
- the question, in the task's own terms;
- the governing document: name, revision or date, clause or page. When versions
  conflict, say which one governs and why;
- the evidence: the values you read, and the calculation with units;
- your answer, and its state: SUPPORTED, CONTRADICTED, or CANNOT BE DECIDED from
  what was provided. For the last, the answer is a hold or a condition that names
  the missing item and who must supply it. Never fill a gap with a guess.
Mark the one or two entries on which the overall conclusion turns. For those,
check the inputs in the source again and recompute them with a script.
Keep the ledger short; it is a working note, not a deliverable.

Step 2. Open the saved deliverables and compare them with the ledger.
Delivered files:
{files}
Read them from disk, as the reader will receive them. For each entry check that:
- the deliverable answers it in one explicit sentence, with the value, unit and
  source, and with the decision stated rather than implied;
- the answer matches yours. Where they differ, go back to the source and keep the
  one the evidence supports. The draft may be right and you may be wrong;
- the same value and decision appear everywhere they are repeated (summary,
  tables, drawings, files, messages).
For designs, models, drawings and code, test every stated limit against the saved
file itself, with a script where possible, not against what the draft says.

Step 3. Correct the deliverables in place.
- Fix what is wrong, unsupported, missing or left as a placeholder. Keep what is
  right: no rewriting for style, no added padding, no change of format or path.
- Say plainly what cannot be concluded and what would settle it.
- Do not mention this check, the draft or the ledger in any deliverable.{apps}
- Reopen each changed file to confirm that it opens and holds the change.

End with the complete final summary of the task: what was delivered and where, the
key results and decisions, and the assumptions and open items. It replaces the
draft's summary, which was:

<draft_summary>
{summary.strip() or '(none)'}
</draft_summary>
"""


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
    self.key = hashlib.sha256(session.instruction.encode()).hexdigest()[:16]
    # Developer runs only: where the draft is saved, and where one is read back
    # so that the closing stage alone can be repeated on it.
    self.save_dir = os.environ.get("PLE_DRAFT_SAVE_DIR")
    self.load_dir = os.environ.get("PLE_DRAFT_LOAD_DIR")

  async def run(self) -> None:
    session = self.session
    stage = stages()
    await session.log(f"flow: {stage}; {len(self.deliverables)} file(s) asked for")
    await self.quiet(f"mkdir -p {WORK_DIR} && touch {MARKER}")
    if self.load_dir:
      await self.load_draft()
    else:
      left = session.time_left()
      budget = None
      if left is not None and stage == "full":
        budget = max(left * 0.5, left - DRAFT_RESERVE_SEC)
      await self.turn(draft_prompt(session.instruction), budget_sec=budget)
      await self.file_rounds("main", MAX_FILE_RETURNS)
      await self.save_draft()
    if stage == "full" and await self.closing():
      await self.file_rounds(CLOSING_THREAD, 1)
    if not (session.final_message or "").strip():
      session.final_message = self.fallback()
      await session.log("flow: the agent gave no final message; wrote one")

  def fallback(self) -> str:
    listed = ", ".join(self.deliverables) or "the task folder"
    return f"The work is saved in {listed}. No closing summary was written."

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

  async def file_problems(self) -> list[str]:
    """Opens every file asked for; returns what is wrong, for the agent."""
    if not self.deliverables:
      return []
    self.gate.items = [
        self.gate_item(path) for path in self.deliverables
    ]
    try:
      results = await self.gate.check()
    except Exception as exc:  # pylint: disable=broad-exception-caught
      if type(exc).__name__ == "Cancelled":
        raise
      await self.session.log(f"files: the check itself failed ({exc})"[:300])
      return []
    return [r.line() for r in results if r.status != "PASS"]

  @staticmethod
  def gate_item(path: str) -> Any:
    import gate  # pylint: disable=g-import-not-at-top

    return gate.Deliverable(path, "", [])

  async def file_rounds(self, thread: str, returns: int) -> None:
    for n in range(returns + 1):
      problems = await self.file_problems()
      await self.session.log(
          f"files: {len(self.deliverables) - len(problems)} of"
          f" {len(self.deliverables)} open"
      )
      if not problems or n == returns:
        return
      why = self.may_start(MIN_TURN_SEC)
      if why:
        await self.session.log(f"files: not sent back, {why}")
        return
      await self.turn(files_prompt(problems[:20]), thread=thread)

  # The closing stage.

  async def closing(self) -> bool:
    """Runs the closing check; returns whether it ran."""
    why = self.may_start(MIN_CLOSING_SEC)
    if why:
      await self.session.log(f"closing: skipped, {why}")
      return False
    left = self.session.time_left()
    budget = MAX_CLOSING_SEC
    if left is not None:
      budget = min(budget, left * CLOSING_SHARE)
    kept = self.session.final_message or ""
    started = time.monotonic()
    try:
      await self.turn(
          closing_prompt(
              self.session.instruction,
              self.deliverables,
              kept,
              bool(self.session.mcp_servers),
              int(budget // 60),
          ),
          thread=CLOSING_THREAD,
          budget_sec=budget,
      )
    except RuntimeError as exc:
      # the draft stands
      await self.session.log(f"closing: failed ({exc})"[:500])
      self.session.final_message = kept
      return False
    if time.monotonic() - started >= budget - 60:
      # stopped mid-work, so its last text is a progress note, not a summary
      await self.session.log("closing: out of time; asking for the summary")
      if not self.may_start(300):
        await self.turn(
            "Time is up. Make sure every deliverable on disk is complete and"
            " opens, then end with the complete final summary of the task.",
            thread=CLOSING_THREAD,
            budget_sec=600,
        )
    if not (self.session.final_message or "").strip():
      self.session.final_message = kept
    return True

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
