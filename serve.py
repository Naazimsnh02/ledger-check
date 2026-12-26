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

"""Antigravity CLI (`agy`) harness that runs one headless session per task.

`agy` runs in the serve container with its built-in local tools disabled
(`tools: []`). Instead, the model interacts with the task container through MCP:
`task_mcp.py` exposes container tools (`shell`, `read_file`, `write_file`,
`edit_file`) over `taskbridge.Relay`, and the task's own MCP servers are
proxied through the same relay. All tools are loaded eagerly so the model sees
every schema up front.

Runs that lose their connection before answering, hit a rate limit, or produce
no output for `STALL_SEC` seconds are automatically resumed in the same
conversation (up to `MAX_RUNS` total runs).

When the declared model is a Claude model, the same session runs on the Claude
Code CLI instead (claude_cli.py, ENGINE_CLAUDE.md). `PLE_ENGINE` overrides this.

`flow.Flow` runs the stages set by `PLE_FLOW`: the work, then the file check, and
in some modes a review, a gate on the agent's record or a second conversation
between them (see flow.py).

Based on the kit's agy-gemini sample and on ple-agy-harness by kuotunyu, both
Apache-2.0; changes are listed in NOTICE.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import os
import pathlib
import re
import signal
import sys
import tempfile
import time
from typing import Any

import apps
import claude_cli
import documents
import flow
import gate
import register
import regtools
import sources
import taskbridge
import views

HERE = pathlib.Path(__file__).resolve().parent
AGY = os.environ.get("AGY_BIN") or "/opt/harness/bin/agy"
# Local development only: home folders, separated by ":", in which the
# unmodified CLI is signed in. Each task uses one of them as it is; the sign-in
# is never read or copied by this harness. Unset in evaluation, where the
# evaluator supplies GEMINI_API_KEY.
DEV_HOMES = [h for h in os.environ.get("AGY_DEV_HOMES", "").split(":") if h]
_free_homes: asyncio.Queue | None = None
EFFORT = os.environ.get("AGY_EFFORT", "medium")
# Developer runs only: a folder on the host that receives the bounded tail of each agy
# stream file, for token analysis after the run (unset in the submission).
KEEP_STREAMS = os.environ.get("PLE_KEEP_STREAMS")
STOP_BEFORE_SEC = 90
# Listing a task MCP server's tools: tries, total wait (overridable via
# PLE_MCP_LIST_WAIT_SEC), and per-step backoff cap.
MCP_LIST_ATTEMPTS = 7
MCP_LIST_WAIT_SEC = 5
MCP_LIST_TOTAL_WAIT_SEC = 90
MCP_LIST_MAX_STEP_SEC = 20
MCP_LIST_TIMEOUT_SEC = 30
DISCOVERY_SEC = 240
SITE_SEC = 90
TAIL_BYTES = 1 << 20
STREAM_LIMIT = 200 << 20
ANSWER_LIMIT = 1_000_000
# agy waits 5 min to connect and 3 min per MCP tool call unless an entry sets
# timeoutSeconds (one value for both). Our shell runs up to
# taskbridge.MAX_TIMEOUT_SEC (600 s), so allow that plus relay overhead.
MCP_CALL_TIMEOUT_SEC = 660
# agy is stopped and resumed after this long without output (longer than one
# command may run, 600 s)
STALL_SEC = 2400
WATCH_SEC = 30
# SIGKILL follows SIGTERM after this long
KILL_GRACE_SEC = 10
MAX_RUNS = 10
# a rate-limited or overloaded run is resumed after this long, doubled for
# each earlier run and capped at MAX_BACKOFF_SEC
BACKOFF_SEC = 60
MAX_BACKOFF_SEC = 300
# bytes; Linux refuses one argument over 128 KiB (MAX_ARG_STRLEN)
MAX_ARGV_PROMPT = 100_000
TASK_TOOLS = ("shell", "read_file", "write_file", "edit_file", "read_document", "view")
CLAUSE_TOOLS = ("list_clauses",)  # added in the plain4 flow (register.py)
REGISTER_TOOLS = ("register_rows", "compare_register")  # plain5 (regtools.py)
INDIRECT_APP_TOOLS = ("app_tools", "app_call")
DEFAULT_MAX_EAGER_TOOLS = 100
# Models built into agy 1.5.21 for a Gemini API key (`agy models`); agy applies
# its own compaction limit to each
CATALOG = (
    "gemini-4-argon",
    "gemini-4-carbon",
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.1-pro",
)
# Any other model runs as a custom model, which agy compacts only if
# settings.json gives it a token budget, once its token estimate passes the
# budget minus its output reserve (about 70k tokens, measured on agy 1.3.3
# and 1.4.10)
CUSTOM_SUFFIX = "-byom"
AGY_RESERVE = 70_000
# tokens; Gemini's context window (set AGY_CONTEXT_WINDOW for another)
CONTEXT_WINDOW = int(os.environ.get("AGY_CONTEXT_WINDOW") or 1_048_576)
RESUME = (
    "Your previous run was interrupted. Continue the task where you left off."
)
# How agy (a Go binary) reports a connection it lost or could not make, and the
# gateway's 500 for a stream its upstream ended early
TRANSPORT = re.compile(
    r"error sending request|unexpected EOF|: EOF\b|connection reset by peer|"
    r"connection refused|broken pipe|i/o timeout|TLS handshake timeout|"
    r"no such host|network issue connecting to the server|\(stream cut\)",
    re.IGNORECASE,
)
# A rate limit as agy reports it: its own `Error 429`, or a 5xx whose message is
# The request itself was rejected (a malformed image or file in the history,
# an over-long context): resuming the same conversation repeats the error, so
# the turn starts over in a fresh one that picks up from the files on disk.
BAD_INPUT = re.compile(
    r"Unable to process input|media data is empty|"
    r"corrupted, or malformed|exceeds the maximum number of tokens|"
    r"context length|prompt is too long|"
    r"Could not process image|No conversation found",
    re.IGNORECASE,
)
FRESH_START = (
    "An earlier session on this task ended on an error from the model service"
    " ({error}), most likely caused by a file it read into the conversation."
    " Its work so far is on disk: look at the task folder, any output folder"
    " and /tmp/plekit-out before redoing anything, and keep what is already"
    " correct. Never load a file you made yourself (crops, renders, plots)"
    " back into the conversation with read_file unless it opens cleanly with a"
    " standard library (PIL, matplotlib); check numbers in code instead.\n\n"
    "The task, unchanged:\n\n{instruction}"
)
# a rate limit or an exhausted quota
RATE_LIMIT = re.compile(
    r"Error 429\b|Error 5\d\d\b[\s\S]*?(?:RateLimitError|RESOURCE_EXHAUSTED|"
    r"Resource exhausted|resource_exhausted|Too Many Requests|Quota exceeded|"
    r"throttled|\b429\b)",
    re.IGNORECASE,
)
# An account that is out of quota: waiting a few minutes does not help, so the
# turn ends at once and no other turn starts.
QUOTA = re.compile(r"Individual quota reached", re.IGNORECASE)
CLAUDE_QUOTA = re.compile(
    r"usage limit|rate.?limit|\b429\b|quota|hit your .{0,60}(?:limit|budget)|"
    r"spend limit|credit balance|out of .{0,20}(?:usage|credits)|temporarily limiting requests",
    re.IGNORECASE,
)
# A lost connection or a failure of the service, as Claude Code words it.
CLAUDE_TRANSIENT = re.compile(
    r"API Error: 5\d\d\b|\b5(?:00|02|03|04|29)\b|overloaded|high load|server error|"
    r"connection (?:error|closed|lost|reset)|unable to connect|ECONNRESET|ECONNREFUSED|"
    r"ETIMEDOUT|EAI_AGAIN|socket hang up|fetch failed|timed out|stream(?:ing)? .{0,40}ended",
    re.IGNORECASE,
)
# a transient server-side failure that is not reported as a rate limit
TRANSIENT_5XX = re.compile(
    r"Error 50[0234]\b|\b(?:UNAVAILABLE|DEADLINE_EXCEEDED|OVERLOADED)\b|"
    r"Bad Gateway|Service Unavailable|Gateway Timeout|server is overloaded",
    re.IGNORECASE,
)
# agy's settings.json: the Gemini API route, no prompts, no telemetry
SETTINGS = {
    "modelProvider": "gemini",
    "toolPermission": "always-proceed",
    "artifactReviewPolicy": "always-proceed",
    "allowNonWorkspaceAccess": True,
    "enableTelemetry": False,
    "showFeedbackSurvey": False,
    "showTips": False,
    "notifications": False,
}

AGENT = """---
name: task-agent
description: Works an engineering task in a remote Linux container through the task tools.
tools: []
---

# System Prompt
You are an engineering agent. The task's files are in a remote Linux container with no internet access; your local
workspace is empty and is not where the work happens. Act on the container only through the tools of the `{bridge}`
server: `{tool}shell` runs bash there (each call starts in {workdir}), `{tool}read_file`,
`{tool}write_file` and `{tool}edit_file` read and change its files;
`{tool}read_document` reads PDF, Office and email text, and `{tool}view` shows a page or drawing, zoomed. Paths are container paths. {apps}

How to work:
- Read the whole instruction first, then inspect the files it points to before deciding anything.
- Work in small, verified steps. Run calculations with python3 in the container rather than by hand.
- Write each deliverable exactly where and in the format the instruction asks (path, file name, file type).
- Save a complete, valid first version of every required deliverable early, before you refine anything. Then improve it
  in steps, and after each step check that the saved file still opens and holds everything that was asked.
- Give every script, solver or search you run a time limit of a few minutes and make it print its progress. Never start
  a long job that runs silently; split it, or save the best result so far and continue from it.
- You have about {minutes} minutes. Leave time to finish the deliverables.
- End with a short summary of what you delivered and where, the key results, and any assumptions you made, unless the
  task sets the exact form of the final message.
"""


def prompt_input(prompt: str) -> tuple[list[str], bytes | None]:
  """Builds `agy` command-line prompt arguments and optional stdin payload.

  Prompts exceeding `MAX_ARGV_PROMPT` bytes are passed via standard input as a
  single `stream-json` user message using `--input-format stream-json`.

  Args:
    prompt: The user prompt string to send to `agy`.

  Returns:
    A tuple of `(cli_args, stdin_bytes)`.
  """
  if len(prompt.encode()) <= MAX_ARGV_PROMPT:
    return ["-p", prompt], None
  message = {"event": "user", "message": {"role": "user", "content": prompt}}
  return ["--input-format", "stream-json", "-p="], (
      json.dumps(message) + "\n"
  ).encode()


def engine() -> str:
  """The CLI that runs the agent: `PLE_ENGINE`, else the one for the declared model."""
  name = os.environ.get("PLE_ENGINE") or (
      "claude" if claude_cli.is_claude(os.environ.get("MODEL_NAME") or "") else "agy")
  if name not in ("agy", "claude"):
    raise ValueError(f"PLE_ENGINE must be agy or claude, not {name!r}")
  return name


def custom_model() -> tuple[str, dict[str, Any]] | None:
  """Returns the custom model slug and settings entry for non-catalog models.

  Configures a token budget of
  `max(CONTEXT_WINDOW - AGY_RESERVE, CONTEXT_WINDOW // 2 + AGY_RESERVE)` so
  `agy` triggers conversation compaction before overflowing the context window.

  Returns:
    A tuple of `(name, entry)`, or `None` for a catalog model or when
    `AGY_MODEL` is set explicitly.
  """
  name = os.environ["MODEL_NAME"]
  if os.environ.get("AGY_MODEL") or name.removesuffix("-preview") in CATALOG:
    return None
  budget = max(CONTEXT_WINDOW - AGY_RESERVE, CONTEXT_WINDOW // 2 + AGY_RESERVE)
  return name + CUSTOM_SUFFIX, {
      "modelName": f"gemini-api://models/{name}",
      "maxTokens": budget,
  }


def model_slug() -> str:
  """Returns the `agy` model identifier string.

  Uses `AGY_MODEL` if set; for a model outside agy's catalog, its name from
  `custom_model`; otherwise strips `-preview` from `MODEL_NAME` and appends
  `EFFORT` (e.g. `gemini-3.8-flash-high`).

  Returns:
    The model slug string for `agy --model`.
  """
  custom = custom_model()
  if custom:
    return custom[0]
  return (
      os.environ.get("AGY_MODEL")
      or f"{os.environ['MODEL_NAME'].removesuffix('-preview')}-{EFFORT}"
  )


def mcp_list_waits(
    total_wait: float | None = None, base_wait: float | None = None
) -> list[float]:
  """Returns the backoff sleep intervals between `mcp_tools` attempts.

  Args:
    total_wait: Total seconds to wait across retries. When `None`, reads
      `PLE_MCP_LIST_WAIT_SEC` from the environment, defaulting to
      `MCP_LIST_TOTAL_WAIT_SEC`.
    base_wait: Initial backoff interval in seconds (defaults to
      `MCP_LIST_WAIT_SEC`).

  Returns:
    A list of sleep durations (in seconds) between consecutive attempts.
  """
  if total_wait is None:
    raw = os.environ.get("PLE_MCP_LIST_WAIT_SEC", "").strip()
    total = float(MCP_LIST_TOTAL_WAIT_SEC)
    if raw:
      with contextlib.suppress(ValueError):
        total = float(raw)
  else:
    total = float(total_wait)
  if total <= 0:
    return []
  step = float(MCP_LIST_WAIT_SEC if base_wait is None else base_wait)
  if step <= 0:
    return [0.0] * max(0, MCP_LIST_ATTEMPTS - 1)
  waits: list[float] = []
  remaining = total
  while remaining > 0:
    delay = min(step, float(MCP_LIST_MAX_STEP_SEC), remaining)
    waits.append(delay)
    remaining -= delay
    step *= 2
  return waits


async def mcp_tools(
    session: taskbridge.Session, url: str, *, total_wait: float | None = None
) -> list[str]:
  """Lists the tool names offered by one of the task's MCP servers.

  Args:
    session: Active task session used to reach the MCP server.
    url: URL of the MCP server inside the task container.
    total_wait: Optional override for total retry wait in seconds.

  Returns:
    A list of tool names exposed by the server.
  """
  # A task's app may still be starting when the session opens: a server left
  # out here is invisible to the agent for the whole task, so retry with
  # backoff up to the configured total wait.
  waits = mcp_list_waits(total_wait=total_wait)
  for attempt in range(len(waits) + 1):
    try:
      client = taskbridge.MCPClient(
          session, url, client="agy-gemini", timeout_sec=MCP_LIST_TIMEOUT_SEC
      )
      await client.initialize()
      return [tool["name"] for tool in await client.list_tools()]
    except taskbridge.Cancelled:
      raise
    except Exception:  # pylint: disable=broad-exception-caught
      if attempt == len(waits):
        raise
      await asyncio.sleep(waits[attempt])
  return []


def redact(message: str) -> str:
  """Filter before stderr or model errors reach any log."""
  message = re.sub(r"http://127\.0\.0\.1:\d+/[a-f0-9]{32}", "[relay]", message)
  for name in (*claude_cli.SECRETS, "TASK_RELAY_URL"):
    value = os.environ.get(name)
    if value:
      message = message.replace(value, "[redacted]")
  message = re.sub(
      r"(?i)\b(?:bearer|basic)\s+\S+|AIza[\w-]+|\bsk-[\w-]+|"
      r"https?://[^/\s:@]+:[^/\s@]+@", "[redacted]", message)
  return re.sub(
      r"""(?ix)(authorization|(?:x-goog-)?api[_-]?key|key|token|password|secret)
          ["']?\s*[:=]\s*["']?[^\s"',&}]+""", r"\1=[redacted]", message)


class Stream:
  """One CLI run. Never accumulate previous steps or raw stream files."""

  def __init__(self, session, thread, kept=""):
    self.session = session
    # The answer of an earlier turn. It stands until this turn completes, so a
    # repair that is cut off never leaves its progress notes as the answer.
    self.kept = kept
    self.last = time.monotonic()
    self.index = None
    self.answer = ""
    self.tail = collections.deque()
    self.size = 0
    self.result = False
    # Compactions of the conversation: trigger, tokens before and after. agy: a
    # NO-OP, always empty. No event for it is known in agy's stream (its events
    # here are init, step_update and result), so none is guessed at.
    self.compactions: list[dict[str, Any]] = []
    self.run = dict(thread=thread, conversation=None, response=None, status=None,
                    error=None, usage={}, tools=collections.Counter(), texts=[],
                    answered=False, ended_on_error=True)

  def read(self, line: bytes) -> dict[str, Any] | None:
    """Notes the activity, keeps the line if asked to, and returns its event."""
    self.last = time.monotonic()
    if KEEP_STREAMS and len(line) < TAIL_BYTES:
      while self.tail and (self.size + len(line) + 1 > TAIL_BYTES
                           or len(self.tail) >= 4096):
        self.size -= len(self.tail.popleft())
      kept = line
      for name in claude_cli.SECRETS:
        if os.environ.get(name):
          kept = kept.replace(os.environ[name].encode(), b"[redacted]")
      self.tail.append(kept + b"\n")
      self.size += len(kept) + 1
    try:
      event = json.loads(line)
    except (ValueError, RecursionError):
      return None
    return event if isinstance(event, dict) else None

  def publish(self, spoke: bool) -> None:
    """Updates the task's final message from the main conversation."""
    out = self.run
    done = self.result and out["status"] == "SUCCESS" and bool(
        (out["response"] or "").strip() or out["answered"])
    if is_main(out["thread"]) and (
        done if self.kept else spoke or self.result):
      self.session.final_message = final_message([out]) or self.session.final_message

  async def feed(self, line: bytes):
    event = self.read(line)
    if event is None:
      return
    out = self.run
    step = event.get("step_update")
    step = step if isinstance(step, dict) else {}
    kind, state = step.get("step_type"), step.get("state")
    if event.get("event") == "init":
      cid = event.get("conversation_id")
      if isinstance(cid, str) and len(cid) <= 4096:
        out["conversation"] = cid
    elif kind == "agent_response":
      index = step.get("step_index", 0)
      if self.index != index:
        self.index, self.answer = index, ""
      self.answer = (self.answer + str(step.get("text_delta") or ""))[-ANSWER_LIMIT:]
      out["ended_on_error"] = False
      if self.answer.strip():
        out["texts"] = [self.answer]
      if state == "DONE":
        out["answered"] = bool(self.answer.strip())
    elif kind:
      if kind in ("tool", "error_message"):
        out["ended_on_error"] = kind == "error_message"
      if kind == "tool" and state == "DONE":
        out["tools"][str(step.get("tool_name") or "?")[:256]] += 1
      if kind != "error_message" and state in ("ACTIVE", "DONE"):
        out["answered"] = False
    elif (event.get("event") == "result"
          and isinstance(event.get("result"), dict) and event["result"]):
      result = event["result"]
      self.result = True
      response = result.get("response")
      usage = result.get("usage") or {}
      out.update(
          response=response[-ANSWER_LIMIT:] if isinstance(response, str) else None,
          status=result.get("status"),
          error=redact(str(result.get("error") or ""))[:4096],
          usage={k: usage[k] for k in ("input_tokens", "output_tokens", "cache_read_tokens")
                 if isinstance(usage, dict) and isinstance(usage.get(k), int)})
    self.publish(kind == "agent_response")

  def finish(self, done, stopped=False):
    out = self.run
    stderr = redact(done.stderr)[-2000:]
    out.update(code=done.code, stderr=stderr)
    if not self.result:
      out["status"] = "STOPPED" if stopped or done.stopped else "ABNORMAL"
      out["error"] = f"exit={done.code} without result. {stderr}"
    elif done.code and not (stopped or done.stopped) and out["status"] != "ERROR":
      out.update(status="ABNORMAL", error=f"exit={done.code}. {stderr}")
    return out


class ClaudeStream(Stream):
  """One Claude Code run: its `stream-json` events, read into the same `run`."""

  def __init__(self, session, thread, kept=""):
    super().__init__(session, thread, kept)
    self.message = None  # id of the message now arriving, one block per event
    self.seen: dict[str, dict[str, int]] = {}  # usage by message id

  @staticmethod
  def tokens(usage: Any) -> dict[str, int]:
    """Claude counts cache reads and writes apart from `input_tokens`."""
    if not isinstance(usage, dict):
      return {}
    n = {k: usage[k] if isinstance(usage.get(k), int) else 0 for k in (
        "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
        "output_tokens")}
    return {"input_tokens": n["input_tokens"] + n["cache_creation_input_tokens"],
            "output_tokens": n["output_tokens"],
            "cache_read_tokens": n["cache_read_input_tokens"]}

  @staticmethod
  def compaction(event: dict[str, Any]) -> dict[str, Any]:
    """Reads a `compact_boundary` event.

    The stream has `compact_metadata` with `pre_tokens` and `post_tokens`; the
    CLI's own session file has the same as `compactMetadata`, `preTokens`.
    """
    data = event.get("compact_metadata") or event.get("compactMetadata")
    data = data if isinstance(data, dict) else {}
    count = lambda *names: next(
        (data[n] for n in names if isinstance(data.get(n), int)), None)
    return {"trigger": str(data.get("trigger") or "unknown")[:40],
            "before": count("pre_tokens", "preTokens"),
            "after": count("post_tokens", "postTokens")}

  async def feed(self, line: bytes):
    event = self.read(line)
    if event is None or event.get("parent_tool_use_id"):
      return
    out, kind, spoke = self.run, event.get("type"), False
    message = event.get("message")
    message = message if isinstance(message, dict) else {}
    if kind == "system" and event.get("subtype") == "init":
      sid = event.get("session_id")
      if isinstance(sid, str) and len(sid) <= 4096:
        out["conversation"] = sid
      out["model"] = event.get("model")
      down = [f"{s.get('name')} {s.get('status')}" for s in event.get("mcp_servers") or []
              if isinstance(s, dict) and s.get("status") != "connected"]
      down += [f"{s.get('name')} skipped: {s.get('message')}"
               for s in event.get("mcp_server_errors") or [] if isinstance(s, dict)]
      if down:
        await self.session.log(redact("claude: MCP server not connected: "
                                      + "; ".join(down))[:1000])
    elif kind == "system" and event.get("subtype") == "compact_boundary":
      self.compactions.append(self.compaction(event))
    elif kind == "system" and event.get("subtype") == "api_retry":
      await self.session.log(
          f"claude: API retry {event.get('attempt')} of {event.get('max_retries')}"
          f" ({event.get('error')}, status {event.get('error_status')})")
    elif kind == "rate_limit_event":
      info = event.get("rate_limit_info")
      if isinstance(info, dict) and info.get("status") == "rejected":
        out["limited"] = True
        await self.session.log(f"claude: {info.get('rateLimitType')} usage limit"
                               f" reached, resets at {info.get('resetsAt')}")
    elif kind == "assistant":
      if event.get("error") or message.get("model") == "<synthetic>":
        # the CLI's own notice of an error, not something the model said
        out["ended_on_error"], out["answered"] = True, False
        if event.get("error") in ("rate_limit", "billing_error"):
          out["limited"] = True
        return
      mid = str(message.get("id"))
      self.seen[mid] = self.tokens(message.get("usage"))
      if self.message != mid:
        self.message, self.answer = mid, ""
      out["ended_on_error"] = False
      for block in message.get("content") or []:
        if not isinstance(block, dict):
          continue
        if block.get("type") == "text":
          spoke = True
          self.answer = (self.answer + str(block.get("text") or ""))[-ANSWER_LIMIT:]
          if self.answer.strip():
            out["texts"] = [self.answer]
            out["answered"] = True
        elif block.get("type") == "tool_use":
          out["tools"][str(block.get("name") or "?")[:256]] += 1
          out["answered"] = False
    elif kind == "user":
      out["answered"] = False
    elif kind == "result":
      self.result = True
      text = event.get("result")
      text = text if isinstance(text, str) else ""
      failed = bool(event.get("is_error")) or event.get("subtype") != "success"
      out["status"] = "ERROR" if failed else "SUCCESS"
      if failed:
        errors = event.get("errors")
        errors = [str(e) for e in errors] if isinstance(errors, list) else []
        code = event.get("api_error_status")
        out["error"] = redact("; ".join(
            x for x in [text, *errors, f"status {code}" if code else ""] if x)
            or str(event.get("subtype")))[:4096]
        out["ended_on_error"] = True
      else:
        out["response"], out["error"] = text[-ANSWER_LIMIT:], ""
        out["ended_on_error"] = False
      out["usage"] = self.tokens(event.get("usage"))
      cost = event.get("total_cost_usd")
      if isinstance(cost, (int, float)):
        out["total_cost_usd"] = cost
    self.publish(spoke)

  def finish(self, done, stopped=False):
    out = super().finish(done, stopped)
    if not self.result and self.seen:
      # stopped before the closing totals: at least what the messages reported
      out["usage"] = {k: sum(u.get(k, 0) for u in self.seen.values()) for k in (
          "input_tokens", "output_tokens", "cache_read_tokens")}
    error = str(out["error"] or "")
    # a rate limit of the evaluator's endpoint passes, a subscription's does not
    out["transient"] = bool(CLAUDE_TRANSIENT.search(error) or (
        not claude_cli.login() and (out.get("limited") or CLAUDE_QUOTA.search(error))))
    return out


def out_of_quota(run: dict[str, Any], name: str = "agy") -> bool:
  """True for a run that failed because the account's limit is used up.

  Claude Code on the evaluator's endpoint has no such limit: a 429 is waited out.
  """
  if run["status"] not in ("ERROR", "ABNORMAL") or (
      name == "claude" and not claude_cli.login()):
    return False
  error = str(run.get("error") or "") + "\n" + str(run.get("stderr") or "")
  return bool(run.get("limited") or QUOTA.search(error)
              or (name == "claude" and CLAUDE_QUOTA.search(error)))


def run_line(index: int, run: dict[str, Any], name: str = "agy") -> str:
  """One log line with what a single agy or claude run cost and did."""
  usage = run["usage"]

  def count(key: str) -> int:
    value = usage.get(key)
    return value if isinstance(value, int) else 0

  tools = run["tools"]
  top = ", ".join(f"{name} {n}" for name, n in tools.most_common(4))
  cost = run.get("total_cost_usd")
  return (
      f"{name} run {index} ({run.get('thread') or 'main'}): status"
      f" {run['status']}, input {count('input_tokens')}, cache"
      f" {count('cache_read_tokens')}, output {count('output_tokens')},"
      f" {sum(tools.values())} tool call(s)" + (f" ({top})" if top else "")
      # Claude Code's own estimate; a resumed session's earlier runs are in it
      + (f", session cost ${cost:.4f}" if cost is not None else "")
      + (f", model {run['model']}" if run.get("model") else "")
  )


def keep_stream(stream: pathlib.Path | bytes, index: int, thread: str) -> None:
  """Optional developer diagnostics, bounded across runs in this folder."""
  if not KEEP_STREAMS:
    return
  try:
    folder = pathlib.Path(KEEP_STREAMS)
    folder.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_-]", "-", thread or "main")[:40]
    if isinstance(stream, pathlib.Path):
      with stream.open("rb") as src:
        src.seek(max(0, stream.stat().st_size - TAIL_BYTES))
        stream = src.read(TAIL_BYTES)
    used = sum(f.stat().st_size for f in folder.glob("stream*.jsonl"))
    if used + len(stream) <= STREAM_LIMIT:
      (folder / f"stream{index:02d}-{safe}.jsonl").write_bytes(stream)
  except OSError:
    pass


NO_ANSWER = (
    "Stopped before a final answer; the work so far is in the task container."
)


def is_main(thread: str | None) -> bool:
  """True for a conversation that answers the task (main, main-fix, ...)."""
  return str(thread or "main").startswith("main")


def final_message(runs: list[dict[str, Any]]) -> str:
  """Extracts the final answer from completed `agy` runs.

  Prefers the last run's final response, falling back to the last streamed text
  if `agy` was stopped early. Strips any leading JSON line echoed from the
  finish tool's arguments.

  Args:
    runs: List of parsed stream dictionaries from `Stream`.

  Returns:
    The cleaned final answer string, or `""` if no text was produced.
  """
  # only the main conversation answers the task; a review thread's text must
  # never become the final message
  runs = [r for r in runs if is_main(r.get("thread", "main"))]
  if not runs:
    return ""
  texts: list[str] = []
  for run in runs:
    texts.extend(run["texts"])
  answer = (runs[-1]["response"] or "").strip() or (texts[-1] if texts else "")
  first, _, rest = answer.partition("\n")
  if first.startswith("{") and '"toolAction"' in first:
    answer = rest.strip()
  return answer


def permanent_error(run):
  """Only diagnosed configuration failures get the configuration label."""
  error = str(run.get("error") or "") + "\n" + str(run.get("stderr") or "")
  return bool(re.search(
      r"(?:invalid|bad|unknown|unsupported|unrecognized|unrecognised)"
      r" (?:model|parameter|field|flag|option|api key|argument\b(?!:))|"
      r"model .{0,100}(?:not found|not supported|does not exist|is invalid)|"
      r"(?:parameter|field|argument) .{0,80}(?:invalid|not supported)|"
      r"api key not valid|invalid json payload|unknown name\b", error, re.I))


def resume_wait(run: dict[str, Any], stalled: bool, n: int) -> float | None:
  """Returns the delay in seconds before resuming a run, or `None` to stop.

  Stalled runs and runs that lost their connection before producing an answer
  resume immediately (`0`). Runs that ended on a rate-limit error resume after
  `BACKOFF_SEC * 2**n` seconds (at most `MAX_BACKOFF_SEC`), as do runs that ended
  on a transient 5xx or exited without a result. Because `agy` records the first error of a
  conversation in `result.error` even if an internal retry later succeeded,
  rate-limit recovery checks `ended_on_error` to confirm the run actually
  stopped on that error.

  Args:
    run: The run's parsed stream, from `Stream`.
    stalled: Whether the run's `Watch` stopped it.
    n: The run's zero-based index.

  Returns:
    The seconds to wait before resuming, or `None` to end the task.
  """
  if run["status"] in ("ERROR", "ABNORMAL"):
    error = str(run.get("error") or "")
    if permanent_error(run) or (
        re.search(r"\b400\b|INVALID_ARGUMENT", error, re.I)
        and not BAD_INPUT.search(error)):
      return None
  if stalled:
    return 0
  abnormal = run["status"] == "ABNORMAL"
  error = (str(run["error"] or "") + "\n" + str(run.get("stderr") or "")
           if run["status"] in ("ERROR", "ABNORMAL") else "")
  backoff = min(MAX_BACKOFF_SEC, BACKOFF_SEC * 2 ** n)
  if TRANSPORT.search(error) and not run["answered"]:
    return 0
  if RATE_LIMIT.search(error) and (run["ended_on_error"] or abnormal):
    return backoff
  if BAD_INPUT.search(error) and run["ended_on_error"] and not abnormal:
    return 0
  if (TRANSIENT_5XX.search(error) or run.get("transient")) and (
      run["ended_on_error"] or abnormal):
    return backoff
  # agy exited without a result (killed, crashed): its conversation is on disk
  if abnormal and not run["answered"]:
    return backoff
  return None


class Watch:
  """Watchdog that stops `agy` once it produces no output for `STALL_SEC`.

  Only `agy` stdout/stderr output counts toward activity, since local file I/O
  may continue while a model call hangs.

  Attributes:
    stalled: Set when the watchdog stops the run, before `agy` is signalled.
  """

  def __init__(self, stream: Stream, pidfile: pathlib.Path):
    self.stream, self.pidfile = stream, pidfile
    self.stalled = False

  async def run(self) -> None:
    """Checks every `WATCH_SEC` and stops agy's process group when stalled."""
    while True:
      await asyncio.sleep(WATCH_SEC)
      with contextlib.suppress(OSError, ValueError):
        if time.monotonic() - self.stream.last > STALL_SEC:
          self.stalled = True
          await stop(int(self.pidfile.read_text()))
          return


async def stop(pgid: int) -> None:
  """Sends a process group SIGTERM, then SIGKILL after `KILL_GRACE_SEC`.

  Args:
    pgid: The process group ID.
  """
  with contextlib.suppress(OSError):
    os.killpg(pgid, signal.SIGTERM)
    await asyncio.sleep(KILL_GRACE_SEC)
    os.killpg(pgid, signal.SIGKILL)


async def expire(pidfile: pathlib.Path, seconds: float) -> None:
  """Stops agy's process group once a turn's time budget is used up.

  Args:
    pidfile: File holding the process group ID of the running agy.
    seconds: How long to wait before stopping it.
  """
  await asyncio.sleep(max(seconds, 0))
  with contextlib.suppress(OSError, ValueError):
    await stop(int(pidfile.read_text()))


def max_eager_tools(override: int | None = None) -> int:
  """Returns the maximum total eager tools before demoting MCP servers."""
  if override is not None:
    return override
  raw = os.environ.get("PLE_MAX_EAGER_TOOLS", "").strip()
  if raw:
    with contextlib.suppress(ValueError):
      return int(raw)
  return DEFAULT_MAX_EAGER_TOOLS


def select_eager_servers(
    discovered: list[tuple[dict[str, Any], list[str]]],
    cap: int,
    *,
    base_tools: int = len(TASK_TOOLS),
    indirect_bridge_tools: int = len(INDIRECT_APP_TOOLS),
) -> tuple[
    list[tuple[dict[str, Any], list[str]]],
    list[tuple[dict[str, Any], list[str]]],
]:
  """Splits discovered MCP servers into direct (eager) and indirect lists."""
  total = base_tools + sum(len(names) for _, names in discovered)
  if cap <= 0 or total <= cap:
    return list(discovered), []
  order = sorted(
      range(len(discovered)),
      key=lambda i: (-len(discovered[i][1]), i),
  )
  eager_total = total + indirect_bridge_tools
  demoted: set[int] = set()
  for idx in order:
    if eager_total <= cap:
      break
    demoted.add(idx)
    eager_total -= len(discovered[idx][1])
  direct = [item for i, item in enumerate(discovered) if i not in demoted]
  indirect = [item for i, item in enumerate(discovered) if i in demoted]
  return direct, indirect


async def discover(session):
  """Limit discovery to two concurrent sites and one shared wall clock."""
  left = session.time_left()
  budget = DISCOVERY_SEC if left is None else min(DISCOVERY_SEC, max(0, left * .2))
  clock = asyncio.get_running_loop().time
  deadline = clock() + budget
  slots = asyncio.Semaphore(2)

  async def probe(server):
    async with slots:
      try:
        seconds = min(SITE_SEC, deadline - clock())
        if seconds <= 0:
          raise asyncio.TimeoutError
        return await asyncio.wait_for(mcp_tools(session, server["url"]), seconds)
      except taskbridge.Cancelled:
        raise
      except Exception as exc:
        await session.log(
            f"MCP server {server['name']}: could not list its tools"
            f" ({type(exc).__name__}: {exc}), deferred to app_tools")
        return None

  jobs = [asyncio.create_task(probe(s)) for s in session.mcp_servers]
  try:
    return await asyncio.gather(*jobs)
  finally:
    for job in jobs:
      job.cancel()
    await asyncio.gather(*jobs, return_exceptions=True)


async def configure(
    session: taskbridge.Session, relay: taskbridge.Relay, home: pathlib.Path
) -> None:
  """Writes `agy` settings, MCP server configs, and the custom agent definition.

  For Claude Code it writes `mcp.json` and `system.md`, which hold the same
  servers and instructions.

  Args:
    session: Active task session.
    relay: Local HTTP relay for the task container.
    home: Temporary `HOME` directory for `agy`.
  """
  # task_mcp.py's server, under a name none of the task's servers has
  bridge, n = "task", 1
  while bridge in {server["name"] for server in session.mcp_servers}:
    n += 1
    bridge = f"task{n}"
  mode = flow.flow_mode()
  registers = "register" in flow.p5()
  tiles = (os.environ.get("PLE_TILES") or ("1" if mode in ("plain5", "lean") else "0")) == "1"
  task_tools = (TASK_TOOLS + (CLAUSE_TOOLS if mode in ("plain4", "plain5") else ())
                + (REGISTER_TOOLS if registers else ())
                + (("view_tiles",) if tiles else ()))
  discovered: list[tuple[dict[str, Any], list[str]]] = []
  unavailable = []
  for server, names in zip(session.mcp_servers, await discover(session)):
    if names is None:
      unavailable.append(server["name"])
    else:
      discovered.append((server, names))
  direct, indirect = select_eager_servers(
      discovered, max_eager_tools(),
      base_tools=len(task_tools) + (len(INDIRECT_APP_TOOLS) if unavailable else 0),
      indirect_bridge_tools=0 if unavailable else len(INDIRECT_APP_TOOLS))
  indirect.extend((s, []) for s in session.mcp_servers if s["name"] in unavailable)
  indirect_names = {s["name"] for s, _ in indirect}
  for server, names in discovered:
    way = "indirect" if server["name"] in indirect_names else "direct"
    await session.log(
        f"MCP server {server['name']}: {len(names)} tools ({way})"
    )
  claude = engine() == "claude"
  names_for = claude_cli.server_names([bridge, *(s["name"] for s, _ in direct)])

  def prefix(server: str) -> str:
    return f"mcp__{names_for[server]}__" if claude else f"mcp_{server}_"

  bridge_tools = task_tools + (INDIRECT_APP_TOOLS if indirect else ())
  bridge_env: dict[str, str] = {
      "TASK_RELAY_URL": relay.url,
      "TASK_WORKDIR": session.workdir,
      **({"TASK_PAGED": "1"} if flow.paged_mode() else {}),
      **({"TASK_WHOLE": "1"} if mode in ("plain4", "plain5") else {}),
      **({"TASK_REGISTER": "1"} if registers else {}),
      **({"TASK_TILES": "1"} if tiles else {}),
      **(
          {
              "TASK_INDIRECT_SERVERS": json.dumps(
                  {s["name"]: relay.mcp_url(s["name"]) for s, _ in indirect}
              )
          }
          if indirect
          else {}
      ),
  }
  servers = {
      bridge: {
          "command": sys.executable,
          "args": [str(HERE / "task_mcp.py")],
          "env": bridge_env,
          "tools": {name: {"eager": True} for name in bridge_tools},
          "timeoutSeconds": MCP_CALL_TIMEOUT_SEC,
      }
  }
  apps = []
  for server, names in direct:
    servers[server["name"]] = {
        "serverUrl": relay.mcp_url(server["name"]),
        "tools": {name: {"eager": True} for name in names},
        "timeoutSeconds": MCP_CALL_TIMEOUT_SEC,
    }
    apps.append(
        f"`{server['name']}` ({len(names)} tools, named"
        f" {prefix(server['name'])}<tool>)"
    )
  indirect_apps = [
      f"`{s['name']}` (deferred, retry with app_tools)" if s["name"] in unavailable
      else f"`{s['name']}` ({len(names)} tools)" for s, names in indirect
  ]
  note_parts = []
  if mode in ("plain4", "plain5"):
    note_parts.append(
        f"`{prefix(bridge)}list_clauses` lists the clauses and labelled rows of a document.")
  if registers:
    note_parts.append(
        f"`{prefix(bridge)}register_rows` turns that list into empty register rows, and"
        f" `{prefix(bridge)}compare_register` compares a register with the other files.")
  if apps:
    note_parts.append(
        f"The task also offers apps through these MCP servers: {', '.join(apps)}."
    )
  if indirect_apps:
    note_parts.append(
        "Additional MCP app server(s) are accessed indirectly to stay within"
        f" the tool limit: {', '.join(indirect_apps)}. Use"
        f" `{prefix(bridge)}app_tools` (with `server`, optional `filter`, or"
        " `name` for full inputSchema) to inspect their tools, and"
        f" `{prefix(bridge)}app_call` (with `server`, `tool`, `arguments`) to"
        " call them."
    )
  if unavailable:
    note_parts.append(
        "Unavailable MCP app(s) (could not connect at startup):"
        f" {', '.join(f'`{name}`' for name in unavailable)}."
    )
  note = "\n".join(note_parts)
  left = session.time_left()
  minutes = "unlimited" if left is None else int(left // 60)
  (home / "workspace").mkdir(exist_ok=True)
  agent = AGENT.format(
      workdir=session.workdir, minutes=minutes, apps=note, bridge=names_for[bridge]
      if claude else bridge, tool=prefix(bridge)
  )
  if claude:
    (home / "mcp.json").write_text(
        json.dumps(claude_cli.mcp_config(servers, names_for), indent=2),
        encoding="utf-8")
    # the instructions without the header that only agy reads
    (home / "system.md").write_text(
        agent.partition("# System Prompt\n")[2], encoding="utf-8")
    return
  config = home / ".gemini" / "config"
  (config / "agents").mkdir(parents=True, exist_ok=True)
  (config / "mcp_config.json").write_text(
      json.dumps({"mcpServers": servers}, indent=2)
  )
  settings = dict(SETTINGS)
  if DEV_HOMES:
    # the signed-in account route instead of the Gemini API key route
    settings.pop("modelProvider")
  custom = custom_model()
  if custom:
    name, entry = custom
    settings["customModelsConfig"] = {"customModels": {name: entry}}
  (home / ".gemini" / "antigravity-cli").mkdir(parents=True, exist_ok=True)
  (home / ".gemini" / "antigravity-cli" / "settings.json").write_text(
      json.dumps(settings)
  )
  (config / "agents" / "task-agent.md").write_text(agent)


@contextlib.asynccontextmanager
async def work_home():
  """Yields the `HOME` for one task: a fresh folder, or a free signed-in one."""
  global _free_homes
  if DEV_HOMES and engine() == "agy":
    if _free_homes is None:
      _free_homes = asyncio.Queue()
      for path in DEV_HOMES:
        _free_homes.put_nowait(path)
    path = await _free_homes.get()
    try:
      yield pathlib.Path(path)
    finally:
      _free_homes.put_nowait(path)
    return
  with tempfile.TemporaryDirectory(
      prefix="agy-",
      dir=os.environ.get("HOME") or "/tmp",
      ignore_cleanup_errors=True,
  ) as scratch:
    yield pathlib.Path(scratch)


def launch(
    home: pathlib.Path, prompt: str, conversation: str | None
) -> tuple[list[str], bytes | None]:
  """Returns the engine's command line and what goes to its standard input."""
  if engine() == "claude":
    servers = json.loads((home / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    return claude_cli.command(
        str(home / "mcp.json"), (home / "system.md").read_text(encoding="utf-8"),
        list(servers), conversation), prompt.encode()
  prompt_args, stdin = prompt_input(prompt)
  return [
      AGY,
      *prompt_args,
      "--agent",
      "task-agent",
      "--model",
      model_slug(),
      "--output-format",
      "stream-json",
      "--dangerously-skip-permissions",
      *(["--conversation", conversation] if conversation else []),
  ], stdin


async def solve(session: taskbridge.Session) -> str:
  """Runs `agy` on the task and returns the final message.

  A run that stalled, lost its connection before answering, or was rate limited
  is resumed in the same conversation (`resume_wait`).

  Args:
    session: Active task session.

  Returns:
    The final response string from `agy`, or `NO_ANSWER` if none was produced.

  Raises:
    RuntimeError: On unexpected exit without a result or permanent CLI errors.
  """
  name = engine()
  if name == "claude":
    claude_cli.check(os.environ)
  count = 0
  exhausted = ""
  tools = collections.Counter()
  used = 0
  checks = gate.Gate(session)
  compactions = turns = 0  # compactions of the main conversation (plain3)
  spent, costs = 0.0, {}  # dollars, in all and by conversation (plain3)
  paged = flow.paged_mode()
  whole = flow.flow_mode() in ("plain4", "plain5")
  reads = sources.Reads(session, checks, flow.WORK_DIR) if paged else None
  office = apps.Apps(session) if paged else None
  routes = {**documents.routes(checks, reads, whole), **views.routes(checks, reads),
            **(reads.routes() if reads else {}),
            **(register.routes(checks, reads) if whole else {}),
            **(regtools.routes(checks, reads, flow.WORK_DIR) if "register" in flow.p5() else {})}
  async with work_home() as home:
    async with gate.GateRelay(session, checks, routes) as relay:
      relay.paged = paged
      relay.note = office.note if office else None
      await configure(session, relay, home)
      conversations: dict[str, str | None] = {}

      async def turn(
          prompt: str, thread: str = "main", budget_sec: float | None = None
      ) -> str:
        """Sends one prompt to agy and waits until it stops.

        A run that stalled, lost its connection before answering, or was
        rate limited is resumed (`resume_wait`), up to `MAX_RUNS` runs.

        Args:
          prompt: The user prompt for this turn.
          thread: Turns with the same name share one agy conversation;
            another name starts a fresh one.
          budget_sec: agy is stopped once the turn has run this long.

        Returns:
          The text the agent ended with, which is all there is of a
          conversation that does not answer the task.
        """
        nonlocal count, used, exhausted, compactions, turns, spent
        turns += 1
        said = ""
        if exhausted:
          await session.log(f"{name}: turn not started, quota exhausted: {exhausted}")
          if not session.final_message:
            raise RuntimeError(f"{name} quota exhausted: {exhausted}")
          return said
        conversation = conversations.get(thread)
        first_prompt = prompt
        kept = session.final_message or ""
        ends = None if budget_sec is None else time.monotonic() + budget_sec
        for n in range(MAX_RUNS):
          if ends is not None and ends - time.monotonic() < 60:
            break
          # numbered across turns, so a later turn never overwrites a stream
          index = count
          count += 1
          stream = (ClaudeStream if name == "claude" else Stream)(
              session, thread, kept)
          pidfile = home / f"agy{index}.pid"
          env = relay.env({
              **os.environ,
              "HOME": str(home),
              "AGY_PID": str(pidfile),
              "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
          })
          if name == "claude":
            env = claude_cli.environment(env)
          command, stdin = launch(home, prompt, conversation)
          # the shell writes its pid and then becomes the CLI, so Watch can
          # signal its process group
          argv = [
              "/bin/sh",
              "-c",
              'echo $$ > "$AGY_PID"; exec "$0" "$@"',
              *command,
          ]
          watch = Watch(stream, pidfile)
          watcher = asyncio.create_task(watch.run())
          timer = (
              asyncio.create_task(expire(pidfile, ends - time.monotonic()))
              if ends is not None
              else None
          )
          try:
            done = await taskbridge.run_process(
                argv,
                session,
                env=env,
                cwd=str(home / "workspace"),
                stdin=stdin,
                on_line=stream.feed,
                sanitize=redact,
                stop_before_sec=STOP_BEFORE_SEC,
                log_prefix=f"{name}: ",
            )
          finally:
            watcher.cancel()
            if timer:
              timer.cancel()
          expired = ends is not None and time.monotonic() >= ends
          run = stream.finish(done, expired or watch.stalled)
          tools.update(run["tools"])
          await session.log(run_line(index, run, name) + f" exit={done.code}"
                            + (f" stderr={run['stderr']}" if run["stderr"] else ""))
          said = (run["response"] or "").strip() or (
              run["texts"][-1] if run["texts"] else said)
          cost = run.get("total_cost_usd")
          if paged and cost is not None:
            # the CLI's figure covers the whole conversation so far
            talk = run["conversation"] or conversation
            step = cost - costs.get(talk, 0.0)
            step = step if step >= 0 else cost
            costs[talk] = cost
            spent += step
            await session.log(f"cost: turn {turns} ({thread}), run {index}, ${step:.2f};"
                              f" task so far ${spent:.2f}")
          if paged and is_main(thread):
            for event in stream.compactions:
              compactions += 1
              tokens = lambda n: "unknown" if n is None else f"{n:,}"
              await session.log(
                  f"compaction: number {compactions}, in run {index}, trigger"
                  f" {event['trigger']}, tokens {tokens(event['before'])} before,"
                  f" {tokens(event['after'])} after")
          if stream.tail:
            await asyncio.to_thread(keep_stream, b"".join(stream.tail), index, thread)
          usage = run["usage"]
          if usage:
            cached = usage.get("cache_read_tokens", 0)
            used += (usage.get("input_tokens", 0) + cached
                     + usage.get("output_tokens", 0))
            await session.usage(os.environ["MODEL_NAME"],
                                usage.get("input_tokens", 0) + cached,
                                usage.get("output_tokens", 0), cached)
          if run["status"] == "ERROR":
            run["error"] = run["error"] or run["stderr"] or f"exit={done.code}"
            await session.log(f"{name} error: {run['error'][:1000]}")
          if out_of_quota(run, name):
            exhausted = str(run["error"] or run["stderr"])[:300]
            await session.log(f"{name}: QUOTA EXHAUSTED, stopping without a retry:"
                              f" {exhausted}")
            conversations[thread] = run["conversation"] or conversation
            if not session.final_message:
              raise RuntimeError(f"{name} quota exhausted: {exhausted}")
            return said
          if run["status"] in ("ERROR", "ABNORMAL") and permanent_error(run):
            raise RuntimeError(f"{name} configuration error: {run['error']}")
          conversation = run["conversation"] or conversation
          conversations[thread] = conversation
          wait = resume_wait(run, watch.stalled, n)
          left = session.time_left()
          # resume only with at least two minutes to work before run_process
          # would stop agy
          fresh = bool(
              run["status"] == "ERROR" and BAD_INPUT.search(str(run["error"] or ""))
          )
          if fresh:
            wait = 0
          # a run that failed before agy reported its conversation starts the
          # turn again from the first prompt
          restart = wait is not None and not conversation and not fresh
          if (
              wait is None
              or n + 1 == MAX_RUNS
              or used > flow.TOKEN_GUARD
              or (ends is not None and ends - time.monotonic() < wait + 60)
              or (left is not None and left < wait + STOP_BEFORE_SEC + 120)
          ):
            if run["status"] == "ABNORMAL" or (
                run["status"] == "ERROR" and not session.final_message):
              raise RuntimeError(f"{name} {run['status']}: {run['error']}")
            break
          why = (
              f"was silent for {STALL_SEC // 60} minutes"
              if watch.stalled
              else f"ended on {str(run['error'])[:200]!r}"
          )
          if fresh:
            await session.log(
                f"{name} {why}; the conversation itself is rejected, so this turn"
                " starts over in a fresh one from the files on disk"
            )
            conversation = None
            conversations.pop(thread, None)
            prompt = FRESH_START.format(
                error=str(run["error"] or "")[:160],
                instruction=(
                    first_prompt if session.instruction in first_prompt
                    # a repair prompt alone would lose the task itself
                    else f"{flow.draft_prompt(session.instruction, session.workdir or '')}"
                         f"\n\n{first_prompt}"
                ),
            )
            continue
          if restart:
            await session.log(f"{name} {why} before it started a conversation;"
                              f" starting the turn again in {wait} s")
            await asyncio.sleep(wait)
            prompt = first_prompt
            continue
          await session.log(f"{name} {why}; resuming its conversation in {wait} s")
          await asyncio.sleep(wait)
          prompt = RESUME
        return said

      def read_only(on: bool | str) -> None:
        relay.write_only_in = flow.REVIEWER_DIR if on else ""
        relay.read_shell = on == "strict"

      await flow.Flow(session, checks, turn, lambda: used, lambda: exhausted,
                      reads, lambda: compactions, office, read_only, lambda: spent).run()
  await session.log(f"{name}: {count} run(s), tools {dict(tools)}")
  return session.final_message or NO_ANSWER


def startup() -> str:
  """Describes the configuration; raises ValueError when no task could run with it."""
  name, mode = engine(), flow.flow_mode()
  flow.p5()
  flow.lean.switches()
  if name == "agy":
    return f"engine agy, model {os.environ.get('MODEL_NAME')}, flow {mode}"
  claude_cli.check(os.environ)
  if not os.access(claude_cli.binary(), os.X_OK):
    raise ValueError(f"{claude_cli.binary()} is missing or cannot be run")
  access = "a developer sign-in" if claude_cli.login() else "the evaluator's endpoint"
  return f"engine claude, model {claude_cli.model()} through {access}, flow {mode}"


if __name__ == "__main__":
  try:
    print(f"harness: {startup()}", file=sys.stderr, flush=True)
  except ValueError as problem:
    sys.exit(f"harness: cannot start: {problem}")
  taskbridge.run(solve)
