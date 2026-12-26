# Ledger-Check

Ledger-Check is an agent harness for the Kaggle competition "Google - Agent Harness on
Physical-Engineering's Last Exam" (PLE). It runs an unmodified coding-agent CLI on an
engineering task, has it keep a record of requirements and open points, and checks the
files it delivers before the task is closed.

The submitted configuration is `google-cloud/claude-opus-5-5` through Claude Code with
the default flow (`plain4`).

## Results

29 public dev tasks, Claude Opus 5.5 at high effort, judged by Claude Opus 5.5 (the
kit's default judge). Cost is computed from tokens at the competition's locked prices.

| Configuration | Mean score | Cost per task |
|---|---:|---:|
| Hosts' stock Claude Code + Opus 5.5 (public leaderboard) | 0.551 | $17.30 |
| Baseline: one work turn and a file check | 0.528 | $5.05 |
| **Submitted flow** (46 runs, each task weighted equally) | **0.585** | $7.91 |
| Submitted flow, the committed `artifacts/` (first valid run per task) | 0.589 | |

Mean runtime of the submitted flow is 33 minutes a task.

Two pipe-routing tasks account for the gain. The agent read a 2 mm clash tolerance as
room to design with, and built joints that overlap by 1 mm; the grader allows no
overlap. Two general rules (a tolerance is for checking, never for designing into; an
interference check counts any overlap above zero as a failure) took those tasks from 0
to 0.91 and 0.96. On the other 27 tasks the submitted flow is level with the baseline
(0.559 against 0.567). The Kaggle writeup has the failure analysis, the ablations and a
comparison with Gemini 4 Neon and Gemini 4 Hydrogen on five matched tasks.

These are dev-set measurements. Official re-scoring and hidden-test results may differ.

## How it works

The default flow is one long conversation with bounded checks and repairs after it.

1. **Survey.** Code lists the task's files, office apps and installed software and puts
   the summary in the first prompt.
2. **Work.** The agent does the task through shell, file, document and page-view tools,
   under short general rules. It keeps a record of requirements, decisions and open
   points, and writes a script that checks the saved files against the hard
   requirements.
3. **Gate.** The harness reruns that script and reads the record. While a check fails or
   a point that matters is unsettled, the agent is sent back, a limited number of times.
   A revision that loses or breaks a file is rolled back.
4. **File check.** The harness opens every file the task asks for and sends the agent
   back when one is missing or unreadable (at most twice).

The engine reaches the task only through an MCP relay, so the harness sees every tool
call: it marks shortened reads with what was shown and how to get the rest, and lists
source files that were never opened. Reads made inside the agent's own scripts are not
tracked. When the engine compacts a long conversation, the harness has the agent reread
its record. A 60M-token guard, checked between turns, stops new turns short of the
competition's 100M cap; it cannot stop a call in progress.

The engine follows from `model_api` in `submission.yaml`: Claude Code for Claude models,
the Antigravity CLI otherwise. `install.sh` installs both (Claude Code 2.1.358,
Antigravity CLI 1.5.21).

## Run it with the competition kit

You need the [PLE kit](https://github.com/google-research/ple) with `uv` and Docker,
and access to the dev tasks. From the kit's folder, with this repo checked out next
to it:

```bash
uv run python -m kit check ../ledger-check --cancel-test    # build, smoke and cancel tests
uv run python eval/run.py ../ledger-check                   # run the dev tasks (calls the model)
uv run python -m kit artifacts ../ledger-check              # validate the committed artifacts/
```

On this commit `kit check` ends `ready to submit` and `kit artifacts` reports 29 of 29
dev tasks usable.

Unit tests, from this folder (Python 3.12; `python-docx` is needed by one test file
only):

```bash
pip install -r requirements.txt python-docx
python -m unittest discover -s tests -t .
```

334 tests pass and 1 is skipped (it replays saved development runs that are not in the
repo).

## Settings

| Setting | Default | Purpose |
|---|---|---|
| `model_api` (`submission.yaml`) | `google-cloud/claude-opus-5-5` | The declared model; it also selects the engine |
| `PLE_FLOW` | `plain4` | The flow, see the table below |
| `CLAUDE_EFFORT` | `high` | Reasoning effort for Claude Code |
| `AGY_EFFORT` | `medium` | Reasoning effort for the Antigravity CLI; no effect on Claude models |

In evaluation the harness uses only the endpoint and key the evaluator supplies.
[ENGINE_CLAUDE.md](ENGINE_CLAUDE.md) documents the Claude engine and the remaining
settings. The development-only settings (`PLE_CLAUDE_LOGIN`, `AGY_DEV_HOMES`,
`PLE_DRAFT_SAVE_DIR`, `PLE_DRAFT_LOAD_DIR`) are unset in `submission.yaml` and must
stay unset in evaluation.

## Flows and the names used in the writeup

The writeup names each version by what it adds. The code, the run folders and
`artifacts/manifest.json` use the short labels.

| Name in the writeup | `PLE_FLOW` | What it adds |
|---|---|---|
| Baseline | `plain` | One work turn, then the file check |
| + Working rules and a finish review | `plain2` | General working rules and one review turn in the same conversation |
| + Requirements file and model-written checks | `plain3` | A record file, shortened reads marked, unread sources listed, a reread after compaction, and a check script the agent writes and the harness reruns |
| **Submitted:** + verification rules and delivery checks | `plain4` (default) | The record and check script of `plain3`, a gate decided by code in place of the review, the two routing rules, an office-app survey and delivery checks |
| Sealed audit (not submitted) | `lean` | A requirements list written before the work by a separate read-only conversation, an audit against it and one repair turn |

`plain5` (switchable extra rules and tools) and `v2` (a staged pipeline) are earlier
experiments kept for regression tests.

## Layout

| Path | Purpose |
|---|---|
| `submission.yaml`, `install.sh`, `requirements.txt` | Competition configuration and build |
| `serve.py`, `harness.py` | The server; `harness.py` is a thin entry point that starts it |
| `taskbridge.py`, `task_mcp.py`, `gate.py` | Evaluator protocol and the MCP relay |
| `claude_cli.py` | How Claude Code is called |
| `flow.py`, `stages.py` | The flows and the rules given to the agent |
| `documents.py`, `views.py`, `clauses.py`, `installed.py`, `apps.py` | Readers for documents, drawings, standards, software and office apps |
| `sources.py`, `shellreads.py`, `dropped.py` | Tracking of what was read and what was cut |
| `checks.py`, `doubts.py`, `register.py`, `lint.py`, `deliverables.py` | Checks on the record and the delivered files |
| `lean.py`, `plain5.py`, `replay.py` and the rest | Other flows and development tools |
| `tests/` | Unit tests |
| `artifacts/` | Dev-set outputs and `manifest.json` |

## Reproducibility and limits

- `artifacts/` holds the first valid run of each dev task on the submitted flow. The
  runs used the kit's `--url` mode, so the manifest records no harness tree. Since
  those runs this repo gained the optional `lean` flow (off by default) and small
  changes to shared code, including a crash fix.
- Development runs used Claude Code and the Antigravity CLI through subscription
  sign-ins. Four runs on three tasks went through the competition container with a
  supplied key.
- The agent writes its own check script, so a misreading it holds can pass its own
  check. That is the main finding of the writeup, and the reason the routing rules are
  stated in the prompt.
- File checks open the formats they support; other formats and very large files get a
  presence check only.
- Repeated runs of one task differ by 0.04 on average, and by up to 0.19.
- No rule or prompt names a task, and no grader is read. One optional unit test replays
  a saved run of a named dev task.

## Credits and licence

Apache License 2.0, see [LICENSE](LICENSE). The harness builds on the hosts' sample
submission in [google-research/ple](https://github.com/google-research/ple) and on two
public Apache-2.0 entries, [kuotunyu/ple-agy-harness](https://github.com/kuotunyu/ple-agy-harness)
and [abdurmasood/ple](https://github.com/abdurmasood/ple). [NOTICE](NOTICE) lists what
was taken from each and what was changed. Claude Code and the Antigravity CLI are
downloaded at build time under their own terms.
