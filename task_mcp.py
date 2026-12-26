# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Stdio MCP server exposing task container tools via `taskbridge.Relay`.

`agy` runs in the serve container and uses these MCP tools (`shell`,
`read_file`, `write_file`, `edit_file`) to interact with the task container over
`TASK_RELAY_URL`. `read_document` and `view` go to the harness, and in the plain4
flow `list_clauses` does too.
"""

from __future__ import annotations

import base64
import secrets
import shlex
from concurrent import futures
import itertools
import json
import os
import posixpath
import struct
import sys
import threading
from typing import Any
import urllib.error
import urllib.request
import zlib

# taskbridge.py sits beside this file, a folder python -I leaves off sys.path.
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import taskbridge  # pylint: disable=g-import-not-at-top,g-bad-import-order

RELAY = os.environ["TASK_RELAY_URL"]
WORKDIR = os.environ.get("TASK_WORKDIR", "/")
# characters of one tool result; serve.py lowers it through TASK_MAX_TEXT
MAX_TEXT = int(os.environ.get("TASK_MAX_TEXT") or 40_000)
# Set by serve.py in the plain3 flow: a shortened result ends with a marker that
# gives the call for the next part, and what was shown is reported to the relay.
PAGED = os.environ.get("TASK_PAGED") == "1"
# Set beside it in the plain4 flow: read results say what a document's text leaves
# out (dropped.py), and `list_clauses` lists its clauses and rows (register.py).
WHOLE = os.environ.get("TASK_WHOLE") == "1"
# Set beside them in the plain5 flow: the tools of regtools.py.
REGISTER = os.environ.get("TASK_REGISTER") == "1"
# Set by serve.py when `view_tiles` is offered (views.py).
TILES = os.environ.get("TASK_TILES") == "1"
MAX_READ = 10_000_000  # bytes; the evaluator returns no more of one file
MAX_IMAGE = 5 << 20
MAX_EXPANDED = 64 << 20
_image_lock = threading.Lock()
SHELL_OUT_DIR = "/tmp/plekit-out/shell"
SHELL_PREVIEW = 8000
# KiB: one command's captured output, and all kept captures together
SHELL_CAP_KB = 200 * 1024
SHELL_KEEP_KB = 300 * 1024
_run_id = f"{os.getpid()}_{secrets.token_hex(8)}"
_outputs = itertools.count(1)
IMAGE_MAGIC = {
    b"\x89PNG": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"GIF8": "image/gif",
    b"RIFF": "image/webp",
}
# the relay is local: skip any HTTP proxy
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
# write_file and edit_file take turns, so concurrent edits cannot undo each
# other
_files = threading.Lock()


def _load_indirect_servers() -> dict[str, str]:
  """Loads indirect MCP server name -> relay URL mapping from environment."""
  raw = os.environ.get("TASK_INDIRECT_SERVERS", "").strip()
  if not raw:
    return {}
  try:
    data = json.loads(raw)
  except ValueError:
    return {}
  if not isinstance(data, dict):
    return {}
  return {
      str(k): str(v)
      for k, v in data.items()
      if isinstance(k, str) and k and isinstance(v, str) and v
  }


INDIRECT_SERVERS: dict[str, str] = _load_indirect_servers()


def _schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
  """Builds a JSON Schema object definition for an MCP tool.

  Args:
    props: Mapping of property names to JSON Schema definitions.
    required: List of required property names.

  Returns:
    A JSON Schema dictionary of type `object`.
  """
  return {"type": "object", "properties": props, "required": required}


TOOLS = [
    {
        "name": "shell",
        "description": (
            "Run a bash command in the task's Linux container (no internet)"
            " and return its exit code and output. Every call starts in"
            f" {WORKDIR}; a cd does not carry over. Use it to inspect files,"
            " run python3 and other installed tools, and check your"
            " deliverables."
        ),
        "inputSchema": _schema(
            {
                "command": {"type": "string"},
                "timeout_sec": {
                    "type": "integer",
                    "description": "default 600, at most 600 or the remaining task time minus 2s",
                },
            },
            ["command"],
        ),
    },
    {
        "name": "read_file",
        "description": (
            "Read a file from the task container: text comes back with line"
            " numbers, png/jpeg/gif/webp images come back as images. Use offset"
            " and limit to page through long files."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string"},
                "offset": {
                    "type": "integer",
                    "description": "first line to return, from 1",
                },
                "limit": {
                    "type": "integer",
                    "description": "number of lines (default 2000)",
                },
            },
            ["path"],
        ),
    },
    {
        "name": "write_file",
        "description": (
            "Write a text file in the task container, replacing it if it exists"
            " and creating its parent directories."
        ),
        "inputSchema": _schema(
            {"path": {"type": "string"}, "content": {"type": "string"}},
            ["path", "content"],
        ),
    },
    {
        "name": "edit_file",
        "description": (
            "Replace text in a file in the task container. old_text must appear"
            " exactly once, unless replace_all is true."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string"},
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
                "replace_all": {"type": "boolean"},
            },
            ["path", "old_text", "new_text"],
        ),
    },
    {
        "name": "read_document",
        "description": (
            "Read the text of a PDF (page by page), Word, Excel (sheet by"
            " sheet, with row numbers), PowerPoint or email file in the task"
            " container. Works even when the container has no PDF or Office"
            " tools. Returns about 6,000 tokens at most and says how to ask"
            " for the rest."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string"},
                "pages": {
                    "type": "string",
                    "description": (
                        'pages, slides, sheets (number or name), e.g. "3",'
                        ' "2-5", "10-" or "Loads"'
                    ),
                },
                "rows": {
                    "type": "string",
                    "description": 'Excel only, e.g. "200-400"',
                },
                "formulas": {
                    "type": "boolean",
                    "description": "Excel only: show formulas beside values",
                },
            },
            ["path"],
        ),
    },
    {
        "name": "view",
        "description": (
            "See a PDF page or an image from the task container as a picture:"
            " the whole page with a labelled grid, or zoomed into one region so"
            " small text such as dimensions, notes and title blocks is"
            " readable."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string"},
                "page": {"type": "integer", "description": "from 1"},
                "region": {
                    "type": "string",
                    "description": (
                        'a grid cell "C4", a block "C4:E5", fractions from the'
                        ' top-left "0.6,0.7,1,1", or e.g. bottom-right'
                    ),
                },
            },
            ["path"],
        ),
    },
]

APP_TOOLS = [
    {
        "name": "app_tools",
        "description": (
            "List tools offered by an indirect MCP app server (name and"
            " one-line description). Use `filter` for a case-insensitive"
            " substring match, or pass `name` to get one tool's full input"
            " schema."
        ),
        "inputSchema": _schema(
            {
                "server": {"type": "string"},
                "filter": {
                    "type": "string",
                    "description": "case-insensitive substring filter",
                },
                "name": {
                    "type": "string",
                    "description": "exact tool name to return full inputSchema",
                },
            },
            ["server"],
        ),
    },
    {
        "name": "app_call",
        "description": (
            "Call a tool on an indirect MCP app server through the local relay."
        ),
        "inputSchema": _schema(
            {
                "server": {"type": "string"},
                "tool": {"type": "string"},
                "arguments": {
                    "type": "object",
                    "description": "JSON arguments object for the tool",
                },
            },
            ["server", "tool"],
        ),
    },
]


INCLUDE = {
    "type": "string",
    "description": (
        'what to show in place beside the plain text, each as a [[...]] mark: "all", or'
        " any of comments,tracked,footnotes,endnotes,headers,hidden,textboxes,notes,"
        "formulas,embedded,annotations,fields. Without it the last line counts what"
        ' was left out. Give "all" from the start for a document that governs the work'
    ),
}
CLAUSE_TOOL = {
    "name": "list_clauses",
    "description": (
        "List, by code, every clause, heading, list item and labelled table or sheet row of"
        " a source document (.docx, .pdf, .xlsx, .xls, .csv, .md, .txt), each with its id,"
        " place and first words. Use it for a document that governs the work: each"
        " listed id inside the parts that apply needs a requirement row in your record. Use"
        " it too to build a register, schedule or list of requirements from its document."
    ),
    "inputSchema": _schema(
        {
            "path": {"type": "string"},
            "offset": {"type": "integer", "description": "first unit to list, from 1"},
        },
        ["path"],
    ),
}
REGISTER_TOOLS = [
    {
        "name": "register_rows",
        "description": (
            "Write a CSV with one empty register row for each unit that list_clauses finds in a"
            " document, with its source, clause, place and full text, to be filled in by"
            " script. Returns the path of the CSV."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string"},
                "parts": {"type": "string", "description": (
                    "only these parts, by the ids that list_clauses gives, separated by"
                    " commas; all of the document without it")},
            },
            ["path"],
        ),
    },
    {
        "name": "compare_register",
        "description": (
            "Compare a saved register, schedule or list of requirements with the other files:"
            " which document names, clauses, ids and figures with a unit they hold and it does"
            " not, and which stand in it alone. Reports differences of text and changes"
            " nothing."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string", "description": "the register"},
                "files": {"type": "array", "items": {"type": "string"}, "description": (
                    "the files whose facts belong in it; without it, the other files asked for")},
            },
            ["path"],
        ),
    },
]
TILES_TOOL = {
    "name": "view_tiles",
    "description": (
        "See a large PDF page or image from the task container as overlapping close-up"
        " tiles at about its native resolution. Use it when a whole-page view is too"
        " coarse: to read small labels, notes and dimensions, or to count or list items"
        " over a full drawing sheet. Returns at most 9 tiles, each with its row, column"
        " and region, and gives the exact call for the next ones."
    ),
    "inputSchema": _schema(
        {
            "path": {"type": "string"},
            "page": {"type": "integer", "description": "from 1"},
            "region": {"type": "string", "description": (
                "only this part, given as for view; the whole page without it")},
            "grid": {"type": "string", "description": (
                'columns x rows, e.g. "3x2"; chosen from the page\'s size without it')},
            "offset": {"type": "integer", "description": "first tile to show, from 1"},
        },
        ["path"],
    ),
}
MARKER_NOTE = (
    " A result that was shortened ends with a [SHORTENED: ...] line that gives the"
    " exact call for the next part."
)


def paged_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """The tools as the plain3 flow describes them, with arguments for later parts."""
  more = {
      "read_file": {"start_char": {
          "type": "integer",
          "description": "first character to return of line `offset`, from 1, to"
                         " continue inside a very long line",
      }},
      "read_document": {"offset": {
          "type": "integer",
          "description": "first character to return of the first page, slide, sheet"
                         " or part asked for, from 1, to continue inside a long one",
      }},
  }
  out = []
  for tool in tools:
    name, schema = tool["name"], tool["inputSchema"]
    if name in ("shell", "read_file", "read_document", "app_tools", "app_call"):
      about = tool["description"].replace(
          " Returns about 6,000 tokens at most and says how to ask for the rest.", "")
      tool = {**tool, "description": about + MARKER_NOTE, "inputSchema": {
          **schema, "properties": {**schema["properties"], **more.get(name, {})}}}
    out.append(tool)
  return out


def whole_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """The paged tools as the plain4 flow has them."""
  out = []
  for tool in tools:
    if tool["name"] == "read_document":
      schema = tool["inputSchema"]
      tool = {**tool, "inputSchema": {
          **schema, "properties": {**schema["properties"], "include": INCLUDE}}}
    out.append(tool)
  return out + [{**CLAUSE_TOOL, "description": CLAUSE_TOOL["description"] + MARKER_NOTE}]


def available_tools() -> list[dict[str, Any]]:
  """Returns the MCP tools exposed by this bridge server."""
  tools = TOOLS + APP_TOOLS if INDIRECT_SERVERS else TOOLS
  tools = whole_tools(paged_tools(tools)) if WHOLE else paged_tools(tools) if PAGED else tools
  tools = tools + [TILES_TOOL] if TILES else tools
  return tools + REGISTER_TOOLS if REGISTER else tools


def relay(route: str, **fields: Any) -> dict[str, Any]:
  """Posts a JSON request to the local taskbridge relay.

  Args:
    route: Relay endpoint route (`exec`, `read_file`, or `write_file`).
    **fields: JSON payload fields to include in the request body.

  Returns:
    The parsed JSON response dictionary from the relay.
  """
  req = urllib.request.Request(
      f"{RELAY}/{route}",
      data=json.dumps(fields).encode(),
      method="POST",
      headers={"Content-Type": "application/json"},
  )
  with OPENER.open(req, timeout=900) as resp:
    return json.loads(resp.read())


def resolve(path: str) -> str:
  """Resolves `path` against `WORKDIR` and normalizes it.

  Args:
    path: Absolute or workdir-relative container path.

  Returns:
    The normalized absolute POSIX path in the container.
  """
  return posixpath.normpath(
      path if path.startswith("/") else posixpath.join(WORKDIR, path)
  )


def clip(content: str) -> str:
  """Truncates `content` in the middle if it exceeds `MAX_TEXT` characters.

  Args:
    content: Text string to clip.

  Returns:
    The original string if within `MAX_TEXT`, or a middle-truncated string.
  """
  if PAGED:
    return kept_page(content)
  if len(content) <= MAX_TEXT:
    return content
  return (
      content[: MAX_TEXT // 2]
      + f"\n[... {len(content) - MAX_TEXT} characters cut ...]\n"
      + content[-MAX_TEXT // 2 :]
  )


def read_bytes(path: str) -> bytes:
  """Reads the full contents of `path` from the task container via the relay.

  Args:
    path: Absolute path inside the task container.

  Returns:
    Raw file bytes.

  Raises:
    ValueError: If the file cannot be read or exceeds the 10 MB read limit.
  """
  r = relay("read_file", path=path)
  if not r.get("ok"):
    raise ValueError(r.get("error") or f"could not read {path}")
  if r.get("truncated") and PAGED:
    first = taskbridge.next_call(
        "shell", command=f"tail -c +1 {shlex.quote(path)} | head -c 7500")
    raise ValueError(
        f"{path} is {r.get('size')} bytes, over the 10 MB a read returns. Read it"
        f" in parts: {first}, then the same with 7500 added to the first number"
    )
  if r.get("truncated"):
    raise ValueError(
        f"{path} is {r.get('size')} bytes, over the 10 MB a read returns; work"
        " on it with shell"
    )
  return base64.b64decode(r["content_b64"])


def write_bytes(path: str, data: bytes) -> int:
  """Writes `data` to `path` in the task container via the relay.

  Args:
    path: Absolute path inside the task container.
    data: Raw bytes to write.

  Returns:
    The number of bytes written.

  Raises:
    ValueError: If the relay reports a write failure.
  """
  r = relay(
      "write_file",
      path=path,
      content_b64=base64.b64encode(data).decode(),
      append=False,
  )
  if not r.get("ok"):
    raise ValueError(r.get("error") or f"could not write {path}")
  return r.get("size", len(data))


def text(message: str) -> list[dict[str, Any]]:
  """Wraps `message` in an MCP text content block list.

  Args:
    message: Text content to return from a tool call.

  Returns:
    A single-element list containing the MCP text content block.
  """
  return [{"type": "text", "text": message}]


def shell(command: str, timeout_sec: int = 600) -> list[dict[str, Any]]:
  """Runs a bash command in the task container and formats the output for MCP.

  Args:
    command: Bash command string to execute.
    timeout_sec: Maximum execution time in seconds (up to `MAX_TIMEOUT_SEC`).

  Returns:
    An MCP content list with the command's exit code and clipped output.

  Raises:
    ValueError: If the relay rejects the `exec` request.
  """
  tag = f"{_run_id}_{next(_outputs)}"
  path = f"{SHELL_OUT_DIR}/out_{tag}.txt"
  # Redirect before exec can discard the middle. Keep shell syntax (including
  # heredocs and exit) in a subshell. Use a byte window for UTF-8 previews.
  marker = f"PLE_{tag}:"
  preview = (
      f'n=$(wc -c < {path}) || exit 1\n'
      f'printf "{marker}%s\\n" "$n"\n'
      f'head -c {4 * SHELL_PREVIEW} {path}\n'
  )
  script = (
      f"mkdir -p {SHELL_OUT_DIR} || exit 1\n"
      f"(eval {shlex.quote(command)}) > {path} 2>&1\nrc=$?\n"
      + preview
      # a capture past SHELL_CAP_KB keeps only its start
      + f"truncate -s '<{SHELL_CAP_KB}K' {path} 2>/dev/null\n"
      + f'if [ "$n" -le {SHELL_PREVIEW} ]; then rm -f {path}; fi\n'
      # keep the newest captures within SHELL_KEEP_KB (the task's /tmp is small)
      + f'ls -t {SHELL_OUT_DIR} 2>/dev/null | {{ t=0; while read -r f; do'
      f' s=$(du -k "{SHELL_OUT_DIR}/$f" | cut -f1); t=$((t+s));'
      f' [ "$t" -gt {SHELL_KEEP_KB} ] && rm -f "{SHELL_OUT_DIR}/$f"; done; }}\n'
      'exit "$rc"'
  )
  r = relay("exec", command=script, timeout_sec=taskbridge.positive_int(
      timeout_sec, taskbridge.MAX_TIMEOUT_SEC, taskbridge.MAX_TIMEOUT_SEC))
  if not r.get("ok", True):
    raise ValueError(r.get("error"))
  timed = bool(r.get("timed_out"))
  status = f"exit_code={r.get('exit_code')}" + (" (timed out)" if timed else "")
  output = r.get("output") or ""
  if timed and not output.startswith(marker):
    try:
      partial = relay("exec", command=preview, timeout_sec=10)
      if (partial.get("output") or "").startswith(marker):
        output = partial["output"]
    except Exception:
      pass  # retain the original timeout even when the task has expired
  header, _, body = output.partition("\n")
  size = header.removeprefix(marker)
  if PAGED:
    known = header.startswith(marker) and size.isdigit() and len(size) < 20
    page = (shell_page(body, int(size), path) if known else
            shell_page(output, None, path, lost=bool(r.get("truncated"))))
    seen("", shell=command, cut=timed or "\n[SHORTENED: " in page[-1000:], text=page)
    return text(status + "\n" + page)
  if header.startswith(marker) and size.isdigit() and len(size) < 20:
    if int(size) > SHELL_PREVIEW or timed:
      label = "partial capture" if timed else "saved"
      next_line = 1 + body[:SHELL_PREVIEW].count("\n")
      status += (
          f" ({label}: {size} bytes at {path}; use read_file(path='{path}',"
          f" offset={next_line}, limit=100) or grep -n PATTERN {path})"
      )
    return text(status + "\n" + body[:SHELL_PREVIEW])
  if r.get("truncated") or len(output) > SHELL_PREVIEW:
    status += " (middle lost; rerun with output redirected to a file)"
  if timed:
    status += f" (check for partial output at {path})"
  return text(status + "\n" + output[:SHELL_PREVIEW])


def shell_page(body: str, size: int | None, path: str, lost: bool = False) -> str:
  """A command's output, or its start and the call for the rest (plain3).

  Args:
    body: The start of the output, at least `SHELL_PREVIEW` characters of it.
    size: Bytes of the whole output, saved at `path`; None when it was not saved.
    path: The saved output.
    lost: Whether the evaluator already dropped a part of `body`.
  """
  if size is None:
    if not lost and len(body) <= SHELL_PREVIEW:
      return body
    return body[: taskbridge.head_end(body, SHELL_PREVIEW)] + taskbridge.shortened(
        "only the start of the output, and the rest was not kept",
        "run the command again with its output sent to a file, then read that"
        " file with read_file")
  if size <= 4 * SHELL_PREVIEW and len(body) <= SHELL_PREVIEW:
    return body
  shown = body[: taskbridge.head_end(body, SHELL_PREVIEW)]
  if size > MAX_READ:
    call = taskbridge.next_call(
        "shell", command=f"tail -c +{len(shown.encode()) + 1} {path} | head -c 7500")
  else:
    call = taskbridge.rest_of(shown, path)
  what = (f"the first {len(shown):,} characters (lines"
          f" 1-{len(shown.splitlines()):,}) of {size:,} bytes of output, saved at {path}")
  if size > SHELL_CAP_KB * 1024:
    what += f", which keeps only the first {SHELL_CAP_KB // 1024} MB"
  return shown + taskbridge.shortened(what, call)


def image_problem(data: bytes, mime: str) -> str | None:
  """Checks that an image is well formed before it goes to the model.

  Hand-written encoders (an agent writing PNG chunks itself) easily produce
  files a viewer might tolerate but the model service rejects, and the
  rejection ends the whole conversation.

  Returns:
    A short description of the first problem found, or None if it looks valid.
  """
  if mime == "image/png":
    pos, idat, seen = 8, [], []
    while pos + 12 <= len(data):
      size = struct.unpack(">I", data[pos : pos + 4])[0]
      kind = data[pos + 4 : pos + 8]
      body = data[pos + 8 : pos + 8 + size]
      crc = data[pos + 8 + size : pos + 12 + size]
      if len(body) < size or len(crc) < 4:
        return f"chunk {kind!r} runs past the end of the file"
      if zlib.crc32(kind + body) & 0xFFFFFFFF != struct.unpack(">I", crc)[0]:
        return f"chunk {kind!r} has a bad CRC"
      seen.append(kind)
      if kind == b"IDAT":
        idat.append(body)
      pos += 12 + size
      if kind == b"IEND":
        break
    if not seen or seen[0] != b"IHDR":
      return "no IHDR chunk first"
    if seen[-1] != b"IEND":
      return "no IEND chunk"
    if len(data) < 33 or data[8:12] != struct.pack(">I", 13):
      return "invalid IHDR"
    width, height, depth, color = struct.unpack(">IIBB", data[16:26])
    if not width or not height:
      return "zero width or height"
    try:
      channels = {0: 1, 2: 3, 3: 4, 4: 2, 6: 4}.get(color)
      if channels is None or depth not in (1, 2, 4, 8, 16):
        return "invalid color type or bit depth"
      too_large = "over 64 MiB expanded; crop or downscale in the task container first"
      if height * (1 + width * channels * (2 if depth == 16 else 1)) > MAX_EXPANDED:
        return too_large
      decoder = zlib.decompressobj()
      left = MAX_EXPANDED
      for chunk in idat:
        while chunk:
          left -= len(decoder.decompress(chunk, min(left + 1, 1 << 20)))
          if left < 0:
            return too_large
          chunk = decoder.unconsumed_tail
      if not decoder.eof:
        return "image data does not decompress completely"
    except zlib.error as exc:
      return f"image data does not decompress ({exc})"
    return None
  if mime == "image/jpeg":
    if not data.rstrip(b"\x00").endswith(b"\xff\xd9"):
      return "no end-of-image marker"
    return None
  if mime == "image/gif":
    if not data.rstrip(b"\x00").endswith(b";"):
      return "no GIF trailer"
    return None
  if mime == "image/webp":
    if struct.unpack("<I", data[4:8])[0] + 8 > len(data):
      return "RIFF size is larger than the file"
  return None


def read_file(
    path: str, offset: int = 1, limit: int = 2000
) -> list[dict[str, Any]]:
  """Reads a text or image file from the task container.

  Args:
    path: Path to the file inside the task container.
    offset: 1-based starting line number for text files.
    limit: Maximum number of lines to return for text files.

  Returns:
    An MCP content list containing numbered text lines or base64 image data.
  """
  path = resolve(path)
  data = read_bytes(path)
  other = not_text(path, data)
  if other:
    return other
  lines = data.decode("utf-8", "replace").splitlines()
  start = taskbridge.positive_int(offset, 1)
  if not lines:
    return text(f"{path} is empty")
  if start > len(lines):
    return text(
        f"{path} has {len(lines)} line{'' if len(lines) == 1 else 's'}; offset"
        f" {start} is past the end"
    )
  shown = lines[start - 1 : start - 1 + taskbridge.positive_int(limit, 2000)]
  formatted = [f"{n:6d}\t{line}" for n, line in enumerate(shown, start)]
  body = "\n".join(formatted)
  if len(body) <= MAX_TEXT:
    more = (
        f"\n[lines {start}-{start + len(shown) - 1} of {len(lines)}]"
        if len(shown) < len(lines)
        else ""
    )
    return text(body + more)
  kept: list[str] = []
  used = 0
  for fline in formatted:
    add = len(fline) + (1 if kept else 0)
    if used + add > MAX_TEXT:
      break
    kept.append(fline)
    used += add
  if kept:
    end = start + len(kept) - 1
    note = (
        f"\n[truncated: showing lines {start}-{end} of {len(lines)};"
        f" call read_file with offset={end + 1} to continue]"
    )
    return text("\n".join(kept) + note)
  cont = (
      f"; call read_file with offset={start + 1} to continue"
      if start < len(lines)
      else ""
  )
  note = (
      f"\n[truncated: line {start} exceeds {MAX_TEXT} chars"
      f" (showing first {MAX_TEXT} chars of line {start} of {len(lines)})"
      f"{cont}]"
  )
  return text(formatted[0][:MAX_TEXT] + note)


def not_text(path: str, data: bytes) -> list[dict[str, Any]] | None:
  """What read_file returns for an image or a binary file; None for a text file."""
  mime = next(
      (m for magic, m in IMAGE_MAGIC.items() if data.startswith(magic)), None
  )
  if mime and (mime != "image/webp" or data[8:12] == b"WEBP"):
    if len(data) > MAX_IMAGE:
      return text(
          f"{path} is a {len(data)}-byte image, too large to view; downscale it"
          " first"
      )
    with _image_lock:
      problem = image_problem(data, mime)
      if problem and "64 MiB" in problem:
        return text(f"{path}: {problem}.")
      if problem:
        # a malformed image makes the model service reject the whole
        # conversation, so it is never sent
        return text(
            f"{path} is not a valid {mime} image ({problem}); it was not shown."
            " Re-save it with PIL or matplotlib (or another standard tool) and"
            " read it again, or check its content in code."
        )
      return [
          {
              "type": "image",
              "data": base64.b64encode(data).decode(),
              "mimeType": mime,
          },
          {"type": "text", "text": f"{path} ({mime}, {len(data)} bytes)"},
      ]
  if b"\x00" in data[:8192]:
    return text(
        f"{path} is a binary file of {len(data)} bytes; inspect or convert it"
        " with shell commands"
    )
  return None


def seen(path: str, **fields: Any) -> None:
  """Tells the harness which part of a file was shown; never fails a read."""
  try:
    relay("tools/seen", path=path, **fields)
  except Exception:  # pylint: disable=broad-exception-caught
    pass


# read_file hands these to the document reader in the plain4 flow
DOCUMENTS = frozenset(
    ".pdf .docx .docm .dotx .xlsx .xlsm .xltx .xls .pptx .pptm .eml".split())
PLAIN_TEXT = "\n[nothing is left out of this view: a plain text file]"


def read_file_paged(
    path: str, offset: int = 1, limit: int = 2000, start_char: int = 1
) -> list[dict[str, Any]]:
  """read_file in the plain3 flow: pages below the evaluator's own cut.

  Args:
    path: Path to the file inside the task container.
    offset: 1-based starting line number for text files.
    limit: Maximum number of lines to return for text files.
    start_char: 1-based first character to return of line `offset`.
  """
  path = resolve(path)
  if WHOLE and posixpath.splitext(path.lower())[1] in DOCUMENTS:
    return read_document_paged(path)
  data = read_bytes(path)
  other = not_text(path, data)
  if other:
    if other[0]["type"] == "image":
      seen(path, image=True)
    elif b"\x00" in data[:8192]:
      seen(path, unreadable="a binary file")
    return other
  lines = data.decode("utf-8", "replace").splitlines()
  total = len(lines)
  start = taskbridge.positive_int(offset, 1)
  char = taskbridge.positive_int(start_char, 1)
  if not lines:
    seen(path, start=1, end=0, total=0)
    return text(f"{path} is empty")
  if start <= total and char > max(1, len(lines[start - 1])):
    start, char = start + 1, 1  # that line was already shown to its end
  if start > total:
    return text(f"{path} has {total} line{'' if total == 1 else 's'}; offset"
                f" {start} is past the end")
  room = min(MAX_TEXT, taskbridge.PAGE_TEXT) - 400 - len(path)
  last = min(total, start - 1 + taskbridge.positive_int(limit, 2000))
  out, used, end, cut = [], 0, start - 1, 0
  for n in range(start, last + 1):
    skip = char - 1 if n == start else 0
    line = f"{n:6d}\t{lines[n - 1][skip:]}"
    if used + len(line) + 1 > room:
      if used < room // 2:  # a very long line: show its beginning
        line = line[: room - used]
        cut = skip + len(line) - len(f"{n:6d}\t")
        out.append(line)
      break
    out.append(line)
    used += len(line) + 1
    end = n
  body = "\n".join(out)
  if end >= start:
    seen(path, start=start, end=end, total=total, text=body)
  if end == total:
    return text(body + (f"\n[lines {start}-{total} of {total}: the end of the file]"
                        if start > 1 or char > 1 else "") + (PLAIN_TEXT if WHOLE else ""))
  size = sum(map(len, lines))
  what = [f"lines {start}-{end} of {total}"] if end >= start else []
  if cut:
    first = char if end < start else 1
    what.append(f"characters {first:,}-{cut:,} of {len(lines[end]):,} of line"
                f" {end + 1} (of {total})")
    call = dict(offset=end + 1, start_char=cut + 1)
  else:
    call = dict(offset=end + 1)
  return text(body + taskbridge.shortened(
      " and ".join(what) + f"; the file has {size:,} characters",
      taskbridge.next_call("read_file", path=path, **call)))


def write_file(path: str, content: str) -> list[dict[str, Any]]:
  """Writes a UTF-8 text file to `path` in the task container.

  Args:
    path: Destination file path inside the task container.
    content: Text content to write.

  Returns:
    An MCP content list confirming the number of bytes written.
  """
  path = resolve(path)
  with _files:
    return text(f"wrote {write_bytes(path, content.encode())} bytes to {path}")


def edit_file(
    path: str, old_text: str, new_text: str, replace_all: bool = False
) -> list[dict[str, Any]]:
  """Replaces `old_text` with `new_text` in a file inside the task container.

  Args:
    path: Target file path inside the task container.
    old_text: Existing substring to search for.
    new_text: Replacement string.
    replace_all: Whether to replace all occurrences instead of requiring one.

  Returns:
    An MCP content list reporting the number of replacements made.

  Raises:
    ValueError: If `old_text` is not found, or appears multiple times when
      `replace_all` is `False`.
  """
  path = resolve(path)
  with _files:
    current = read_bytes(path).decode("utf-8")
    count = current.count(old_text) if old_text else 0
    if count == 0:
      raise ValueError(f"old_text was not found in {path}")
    if count > 1 and not replace_all:
      raise ValueError(
          f"old_text appears {count} times in {path}; give more context or set"
          " replace_all"
      )
    write_bytes(
        path,
        current.replace(old_text, new_text, -1 if replace_all else 1).encode(),
    )
  return text(f"replaced {count if replace_all else 1} occurrence(s) in {path}")


def read_document(
    path: str,
    pages: str | None = None,
    rows: str | None = None,
    formulas: bool = False,
) -> list[dict[str, Any]]:
  """Returns a document's text, extracted by the harness (documents.py)."""
  r = relay("tools/read", path=path, pages=pages, rows=rows, formulas=formulas)
  if not r.get("ok"):
    raise ValueError(r.get("error") or f"could not read {path}")
  return text(r.get("text") or "")


def read_document_paged(
    path: str, pages: str | None = None, rows: str | None = None,
    formulas: bool = False, offset: int = 1, include: str | None = None
) -> list[dict[str, Any]]:
  """read_document in the plain3 and plain4 flows (documents.render_paged)."""
  r = relay("tools/read", path=path, pages=pages, rows=rows, formulas=formulas,
            offset=offset, **({"include": include} if include else {}))
  if not r.get("ok"):
    raise ValueError(r.get("error") or f"could not read {path}")
  return text(r.get("text") or "")


def list_clauses(path: str, offset: int = 1) -> list[dict[str, Any]]:
  """Returns the clauses and labelled rows of a document (register.py)."""
  r = relay("tools/clauses", path=path, offset=offset)
  if not r.get("ok"):
    raise ValueError(r.get("error") or f"could not list {path}")
  return text(r.get("text") or "")


def register_rows(path: str, parts: str = "") -> list[dict[str, Any]]:
  """Writes empty register rows for a document (regtools.py)."""
  r = relay("tools/register_rows", path=resolve(path), parts=parts)
  if not r.get("ok"):
    raise ValueError(r.get("error") or f"could not list {path}")
  return text(r.get("text") or "")


def compare_register(path: str, files: list[str] | str | None = None) -> list[dict[str, Any]]:
  """Compares a register with the other files (regtools.py)."""
  files = [files] if isinstance(files, str) else files or []
  r = relay("tools/compare_register", path=resolve(path), files=[resolve(f) for f in files])
  if not r.get("ok"):
    raise ValueError(r.get("error") or f"could not compare {path}")
  return text(r.get("text") or "")


def view(
    path: str, page: int = 1, region: str | None = None
) -> list[dict[str, Any]]:
  """Returns a PDF page or an image as a picture (views.py)."""
  r = relay("tools/view", path=path, page=page, region=region,
            **({"tiles": True} if TILES else {}))
  if not r.get("ok"):
    raise ValueError(r.get("error") or f"could not show {path}")
  image = {"type": "image", "data": r["image_b64"], "mimeType": r["mime"]}
  return text(r.get("text") or "") + [image]


def view_tiles(
    path: str, page: int = 1, region: str | None = None, grid: str | None = None,
    offset: int = 1
) -> list[dict[str, Any]]:
  """Returns a PDF page or an image as overlapping close-ups (views.py)."""
  r = relay("tools/view_tiles", path=path, page=page, region=region, grid=grid,
            offset=offset)
  if not r.get("ok"):
    raise ValueError(r.get("error") or f"could not show {path}")
  out = text(r.get("text") or "")
  for tile in r["tiles"]:
    out += text(tile["text"]) + [
        {"type": "image", "data": tile["image_b64"], "mimeType": tile["mime"]}]
  return out + (text(r["more"]) if r.get("more") else [])


HANDLERS = {
    "shell": shell,
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "read_document": read_document,
    "view": view,
    "view_tiles": view_tiles,
}


PAGED_HANDLERS = {
    "read_file": read_file_paged,
    "read_document": read_document_paged,
    **({"list_clauses": list_clauses} if WHOLE else {}),
    **({"register_rows": register_rows, "compare_register": compare_register}
       if REGISTER else {}),
}


class _RelayMCPClient:
  """Synchronous Streamable-HTTP MCP client talking to an indirect server via Relay."""

  def __init__(self, url: str):
    self.url = url
    self.headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **({taskbridge.RAW_HEADER: "1"} if PAGED else {}),
    }
    self._ids = itertools.count(1)
    self._lock = threading.Lock()
    self._headers_lock = threading.Lock()
    self._initialized = False
    self._tools: list[dict[str, Any]] | None = None

  def _post(
      self,
      method: str,
      params: dict[str, Any] | None = None,
      notify: bool = False,
  ) -> dict[str, Any] | None:
    message: dict[str, Any] = {
        "jsonrpc": "2.0",
        "method": method,
        **({"params": params} if params is not None else {}),
    }
    if not notify:
      message["id"] = next(self._ids)
    with self._headers_lock:
      headers = dict(self.headers)
    req = urllib.request.Request(
        self.url,
        data=json.dumps(message).encode("utf-8"),
        method="POST",
        headers=headers,
    )
    try:
      with OPENER.open(req, timeout=taskbridge.MAX_TIMEOUT_SEC + 60) as resp:
        for key, value in resp.headers.items():
          if key.lower() == "mcp-session-id":
            with self._headers_lock:
              self.headers["Mcp-Session-Id"] = value
        if notify:
          return None
        body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
      err_body = exc.read().decode("utf-8", "replace")[:300]
      raise ValueError(f"{method}: HTTP {exc.code}: {err_body!r}") from None
    for answer in taskbridge.MCPClient.messages(body):
      if answer.get("id") == message["id"]:
        if "error" in answer:
          raise ValueError(f"{method}: {answer['error']}")
        return (
            answer["result"] if isinstance(answer.get("result"), dict) else {}
        )
    raise ValueError(f"{method}: no answer in {body[:300]!r}")

  def _ensure_initialized(self) -> None:
    with self._lock:
      self._ensure_initialized_locked()

  def list_tools(self, max_pages: int = 100) -> list[dict[str, Any]]:
    with self._lock:
      if self._tools is not None:
        return self._tools
      self._ensure_initialized_locked()
      tools: list[dict[str, Any]] = []
      cursor = None
      for _ in range(max_pages):
        page = (
            self._post("tools/list", {"cursor": cursor} if cursor else {}) or {}
        )
        found = page.get("tools") if isinstance(page.get("tools"), list) else []
        tools += [
            {
                **t,
                "description": str(t.get("description") or ""),
                "inputSchema": (
                    t["inputSchema"]
                    if isinstance(t.get("inputSchema"), dict)
                    else {}
                ),
            }
            for t in found
            if isinstance(t, dict)
            and isinstance(t.get("name"), str)
            and t["name"]
        ]
        cursor = page.get("nextCursor")
        if not cursor:
          break
      self._tools = tools
      return tools

  def _ensure_initialized_locked(self) -> None:
    if self._initialized:
      return
    result = self._post(
        "initialize",
        {
            "protocolVersion": taskbridge.MCPClient.VERSION,
            "capabilities": {},
            "clientInfo": {"name": "task-mcp", "version": "1.0"},
        },
    )
    version = (result or {}).get("protocolVersion")
    self.headers["MCP-Protocol-Version"] = (
        version
        if isinstance(version, str) and version
        else taskbridge.MCPClient.VERSION
    )
    self._post("notifications/initialized", notify=True)
    self._initialized = True

  def call_tool(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    self._ensure_initialized()
    return (
        self._post("tools/call", {"name": tool, "arguments": arguments}) or {}
    )


_mcp_clients: dict[tuple[str, str], _RelayMCPClient] = {}
_mcp_clients_lock = threading.Lock()


def _get_mcp_client(server: str) -> _RelayMCPClient:
  url = INDIRECT_SERVERS.get(server)
  if not url:
    available = ", ".join(sorted(INDIRECT_SERVERS)) or "none"
    raise ValueError(
        f"unknown indirect MCP server {server!r} (available: {available})"
    )
  key = (server, url)
  with _mcp_clients_lock:
    client = _mcp_clients.get(key)
    if client is None:
      client = _RelayMCPClient(url)
      _mcp_clients[key] = client
    return client


def keep_text(whole: str) -> str | None:
  """Saves a long result in the container; returns its path, or None."""
  path = f"{taskbridge.APP_OUT_DIR}/out_{_run_id}_{next(_outputs)}.txt"
  try:
    write_bytes(path, whole.encode("utf-8", "replace"))
  except Exception:  # pylint: disable=broad-exception-caught
    return None
  return path


def kept_page(whole: str) -> str:
  """A long text's first page, with the call for the rest (plain3)."""
  if len(whole) <= taskbridge.PAGE_TEXT:
    return whole
  return taskbridge.first_page(whole, keep_text(whole))


def app_tools(
    server: str, filter: str = "", name: str = ""
) -> list[dict[str, Any]]:
  """Lists tools on an indirect MCP server, or returns one tool's schema."""
  tools = _get_mcp_client(server).list_tools()
  if name:
    match = next((t for t in tools if t["name"] == name), None)
    if match is None:
      raise ValueError(f"tool {name!r} not found on server {server!r}")
    return text(
        clip(
            json.dumps(
                {
                    "name": match["name"],
                    "description": match["description"],
                    "inputSchema": match["inputSchema"],
                },
                indent=2,
            )
        )
    )
  needle = (filter or "").strip().lower()
  matches = [
      t
      for t in tools
      if not needle
      or needle in t["name"].lower()
      or needle in t["description"].lower()
  ]
  header = f"Server `{server}`: {len(matches)} of {len(tools)} tool(s)"
  if needle:
    header += f" matching {filter!r}"
  lines = [header]
  for t in matches:
    desc = t["description"].splitlines()[0] if t["description"] else ""
    one_line = " ".join(desc.split())
    lines.append(f"- {t['name']}: {one_line}" if one_line else f"- {t['name']}")
  return text(clip("\n".join(lines)))


def safe_image(block: Any) -> Any:
  """Replaces an image block the model service could reject with a notice.

  A malformed or oversized image from a task's MCP server would otherwise make
  the service reject the whole conversation, as for files in `read_file`.
  """
  if not isinstance(block, dict) or block.get("type") != "image":
    return block
  mime = str(block.get("mimeType") or "")
  try:
    data = base64.b64decode(str(block.get("data") or ""), validate=True)
  except ValueError:
    data = b""
  kind = next((m for magic, m in IMAGE_MAGIC.items() if data.startswith(magic)),
              None)
  if not data or not kind or (kind == "image/webp" and data[8:12] != b"WEBP"):
    problem = "not a PNG, JPEG, GIF or WebP image"
  elif len(data) > MAX_IMAGE:
    problem = f"{len(data)} bytes, too large to view"
  else:
    with _image_lock:
      problem = image_problem(data, kind)
    if not problem:
      return {**block, "mimeType": kind} if mime != kind else block
  return {"type": "text",
          "text": f"[an image from the tool was not shown: {problem}]"}


structured_text = taskbridge.structured_text


def app_call(
    server: str, tool: str, arguments: dict[str, Any] | None = None
) -> dict[str, Any]:
  """Calls a tool on an indirect MCP server via the local relay."""
  if arguments is None:
    arguments = {}
  if not isinstance(arguments, dict):
    raise ValueError("arguments must be a JSON object")
  res = _get_mcp_client(server).call_tool(tool, arguments)
  if PAGED:
    if not isinstance(res.get("content"), list):
      return {"content": text(kept_page(json.dumps(res))),
              "isError": bool(res.get("isError", False))}
    res, _ = taskbridge.page_mcp_result(res, keep_text, structured=True)
    return {"content": [safe_image(b) for b in res["content"]],
            "isError": bool(res.get("isError", False))}
  clipped, _ = taskbridge.truncate_mcp_result(res or {}, MAX_TEXT)
  content = clipped.get("content")
  if not isinstance(content, list):
    content = text(clip(json.dumps(clipped)))
  else:
    extra = structured_text(res)
    if extra:
      content = content + text(clip(extra))
  content = [safe_image(block) for block in content]
  return {"content": content, "isError": bool(clipped.get("isError", False))}


APP_HANDLERS = {
    "app_tools": app_tools,
    "app_call": app_call,
}
_out = threading.Lock()


def send(message: dict[str, Any]) -> None:
  """Writes a JSON-RPC message line to stdout under a lock.

  Args:
    message: JSON-RPC response dictionary.
  """
  with _out:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def call(rid: Any, params: dict[str, Any]) -> None:
  """Executes a `tools/call` request and sends the JSON-RPC response.

  Args:
    rid: JSON-RPC request ID.
    params: Request `params` dictionary containing `name` and `arguments`.
  """
  name, args = params.get("name"), params.get("arguments") or {}
  try:
    handler = (PAGED and PAGED_HANDLERS.get(name)) or HANDLERS.get(name)
    if handler is None and INDIRECT_SERVERS:
      handler = APP_HANDLERS.get(name)
    if handler is None:
      raise ValueError(f"unknown tool {name}")
    res = handler(**args)
    if isinstance(res, dict) and "content" in res:
      result = {
          "content": res["content"],
          "isError": bool(res.get("isError", False)),
      }
    else:
      result = {"content": res, "isError": False}
  except Exception as exc:  # pylint: disable=broad-exception-caught
    message = (
        str(exc)
        if isinstance(exc, ValueError)
        else f"{type(exc).__name__}: {exc}"
    )
    result = {"content": text(f"error: {message}"), "isError": True}
  send({"jsonrpc": "2.0", "id": rid, "result": result})


def error(rid: Any, code: int, message: str) -> None:
  """Sends a JSON-RPC error response to stdout.

  Args:
    rid: JSON-RPC request ID (or `None` if unknown).
    code: JSON-RPC numeric error code.
    message: Human-readable error message.
  """
  send(
      {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}
  )


def handle(pool: futures.ThreadPoolExecutor, req: Any) -> None:
  """Dispatches a single JSON-RPC message read from stdin.

  Executes `tools/call` in `pool` so long-running commands do not block
  subsequent requests. Ignores notifications and returns an Invalid Request
  error for non-dict messages.

  Args:
    pool: Thread pool executor for running tool calls concurrently.
    req: Parsed JSON-RPC request message.
  """
  if not isinstance(req, dict):
    error(None, -32600, "invalid request: not a JSON object")
    return
  rid, method = req.get("id"), req.get("method")
  if rid is None:
    return
  params = req.get("params") if isinstance(req.get("params"), dict) else {}
  if method == "initialize":
    version = params.get("protocolVersion", "2025-06-18")
    send({
        "jsonrpc": "2.0",
        "id": rid,
        "result": {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "task", "version": "1"},
        },
    })
  elif method == "tools/list":
    send({"jsonrpc": "2.0", "id": rid, "result": {"tools": available_tools()}})
  elif method == "tools/call":
    pool.submit(call, rid, params)
  elif method == "ping":
    send({"jsonrpc": "2.0", "id": rid, "result": {}})
  else:
    error(rid, -32601, f"unknown method {method}")


def main() -> None:
  """Reads JSON-RPC lines from stdin and dispatches them until EOF."""
  pool = futures.ThreadPoolExecutor(4)
  for line in sys.stdin:
    if not line.strip():
      continue
    try:
      msg = json.loads(line)
    except ValueError:
      error(None, -32700, "parse error: not JSON")
      continue
    for req in msg if isinstance(msg, list) and msg else [msg]:
      handle(pool, req)


if __name__ == "__main__":
  main()
