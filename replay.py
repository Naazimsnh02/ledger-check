"""Replays one more turn on a saved run (developer tool, never part of a submission).

A finished run left its conversation on the host and its files in the run's folder,
but its task container is gone. `python replay.py serve` is `serve.py` for one task
that, when the evaluator starts the task as usual,

  1. runs the tool calls recorded in the saved conversation again, in order, through
     the same tool server (`task_mcp.py`); no model is involved. That rebuilds the
     record, the check script and every scratch file, and the note of what was read;
  2. puts the delivered files of the saved run back over the result, byte for byte;
  3. reruns the check script, and stops before any model call when more checks fail
     than at the end of the saved run;
  4. resumes a copy of the saved conversation (`--fork-session`) with the text of
     `PLE_REPLAY_TURN_FILE`, and ends with the usual file check, repairs and export.

With `PLE_REPLAY_MODE=audit` it runs the steps of the lean flow around the saved files
instead of a given turn: the checker writes its list first, in a conversation of its own
and before steps 1 and 2, so that no saved file exists yet; then steps 1 and 2; then the
program checks, the audit and the repair turn, which resumes the copy of the saved
conversation. `PLE_FLOW` should be that of the saved run, so that the tools are the same,
or lean. A run without a list or an audit report ends as an error, not as a score.

`serve.py` and `flow.py` are unchanged: `install` replaces four names in them at start.

  python replay.py locate LABEL TASK [--shell]   the saved run, its session and the cost
  python replay.py check                         a dry run of `serve`; writes nothing
  python replay.py serve                         needs the PLE_REPLAY_* variables below
  python replay.py report LABEL NEW TASK         old and new score; exit 3 when invalid

Not related to `PLE_REPLAY_DIR`, which only the tests use.

  PLE_REPLAY_FROM       trial folder of the saved run (.../jobs/dev/<task>__xxxx)
  PLE_REPLAY_SESSION    its session file (.jsonl)
  PLE_REPLAY_HOME       the home folder it had; the CLI finds a session by its cwd
  PLE_REPLAY_TURN_FILE  text of the new turn; not used in audit mode
  PLE_REPLAY_MODE       turn (default) or audit
  PLE_LEAN_REPAIR=0     audit mode: log the defects, send no repair turn
  PLE_REPLAY_RERUN_SEC  limit for step 1 (default 3600)
  PLE_REPLAY_LOOSE=1    go on when the restored files fail more checks than before
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime
import io
import json
import os
import pathlib
import re
import shlex
import shutil
import sys
import tarfile
from typing import Any

OUT_DIR = "/tmp/plekit-out/shell"
_OUT = re.compile(r"out_\d+_[0-9a-f]{16}_\d+\.txt")  # a kept shell output (task_mcp.py)
_CHECKS = re.compile(r"checks: at the end, ([\d,]+) run, ([\d,]+) failed")
_RECORD = re.compile(r"record: [^\n]*?/record\.csv ([\d,]+) bytes")
CLOSING = ("\n\nEnd with the complete final summary of the task, not only what changed"
           " in this step.")
DONE = "replay: the turn completed"
# Dollars per million tokens, solved from the CLI's own cost figures in 237 saved
# totals (note 36): cache write for one hour, and the usual cost of a later turn.
WRITE_PRICE, LATER_TURN = 8.0, (1.1, 2.4)


# The saved run.


def moment(text: str) -> datetime.datetime:
  return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


@dataclasses.dataclass
class Saved:
  """What a session file says, read without changing it."""

  path: pathlib.Path
  prompt: str = ""
  answer: str = ""
  cwd: str = ""
  version: str = ""
  first: str = ""
  last: str = ""
  context: int = 0  # tokens of the conversation at its end
  compactions: int = 0
  cost: float = 0.0
  tool_sec: float = 0.0
  calls: list[dict[str, Any]] = dataclasses.field(default_factory=list)


def read_session(path: pathlib.Path) -> Saved:
  """Reads a Claude Code session file: its prompt, last answer and tool calls."""
  out, by_id = Saved(path), {}
  with path.open(encoding="utf-8") as lines:
    for line in lines:
      try:
        event = json.loads(line)
      except ValueError:
        continue  # a last line cut off by a kill
      if not isinstance(event, dict):
        continue
      if event.get("timestamp"):
        out.first, out.last = out.first or event["timestamp"], event["timestamp"]
      if event.get("type") == "cost-state":
        out.cost = event.get("totalCostUSD") or 0.0
        out.tool_sec = (event.get("totalToolDuration") or 0) / 1000
      if event.get("subtype") == "compact_boundary":
        out.compactions += 1
      message = event.get("message")
      if event.get("isSidechain") or not isinstance(message, dict):
        continue
      out.cwd = out.cwd or event.get("cwd") or ""
      out.version = event.get("version") or out.version
      content = message.get("content")
      blocks = ([{"type": "text", "text": content}] if isinstance(content, str) else
                [b for b in content or [] if isinstance(b, dict)])
      if event.get("type") == "user":
        if not out.prompt:
          out.prompt = next((b["text"] for b in blocks if b.get("type") == "text"), "")
        for block in blocks:
          call = by_id.get(block.get("tool_use_id"))
          if block.get("type") == "tool_result" and call:
            call.update(text=result_text(block.get("content")),
                        error=bool(block.get("is_error")))
      elif event.get("type") == "assistant" and message.get("model") != "<synthetic>":
        for block in blocks:
          if block.get("type") == "text":
            out.answer = block["text"]
          elif block.get("type") == "tool_use" and block["id"] not in by_id:
            by_id[block["id"]] = call = {
                "name": block["name"], "input": block.get("input") or {},
                "text": None, "error": False}
            out.calls.append(call)
        usage = message.get("usage") or {}
        out.context = sum(usage.get(k) or 0 for k in (
            "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
            "output_tokens"))
  return out


def result_text(content: Any) -> str:
  if isinstance(content, str):
    return content
  return "\n".join(str(b.get("text") or f"[{b.get('type')}]")
                   for b in content or [] if isinstance(b, dict))


def trial_of(runs: pathlib.Path, label: str, task: str) -> pathlib.Path:
  """The folder of one task in a run; Harbor may cut a long task name."""
  found = [p.parent for p in sorted((runs / label).glob("attempt*/jobs/dev/*__*/result.json"))
           if json.loads(p.read_text(encoding="utf-8")).get("task_name", "").split("/")[-1]
           == task]
  if not found:
    raise SystemExit(f"replay: {runs / label} holds no finished run of {task}")
  return found[-1]


def score_of(trial: pathlib.Path) -> float | None:
  result = json.loads((trial / "result.json").read_text(encoding="utf-8"))
  return ((result.get("verifier_result") or {}).get("rewards") or {}).get("reward")


def find_session(trial: pathlib.Path, configs: list[pathlib.Path]) -> Saved:
  """The one session that began with this task's text while the trial's agent ran.

  Neither the evaluator's files nor the serve log name the conversation. A copy
  made by an earlier replay ends after the trial and is left out by that.
  """
  span = json.loads((trial / "result.json").read_text(encoding="utf-8"))["agent_execution"]
  start, end = moment(span["started_at"]), moment(span["finished_at"])
  steps = json.loads((trial / "agent" / "trajectory.json").read_text(encoding="utf-8"))["steps"]
  task, found = steps[0]["message"], []
  for config in configs:
    for path in sorted(config.glob("projects/-home-*-agy-*-workspace/*.jsonl")):
      if path.stat().st_mtime < start.timestamp():
        continue
      saved = read_session(path)
      if (saved.first and saved.prompt.startswith(task)
          and start <= moment(saved.first) <= end
          and moment(saved.last) <= end + datetime.timedelta(seconds=60)):
        found.append(saved)
  if len(found) != 1:
    raise SystemExit(f"replay: {len(found)} session files match {trial.name}, need exactly one")
  return found[0]


def saved_files(trial: pathlib.Path) -> tuple[bytes, list[str]]:
  """The delivered files as a tar with absolute names, and those names.

  The stores of the task's apps are left out: the running apps hold them open, and
  the recorded calls have already been made again.
  """
  root, modes = trial / "deliverables" / "files", {}
  with contextlib.suppress(OSError, ValueError):
    modes = json.loads((trial / "deliverables" / "capture.json").read_text(
        encoding="utf-8")).get("files") or {}
  names, out = [], io.BytesIO()
  with tarfile.open(fileobj=out, mode="w") as tar:
    for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink()):
      name = path.relative_to(root).as_posix()
      if "/.apps_data/" in f"/{name}":
        continue
      info, data = tarfile.TarInfo("/" + name), path.read_bytes()
      info.size = len(data)
      info.mode = int(str((modes.get(name) or {}).get("mode") or "644"), 8)
      tar.addfile(info, io.BytesIO(data))
      names.append("/" + name)
  return out.getvalue(), names


# The replay itself.


class Replay:
  """The saved run, the turn to add, and what is known once the model has run."""

  def __init__(self, trial: pathlib.Path, session: pathlib.Path, home: pathlib.Path,
               text: str, audit: bool = False):
    if not audit and not text.strip():
      raise ValueError("the text of the new turn is empty")
    self.audit = audit
    self.trial, self.home, self.text = trial, home, text.strip()
    self.saved = read_session(session)
    if self.saved.cwd != str(home / "workspace"):
      raise ValueError(f"the session ran in {self.saved.cwd}, not in {home / 'workspace'}")
    if not self.saved.calls:
      raise ValueError("the session holds no tool call; there is nothing to resume")
    self.tar, self.names = saved_files(trial)
    if not self.names:
      raise ValueError("the saved run delivered no file")
    self.message = (trial / "deliverables" / "final_message.md").read_text(encoding="utf-8")
    ledger = (trial / "agent" / "ledger-check.txt").read_text(encoding="utf-8", errors="replace")
    number = lambda text: int(text.replace(",", ""))
    checks, record = _CHECKS.findall(ledger), _RECORD.findall(ledger)
    self.checks = tuple(map(number, checks[-1])) if checks else None
    self.record = number(record[-1]) if record else None
    self.started = self.forked = False
    self.base: float | None = None  # dollars of the saved run in the CLI's total
    self.thread = "main"  # the conversation of the turn that runs now
    self.ended: dict[str, tuple[str, str]] = {}  # status and error of each one's last run

  @classmethod
  def from_env(cls) -> Replay:
    get = lambda name: pathlib.Path(os.environ[name])
    mode = os.environ.get("PLE_REPLAY_MODE") or "turn"
    if mode not in ("turn", "audit"):
      raise ValueError(f"PLE_REPLAY_MODE must be turn or audit, not {mode!r}")
    text = "" if mode == "audit" else get("PLE_REPLAY_TURN_FILE").read_text(encoding="utf-8")
    return cls(get("PLE_REPLAY_FROM"), get("PLE_REPLAY_SESSION"), get("PLE_REPLAY_HOME"),
               text, mode == "audit")

  def install(self, serve: Any) -> Any:
    """Puts the replay's parts into `serve`; returns the handler for one task."""
    modes = ("plain3", "plain4", "plain5") + (("lean",) if self.audit else ())
    if serve.engine() != "claude" or serve.flow.flow_mode() not in modes:
      raise ValueError("a replay needs PLE_ENGINE=claude and PLE_FLOW=plain3, plain4 or plain5"
                       " (or lean, with PLE_REPLAY_MODE=audit)")
    if self.audit and "AUDIT" not in serve.flow.lean.switches():
      raise ValueError("PLE_REPLAY_MODE=audit does nothing with PLE_LEAN_AUDIT=0")
    if not serve.claude_cli.login():
      raise ValueError("a replay needs PLE_CLAUDE_LOGIN=1: the saved session is in a"
                       " signed-in config folder")
    replay, solve, launch = self, serve.solve, serve.launch

    @contextlib.asynccontextmanager
    async def work_home():
      replay.home.mkdir()  # fails when another replay of this run is at work
      try:
        yield replay.home
      finally:
        shutil.rmtree(replay.home, ignore_errors=True)

    def forked(home, prompt, conversation):
      if conversation or replay.thread != "main":  # the checker has its own
        return launch(home, prompt, conversation)
      if replay.forked:
        # serve.py would start the whole task over in a new conversation
        raise RuntimeError("replay: the saved conversation could not be resumed")
      replay.forked = True
      command, stdin = launch(home, prompt, replay.saved.path.stem)
      return [*command, "--fork-session"], stdin

    class Stream(serve.ClaudeStream):
      def finish(self, done, stopped=False):
        out = super().finish(done, stopped)
        replay.ended[out["thread"]] = str(out["status"]), str(out["error"] or "")
        cost = out.get("total_cost_usd")
        if cost is not None and out["thread"] == "main":
          if replay.base is None:
            # not known: whether the copy goes on counting from the saved total
            replay.base = replay.saved.cost if cost >= replay.saved.cost else 0.0
          out["total_cost_usd"] = cost - replay.base
        return out

    async def once(session):
      if replay.started:
        raise RuntimeError("replay: this server has already run its one task")
      replay.started = True
      return await solve(session)

    serve.work_home, serve.launch, serve.ClaudeStream = work_home, forked, Stream
    serve.flow.Flow = flow_class(serve.flow, self)
    return once


class Tools:
  """Calls the task's tool server over its standard input and output."""

  def __init__(self, entry: dict[str, Any]):
    self.entry, self.process, self.count = entry, None, 0

  async def __aenter__(self) -> Tools:
    self.process = await asyncio.create_subprocess_exec(
        self.entry["command"], *self.entry["args"], stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, env={**os.environ, **self.entry["env"]},
        limit=256 << 20)
    return self

  async def __aexit__(self, *exc) -> None:
    with contextlib.suppress(ProcessLookupError):
      self.process.kill()
    await self.process.wait()

  async def call(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
    self.count += 1
    self.process.stdin.write(json.dumps({
        "jsonrpc": "2.0", "id": self.count, "method": "tools/call",
        "params": {"name": name, "arguments": arguments}}).encode() + b"\n")
    await self.process.stdin.drain()
    while True:
      line = await self.process.stdout.readline()
      if not line:
        raise RuntimeError("replay: the tool server ended")
      answer = json.loads(line)
      if answer.get("id") == self.count:
        result = answer.get("result") or {}
        return result_text(result.get("content")), bool(result.get("isError"))


def outcome(text: str | None, error: bool) -> str:
  """How a call ended, without its output."""
  first = (text or "").partition("\n")[0]
  return "error" if error else first[:40] if first.startswith("exit_code=") else "ok"


def flow_class(flow: Any, replay: Replay) -> type:
  """`flow.Flow` with the restore and the new turn in place of the work."""

  class ReplayFlow(flow.Flow):

    def __init__(self, session, gate, turn, *rest, **named):
      async def noted(prompt, thread="main", budget_sec=None):
        replay.thread = thread  # serve.launch is not told which conversation it starts
        return await turn(prompt, thread=thread, budget_sec=budget_sec)
      super().__init__(session, gate, noted, *rest, **named)

    async def run(self) -> None:
      session, log = self.session, self.session.log
      if not replay.saved.prompt.startswith(session.instruction):
        raise RuntimeError("replay: this is not the task of the saved run")
      await log(f"replay: {replay.trial.name}, session {replay.saved.path.stem},"
                f" {replay.saved.context:,} tokens, {replay.saved.compactions} compaction(s)")
      await session.exec(f"mkdir -p {flow.WORK_DIR} && touch {flow.MARKER}")
      await self.guarded("sources", self.prepare())
      await self.look_around()  # the agent has seen its text; the file is needed
      if replay.audit:
        # now, while the container holds nothing of the saved run
        await self.seal_list()
        if not self.sealed:
          raise RuntimeError("replay: the checker left no usable list; nothing was restored")
      await self.rerun()
      await self.put_files()
      # A failure must not look like a result: without a final message the evaluator
      # reports an error.
      try:
        session.final_message = replay.message
        if replay.audit:
          await self.audit_saved()
        else:
          await self.compare()
          await self.new_turn()
      except BaseException:
        session.final_message = ""
        raise
      if replay.audit:
        await self.work_rounds()
        await self.save_draft()
        return
      await self.guarded("compaction", self.after_compaction())
      await self.guarded("checks", self.repair_rounds())
      await self.work_rounds()
      await self.guarded("checks", self.repair_rounds())
      await self.log_checks("at the end")
      await self.save_draft()

    async def rerun(self) -> None:
      """Makes the recorded tool calls again, one after the other."""
      log, calls = self.session.log, replay.saved.calls
      servers = json.loads((replay.home / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]
      name, entry = next((n, s) for n, s in servers.items() if s["type"] == "stdio")
      prefix = f"mcp__{name}__"
      other = {c["name"] for c in calls if not c["name"].startswith(prefix)}
      if other:
        raise RuntimeError(f"replay: calls that cannot be made again: {sorted(other)}"[:300])
      seconds = int(os.environ.get("PLE_REPLAY_RERUN_SEC") or 3600)
      await log(f"replay: making {len(calls)} recorded tool calls again, at most {seconds} s")
      names: dict[str, str] = {}  # kept shell outputs: recorded name to new name
      same, changed = 0, []
      swap = lambda text: _OUT.sub(lambda m: names.get(m[0], m[0]), text)

      async def every() -> None:
        nonlocal same
        async with Tools(entry) as tools:
          for n, call in enumerate(calls, 1):
            arguments = json.loads(swap(json.dumps(call["input"])))
            text, error = await tools.call(call["name"][len(prefix):], arguments)
            before = call["text"] or ""
            old, new = _OUT.findall(before), _OUT.findall(text)
            if len(old) == len(new):
              names.update(zip(old, new))
            same += _OUT.sub("", before).strip() == _OUT.sub("", text).strip()
            was, now = outcome(before, call["error"]), outcome(text, error)
            if was != now:
              changed.append(f"call {n} ({call['name'][len(prefix):]}): {was}, now {now}")

      try:
        await asyncio.wait_for(every(), seconds)
      except asyncio.TimeoutError:
        raise RuntimeError(f"replay: the recorded calls took over {seconds} s") from None
      links = [f"{{ [ -e {new} ] && ln -sfn {new} {old}; }}" for old, new in names.items()
               if old != new]
      for at in range(0, len(links), 200):
        # the conversation still names the old files
        await self.quiet(f"cd {OUT_DIR} && {{ {'; '.join(links[at : at + 200])}; true; }}")
      await log(f"replay: {same} of {len(calls)} results are the same as recorded,"
                f" {len(changed)} ended differently")
      for line in changed[:10]:
        await log(f"replay: {line}")

    async def put_files(self) -> None:
      """Puts the delivered files back, newer than the marker so they are found."""
      apart = 0
      with tarfile.open(fileobj=io.BytesIO(replay.tar)) as tar:
        for info in tar:
          data, _ = await self.gate.fetch(info.name)
          apart += data != tar.extractfile(info).read()
      path = f"{flow.WORK_DIR}/replay.tar"
      await self.session.write_file(path, replay.tar)
      done = await self.session.exec(f"tar -P -m -xf {path} && rm -f {path}", timeout_sec=300)
      if done.get("exit_code") != 0:
        raise RuntimeError(f"replay: the files were not put back: {done.get('output')}"[:300])
      await self.session.log(f"replay: {len(replay.names)} delivered file(s) put back,"
                             f" {apart} differed from what the calls had made")

    async def audit_saved(self) -> None:
      """The program checks, the audit and the repair of the lean flow."""
      stamp = await self.stamp()
      problems = await self.file_problems()
      if problems:
        raise RuntimeError(f"replay: the restored files have problems: {problems}"[:400])
      await self.check_and_repair()
      audit, repair = (self.steps.get(k) or "not reached" for k in ("audit", "repair"))
      if audit != "done":
        raise RuntimeError(f"replay: the audit did not complete ({audit})")
      status, error = replay.ended.get("main", ("", ""))
      if self.exhausted() or replay.forked and status != "SUCCESS":
        raise RuntimeError(f"replay: the repair turn did not complete ({status}:"
                           f" {self.exhausted() or error})"[:400])
      if not (self.session.final_message or "").strip():
        self.session.final_message = replay.message
      await self.session.log(
          f"{DONE}: audit {audit}, repair {repair}, files"
          f" {'changed' if await self.stamp() != stamp else 'unchanged'}")

    async def compare(self) -> None:
      """Stops before the model runs when the restored state is not the saved one."""
      log = self.session.log
      problems = await self.file_problems()
      if problems:
        raise RuntimeError(f"replay: the restored files have problems: {problems}"[:400])
      data, _ = await self.gate.fetch(flow.RECORD_FILE)
      await log(f"replay: record.csv has {len(data or b''):,} bytes, last logged with"
                f" {'unknown' if replay.record is None else f'{replay.record:,}'}")
      await self.first_check()
      if replay.checks is None:
        await log("replay: the saved run logged no final check; nothing to compare")
        return
      total, failed = replay.checks
      await log(f"replay: checks now {self.checked.text()}; saved {total:,} run, {failed:,} failed")
      if ((not self.checked.usable or self.checked.failed > failed)
          and os.environ.get("PLE_REPLAY_LOOSE") != "1"):
        raise RuntimeError("replay: the restored container does not pass the checks that"
                           " the saved run passed; no model was called")

    async def new_turn(self) -> None:
      log, stamp = self.session.log, await self.stamp()
      await self.revise("replay", self.turn(
          replay.text + CLOSING, budget_sec=self.share(flow.CLOSE_SHARE)))
      status, error = replay.ended.get("main", ("NOT STARTED", ""))
      if self.exhausted() or status != "SUCCESS":
        raise RuntimeError(f"replay: the new turn did not complete ({status}:"
                           f" {self.exhausted() or error})"[:400])
      if not (self.session.final_message or "").strip():
        self.session.final_message = replay.message
      undone = f"; the harness undid it: {self.undone}" if self.undone else ""
      await log(f"{DONE}, files {'changed' if await self.stamp() != stamp else 'unchanged'}"
                f"{undone}"[:500])

  return ReplayFlow


# The commands.


def locate(label: str, task: str, shell: bool, home: pathlib.Path | None = None) -> None:
  home = home or pathlib.Path.home()
  trial = trial_of(home / "runs", label, task)
  saved = find_session(trial, [home / "claude-config", home / "claude-config-b"])
  config = saved.path.parents[2]
  if not (config / ".credentials.json").is_file():
    raise SystemExit(f"replay: {config} is not signed in")
  final = trial / "deliverables" / "final_message.md"
  cold = saved.context * WRITE_PRICE / 1e6
  about = {
      "TRIAL": trial, "SESSION": saved.path, "CONFIG": config,
      "WORK_HOME": pathlib.Path(saved.cwd).parent, "CLI_VERSION": saved.version,
      "OLD_SCORE": score_of(trial), "CONTEXT_TOKENS": saved.context,
      "COMPACTIONS": saved.compactions, "CALLS": len(saved.calls),
      "TOOL_SEC": round(saved.tool_sec),
      "ANSWER_MATCHES": final.is_file()
                        and final.read_text(encoding="utf-8").strip() == saved.answer.strip(),
      "EST_USD": f"{cold + LATER_TURN[0]:.2f}-{cold + LATER_TURN[1]:.2f}",
  }
  for name, value in about.items():
    print(f"{name}={shlex.quote(str(value))}" if shell else f"{name:15} {value}")


def check() -> None:
  """All that `serve` does before it listens, and what the replay would restore."""
  import serve  # pylint: disable=g-import-not-at-top

  replay = Replay.from_env()
  replay.install(serve)
  touching = lambda name: sum(name in json.dumps(c["input"]) for c in replay.saved.calls)
  print(f"would make {len(replay.saved.calls)} recorded calls again;"
        f" {touching('record.csv')} name record.csv, {touching('checks.py')} name checks.py")
  print(f"would put back {len(replay.names)} file(s), {len(replay.tar):,} bytes as tar:")
  print("".join(f"  {name}\n" for name in replay.names[:20]), end="")
  print(f"saved checks (run, failed): {replay.checks}; record.csv: {replay.record} bytes")
  print("audit mode: first the checker's list, in a new conversation; then the calls, the"
        " files, the program checks, the audit and the repair turn" if replay.audit else
        f"new turn: {len(replay.text + CLOSING):,} characters")
  command = serve.claude_cli.command(
      "<home>/mcp.json", "<system.md>", ["task"], replay.saved.path.stem)
  print(f"would run in {replay.home / 'workspace'}, with the new turn on standard input:")
  print("  " + shlex.join([*command, "--fork-session"]))


def report(label: str, new: str, task: str, home: pathlib.Path | None = None) -> int:
  """Prints both scores; 3 when the new one says nothing about the new turn."""
  runs = (home or pathlib.Path.home()) / "runs"
  old_trial, new_trial = trial_of(runs, label, task), trial_of(runs, new, task)
  ledger = (new_trial / "agent" / "ledger-check.txt").read_text(encoding="utf-8", errors="replace")
  for line in ledger.splitlines():
    if re.match(r"harness: (?:replay:|lean: (?!lean_)|cost:|compaction:|checks: (?:after replay|at the end))"
                r"|harness: .*(?:QUOTA|usage limit)|harness error", line):
      print("  " + line[:300])
  old, now = score_of(old_trial), score_of(new_trial)
  print(f"{task}: saved {label} {old}, replay {new} {now}"
        + (f", difference {now - old:+.4f}" if None not in (old, now) else ""))
  if DONE not in ledger or "QUOTA EXHAUSTED" in ledger or now is None:
    print("INVALID: the new turn or its repairs did not complete, or nothing was graded."
          " Not a result.")
    return 3
  return 0


def main(argv: list[str]) -> int:
  if argv[:1] == ["locate"] and len(argv) in (3, 4):
    locate(argv[1], argv[2], "--shell" in argv[3:])
  elif argv == ["check"]:
    check()
  elif argv == ["serve"]:
    import serve  # pylint: disable=g-import-not-at-top

    serve.taskbridge.run(Replay.from_env().install(serve))
  elif argv[:1] == ["report"] and len(argv) == 4:
    return report(*argv[1:])
  else:
    print(__doc__)
    return 2
  return 0


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
