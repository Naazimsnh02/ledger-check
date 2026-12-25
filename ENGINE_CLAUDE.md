# Claude Code as the engine (developer runs)

`PLE_ENGINE=claude` runs the same harness (stages, relay, task tools, file checks)
on the Claude Code CLI instead of `agy`. Unset, nothing changes: `agy` stays the
engine and `submission.yaml` is not touched.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `PLE_ENGINE` | `agy` | `agy` or `claude`; any other value is refused |
| `PLE_FLOW` | `v2` | `v2` (all stages), `plain` (one work turn, then the file check with at most 2 returns), `plain2` (`plain` with extra working rules and one finish review before the file check) or `plain3` (`plain2` with the additions below); both engines |
| `PLE_REVIEW` | on | `0` leaves the finish review out of `plain2` and `plain3` |
| `PLE_LOG_READ_CHARS` | `20000` | characters of each file or document read that reach the log. The evaluator's own record stops at 20,000; above that the rest goes out as `read <path>: characters a-b` log lines. The run log is bounded, so a very high value can push other lines out |
| `CLAUDE_BIN` | `/opt/harness/bin/claude` | the CLI |
| `CLAUDE_MODEL` | `claude-opus-5-5` | `--model` |
| `CLAUDE_EFFORT` | `high` | `--effort` |
| `CLAUDE_CONFIG_HOME` | unset | signed-in config folder, given to the CLI as `CLAUDE_CONFIG_DIR` |
| `INSTALL_CLAUDE=1` or `PLE_ENGINE=claude` | unset | at install time: `install.sh` also installs the CLI |
| `CLAUDE_VERSION` | `2.1.358` | at install time: the version to install |

`MODEL_NAME` must still be set; token use is reported under that name.

## `PLE_FLOW=plain3`

- Tool results stay under 19,000 characters, below the 20,000 at which the evaluator's
  record of a result stops. A shortened one ends with `[SHORTENED: showed ... Next part:
  <call>]`. The switch for the tools is `TASK_PAGED=1`, set in the bridge's environment.
  An app server that the CLI calls directly keeps its `structuredContent` whole.
- `sources.py` notes what `read_file`, `read_document` and `view` delivered of each source
  file (`/tmp/ple/reads.json`). The review starts with what was never shown. Reads by shell
  commands are not tracked.
- The agent keeps `/tmp/ple/record.csv`; the task's text is in `/tmp/ple/brief.md`. Log
  lines: `sources:`, `record:`, `compaction:`.
- A `system` event with subtype `compact_boundary` in the stream counts as a compaction.
  After that turn, a turn in the same session has the agent reread its record (at most 2 per
  task). `agy` has no known event for this, so nothing is detected there.
- Not yet seen in a real run: the event on standard output. Its field names
  (`compact_metadata.pre_tokens`, `post_tokens`) come from the CLI's program text; session
  files on disk have `compactMetadata.preTokens`, and both are read.

## Command

The prompt goes to standard input. `<home>` is a fresh folder for each task.

```
claude -p --output-format stream-json --verbose
  --model claude-opus-5-5 --effort high
  --tools ""
  --mcp-config <home>/mcp.json --strict-mcp-config
  --permission-mode dontAsk --allowedTools mcp__task,mcp__<app>,...
  --setting-sources "" --disable-slash-commands
  --append-system-prompt "<text of <home>/system.md>"
  [--resume <session id>]
```

- `--tools ""` removes every built-in tool: shell, files, web, sub-agents. Only the
  relay's MCP servers are left.
- `dontAsk` with those servers allowed never prompts and denies everything else. It is
  used instead of `--dangerously-skip-permissions`, which the CLI refuses as root.
- `mcp.json` has the servers `agy` gets. `system.md` is the `task-agent` text with
  Claude Code's tool names (`mcp__task__shell`). Server names that Claude Code reserves
  or cannot use are changed (`workspace` becomes `app_workspace`).
- Each `thread` has its own session, resumed by the id in the stream.

Environment set by `claude_cli.environment`: updates, telemetry, memory and CLAUDE.md off;
`ENABLE_TOOL_SEARCH=false` (all tool schemas up front);
`CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS=0` (a tool call over 2 minutes would otherwise move to
the background); `MAX_MCP_OUTPUT_TOKENS=100000`. Inherited `ANTHROPIC_*`, `CLAUDE_CODE_*`
(except `CLAUDE_CODE_OAUTH_TOKEN`) and other providers' API keys are removed, because an
API key would take precedence over the subscription.

## Sign-in on a Linux host

1. On the host, once: `CLAUDE_CONFIG_DIR=/srv/claude-config claude auth login`.
2. Mount that folder into the serve container, **writable** (the CLI refreshes its login
   and saves its sessions there), readable by the container's user.
3. Set `CLAUDE_CONFIG_HOME` to the mounted path.

The harness never reads, copies or prints the sign-in. Tasks may share the folder. Without
`CLAUDE_CONFIG_HOME`, a `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) also works
according to the documentation, and takes precedence over the folder if both are set.

## Limits and errors

- A run that fails on a usage limit, rate limit, 429 or quota logs `QUOTA EXHAUSTED`,
  is not retried, and no later turn of that task starts. With no text from the agent yet
  the task ends in an error; otherwise it ends with what is on disk. **Leave runs with
  that log line out of any score comparison.**
- `agy` does the same for "Individual quota reached" only; its other rate limits are still
  waited out.
- The CLI retries short API errors itself (up to 10 times, logged as `API retry`) before
  the harness sees a failure. Server and connection errors after that are resumed.
- `session cost` in the log is the CLI's estimate at list prices, not a bill. It covers
  the whole session, earlier runs included: per thread, take the last figure, do not add.
- A run stopped before its closing totals reports the sum of its messages' token counts,
  which may be low for output.

## What was verified

Real calls (Windows laptop, CLI 2.1.358, subscription sign-in, effort `low`):

- the command above as built by the harness, with the real `task_mcp.py` and a stand-in
  relay: only the six task tools were offered, one `shell` call worked, and the parser read
  text, tool count, tokens and cost;
- `--resume` with the session id: the context was kept, tokens are per run, cost adds up;
- `--resume` with an unknown id: the error that makes the harness start the turn afresh.

Unit tests only (`tests/test_engine_claude.py`, `tests/test_flow_stages.py`): quota stop
and service errors (wording from Claude Code's error documentation, not a recorded limit),
restart after a lost session, app servers, environment, plain flow, unchanged `agy` command.

Not run at all: anything on Linux or in a container, the install block, `CLAUDE_CONFIG_HOME`
with a real folder, task apps over HTTP, page images through `view`, effort `high`, a real
task.

## Known risks

- Session transcripts, which contain task text, are saved by the CLI under
  `<config folder>/projects/`. Resuming needs them. The harness writes nothing there itself.
- Several tasks on one sign-in share its usage limits and refresh one login. Concurrent
  refresh was not tested; start with few tasks at once.
- Claude Code's own system prompt stays in place under ours (`--append-system-prompt`).
- The binary is about 330 MB. Stream format and flags can change with another version.
- Check that the subscription's terms allow the planned automated use.
