# Claude Code as the engine

The same harness (stages, relay, task tools, file checks) runs on the Claude Code CLI when
the declared model (`MODEL_NAME`) starts with `claude`, and on `agy` otherwise.
`PLE_ENGINE` overrides this. `install.sh` installs both CLIs.

## Two modes

| | Competition (default) | Developer: `PLE_CLAUDE_LOGIN=1` |
|---|---|---|
| Access | `ANTHROPIC_BASE_URL` and `ANTHROPIC_API_KEY`, as the evaluator sets them | sign-in in `CLAUDE_CONFIG_HOME`, or `CLAUDE_CODE_OAUTH_TOKEN` |
| Model | `MODEL_NAME`, also for the CLI's own side tasks; `CLAUDE_MODEL` is ignored | `CLAUDE_MODEL` |
| Removed | every other `ANTHROPIC_*` and `CLAUDE_CODE_*`, any sign-in, other keys | every `ANTHROPIC_*`, `CLAUDE_CODE_*` but the token, other keys |
| Added | `API_FORCE_IDLE_TIMEOUT=0`, as the kit's docs/models.md advises | nothing |
| The CLI's files | in `HOME`, a fresh folder for each task | in `CLAUDE_CONFIG_HOME` |
| Rate limit (429) | waited out, like a server error | ends the task: `QUOTA EXHAUSTED` |

`serve.py` prints engine, model, access and flow when it starts. With a missing variable or
CLI it exits at once with `harness: cannot start: ...`. In both modes the task tools, which
are children of the CLI, get blank credentials, and known keys are cut from logs and kept
streams.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `PLE_ENGINE` | by the model | `agy` or `claude`; any other value is refused |
| `PLE_FLOW` | `plain4` | `v2` (all stages), `plain` (one work turn, then the file check with at most 2 returns), `plain2` (`plain` with extra working rules and one finish review before the file check), `plain3` (`plain2` with the additions below), `plain4` (`plain3`'s tools and check script with a gate on the agent's record in place of the review, see below) or `plain5` (`plain4` with further rules and checks behind switches, see below) or `lean` (`plain` with a few rules and a separate checker, see below); both engines |
| `PLE_REVIEW` | on | `0` leaves the finish review out of `plain2` and `plain3`. `plain4` has none unless this is `1` |
| `PLE_MAX_GATE_TURNS` | `2` | `plain4`: most turns sent because the record leaves something unsettled. The second starts only within the budget |
| `PLE_LEAN_AUDIT`, `PLE_LEAN_REPAIR` | on | `lean`: `0` turns off the checker with all that follows from it, or only the repair turn. Another `PLE_LEAN_` name stops the run |
| `PLE_P5_<NAME>` | on | `plain5`: `0` turns one switch off; the names are in `plain5.py`. An unknown name stops the run. The limits given below for `plain4` hold for `plain5` too |
| `PLE_REVIEWER` | off | `plain3`: `1` adds a reviewer in a new conversation after the repairs |
| `PLE_REVIEW2` | off | `plain3`: `1` adds a second finish review when checks still fail after the first |
| `PLE_MAX_REPAIRS` | `3`, in `plain4` `1` | `plain3`, `plain4`: most turns sent because the agent's check script fails |
| `PLE_MAX_FILE_RETURNS` | `2` | `plain3`, `plain4`: most turns sent because a deliverable is missing or broken |
| `PLE_MAX_COMPACT_TURNS` | `2` | `plain3`, `plain4`: most reread turns after compactions |
| `PLE_MAX_UNREAD` | `12` | `plain3`, `plain4`: most unread source files listed in the review or the gate |
| `PLE_TASK_BUDGET_USD` | `12` | `plain3`, `plain4`: soft limit on the task's cost as the CLI reports it. Above it these no longer start: second review, repairs after the first, the reviewer and its findings turn, reread turns after the first. A task can still end above it |
| `PLE_LOG_READ_CHARS` | `20000` | characters of each file or document read that reach the log. The evaluator's own record stops at 20,000; above that the rest goes out as `read <path>: characters a-b` log lines. The run log is bounded, so a very high value can push other lines out |
| `CLAUDE_BIN` | `/opt/harness/bin/claude` | the CLI |
| `PLE_CLAUDE_LOGIN` | unset | `1`: developer mode, see above |
| `CLAUDE_MODEL` | `claude-opus-5-5` | developer mode only: `--model` |
| `CLAUDE_EFFORT` | `high` | `--effort` |
| `CLAUDE_CONFIG_HOME` | unset | developer mode only: signed-in config folder, given to the CLI as `CLAUDE_CONFIG_DIR` |
| `CLAUDE_VERSION` | `2.1.358` | at install time: the version to install |

`MODEL_NAME` must still be set; token use is reported under that name.

## `PLE_FLOW=plain3`

- Tool results stay under 19,000 characters, below the 20,000 at which the evaluator's
  record of a result stops. A shortened one ends with `[SHORTENED: showed ... Next part:
  <call>]`. The switch for the tools is `TASK_PAGED=1`, set in the bridge's environment.
  An app server that the CLI calls directly keeps its `structuredContent` whole.
- `sources.py` notes what `read_file`, `read_document` and `view` delivered of each source
  file (`/tmp/ple/reads.json`), and what a shell command plainly printed (`shellreads.py`).
  The review starts with what was never shown: files the task names first, then those that
  documents already read name, then those that look as if they govern, then the largest gaps. What a script reads is not tracked.
- The agent keeps `/tmp/ple/record.csv`; the task's text is in `/tmp/ple/brief.md`. Log
  lines: `sources:`, `record:`, `compaction:`.
- Check script (`checks.py`): the agent writes `/tmp/ple/checks.py`, which tests every hard
  requirement on the saved files, prints `FAIL | item | requirement | found` lines and ends
  with `CHECKS: <n> run, <m> failed`. The harness runs it (at most 300 s) after the work and
  after each later turn that changed the files or the script. While it fails, the agent is
  sent back. A turn after which the script, as it is now, reports more failures than before,
  or after which a file no longer opens, is undone. An earlier version of the script never
  undoes a turn; its result is logged. When checks failed and a changed script reports none
  because it dropped them, they are quoted back in a repair turn. Lines that look like
  exemptions are quoted back once. A missing script never blocks delivery. Log:
  `checks:`.
- First prompt: the installed tools, and what the apps hold (`apps.py`, read-only calls, at
  most 120 s and 200 calls; the whole list is in `/tmp/ple/apps.txt`). A record read through
  the relay gets a line with its comment and attachment counts. Log: `apps:`.
- The review also gets possible defects found by `lint.py`. Log: `lint:`.
- A deliverable that exists only in a temporary folder is a file problem.
- `PLE_REVIEWER=1`: the reviewer gets the brief, the sources and the deliverables. The
  agent's files in `/tmp/ple` are moved away meanwhile, `write_file` and app tools that
  change something are refused, and its edits by shell are undone. Its findings
  (`/tmp/ple/findings.md`) go to the agent, whose changes the check script judges. It needs
  a deliverable on disk. Log: `reviewer:`.
- `budget:` lines say which turn was left out because of the cost.
- `cost:` lines give the CLI's list-price estimate for each run and the task so far.
- Most turns with the defaults: 1 work, 2 reread, 1 review, 3 repair, 2 file returns.
- A `system` event with subtype `compact_boundary` in the stream counts as a compaction.
  After that turn, a turn in the same session has the agent reread its record (at most 2 per
  task). `agy` has no known event for this, so nothing is detected there.
- Not yet seen in a real run: the event on standard output. Its field names
  (`compact_metadata.pre_tokens`, `post_tokens`) come from the CLI's program text; session
  files on disk have `compactMetadata.preTokens`, and both are read.

## `PLE_FLOW=plain4`

As `plain3`, with these differences:

- No finish review. After the work, and after a reread turn, `doubts.py` reads the doubt and
  assumption rows of `/tmp/ple/record.csv` (extra columns `touches`, `settled_by`, `redone`,
  `needed`, `id`, `depends_on`). A doubt that touches a hard requirement or the final decision
  must have the status `settled` (with a source or a computation), `not on file` (with the
  quoted rule, `needed` and `redone`, and no number that depends on it still in use) or
  `conflict` (with the quoted rule of precedence). An open one blocks the finish, as does a
  contradicted assumption with an empty `redone` or a number with a conditional status. A
  doubt that touches neither may stay open.
- `list_clauses` (`register.py`) lists a document's numbered clauses, headings, list items and
  labelled rows. The record's `governing` rows name the documents that govern the work and the
  parts that apply. Only a listed id inside such a part blocks the finish when no requirement
  row names it. When there is no governing row although there are source documents, the agent
  is asked once.
- The gate turn quotes at most 40 rows and 25 ids. The first one also carries the
  findings of the check script and of `lint.py` and the unread sources, which do not cause a
  gate turn on their own. When its changes are undone, the record is put back with the files.
  Log: `gate:`.
- Reads end with a count of what the text leaves out (`dropped.py`), and `include` shows it in
  place. A file counts as shown only when that was fetched too. The switch for the tools is
  `TASK_WHOLE=1`, beside `TASK_PAGED=1`.
- Possible exemptions in the check script are quoted only in a turn that has another reason.
- A floating-point epsilon of at most 1e-6 in the check script is not quoted as an exemption.
- Most turns with the defaults: 1 work, 2 reread, 2 gate, 1 repair, 2 file returns.

## `PLE_FLOW=lean`

`plain`'s work turn with the rules in `lean.py`, the survey of tools and apps, the paged
reader of `plain3` and the check for files left in a temporary folder. No record, no check
script, no review by the agent itself. Around the work turn:

1. Before it, the thread `checker` writes down what the brief asks for: files, places where
   something must appear, deciding points with their source, and what is out of scope. The
   harness validates the JSON, keeps it in memory, in the log and in `PLE_DRAFT_SAVE_DIR`
   (`lean_list.json`), and removes the file. Without a usable list the run goes on as `plain`.
2. After it, a program looks for the listed files and labels (`lean.look`).
3. `checker` compares the files with its list and reports at most five defects, each with a
   quotation. While it works its tools only read (`readonly.py` for the shell).
4. The agent gets one turn on the defects and misses. The files are put back when one is
   lost or broken, or when more labels are missing than before.

Then come the file rounds of `plain`. Every step writes a `lean:` line to the log.

## `PLE_FLOW=plain5`

As `plain4`, with further rules and checks (`plain5.py`). Each has a switch `PLE_P5_<NAME>`;
with all of them at `0` the first prompt is that of `plain4`. `stages.P5_NAMES` lists the rule
blocks and `stages.p5_block(name)` gives one by itself, for a replay turn.

- `SETTLED`: the gate looks up what a settled doubt quotes (`quotes.py`). Words that stand in
  no opened file, or only in a file that was searched by keyword, block the finish. What code
  cannot look up is named in the gate turn and the log (`quotes:`) and does not block.
- `REGRESS`: checks of the earlier script that passed before a change and fail after it go
  back once, by at most one repair turn above `PLE_MAX_REPAIRS`.
- `READING`: a keyword search does not count as a read of a source file.
- `REGISTER`: the tools `register_rows` and `compare_register` (`regtools.py`), given to the
  bridge by `TASK_REGISTER=1`.
- `ONFILE` and `TRIGGERS` drop findings of the gate that had no cause in the work.
- The other switches are rules alone.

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
the background); `MAX_MCP_OUTPUT_TOKENS=100000`; and what the mode adds and removes. In
developer mode the API key goes because it would take precedence over the subscription.

## Sign-in on a Linux host (developer mode)

1. On the host, once: `CLAUDE_CONFIG_DIR=/srv/claude-config claude auth login`.
2. Mount that folder into the serve container, **writable** (the CLI refreshes its login
   and saves its sessions there), readable by the container's user.
3. Set `PLE_CLAUDE_LOGIN=1`, and `CLAUDE_CONFIG_HOME` to the mounted path.

The harness never reads, copies or prints the sign-in. Tasks may share the folder. Without
`CLAUDE_CONFIG_HOME`, a `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) also works
according to the documentation, and takes precedence over the folder if both are set.

## Limits and errors

- In developer mode a run that fails on a usage limit, rate limit, 429 or quota logs `QUOTA EXHAUSTED`,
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

The CLI against a stand-in endpoint on the same machine (Windows, 2.1.358, no model, all
other addresses blocked), competition mode: it ran without a sign-in on the supplied
endpoint and key, asked for the declared model alone, and called a tool; the tool server's
process had no key; no file held the key; a 403 ended the run.

Unit tests only (`tests/test_engine_claude.py`, `tests/test_flow_stages.py`): quota stop
and service errors (wording from Claude Code's error documentation, not a recorded limit),
restart after a lost session, app servers, environment, plain flow, unchanged `agy` command.

Competition mode on Linux: `kit check --cancel-test --rebuild` passes on the submitted
commit (build with the install block, model, listen, smoke, MCP and cancel), and four
full dev-task runs on three tasks went through the competition container and the kit's
proxy with a supplied key.

## Known risks

- Session transcripts, which contain task text, are saved by the CLI under
  `<config folder>/projects/`. Resuming needs them. The harness writes nothing there itself.
- Several tasks on one sign-in share its usage limits and refresh one login. Concurrent
  refresh was not tested; start with few tasks at once.
- Claude Code's own system prompt stays in place under ours (`--append-system-prompt`).
- The binary is about 330 MB. Stream format and flags can change with another version.
- Subscription sign-in is a development convenience only; evaluation uses the supplied
  endpoint and key.
