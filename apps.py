"""What the task's office apps hold, found with their own read-only tools (plain3).

Before the first turn the harness lists every app's records, so far as the tools
allow, and counts the comments, attachments and revisions on each. While the
agent works, the same counts are added to every record it reads.

No product is known here. A tool is used only when its name says that it lists or
reads something and nothing in its name or annotations says that it changes
anything, and only when its required arguments can be filled from the records.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import taskbridge

SURVEY_SEC = 120
CALL_SEC = 20
NOTE_SEC = 30
MAX_CALLS = 200
MAX_PAGES = 5
MAX_FOLDERS = 40
MAX_TEXT = 9000
PAGE_SIZE = 100

_LIST = {"list", "ls", "browse", "index", "enumerate"}
_SEARCH = {"search", "find"}
_READ = {"get", "read", "show", "view", "fetch", "open", "retrieve"}
_CHANGE = set(
    "add append apply approve archive assign attach book cancel clear close commit convert copy"
    " create delete disable download drop duplicate edit enable exec execute export flush forward"
    " generate grant import insert invite join leave lock mark merge modify move new patch post"
    " publish purge push put rebuild reject remove rename render replace reply reset resolve"
    " restore revoke run save schedule send set share start stop submit sync transfer trash"
    " unassign unlock update upload upsert write".split())
_KINDS = {"comment": "comments", "attachment": "attachments", "revision": "revisions",
          "history": "history entries", "version": "versions", "reply": "replies"}
_ACTION = ("action", "operation", "command", "method")
_ID = ("id", "uuid", "key", "uid")
_TITLE = ("title", "subject", "name", "summary", "filename", "file_name", "display_name",
          "path", "text", "content")
_MORE = ("path", "status", "state", "type", "from", "sender", "date", "start", "updated_at",
         "updatedAt", "modified", "last_modified")
_FOLDER = ("path", "folder", "directory", "folder_path", "dir")


def words(name: str) -> list[str]:
  """`listWorkPackages` or `list_work_packages` as lower-case words."""
  name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
  return [w for w in re.split(r"[^A-Za-z0-9]+", name.lower()) if w]


def singular(word: str) -> str:
  if word.endswith("ies") and len(word) > 4:
    return word[:-3] + "y"
  if re.search(r"(?:s|x|ch|sh)es$", word):
    return word[:-2]
  return word[:-1] if word.endswith("s") and not word.endswith("ss") else word


def safe(tool: dict[str, Any]) -> bool:
  """Whether nothing says that a tool changes something."""
  hints = tool.get("annotations")
  hints = hints if isinstance(hints, dict) else {}
  if hints.get("readOnlyHint") is False or hints.get("destructiveHint") is True:
    return False
  return not set(words(tool["name"])) & _CHANGE


def reads_only(params: dict[str, Any]) -> bool:
  """Whether a `tools/call` request names nothing that changes an app."""
  said, args = words(str(params.get("name") or "")), params.get("arguments")
  if isinstance(args, dict):
    for level in (args, *(v for v in args.values() if isinstance(v, dict))):
      said += [w for k in _ACTION for w in words(str(level.get(k) or ""))]
  return not set(said) & _CHANGE


class Shape:
  """A tool's arguments, also when they are wrapped in one `request` object."""

  def __init__(self, tool: dict[str, Any]):
    self.root = tool.get("inputSchema") or {}
    self.wrap = ""
    props, required = self._object(self.root)
    if len(props) == 1:
      name, inner = next(iter(props.items()))
      inside, needed = self._object(inner)
      if inside:
        self.wrap, props, required = name, inside, needed
    self.props = props
    self.required = [r for r in required if "default" not in props.get(r, {})]

  def _resolve(self, schema: Any) -> dict[str, Any]:
    for _ in range(5):
      if not isinstance(schema, dict):
        return {}
      ref = schema.get("$ref")
      if isinstance(ref, str) and ref.startswith("#/"):
        target: Any = self.root
        for part in ref[2:].split("/"):
          target = target.get(part) if isinstance(target, dict) else None
        schema = target
        continue
      options = [o for o in schema.get("anyOf") or [] if isinstance(o, dict)
                 and o.get("type") != "null"]
      if not options:
        return schema
      schema = {**{k: v for k, v in schema.items() if k != "anyOf"}, **options[0]}
    return schema if isinstance(schema, dict) else {}

  def _object(self, schema: Any) -> tuple[dict[str, dict[str, Any]], list[str]]:
    schema = self._resolve(schema)
    props = schema.get("properties")
    if not isinstance(props, dict):
      return {}, []
    needed = schema.get("required")
    return {str(k): self._resolve(v) for k, v in props.items()}, [
        r for r in needed if isinstance(r, str)] if isinstance(needed, list) else []

  def fill(self, values: dict[str, Any]) -> dict[str, Any]:
    return {self.wrap: values} if self.wrap else values


def data_of(result: dict[str, Any]) -> Any:
  """A result as data: its structured content, its JSON text, or its text."""
  data = result.get("structuredContent")
  if data:
    return data
  text = "\n".join(str(b.get("text") or "") for b in result.get("content") or []
                   if isinstance(b, dict) and b.get("type") == "text")
  try:
    return json.loads(text)
  except ValueError:
    return text


def records(data: Any, depth: int = 0) -> list[dict[str, Any]]:
  """The longest list of records in a result."""
  if isinstance(data, list):
    rows = [x for x in data if isinstance(x, dict)]
    if rows:
      return rows
    return [{"name": x} for x in data if isinstance(x, str) and x.strip()]
  if isinstance(data, dict) and depth < 5:
    return max((records(v, depth + 1) for k, v in data.items()
                if not str(k).lower().startswith("error")), key=len, default=[])
  return []


def attached(record: Any, depth: int = 0) -> dict[str, int]:
  """How many comments, attachments ... a record's own fields show."""
  found: dict[str, int] = {}
  if not isinstance(record, dict) or depth > 2:
    return found
  for key, value in record.items():
    parts = [singular(w) for w in words(str(key))]
    kind = next((k for k in _KINDS if k in parts), "")
    if kind and not set(parts) - {kind, "count", "total", "number", "num", "list", "n"}:
      if isinstance(value, dict):
        value = next((value[k] for k in ("total", "count", "items", "elements")
                      if isinstance(value.get(k), (int, list))), None)
      size = len(value) if isinstance(value, list) else value
      if isinstance(size, int) and not isinstance(size, bool) and size >= 0 and (
          isinstance(value, list) or len(parts) > 1 or str(key).endswith("s")):
        found[_KINDS[kind]] = max(size, found.get(_KINDS[kind], 0))
    elif isinstance(value, dict):
      for name, size in attached(value, depth + 1).items():
        found.setdefault(name, size)
  return found


def fields(data: Any, depth: int = 0) -> dict[str, Any]:
  """The plain values of a record, the outermost ones first."""
  out: dict[str, Any] = {}
  if isinstance(data, dict):
    out = {k: v for k, v in data.items() if isinstance(v, (str, int)) and v != ""}
    if depth < 3:
      for value in data.values():
        for k, v in fields(value, depth + 1).items():
          out.setdefault(k, v)
  return out


def told(counts: dict[str, int]) -> str:
  return ", ".join(f"{n} {kind}" for kind, n in counts.items())


class Tool:
  """One read-only tool: its noun, its arguments and how it is called."""

  def __init__(self, tool: dict[str, Any], action: str = ""):
    self.name, self.shape = tool["name"], Shape(tool)
    self.about = str(tool.get("description") or "")
    self.verbs = set(words(action or tool["name"]))
    self.fixed = {}
    if action:
      self.fixed = {self.action_field(self.shape): action}
    skip = _LIST | _SEARCH | _READ | {"all", "by", "for", "mcp", "of"}
    self.nouns = [singular(w) for w in words(tool["name"]) if w not in skip]
    self.kind = next((k for k in _KINDS if k in self.nouns), "")
    self.required = [r for r in self.shape.required if r not in self.fixed]

  @staticmethod
  def action_field(shape: Shape) -> str:
    return next((a for a in _ACTION if isinstance(shape.props.get(a, {}).get("enum"), list)),
                "")

  @property
  def noun(self) -> str:
    return " ".join(self.nouns)

  def about_noun(self, noun: str) -> bool:
    """Whether the tool speaks of records of this kind."""
    text = " ".join([*map(singular, words(self.name)), *(
        singular(w) for r in self.required for w in words(r)), *(
            singular(w) for r in self.required
            for w in words(str(self.shape.props.get(r, {}).get("description") or ""))),
        *(singular(w) for w in words(self.about))])
    return bool(noun) and f" {noun} " in f" {text} "

  def value(self, record: dict[str, Any], noun: str) -> Any:
    """The one required argument, taken from a record; None when it is not there."""
    name = self.required[0]
    if name in record:
      return record[name]
    parts = words(name)
    if parts[-1] in _ID and (len(parts) == 1 or " ".join(parts[:-1]) in noun):
      return next((record[k] for k in (parts[-1], *_ID) if k in record), None)
    return None


def read_tools(tools: list[dict[str, Any]]) -> list[Tool]:
  """The read-only tools; one with an action argument gives one for each action."""
  out = []
  for tool in tools:
    if not safe(tool):
      continue
    shape = Shape(tool)
    field = Tool.action_field(shape)
    if field:
      out += [Tool(tool, a) for a in shape.props[field]["enum"] if isinstance(a, str)
              and set(words(a)) & (_LIST | _READ) and not set(words(a)) & _CHANGE]
    elif set(words(tool["name"])) & (_LIST | _SEARCH | _READ):
      out.append(Tool(tool))
  return out


class Server:
  """One app: its client and its tools by what they are for."""

  def __init__(self, session: Any, name: str, url: str):
    self.name = name
    self.client = taskbridge.MCPClient(
        session, url, client="harness", timeout_sec=CALL_SEC, max_text=5_000_000)
    self.count = 0
    self.lists: list[Tool] = []
    self.on: list[Tool] = []  # list what is attached to one record
    self.reads: dict[str, list[Tool]] = {}
    self.found: list[tuple[Tool, list[dict[str, Any]], bool]] = []

  async def start(self) -> None:
    await self.client.initialize()
    tools = await self.client.list_tools()
    self.count = len(tools)
    for tool in read_tools(tools):
      if tool.kind and len(tool.required) == 1:
        self.on.append(tool)
      elif tool.verbs & (_LIST | _SEARCH) and all(r in _FOLDER for r in tool.required):
        self.lists.append(tool)
      elif tool.verbs & _READ and not tool.kind:
        self.reads.setdefault(tool.name, []).append(tool)
    # a search is only used where the same records cannot be listed
    listed = {t.noun for t in self.lists if t.verbs & _LIST}
    self.lists = [t for t in self.lists if t.verbs & _LIST or t.noun not in listed]


class Apps:
  """The apps of one task."""

  def __init__(self, session: Any):
    self.session = session
    self.servers: dict[str, Server] = {}
    self.calls = 0

  async def _call(self, server: Server, tool: Tool, values: dict[str, Any]) -> Any:
    self.calls += 1
    result = await asyncio.wait_for(server.client.call_tool(
        tool.name, tool.shape.fill({**tool.fixed, **values})), CALL_SEC)
    if result.get("isError"):
      raise ValueError(str(data_of(result))[:200])
    return data_of(result)

  async def _attached(self, server: Server, record: dict[str, Any], noun: str) -> dict[str, int]:
    """What is attached to a record, by its own fields and by the app's tools."""
    counts = attached(record)
    plain = fields(record)
    for tool in server.on:
      if not (tool.about_noun(noun) or len(server.lists) == 1):
        continue
      value = tool.value(plain, noun)
      if value is None:
        continue
      try:
        rows = records(await self._call(server, tool, {tool.required[0]: value}))
      except taskbridge.Cancelled:
        raise
      except Exception:  # pylint: disable=broad-exception-caught
        continue
      kind = _KINDS[tool.kind]
      counts[kind] = max(len(rows), counts.get(kind, 0))
    return counts

  # Before the first turn.

  async def survey(self) -> str:
    """Lists what the apps hold; "" when nothing can be listed."""
    left = self.session.time_left()
    seconds = SURVEY_SEC if left is None else min(SURVEY_SEC, max(1, left * .05))
    cut = False
    try:
      await asyncio.wait_for(self._survey(), seconds)
    except asyncio.TimeoutError:
      cut = True
    rows = sum(len(r) for s in self.servers.values() for _, r, _ in s.found)
    if not rows:
      await self.session.log("apps: survey unavailable")
      return ""
    await self.session.log(
        f"apps: {len(self.servers)} of {len(self.session.mcp_servers)} app(s) looked at,"
        f" {rows} record(s) listed, {self.calls} call(s)"
        + (", stopped by its time" if cut else ""))
    return self.text(cut)

  async def _survey(self) -> None:
    for entry in self.session.mcp_servers:
      name, url = str(entry.get("name") or ""), entry.get("url")
      if not name or not isinstance(url, str):
        continue
      server = Server(self.session, name, url)
      try:
        await asyncio.wait_for(server.start(), CALL_SEC)
      except taskbridge.Cancelled:
        raise
      except Exception as exc:  # pylint: disable=broad-exception-caught
        await self.session.log(f"apps: {name} could not be asked"
                               f" ({type(exc).__name__}: {exc})"[:300])
        continue
      self.servers[name] = server
    # first the records of every app, then what is attached to them
    for server in self.servers.values():
      for tool in server.lists:
        try:
          rows, more = await self._list(server, tool)
        except taskbridge.Cancelled:
          raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
          await self.session.log(f"apps: {server.name} {tool.name} failed"
                                 f" ({type(exc).__name__}: {exc})"[:300])
          continue
        if rows:
          server.found.append((tool, rows, more))
    for server in self.servers.values():
      for tool, rows, _ in server.found:
        for row in rows:
          if self.calls >= MAX_CALLS:
            return
          row[""] = await self._attached(server, row, tool.noun)

  async def _list(self, server: Server, tool: Tool) -> tuple[list[dict[str, Any]], bool]:
    """All records a listing tool gives, and whether there are more."""
    props, values = tool.shape.props, {}
    size = next((p for p in props if words(p)[-1:] in (["limit"], ["size"], ["results"])
                 or p == "per_page"), "")
    if size:
      top = props[size].get("maximum")
      values[size] = min(PAGE_SIZE, top) if isinstance(top, int) else PAGE_SIZE
    step = next((p for p in props if p in ("offset", "skip", "page")), "")
    folder = next((p for p in props if p in _FOLDER), "")
    if folder:
      return await self._walk(server, tool, folder, values)
    rows: list[dict[str, Any]] = []
    for n in range(MAX_PAGES):
      if n:
        start = props[step].get("default")
        values[step] = len(rows) if step != "page" else n + (
            start if isinstance(start, int) else 1)
      new = [r for r in records(await self._call(server, tool, values)) if r not in rows]
      rows += new
      if not new or not step or not size or len(new) < values[size]:
        return rows, bool(new) and bool(size) and len(new) >= values[size]
    return rows, True

  async def _walk(self, server: Server, tool: Tool, folder: str,
                  values: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    """The files of a document store, folder by folder."""
    default = tool.shape.props[folder].get("default")
    todo, seen, rows = [default if isinstance(default, str) else "/"], set(), []
    while todo and len(seen) < MAX_FOLDERS:
      path = todo.pop(0)
      seen.add(path)
      new = records(await self._call(server, tool, {**values, folder: path}))
      names = {str(r.get("name") or r.get("path") or "").strip("/").lower() for r in new}
      if len(seen) == 1 and {"etc", "usr"} <= names:
        return [], False  # the container's own disk, not a store
      for row in new:
        where = row.get("path")
        kind = " ".join(str(v) for k, v in row.items() if k in (
            "type", "kind", "mimetype", "content_type")).lower()
        is_folder = (row.get("is_dir") is True or row.get("is_directory") is True
                     or row.get("is_folder") is True or "director" in kind or "folder" in kind)
        if is_folder:
          if isinstance(where, str) and where not in seen and where not in todo:
            todo.append(where)
        elif row not in rows:
          rows.append(row)
    return rows, bool(todo)

  def text(self, cut: bool = False, room: int | None = MAX_TEXT) -> str:
    """The inventory; with `room`, as many records of each kind as fit."""
    for most in (60, 30, 15, 8, 4, 2, 0) if room else (100_000,):
      lines = []
      for name, server in self.servers.items():
        lines.append(f"- {name} ({server.count} tools)" + (
            "" if server.found else ": its records could not be listed, look with its tools"))
        for tool, rows, more in server.found:
          by = f"{tool.name} {next(iter(tool.fixed.values()), '')}".strip()
          lines.append(f"  - {tool.noun or 'records'}: {len(rows)}"
                       f"{' or more' if more else ''} (from {by})")
          # those with something attached come first
          order = sorted(rows, key=lambda r: -sum((r.get("") or {}).values()))
          lines += [f"    - {self.line(r)}" for r in order[:most]]
          if len(rows) > most:
            lines.append(f"    - and {len(rows) - most} more")
      text = "\n".join(lines)
      if not room or len(text) <= room:
        break
    if cut:
      text += "\n- The survey ran out of time; the list is not complete."
    return text if not room else text[:room]

  @staticmethod
  def line(record: dict[str, Any]) -> str:
    plain = {k: v for k, v in record.items() if isinstance(v, (str, int)) and v != ""}
    number = next((k for k in _ID if k in plain), None) or next(
        (k for k in plain if words(k)[-1:] == ["id"]), None)
    title = next((k for k in _TITLE if k in plain), None)
    clean = lambda v: " ".join(str(v).split())[:90]
    text = " ".join(filter(None, (
        f"{number} {clean(plain[number])}:" if number else "",
        clean(plain[title]) if title else "")))
    more = [f"{k} {clean(plain[k])}" for k in _MORE if k in plain and k not in (title, number)]
    counts = {k: n for k, n in (record.get("") or {}).items() if n}
    return text + (f" ({'; '.join(more[:3])})" if more else "") + (
        f" [{told(counts)}]" if counts else "")

  # While the agent works.

  async def note(self, name: str, params: dict[str, Any], result: dict[str, Any]) -> str:
    """The line on comments and attachments for a record that was just read, or ""."""
    server = self.servers.get(name)
    tools = server.reads.get(str(params.get("name"))) if server else None
    if not tools or result.get("isError"):
      return ""
    args = params.get("arguments")
    args = args if isinstance(args, dict) else {}
    if tools[0].shape.wrap:
      args = args.get(tools[0].shape.wrap) if isinstance(
          args.get(tools[0].shape.wrap), dict) else args
    tool = next((t for t in tools if all(args.get(k) == v for k, v in t.fixed.items())), None)
    data = data_of(result)
    if tool is None or not isinstance(data, dict):
      return ""
    record = {**data, "\x00": {k: v for k, v in args.items() if k not in tool.fixed}}
    # `page_id=12` names the record itself
    for key, value in args.items():
      parts = words(key)
      if parts and parts[-1] in _ID and " ".join(parts[:-1]) in tool.noun:
        record.setdefault(parts[-1], value)
    try:
      counts = await asyncio.wait_for(self._attached(server, record, tool.noun), NOTE_SEC)
    except asyncio.TimeoutError:
      return ""
    if not counts:
      return ""
    ways = [t.name for t in server.on if t.about_noun(tool.noun)]
    return (f"[Attached to this record: {told(counts)}."
            + (f" Read them with {', '.join(ways)}." if ways and any(counts.values()) else "")
            + "]")
