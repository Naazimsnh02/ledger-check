"""Claude Code CLI (`claude`) as the second engine: its command line, environment
and MCP configuration. `serve.py` runs it and reads its stream; the default
engine stays `agy`. See ENGINE_CLAUDE.md.

The CLI runs headless with no built-in tools: like agy, it reaches the task only
through the MCP servers of the local relay.
"""

from __future__ import annotations

import os
import re
from typing import Any

# Server names that Claude Code keeps for itself; it skips a configured server
# that has one of them.
RESERVED = {"workspace", "claude-in-chrome", "computer-use", "claude_preview",
            "claude_browser", "claude-artifacts", "ide"}
# Inherited variables that would move the run off the signed-in subscription, to
# another model or endpoint, or into an endless wait for a usage limit.
_DROP = re.compile(r"^(?:ANTHROPIC_|CLAUDE_CODE_(?!OAUTH_TOKEN$)|CLAUDECODE$|CLAUDE_CONFIG_DIR$|"
                   r"(?:GEMINI|MODEL|OPENAI|GOOGLE)_API_KEY$)")


def model() -> str:
  return os.environ.get("CLAUDE_MODEL") or "claude-opus-5-5"


def binary() -> str:
  return os.environ.get("CLAUDE_BIN") or "/opt/harness/bin/claude"


def server_names(names: list[str]) -> dict[str, str]:
  """Maps each MCP server's name to the one Claude Code is given for it.

  Claude Code allows letters, digits, `_` and `-` in a tool name and replaces the
  rest, and it skips servers with a reserved name.
  """
  out: dict[str, str] = {}
  for name in names:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", name) or "app"
    if safe.lower() in RESERVED:
      safe = f"app_{safe}"
    base, n = safe, 1
    while safe in out.values():
      n += 1
      safe = f"{base}_{n}"
    out[name] = safe
  return out


def mcp_config(servers: dict[str, dict[str, Any]], names: dict[str, str]) -> dict[str, Any]:
  """Turns agy's `mcpServers` entries into Claude Code's."""
  out = {}
  for name, entry in servers.items():
    new: dict[str, Any] = {"timeout": entry["timeoutSeconds"] * 1000, "alwaysLoad": True}
    if "serverUrl" in entry:
      new.update(type="http", url=entry["serverUrl"])
    else:
      new.update(type="stdio", command=entry["command"], args=entry["args"],
                 env=entry["env"])
    out[names[name]] = new
  return {"mcpServers": out}


def command(config: str, system: str, servers: list[str],
            conversation: str | None = None) -> list[str]:
  """The CLI's argument list; the prompt goes to its standard input.

  `dontAsk` with the task's servers allowed never prompts, denies anything else,
  and works as root, where the CLI refuses `--dangerously-skip-permissions`.
  """
  return [
      binary(), "-p",
      "--output-format", "stream-json", "--verbose",
      "--model", model(),
      "--effort", os.environ.get("CLAUDE_EFFORT") or "high",
      "--tools", "",
      "--mcp-config", config, "--strict-mcp-config",
      "--permission-mode", "dontAsk",
      "--allowedTools", ",".join(f"mcp__{s}" for s in servers),
      "--setting-sources", "",
      "--disable-slash-commands",
      "--append-system-prompt", system,
      *(["--resume", conversation] if conversation else []),
  ]


def environment(base: dict[str, str]) -> dict[str, str]:
  """The CLI's environment: signed in through `CLAUDE_CONFIG_HOME`."""
  env = {k: v for k, v in base.items() if not _DROP.match(k)}
  config = base.get("CLAUDE_CONFIG_HOME")
  if config:
    env["CLAUDE_CONFIG_DIR"] = config
  env.update({
      "DISABLE_AUTOUPDATER": "1",
      "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
      "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
      "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
      # every tool's schema up front, as with agy
      "ENABLE_TOOL_SEARCH": "false",
      # a tool call over two minutes would otherwise move to the background
      "CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS": "0",
      # The harness clips results itself. A result over this limit goes to a
      # local file, which the agent has no tool to open.
      "MAX_MCP_OUTPUT_TOKENS": "100000",
  })
  return env
