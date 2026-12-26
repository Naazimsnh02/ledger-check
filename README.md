# ledger-check

A PLE harness around an unmodified coding CLI, which follows from `model_api` in
`submission.yaml`: Claude Code (`claude`) for Claude models, the Antigravity CLI (`agy`)
otherwise. Both are installed. Declared now: Gemini 4 Neon at medium effort.

1. **Work:** the agent does the task through shell, file, document and page-view
   tools, under short general rules. It keeps a record of requirements and open points and
   writes a script that checks the saved files.
2. **Gate:** the harness runs that script and reads the record, and returns the agent a
   limited number of times for what fails or is unsettled.
3. **File check:** the harness opens every file the task asks for and returns the
   agent when one is missing or unreadable (at most twice).

`flow.py` holds the stages, `stages.py` the rules; `PLE_FLOW` picks another flow than this
one (`plain4`). ENGINE_CLAUDE.md has all settings. No task is named anywhere, and no grader is read.

Settings for development runs only (unset in evaluation): `PLE_DRAFT_SAVE_DIR`
saves the result, `PLE_DRAFT_LOAD_DIR` restores it so that it can be judged again
without running the model, and `AGY_DEV_HOMES` lists home folders where the CLI is
signed in. Two servers must never share one of those folders. `PLE_CLAUDE_LOGIN=1` runs
Claude Code on a signed-in subscription instead of the evaluator's endpoint.
