"""Which shell commands only read, for a conversation that may change nothing.

The checker of the lean flow gets the same tools as the worker. While it works the
relay (gate.GateRelay) lets a shell command through only when `refusal` finds nothing
against it: a pipeline of plain reading programs, without redirection, substitution
or a script. This stops a careless command; it is no sandbox, so the flow also
compares the deliverables afterwards and puts them back when they changed.
"""

from __future__ import annotations

import re
import shlex

PLAIN = frozenset(
    "ls cat head tail grep egrep fgrep zgrep pdfgrep zcat wc stat du cut tr nl od strings"
    " column comm cmp diff jq md5sum sha256sum basename dirname realpath readlink pwd cd echo"
    " true pdfinfo pdffonts".split())
LIMITED = ("find", "sort", "tar", "unzip", "pdftotext")
ALLOWED = ("The shell only reads now. It takes pipelines of " + ", ".join(
    ("ls", "cat", "head", "tail", "grep", "wc", "cut", "diff", "stat", "jq", "find", "sort"))
    + ", `unzip -l` or `-p`, `tar -tf` and `pdftotext FILE -`, without redirection,"
    " substitution, loops or scripts")
_NOWHERE = re.compile(r"(?<!\S)(?:[12]?>\s*/dev/null|2>&1)(?![^\s;|&])")
_FIND = re.compile(r"-(?:exec|execdir|ok|okdir|delete|fls|fprint\w*)")


def _limited(name: str, args: list[str]) -> bool:
  """Whether one of the `LIMITED` programs is used in a way that only reads."""
  if name == "find":
    return not any(_FIND.fullmatch(a) for a in args)
  if name == "sort":  # -o writes a file; a long option may run a program
    return not any(a.startswith("--") or a.startswith("-") and "o" in a for a in args)
  plain = all(not a.startswith("-") for a in args[1:])
  if name == "tar":
    return bool(args and plain and re.fullmatch(r"-?[vzjJ]*t[vzjJ]*f", args[0]))
  if name == "unzip":
    return bool(args and plain and re.fullmatch(r"-(?:l|v|lv|p|Z|Z1)", args[0]))
  return len(args) > 1 and args[-1] == "-"  # pdftotext writes a file otherwise


def refusal(command: str) -> str:
  """Why a command may not run while only reading is allowed, or ""."""
  text = _NOWHERE.sub(" ", command)
  # a comment could hide a quote mark, and with it the commands of the next line
  if re.search(r"\$\(|`|(?:^|[\s;|&=])\$'|(?:^|[\s;|&()])#", text):
    return ALLOWED
  lexer = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=True)
  lexer.whitespace_split, lexer.commenters = True, ""
  try:
    tokens = list(lexer)
  except ValueError:
    return ALLOWED
  step: list[str] = []
  for token in [*tokens, ";"]:
    if token and set(token) <= set("();<>|&"):
      if token not in (";", "|", "&&", "||"):
        return ALLOWED
      if step and step[0] not in PLAIN and not (
          step[0] in LIMITED and _limited(step[0], step[1:])):
        return f"`{step[0][:60]}` may not run as given. {ALLOWED}"
      step = []
    else:
      step.append(token)
  return ""


def agent_command(script: str) -> str | None:
  """The agent's own command inside the script that task_mcp.py's shell sends."""
  match = re.search(r"^\(eval (.*)\) > \S+ 2>&1\nrc=\$\?$", script, re.S | re.M)
  if not match:
    return None
  try:
    words = shlex.split(match[1])
  except ValueError:
    return None
  return words[0] if len(words) == 1 else None
