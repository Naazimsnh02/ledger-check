"""Which source files a shell command showed to the agent (plain3).

Only files on the task's own source list count, and only what a command plainly
prints: `cat` shows a file in full; `head`, `grep`, a script or a cut pipe shows
a part. A command that is not understood counts for nothing.

In the plain5 flow a keyword search (`grep`, or `sed` and `awk` with a pattern) is told
apart from a read: it shows the lines that match and nothing around them.
"""

from __future__ import annotations

import fnmatch
import posixpath
import re
import shlex
from typing import Iterable

FULL, PART, SEARCH = "full", "part", "search"
_SEARCH = {"grep", "egrep", "fgrep", "rg", "zgrep", "pdfgrep"}
_FULL = {"cat", "nl", "tac", "less", "more", "bat", "batcat"}
_PART = {"head", "tail", "sed", "awk", "gawk", "grep", "egrep", "fgrep", "rg", "zgrep",
         "zcat", "strings", "cut", "sort", "uniq", "column", "jq", "xmllint", "od", "xxd",
         "hexdump", "pandoc", "docx2txt", "antiword", "catdoc", "xlsx2csv", "in2csv",
         "csvlook", "csvcut", "pdfgrep", "tesseract"}
_PYTHON = re.compile(r"^python[\d.]*$")
_SPLIT = {";", "&&", "||", "&", "\n", "|", "|&", "(", ")", ";;"}
_WORDS = {"do", "then", "else", "if", "elif", "while", "until", "time", "sudo", "nice",
          "command", "{", "!", "exec", "stdbuf"}
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n(.*?)(?:\n[ \t]*\2[ \t]*(?=\n|$)|\Z)",
                      re.S)
_TEXT = re.compile(r"(['\"])((?:(?!\1)[^\n\\]|\\.){1,300})\1")
# a sed or awk program that prints matching lines: /x/p, /x/, $2 ~ /x/ {print $1}
_MATCHING = re.compile(r"(?:\$\d+\s*~\s*)?/(?:[^/\\]|\\.)+/I?\s*(?:p|\{\s*print\b[^}]*\})?")
MAX_COMMAND = 60_000


class Sources:
  """The source files, for looking up the words of a command."""

  def __init__(self, paths: Iterable[str]):
    self.paths = set(paths)

  def match(self, word: str, cwd: str) -> list[str]:
    """The source files that a path or a pattern names."""
    if not word or word.startswith("-") or "\n" in word:
      return []
    path = posixpath.normpath(posixpath.join(cwd, word))
    if path in self.paths:
      return [path]
    if re.search(r"[*?\[]", word):
      depth = path.count("/")
      return sorted(p for p in self.paths
                    if p.count("/") == depth and fnmatch.fnmatchcase(p, path))
    return []


def _tokens(command: str) -> list[str]:
  # a line break ends a command; inside quotes it does not
  command = re.sub(r"(?m)^[ \t]*#.*$", "", command.replace("\\\n", " "))
  lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n<>")
  lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
  out, comment = [], False
  try:
    for token in lexer:
      comment = "\n" not in token and (comment or token.startswith("#"))
      if not comment:
        out.append(token)
  except ValueError:  # quotes that do not close
    return []
  return out


def _split(tokens: list[str]) -> list[tuple[list[str], str]]:
  """Simple commands, each with the operator that follows it."""
  out, words = [], []
  for token in tokens:
    if token in _SPLIT or token and not token.strip(";&|()\n"):
      if words:
        out.append((words, token))
      words = []
    else:
      words.append(token)
  return out + ([(words, "")] if words else [])


def _pipe(parts: list[tuple[list[str], str]], i: int) -> list[list[str]]:
  """The commands that the output of command `i` goes through."""
  out = []
  while parts[i][1] in ("|", "|&") and i + 1 < len(parts):
    i += 1
    out.append(parts[i][0])
  return out


def _quoted_paths(code: str, cwd: str, known: Sources) -> list[str]:
  """Source files named in the text of a program."""
  return [p for _, text in _TEXT.findall(code) for p in known.match(text, cwd)]


def _searches(words: list[str]) -> bool:
  """Whether a simple command prints only the lines that match a pattern."""
  name = posixpath.basename(words[0]) if words else ""
  plain = [w for w in words[1:] if not w.startswith("-")]
  if name in ("sed", "awk", "gawk"):  # not a range of lines, nor what a pattern leaves out
    return bool(plain) and _MATCHING.fullmatch(plain[0].strip()) is not None
  # an empty pattern prints every line
  return name in _SEARCH and (len(plain) == 0 or plain[0] not in ("", ".", "^", "$", ".*"))


def parse(command: str, cwd: str, paths: Iterable[str],
          searches: bool = False) -> dict[str, str]:
  """The source files that `command` prints: `{path: "full" or "part"}`.

  With `searches` (plain5) a file of which only matching lines were printed is "search".
  """
  known = Sources(paths)
  found: dict[str, str] = {}
  if len(command) > MAX_COMMAND or not known.paths:
    return found

  def note(names: list[str], extent: str) -> None:
    for name in names:
      if found.get(name) != FULL and not (extent == SEARCH and name in found):
        found[name] = extent

  bodies: list[str] = []

  def lift(match: re.Match[str]) -> str:
    bodies.append(match[4])
    return f" __heredoc{len(bodies) - 1}__ {match[3]}\n"

  parts = _split(_tokens(_HEREDOC.sub(lift, command)))
  loop: dict[str, list[str]] = {}
  for i, (words, after) in enumerate(parts):
    while words and (words[0] in _WORDS or re.fullmatch(r"\w+=\S*", words[0])):
      words = words[1:]
    if words and posixpath.basename(words[0]) == "timeout":
      words = words[1:]
      while words and (words[0].startswith("-") or re.fullmatch(r"[\d.]+[smh]?", words[0])):
        words = words[1:]
    if not words:
      continue
    if words[0] == "for" and len(words) > 3 and words[2] == "in":
      loop[words[1]] = [p for w in words[3:] for p in known.match(w, cwd)]
      continue
    if words[0] == "cd":
      cwd = posixpath.normpath(posixpath.join(cwd, words[1] if len(words) > 1 else "/"))
      continue
    # redirections: output to a file is not shown
    shown, args, skip = True, [], False
    for n, word in enumerate(words):
      if skip:
        skip = False
        continue
      if word.strip("<>&") == "" and (">" in word or "<" in word):
        errors = bool(args) and args[-1] == "2"
        if errors:
          args.pop()
        elif ">" in word:
          shown = False
        elif word == "<" and n + 1 < len(words):
          args.append(words[n + 1])
        skip = word != "<<"
        continue
      args.append(word)
    # the next command decides what of this one's output is seen
    follows = posixpath.basename(parts[i + 1][0][0]) if (
        after in ("|", "|&") and i + 1 < len(parts)) else ""
    whole = not follows or follows in ("cat", "nl")
    some = SEARCH if searches and (_searches(words) or any(
        _searches(p) for p in _pipe(parts, i))) else PART
    name, rest = posixpath.basename(args[0]) if args else "", args[1:]
    files = []
    for word in rest:
      variable = re.fullmatch(r"\$\{?(\w+)\}?", word)
      files += loop.get(variable[1], []) if variable else known.match(word, cwd)
    if _PYTHON.match(name):
      code = [rest[n + 1] for n, w in enumerate(rest[:-1]) if w == "-c"]
      code += [bodies[int(w[9:-2])] for w in rest if re.fullmatch(r"__heredoc\d+__", w)]
      if re.search(r"\bprint\b|\.write\b", "\n".join(code)):
        note([p for c in code for p in _quoted_paths(c, cwd, known)], PART)
      continue
    if not shown or not files:
      continue
    if name == "pdftotext":
      if rest[-1] == "-":
        paged = any(w in ("-f", "-l") for w in rest)
        note(files, FULL if whole and not paged else some)
    elif name in ("unzip", "7z", "bsdtar"):
      if any(w.startswith("-p") or w in ("-so", "-c") for w in rest):
        note(files, some)
    elif name in ("grep", "egrep", "fgrep", "rg", "zgrep"):
      if not any(re.fullmatch(r"-\w*[lcqL]\w*|--(?:count|quiet|files\S*)", w) for w in rest):
        note(files, some)
    elif name == "sed":
      if not any(re.match(r"-\w*i|--in-place", w) for w in rest):
        note(files, some)
    elif name in _FULL:
      note(files, FULL if whole else some)
    elif name in _PART:
      note(files, some)
  return found
