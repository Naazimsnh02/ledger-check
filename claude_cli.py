"""Claude Code CLI (`claude`), the engine for Claude models: its command line,
environment and MCP configuration. `serve.py` runs it and reads its stream. See
ENGINE_CLAUDE.md.

Two modes. By default the CLI calls the declared model (`MODEL_NAME`) through the
endpoint and key that the evaluator supplies, and nothing else. For developer runs
only, `PLE_CLAUDE_LOGIN=1` uses a signed-in subscription and `CLAUDE_MODEL`.

The CLI runs headless with no built-in tools: like agy, it reaches the task only
through the MCP servers of the local relay.
"""

from __future__ import annotations

import os
import re
from typing import Any, Mapping

# Server names that Claude Code keeps for itself; it skips a configured server
# that has one of them.
RESERVED = {"workspace", "claude-in-chrome", "computer-use", "claude_preview",
            "claude_browser", "claude-artifacts", "ide"}
# What the evaluator supplies for a Claude model (the kit's docs/models.md).
SUPPLIED = ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY")
# Every variable that may hold a credential of a model.
SECRETS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
           "GEMINI_API_KEY", "MODEL_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY")
# The CLI's names for the models it picks itself, for example for a side task.
_ALIASES = ("ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_DEFAULT_FABLE_MODEL",
            "CLAUDE_CODE_SUBAGENT_MODEL")
# Inherited variables that would move the run to another account, model or
# endpoint, or into an endless wait for a usage limit.
_DROP = re.compile(r"^(?:ANTHROPIC_|CLAUDE_CODE_(?!OAUTH_TOKEN$)|CLAUDECODE$|CLAUDE_CONFIG_DIR$|"
                   r"(?:GEMINI|MODEL|OPENAI|GOOGLE)_API_KEY$)")


def login(env: Mapping[str, str] | None = None) -> bool:
  """True for a developer run on a signed-in subscription."""
  return (os.environ if env is None else env).get("PLE_CLAUDE_LOGIN") == "1"


def is_claude(name: str) -> bool:
  """Whether a declared model is a Claude model, by the kit's own rule."""
  return name.startswith("claude")


def check(env: Mapping[str, str]) -> None:
  """Raises ValueError when the CLI could not reach the declared model."""
  if login(env):
    return
  hint = "; PLE_CLAUDE_LOGIN=1 is the developer mode that uses a sign-in instead"
  missing = [name for name in ("MODEL_NAME", *SUPPLIED) if not (env.get(name) or "").strip()]
  if missing:
    raise ValueError(f"the claude engine needs {', '.join(missing)}, which the evaluator"
                     f" sets for a Claude model{hint}")
  if not is_claude(env["MODEL_NAME"]):
    raise ValueError(f"the claude engine cannot run the declared model"
                     f" {env['MODEL_NAME']!r}{hint}")


def model() -> str:
  """The declared model; in a developer run on a sign-in, `CLAUDE_MODEL`."""
  if login():
    return os.environ.get("CLAUDE_MODEL") or "claude-opus-5-5"
  return os.environ["MODEL_NAME"]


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
  """Turns agy's `mcpServers` entries into Claude Code's.

  The task tools run as a child of the CLI: its credentials are blanked for them.
  """
  out = {}
  for name, entry in servers.items():
    new: dict[str, Any] = {"timeout": entry["timeoutSeconds"] * 1000, "alwaysLoad": True}
    if "serverUrl" in entry:
      new.update(type="http", url=entry["serverUrl"])
    else:
      new.update(type="stdio", command=entry["command"], args=entry["args"],
                 env={**dict.fromkeys(SECRETS, ""), **entry["env"]})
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
  """The CLI's environment: the evaluator's endpoint and key, or the sign-in.

  Without `PLE_CLAUDE_LOGIN=1` the CLI keeps its files in `HOME`, a fresh folder
  for each task, so no earlier sign-in or setting is found.
  """
  env = {k: v for k, v in base.items() if not _DROP.match(k)}
  if login(base):
    if base.get("CLAUDE_CONFIG_HOME"):
      env["CLAUDE_CONFIG_DIR"] = base["CLAUDE_CONFIG_HOME"]
  else:
    check(base)
    env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    env.update({name: base[name] for name in SUPPLIED})
    # the key works for the declared model alone; any other gets a 403
    env.update(dict.fromkeys(_ALIASES, base["MODEL_NAME"]))
    # else the CLI drops a stream that is silent for some minutes (docs/models.md)
    env["API_FORCE_IDLE_TIMEOUT"] = "0"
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
