# ledger-check

A PLE harness around the unmodified Antigravity CLI (`agy`) and Gemini 4 Neon at
medium effort.

1. **Work:** the agent does the task through shell, file, document and page-view
   tools, under short general rules that end with its own check of the saved files.
2. **File check:** the harness opens every file the task asks for and returns the
   agent when one is missing or unreadable (at most twice).

`flow.py` holds the stages and rules. No task is named anywhere, and no grader is read.

Settings for development runs only (unset in evaluation): `PLE_DRAFT_SAVE_DIR`
saves the result, `PLE_DRAFT_LOAD_DIR` restores it so that it can be judged again
without running the model, and `AGY_DEV_HOMES` lists home folders where the CLI is
signed in. Two servers must never share one of those folders.
