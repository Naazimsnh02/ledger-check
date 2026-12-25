"""The mandatory-check script of the plain3 and plain4 flows: its contract, its result, its scan.

The agent writes one script that tests the saved deliverables against every hard
requirement of the brief. The harness runs that script itself, so a failure the
agent knows of cannot be delivered as if the work were finished. Nothing here
knows what any script tests.
"""

from __future__ import annotations

import ast
import dataclasses
import re
import shlex
from typing import Any

import taskbridge

RUN_SEC = 300  # longest run of the script
MIN_RUN_SEC = 30
MAX_LINES = 30  # failing lines quoted to the agent
MAX_LINE = 300
MAX_SCAN = 25

CONTRACT = """\
{script}, run as `python3 {script}` from {home}:
  - it opens the delivered files again from disk at their final paths, never your working
    data, and tests every hard requirement of the brief and of the documents it makes
    binding, on every item each one covers;
  - for each check that fails it prints one line
    `FAIL | <item> | <the requirement in the source's own words> | <what was found>`;
  - its last line is `CHECKS: <number> run, <number> failed`, which counts each requirement
    on each item as one check;
  - it exits with 1 when anything failed and with 0 otherwise. A file that is missing or
    does not open is a failure, not a crash;
  - it has no exemption, tolerance or skip that the brief does not state. Where the brief
    states one, quote its sentence in a comment on that line."""

# plain4: an exact comparison of computed figures needs a floating-point epsilon.
MAX_EPSILON = 1e-6
CONTRACT4 = CONTRACT[: CONTRACT.index("  - it has no exemption")] + """\
  - it has no exemption or skip that the brief does not state, and it applies a tolerance
    the brief gives only as the brief words it. Quote the sentence in a comment on that
    line. A floating-point epsilon of at most 1e-6, relative, is no exemption."""

_COUNT = re.compile(r"^CHECKS:\s*(\d+)\s+run,\s*(\d+)\s+failed\s*\.?\s*$", re.M | re.I)
_FAIL = re.compile(r"^FAIL\b.*$", re.M)

# What an exemption usually looks like. Each hit is only shown to the agent.
SCAN = (
    ("a skip", re.compile(r"\bcontinue\b")),
    ("a tolerance", re.compile(r"\b\w*(?:toleran|epsilon)\w*\b|\b(?:\w+_)?(?:tol|eps)\b"
                               r"|\bisclose\b|\bapprox\b|\ballclose\b", re.I)),
    ("an exemption", re.compile(r"\b\w*(?:ignor|skip|exempt|exclud|whitelist|allowlist"
                                r"|known_ok)\w*\b", re.I)),
    ("a comparison with slack", re.compile(r"\babs\s*\(.+\)\s*(?:<|>)|\bround\s*\(")),
    ("a comparison with slack", re.compile(r"(?:<|>)=?[^=#]*[+-]\s*(?:0?\.\d+|1e-?\d+)\b")),
    ("a filter on equal items", re.compile(r"\bif\b.*\bsame\w*|\bsame_\w+", re.I)),
)


@dataclasses.dataclass
class Run:
  """One run of a check script on the files as they were then."""

  script: bytes | None = None
  why: str = ""  # why the result cannot be used, or ""
  total: int = 0
  failed: int = 0
  lines: list[str] = dataclasses.field(default_factory=list)

  @property
  def usable(self) -> bool:
    return self.script is not None and not self.why

  def text(self) -> str:
    return f"{self.total} run, {self.failed} failed" if self.usable else self.why


def parse(script: bytes, code: Any, output: str) -> Run:
  """Reads what the script printed."""
  lines = [x.strip()[:MAX_LINE] for x in _FAIL.findall(output)]
  counts = _COUNT.findall(output)
  tail = " / ".join(x.strip() for x in output.strip().splitlines()[-4:])[-400:]
  if code in (124, 137):
    return Run(script, "the script did not finish in time")
  if not counts:
    return Run(script, f"the script printed no count line (exit code {code};"
                       f" its last output: {tail or 'none'})")
  total, failed = map(int, counts[-1])
  failed = max(failed, len(lines))
  if not total:
    return Run(script, "the script reports zero checks")
  if not failed and code != 0:
    return Run(script, f"the script reports no failure but ends with exit code {code}"
                       f" (its last output: {tail})")
  return Run(script, "", total, failed, lines)


def command(script: str, home: str, out: str, seconds: int) -> str:
  return (f"cd {shlex.quote(home)} && timeout -k 5 {seconds} python3 {shlex.quote(script)}"
          f" > {shlex.quote(out)} 2>&1 < /dev/null; echo \"PLE_EXIT:$?\"")


async def run(session: Any, gate: Any, script: bytes, path: str, out: str,
              seconds: int) -> Run:
  """Runs the script at `path`, whose content is `script`, in the task's container."""
  try:
    done = await session.exec(command(path, session.workdir or "/", out, seconds),
                              timeout_sec=seconds + 15)
    match = re.search(r"PLE_EXIT:(\d+)", str(done.get("output") or ""))
    if done.get("timed_out") or not match:
      return Run(script, "the script did not finish in time")
    data, reason = await gate.fetch(out)
  except taskbridge.TaskError as exc:
    return Run(script, f"the script could not be run ({exc})"[:300])
  if data is None:
    return Run(script, f"the script's output could not be read ({reason})"[:300])
  return parse(script, int(match[1]), data.decode("utf-8", "replace"))


_FIGURE = r"(?<![\w.])(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?(?![\w.])"
_SET = re.compile(rf"\b(\w+)\s*(?::\s*float\s*)?=\s*({_FIGURE})")
_CLOSE = r"\b(?:\w+\.)*(?:isclose|allclose|approx)\b"


def _epsilons(text: str) -> set[str]:
  """Names that the script sets only to a floating-point epsilon."""
  values: dict[str, list[float]] = {}
  for name, figure in _SET.findall(text):
    values.setdefault(name, []).append(float(figure))
  return {n for n, held in values.items() if all(0 <= v <= MAX_EPSILON for v in held)}


def _exact(code: str, names: set[str]) -> str:
  """A line of code without what only allows for floating-point error."""
  code = re.sub(_FIGURE, lambda m: "EXACT" if 0 < float(m[0]) <= MAX_EPSILON else m[0], code)
  code = re.sub(r"\b\w+\s*(?::\s*float\s*)?=\s*EXACT\b", "EXACT", code)
  if names:
    code = re.sub(r"\b(?:" + "|".join(map(re.escape, sorted(names))) + r")\b", "EXACT", code)
  code = re.sub(r"\b\w+\s*=\s*EXACT\b", "EXACT", code)
  if re.search(_CLOSE, code) and not re.search(r"\b\w*tol\w*\s*=", code):
    loose = re.search(r"\b(?:np|numpy)\.", code) or "allclose" in code  # 1e-5 by default
    if code.count("EXACT") >= (2 if loose else 0):
      code = re.sub(_CLOSE, "EXACT", code)
  return re.sub(r"\babs(\s*\(.+\)\s*[<>]=?\s*EXACT)", r"EXACT\1", code)


def scan(script: bytes, epsilon: bool = False) -> list[str]:
  """Lines of the script that may let a failure pass, as `line N (kind): text`.

  Args:
    script: The check script.
    epsilon: Whether a floating-point epsilon, at most `MAX_EPSILON`, is let be (plain4).
  """
  lines, found = script.decode("utf-8", "replace").splitlines(), {}
  tiny = _epsilons(script.decode("utf-8", "replace")) if epsilon else set()
  for n, line in enumerate(lines, 1):
    # a comment may name a tolerance; the code on the line is what counts
    code = re.sub(r"(^|\s)#.*$", "", line)
    # so may the wording a check prints
    code = re.sub(r"(\"[^\"]*\"|'[^']*')", lambda m: m[0] if len(m[0]) < 25 else "''", code)
    if epsilon:
      code = _exact(code, tiny)
    kind = next((k for k, pattern in SCAN if pattern.search(code)), None)
    if kind:
      found[n] = kind
  for n in _silent_handlers(script):
    found.setdefault(n, "an error that is passed over")
  return [f"line {n} ({kind}): {lines[n - 1].strip()[:200]}"
          for n, kind in sorted(found.items()) if n <= len(lines)]


def _silent_handlers(script: bytes) -> list[int]:
  """Lines of `except` blocks that only pass or go on."""
  try:
    tree = ast.parse(script)
  except (SyntaxError, ValueError, RecursionError):
    return []
  return [node.lineno for node in ast.walk(tree)
          if isinstance(node, ast.ExceptHandler)
          and all(isinstance(x, (ast.Pass, ast.Continue)) for x in node.body)]


def _plain(text: str) -> str:
  return " ".join(re.sub(r"[^\w%.<>=]+", " ", text.lower()).split())


def label(line: str) -> tuple[str, str]:
  """The item and the requirement that a failing line names."""
  parts = [_plain(x) for x in line.split("|")[1:3]]
  return (parts + ["", ""])[0], (parts + ["", ""])[1]


def names(script: bytes | None, line: str) -> bool:
  """Whether a script's text holds the requirement of a failing line."""
  item, need = label(line)
  return bool(need or item) and (need or item) in _plain(
      (script or b"").decode("utf-8", "replace"))


def newly_failing(old: Run, new: Run, old_now: Run) -> list[str]:
  """Checks of an earlier script that passed before a change and fail after it (plain5).

  Checks that the changed script fails too are left out: they are reported as its own.

  Args:
    old, new, old_now: As for `dropped`.
  """
  if not (old.usable and new.usable and old_now.usable):
    return []
  known = {label(x) for x in (*old.lines, *new.lines)}
  return [x for x in old_now.lines if label(x) not in known]


def dropped(old: Run, new: Run, old_now: Run | None) -> list[str]:
  """Failing checks that a changed script got rid of instead of passing.

  Looked for only when checks failed before and none fails now. A check of the
  earlier version counts as passed when that version no longer reports it.

  Args:
    old: The last run of the earlier version.
    new: The run of the changed version on the files as they are now.
    old_now: The earlier version on the same files as `new`, when it ran.
  """
  if not (old.usable and new.usable and old.failed and not new.failed):
    return []
  if old_now and old_now.usable and not old_now.failed:
    return []
  texts = [_plain((r.script or b"").decode("utf-8", "replace")) for r in (old, new)]
  # a name made up while the script runs is in neither text and says nothing
  is_gone = lambda x: any(part and part in texts[0] and part not in texts[1]
                          for part in label(x))
  gone = [x for x in old.lines if is_gone(x)]
  if not gone and new.total >= old.total:
    return []
  if old_now and old_now.usable:
    still = {label(x) for x in old_now.lines}
    gone, lines = [x for x in gone if label(x) in still], [
        x for x in old.lines if label(x) in still]
  else:
    lines = old.lines
  if gone or new.total >= old.total:
    return gone
  if old.lines:
    return lines
  return [f"{old.failed} of {old.total} checks failed before; the script now runs"
          f" {new.total} and names none of them"]
