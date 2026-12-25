"""The mandatory-check script of the plain3 flow: its contract, its result, its scan.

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


def scan(script: bytes) -> list[str]:
  """Lines of the script that may let a failure pass, as `line N (kind): text`."""
  lines, found = script.decode("utf-8", "replace").splitlines(), {}
  for n, line in enumerate(lines, 1):
    # a comment may name a tolerance; the code on the line is what counts
    code = re.sub(r"(^|\s)#.*$", "", line)
    # so may the wording a check prints
    code = re.sub(r"(\"[^\"]*\"|'[^']*')", lambda m: m[0] if len(m[0]) < 25 else "''", code)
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


def wordings(script: bytes) -> list[str]:
  """The longer texts in a script, which hold the requirements it quotes."""
  try:
    tree = ast.parse(script)
  except (SyntaxError, ValueError, RecursionError):
    return []
  texts = [" ".join(n.value.split()) for n in ast.walk(tree)
           if isinstance(n, ast.Constant) and isinstance(n.value, str)]
  return list(dict.fromkeys(t for t in texts if len(t) >= 25 and " " in t))


def removed(old: Run, new: Run, old_now: Run | None) -> list[str]:
  """What the changed script no longer tests, as far as code can tell.

  Args:
    old: The last run of the previous version.
    new: The run of the changed version on the files as they are now.
    old_now: The previous version on the same files as `new`, when it ran.
  """
  notes = []
  gone = set(wordings(old.script or b"")) - set(wordings(new.script or b""))
  if old_now and old_now.usable and new.usable:
    if new.total < old_now.total:
      notes.append(f"it now runs {new.total} checks, the earlier version ran"
                   f" {old_now.total} on the same files")
    if new.failed < old_now.failed:
      notes.append(f"on the same files the earlier version finds {old_now.failed}"
                   f" failure(s), the new one {new.failed}")
      notes += [f"the earlier version still reports: {x}"
                for x in old_now.lines if x not in new.lines][:MAX_LINES]
  notes += [f"no longer in the script: \"{t[:200]}\"" for t in sorted(gone)][:10]
  return notes
