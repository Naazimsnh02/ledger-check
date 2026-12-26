# ledger-check

A PLE harness around an unmodified coding CLI, which follows from `model_api` in
`submission.yaml`: Claude Code (`claude`) for Claude models, the Antigravity CLI (`agy`)
otherwise. Both are installed. Declared now: Claude Opus 5.5.

1. **Work:** the agent does the task through shell, file, document and page-view
   tools, under short general rules. It keeps a record of requirements and open points and
   writes a script that checks the saved files.
2. **Gate:** the harness runs that script and reads the record, and returns the agent a
   limited number of times for what fails or is unsettled.
3. **File check:** the harness opens every file the task asks for and returns the
   agent when one is missing or unreadable (at most twice).

`flow.py` holds the stages, `stages.py` the rules; `PLE_FLOW` picks another flow than this
one (`plain4`). ENGINE_CLAUDE.md has all settings. No task is named anywhere, and no grader is read.

## Version names

The writeup names each version by what it adds. The code, the run folders and
`artifacts/manifest.json` use the short working labels below.

| Name in the writeup | `PLE_FLOW` | What it adds |
|---|---|---|
| Baseline | `plain` | One work turn, then the file check |
| + Requirements file | `plain2` | A requirements and decisions file, reread after a compaction; shortened reads marked; unread sources listed |
| + Model-written checks | `plain3` | A check script written by the model and rerun by the harness (abandoned) |
| + Verification rules and delivery checks (submitted) | `plain4` (default) | General rules (design to zero overlap, open every app comment), a check script the agent writes and the harness reruns, an office-app survey and file delivery checks |
| + Sealed audit | `lean` | A requirements list sealed before the work, an audit against it and one repair turn |

Settings for development runs only (unset in evaluation): `PLE_DRAFT_SAVE_DIR`
saves the result, `PLE_DRAFT_LOAD_DIR` restores it so that it can be judged again
without running the model, and `AGY_DEV_HOMES` lists home folders where the CLI is
signed in. Two servers must never share one of those folders. `PLE_CLAUDE_LOGIN=1` runs
Claude Code on a signed-in subscription instead of the evaluator's endpoint.
