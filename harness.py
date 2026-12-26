"""Entry point named by the competition's submission requirements.

The harness itself lives in serve.py (session, clock, token guard), flow.py (the
sequence of turns), stages.py (prompts) and gate.py / task_mcp.py (the tool relay).
submission.yaml starts serve.py directly; running this file does the same.
"""
import runpy

if __name__ == "__main__":
  runpy.run_path(__file__.replace("harness.py", "serve.py"), run_name="__main__")
