# ledger-check

A PLE harness around the unmodified Antigravity CLI (`agy`) and Gemini 4 Neon at
medium effort.

1. **Draft:** the agent does the task through shell, file, document and page-view tools.
2. **File check:** the harness opens every file the task asks for and returns the agent when one is missing or unreadable (at most twice).
3. **Closing check:** a fresh conversation settles each decision from the source documents in a ledger before it opens the draft, then compares, corrects and writes the final summary.
4. **File check** once more.

`flow.py` holds the stages and prompts. No task is named anywhere, and no grader is read.

Settings for development runs only (unset in evaluation): `PLE_STAGES=draft` skips
the closing check, `PLE_DRAFT_SAVE_DIR` and `PLE_DRAFT_LOAD_DIR` save a draft and
repeat the closing check on it, `AGY_DEV_HOMES` lists home folders where the CLI is signed in.
