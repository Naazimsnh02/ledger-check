"""PLE_FLOW=plain3: markers, read coverage, the record file and compactions."""
import asyncio
import base64
import hashlib
import io
import json
import os
import re
import tempfile
import unittest
from unittest import mock

import openpyxl

import documents
import flow
import gate
import sources
import stages
import taskbridge
from tests import _fixtures
from tests.test_flow_stages import TASK, Session, good, run

os.environ.setdefault("TASK_RELAY_URL", "http://127.0.0.1:9")  # never called
import task_mcp  # pylint: disable=g-import-not-at-top

try:
  import serve
  from tests import test_engine_claude as engine
except ImportError:
  serve = engine = None

digest = lambda s: hashlib.sha256(s.encode()).hexdigest()
MARK = re.compile(r"\n\[SHORTENED: showed (.*)\. Next part: (\w+)\((.*)\)\]$", re.S)


def next_part(text):
  """The call that a marker gives, as (tool, arguments); None without a marker."""
  match = MARK.search(text)
  if not match:
    return None
  return match[2], eval(f"dict({match[3]})", {"true": True})  # pylint: disable=eval-used


class Unchanged(unittest.TestCase):
  """The other flows are what they were at commit 107e370."""

  def test_prompts_and_tools(self):
    for mode, want in (
        ("v2", "fbd73d887cb42bd04fd0fcc2eb4abb9868778c5702bce1f8366f159668675f7f"),
        ("plain", "fbd73d887cb42bd04fd0fcc2eb4abb9868778c5702bce1f8366f159668675f7f"),
        ("plain2", "6cd5d4b447f7e45c7e2c0252e1441b98035cf962a696ec810df3116959f4432b")):
      with mock.patch.dict(os.environ, {"PLE_FLOW": mode}):
        self.assertEqual(digest(flow.draft_prompt("TASK")), want, mode)
    self.assertEqual(digest(stages.review_prompt("/tmp/ple", ["a", "b"], 12)),
                     "5721d275ffcea799fe3c9585f7e2d88d9b33aa2a2d008527498c60133ed42c0e")
    self.assertEqual(digest(stages.review_prompt("/tmp/ple", [], None)),
                     "7e223c3fa1e3d692034456405c9b14828466438a005e9102a68d570b2e9cafad")
    self.assertFalse(task_mcp.PAGED)
    self.assertEqual(digest(json.dumps(task_mcp.TOOLS + task_mcp.APP_TOOLS)),
                     "1ca32edf7e22af17404812c97ba6b289749fe9e3c08832e4426c7e027ba09e3c")
    self.assertIs(task_mcp.available_tools(), task_mcp.TOOLS)

  def test_turns(self):
    for mode, count in (("plain", 1), ("plain2", 2)):
      s = Session(TASK)
      with mock.patch.object(flow.Flow, "after_compaction", side_effect=AssertionError):
        calls = run(s, good, PLE_FLOW=mode) if mode == "plain2" else run(
            s, good, PLE_FLOW=mode)
      self.assertEqual(len(calls), count)
      self.assertEqual([x for x in s.logs if x.startswith(("record:", "sources:"))], [])
      self.assertEqual({p for p in s.files if p.startswith("/tmp/ple/")}, set())
      if mode == "plain2":
        self.assertEqual(calls[1][1], stages.review_prompt("/tmp/ple", [], 200))


class Container:
  """Files and commands behind the relay, for task_mcp.py's tools."""

  def __init__(self, files=None):
    self.session = Session("Do it.", files)
    self.reads = sources.Reads(self.session, gate.Gate(self.session), "/tmp/ple")
    checks = gate.Gate(self.session)
    self.routes = {**documents.routes(checks, self.reads), **self.reads.routes()}
    self.output = b""

  def relay(self, route, **fields):
    if route in self.routes:
      return asyncio.run(self.routes[route](fields))
    if route == "read_file":
      return asyncio.run(self.session.read_result(fields["path"]))
    if route == "write_file":
      self.session.files[fields["path"]] = base64.b64decode(fields["content_b64"])
      return {"ok": True}
    marker = re.search(r"PLE_\w+:", fields["command"])[0]
    self.session.files[re.search(r"> (\S+) 2>&1", fields["command"])[1]] = self.output
    return {"ok": True, "exit_code": 0, "output": f"{marker}{len(self.output)}\n"
            + self.output[:32000].decode("utf-8", "replace")}


class Markers(unittest.TestCase):

  def setUp(self):
    self.box = Container()
    for target in (mock.patch.object(task_mcp, "PAGED", True),
                   mock.patch.object(task_mcp, "relay", self.box.relay)):
      target.start()
      self.addCleanup(target.stop)

  def call(self, name, **args):
    sent = []
    with mock.patch.object(task_mcp, "send", sent.append):
      task_mcp.call(1, {"name": name, "arguments": args})
    result = sent[0]["result"]
    self.assertFalse(result["isError"], result["content"])
    text = result["content"][-1]["text"]
    # the evaluator's record of a result ends at 20,000 characters
    self.assertLess(len(text), taskbridge.LOG_CHARS)
    return text

  def follow(self, text):
    """Every page from `text` on, by the calls the markers give."""
    pages = [text]
    while next_part(pages[-1]):
      self.assertLess(len(pages), 200)
      tool, args = next_part(pages[-1])
      pages.append(self.call(tool, **args))
    return pages

  @staticmethod
  def body(page):
    """The text of a read_file page without line numbers and closing line."""
    page = MARK.sub("", page)
    page = re.sub(r"\n\[lines [\d-]+ of \d+: the end of the file\]$", "", page)
    return re.sub(r"(?m)^ {0,5}\d+\t", "", page)

  def test_file_read(self):
    lines = [f"clause {n} " + "x" * (n % 90) for n in range(3000)]
    lines[700] = "long " + "abcdefghij" * 6000
    self.box.session.files["/app/a b.md"] = "\n".join(lines).encode()
    first = self.call("read_file", path="/app/a b.md")
    self.assertIn("of 3000", MARK.search(first)[1])
    self.assertIn(f"the file has {sum(map(len, lines)):,} characters", first)
    pages = self.follow(first)
    self.assertEqual("".join(self.body(p) for p in pages).replace("\n", ""), "".join(lines))
    self.assertEqual(self.box.reads.left(self.box.reads.files["/app/a b.md"])[0], 0)

  def test_a_limit_is_marked_too_and_a_short_file_is_not(self):
    self.box.session.files["/app/a.md"] = b"1\n2\n3\n"
    self.assertEqual(next_part(self.call("read_file", path="/app/a.md", offset=2, limit=1)),
                     ("read_file", {"path": "/app/a.md", "offset": 3}))
    self.assertEqual(self.box.reads.left(self.box.reads.files["/app/a.md"])[1],
                     "lines 1, 3 of 3 not shown")
    self.assertEqual(self.call("read_file", path="/app/a.md"), "     1\t1\n     2\t2\n     3\t3")

  def test_shell_output(self):
    for lines in ([f"row {n}" for n in range(9000)], ["y" * 50000]):
      self.box.output = "\n".join(lines).encode()
      first = self.call("shell", command="cat big")
      self.assertIn(f"{len(self.box.output):,} bytes of output", first)
      pages = self.follow(first)
      self.assertEqual(next_part(first)[0], "read_file")
      shown = MARK.sub("", first).partition("\n")[2] + "".join(map(self.body, pages[1:]))
      self.assertEqual(shown.replace("\n", ""), "".join(lines))
    self.box.output = b"short"
    self.assertEqual(self.call("shell", command="echo short"), "exit_code=0\nshort")

  def test_shell_output_too_large_for_a_read(self):
    text = task_mcp.shell_page("ab\n" * 9000, 30_000_000, "/o.txt")
    tool, args = next_part(text)
    self.assertEqual(tool, "shell")
    shown = len(MARK.sub("", text))
    self.assertEqual(args["command"], f"tail -c +{shown + 1} /o.txt | head -c 7500")
    lost = task_mcp.shell_page("ab" * 9000, None, "/o.txt", lost=True)
    self.assertIn("the rest was not kept", lost)

  def test_word_and_text_documents(self):
    with tempfile.TemporaryDirectory() as tmp:
      _fixtures.make_docx(f"{tmp}/a.docx", [f"paragraph {n} " + "z" * 80 for n in range(900)])
      with open(f"{tmp}/a.docx", "rb") as f:
        self.box.session.files["/app/a.docx"] = f.read()
    pages = self.follow(self.call("read_document", path="/app/a.docx"))
    self.assertGreater(len(pages), 3)
    found = [int(n) for p in pages for n in re.findall(r"paragraph (\d+) z", p)]
    self.assertEqual(found, list(range(900)))
    self.assertEqual(self.box.reads.left(self.box.reads.files["/app/a.docx"])[0], 0)

  def test_a_sheet_longer_than_one_result(self):
    book, out = openpyxl.Workbook(), io.BytesIO()
    book.active.title = "Notes"
    book.active["A1"] = "read me"
    loads = book.create_sheet("Loads")
    for n in range(1, 1001):
      loads.append([f"item {n} " + "q" * 60])
    book.save(out)
    self.box.session.files["/app/a.xlsx"] = out.getvalue()
    left = lambda: self.box.reads.left(self.box.reads.files["/app/a.xlsx"])
    self.call("read_document", path="/app/a.xlsx", pages="Loads", rows="100-199")
    self.assertIn("sheet 1 of 2 not shown", left()[1])
    self.assertIn("sheet 2: rows 1-99, 200-1,000 of 1,000 not shown", left()[1])
    first = self.call("read_document", path="/app/a.xlsx")
    self.assertIn("showed sheet 1 of 2; sheet 2 still to come", first)
    pages = self.follow(first)
    self.assertRegex(pages[1], r"showed characters 1-[\d,]+ of [\d,]+ of sheet 2: Loads")
    found = [int(n) for p in pages for n in re.findall(r"item (\d+) q", p)]
    self.assertEqual(found, list(range(1, 1001)))
    self.assertEqual(left()[0], 0)

  def test_many_units_and_one_long_one(self):
    texts = ["a" * 9000, "b" * 9000, "", "c" * 45000, "d"]
    doc = documents.Document("PDF", "page", 5, lambda n: (
        f"page {n}" + ("" if texts[n - 1] else " (no text: it may be a scan or a drawing)"),
        texts[n - 1]))
    offset, wanted, shown, pages = 1, None, "", 0
    while True:
      text, seen = documents.render_paged("/app/x.pdf", doc, 10, wanted, offset=offset)
      self.assertLess(len(text), taskbridge.LOG_CHARS)
      self.box.reads.parts("/app/x.pdf", "page", 5, seen)
      shown += "".join(re.findall(r"(?m)^[abcd]+$", text))
      pages += 1
      step = next_part(text)
      if not step:
        break
      wanted, offset = step[1]["pages"], step[1].get("offset", 1)
    self.assertEqual((shown, pages), ("".join(texts), 5))
    left = lambda: self.box.reads.left(self.box.reads.files["/app/x.pdf"])[1]
    self.assertEqual(left(), "page 3: holds no text and was not viewed")
    self.box.reads.view("/app/x.pdf", "/app/x.pdf: page 3 of 5, 8 x 11 in. Region A1"
                        " (x 0%-50%, y 0%-100% of the page) at 100 dpi.")
    self.assertEqual(left(), "page 3: only about 50% of it was viewed")
    self.box.reads.view("/app/x.pdf", "/app/x.pdf: page 3 of 5, 8 x 11 in. The whole page")
    self.assertEqual(left(), "")
    self.assertRaises(ValueError, documents.render_paged, "/x", doc, 1, "5", offset=9)

  def test_app_results_through_the_bridge(self):
    whole = "\n".join(f"record {n}" for n in range(6000))
    client = mock.Mock()
    client.call_tool.return_value = {"content": [{"type": "text", "text": whole}]}
    client.list_tools.return_value = [
        {"name": f"tool{n}", "description": "d" * 50, "inputSchema": {}} for n in range(900)]
    with mock.patch.object(task_mcp, "INDIRECT_SERVERS", {"app": "u"}), mock.patch.object(
        task_mcp, "_get_mcp_client", lambda _: client):
      first = self.call("app_call", server="app", tool="list")
      tools = self.call("app_tools", server="app")
    self.assertEqual(client.call_tool.call_count, 1)  # the rest never calls the app again
    self.assertIn(f"of {len(whole):,} characters", first)
    pages = self.follow(first)
    found = [int(n) for p in pages for n in re.findall(r"record (\d+)", p)]
    self.assertEqual(found, list(range(6000)))
    names = [int(n) for p in self.follow(tools) for n in re.findall(r"- tool(\d+):", p)]
    self.assertEqual(names, list(range(900)))

  def test_app_results_through_the_relay(self):
    whole = "\n".join(f"record {n}" for n in range(6000))
    session = self.box.session
    session.mcp_servers = [{"name": "my app", "url": "http://127.0.0.1:9/mcp"}]
    body = json.dumps({"id": 1, "result": {"content": [{"type": "text", "text": whole}]}})

    async def http(*args, **kw):
      return {"status": 200, "headers": {"Content-Type": "application/json"},
              "body": body.encode(), "truncated": False}
    session.http = http
    ask = json.dumps({"method": "tools/call"}).encode()

    def answer(paged, headers=()):
      relay = taskbridge.Relay(session)
      relay.paged = paged
      reply = asyncio.run(relay._mcp("POST", "my%20app/", "", dict(headers), ask))  # pylint: disable=protected-access
      return json.loads(reply[2])["result"]["content"][0]["text"]
    self.assertEqual(answer(False), taskbridge.clip_mcp_text(whole))
    self.assertEqual(answer(True, {taskbridge.RAW_HEADER: "1"}), whole)
    pages = self.follow(answer(True))
    found = [int(n) for p in pages for n in re.findall(r"record (\d+)", p)]
    self.assertEqual(found, list(range(6000)))

    stream = f"event: message\ndata: {body}\n\n".encode()
    cut = taskbridge.truncate_mcp_http_body(
        stream, "text/event-stream", cut=lambda r: taskbridge.page_mcp_result(
            r, lambda _: "/kept.txt"))
    self.assertIn(b"[SHORTENED: showed", cut)

    async def refuse(*args, **kw):
      raise taskbridge.TaskError("disk full")
    session.write_file = refuse
    self.assertIn("the rest was not kept", answer(True))

  def test_the_tools_describe_the_arguments_the_markers_use(self):
    tools = {t["name"]: t for t in task_mcp.available_tools()}
    self.assertIn("start_char", tools["read_file"]["inputSchema"]["properties"])
    self.assertIn("offset", tools["read_document"]["inputSchema"]["properties"])
    self.assertIn("[SHORTENED", tools["shell"]["description"])
    self.assertNotIn("6,000 tokens", tools["read_document"]["description"])


class Tracked(Session):
  """A session whose container lists source files."""

  async def exec(self, command, timeout_sec=120):
    match = re.search(r"-printf .* > (\S+)$", command)
    if match:
      self.files[match[1]] = "".join(
          f"{len(d)}\t{p}\n" for p, d in self.files.items() if p.startswith("/app/in/")).encode()
    return await super().exec(command, timeout_sec)


class Coverage(unittest.TestCase):

  def test_ranges(self):
    self.assertEqual(sources.merge([[5, 9], [1, 4], [20, 30]]), [[1, 9], [20, 30]])
    self.assertEqual(sources.gaps([[3, 4], [8, 20]], 10), [[1, 2], [5, 7]])
    self.assertEqual(sources.gaps([], 0), [])
    self.assertEqual(sources.spans([[1, 1], [3, 1000], [2000, 2001]], 2),
                     "3-1,000, 2,000-2,001 and 1 more")

  def test_the_list_and_a_restart(self):
    async def play():
      s = Tracked(TASK, files={"/app/in/a.md": b"x" * 500, "/app/in/b.md": b"x" * 900,
                               "/app/in/c.md": b"x" * 10, "/app/in/d.zip": b"x" * 9000,
                               "/app/in/e.xyz": b"x" * 9000})
      reads = sources.Reads(s, gate.Gate(s), "/tmp/ple")
      await reads.start(["/app/out/memo.md"])
      s.files["/app/in/made_later.md"] = b"x" * 9999
      seen = reads.routes()["tools/seen"]
      await seen({"path": "in/a.md", "start": 1, "end": 50, "total": 100})
      await seen({"path": "/app/in/c.md", "start": 1, "end": 2, "total": 2})
      await seen({"path": "/app/in/e.xyz", "unreadable": "a binary file"})
      await reads.save(now=True)
      again = sources.Reads(s, gate.Gate(s), "/tmp/ple")
      await again.start([])
      return await reads.unread(), await again.unread(), s
    first, again, s = asyncio.run(play())
    self.assertEqual(first["gaps"], [("/app/in/b.md", "never opened"),
                                     ("/app/in/a.md", "lines 51-100 of 100 not shown")])
    self.assertEqual(first["unreadable"], ["/app/in/d.zip", "/app/in/e.xyz"])
    self.assertEqual(first, again)
    self.assertTrue(any("went on with the saved record" in x for x in s.logs))

  def test_folders_named_in_the_task(self):
    s = Session("Read /filesystem/docs/brief.md and /data/set/. Not /tmp/x/y.md or 3/4 in."
                " See https://a.b/c/d.md. Save /out/r.md.")
    reads = sources.Reads(s, gate.Gate(s), "/tmp/ple")
    self.assertEqual(reads.roots(["/out/r.md"]), ["/app", "/data/set", "/filesystem/docs"])

  def test_the_step_is_capped(self):
    unread = {"gaps": [(f"/app/in/{n}", "never opened") for n in range(40)],
              "unreadable": [], "tracked": 50, "cut": False}
    text = stages.sources_step("/tmp/ple", unread, 25)
    self.assertEqual(text.count("never opened"), 25)
    self.assertIn("and 15 more files", text)
    self.assertIn("belong to other matters", text)
    self.assertIn("in ONE row", text)
    self.assertNotIn("one row with its path", text)
    self.assertIn("not tracked", text)
    self.assertIn("could not list", stages.sources_step("/tmp/ple", None, 25))
    none = stages.sources_step("/tmp/ple", {**unread, "gaps": []}, 25)
    self.assertIn("were all", none)


RECORD = (b"kind,text,source,applies_to,basis,status\n"
          + b'requirement,"Provide, always, a label.",spec 2.1,ALL,,open\n' * 4
          + b"number,margin 3%,,,my own choice,\ndoubt,which edition,,,,open\n")


class Plain3(unittest.TestCase):

  def go(self, events=(), session=None, work=None, **env):
    """Runs the flow; `events` holds how many compactions each turn sees."""
    s = session or Tracked(TASK, files={"/app/in/spec.md": b"x" * 99})
    count, calls = [0], []

    async def turn(prompt, thread="main", budget_sec=None):
      calls.append((thread, prompt, budget_sec))
      good(s, len(calls), thread)
      count[0] += events[len(calls) - 1] if len(calls) <= len(events) else 0
      if work:
        work(s, len(calls))
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PLE_")}
    with mock.patch.dict(os.environ, {**clean, "PLE_FLOW": "plain3", **env}, clear=True):
      asyncio.run(flow.Flow(s, gate.Gate(s), turn, lambda: 0, lambda: s.exhausted,
                            None, lambda: count[0]).run())
    return s, calls

  def logs(self, s, name):
    return [x for x in s.logs if x.startswith(name + ":")]

  def test_work_then_review(self):
    s, calls = self.go()
    self.assertEqual([c[2] for c in calls], [16000, 12000])
    for text in (stages.PLAIN3_BASE, "/tmp/ple/record.csv", "/tmp/ple/brief.md",
                 "footnotes. Read the original", "my own choice", "may be compacted"):
      self.assertIn(text, calls[0][1])
    self.assertEqual(s.files["/tmp/ple/brief.md"], TASK.encode())
    review = calls[1][1]
    steps = [review.index(x) for x in ("\n0. Unread", "\n1. Open", "\n2. Req", "\n3. Record",
                                       "\n4. Fixes")]
    self.assertEqual(steps, sorted(steps))
    self.assertIn("- /app/in/spec.md: never opened", review)
    self.assertIn("missing or nearly empty", review)
    self.assertIn("Read the task again, in /tmp/ple/brief.md, then", review)
    self.assertEqual(self.logs(s, "record")[0],
                     "record: after the work, /tmp/ple/record.csv missing")
    self.assertIn("sources: 1 of 1 file(s) not shown in full, 0 not readable with these"
                  " tools", s.logs)

  def test_rules_only_in_plain3(self):
    for mode in ("v2", "plain", "plain2"):
      for call in run(Session(TASK), good, PLE_FLOW=mode):
        for text in ("record.csv", "SHORTENED", "compacted", "checks.py", "least cost, add"):
          self.assertNotIn(text, call[1])

  def test_a_kept_record(self):
    s, calls = self.go(work=lambda s, n: s.files.update({"/tmp/ple/record.csv": RECORD}))
    self.assertNotIn("nearly empty", calls[1][1])
    self.assertEqual(self.logs(s, "record")[1],
                     f"record: before the review, /tmp/ple/record.csv {len(RECORD)} bytes,"
                     " 6 rows (4 requirement, 0 decision, 1 number, 1 doubt; 1 doubts open,"
                     " 1 numbers of its own choice)")
    self.assertIn("rows not readable", stages.record_state(b"# notes\n" * 90)[0])

  def test_reread_turn_after_a_compaction(self):
    s, calls = self.go(events=[2])
    self.assertEqual(len(calls), 3)
    self.assertEqual([c[0] for c in calls], ["main"] * 3)
    self.assertIn("The conversation was compacted", calls[1][1])
    self.assertTrue(calls[1][1].endswith(TASK))
    self.assertIn("Before this job is closed", calls[2][1])
    self.assertEqual(calls[1][2], 10000)
    self.assertIn("compaction: 2 in the last turn, sending reread turn 1 of at most 2", s.logs)

  def test_reread_turns_are_capped(self):
    s, calls = self.go(events=[1] * 9)
    self.assertEqual(len(calls), 4)  # work, two reread turns, review
    self.assertEqual(sum("was compacted while" in c[1] for c in calls), 2)
    self.assertTrue(any("2 such turns were already sent" in x for x in s.logs))
    _, calls = self.go(events=[0, 1])  # in the review, before the file check
    self.assertIn("was compacted while", calls[2][1])
    self.assertEqual(len(calls), 3)

  def test_no_reread_turn_without_time_or_quota(self):
    s = Tracked(TASK, left=2000)
    s, calls = self.go(events=[1], session=s)
    self.assertEqual(len(calls), 2)  # the review goes first
    self.assertIn("compaction: 1 in the last turn, no reread turn sent, only 2000 s are"
                  " left", s.logs)
    s = Tracked(TASK)
    s.exhausted = "limit"
    s, calls = self.go(events=[1], session=s)
    self.assertEqual(len(calls), 1)
    self.assertTrue(any("the quota is used up" in x for x in self.logs(s, "compaction")))

  def test_a_file_lost_in_the_reread_turn_is_put_back(self):
    def work(s, n):
      if n == 2:
        del s.files["/app/out/memo.md"]
    s, calls = self.go(events=[1], work=work, PLE_REVIEW="0", PLE_MAX_REPAIRS="0")
    self.assertEqual(len(calls), 2)
    self.assertIn("/app/out/memo.md", s.files)
    self.assertTrue(any("was lost or broken" in x for x in self.logs(s, "compaction")))


# The event as the CLI prints it, with made-up values; `STORED` is the form in the
# session file it keeps on disk.
BOUNDARY = {"type": "system", "subtype": "compact_boundary", "session_id": "s", "uuid": "u",
            "compact_metadata": {"trigger": "auto", "pre_tokens": 1000, "post_tokens": 50}}
STORED = {"parentUuid": None, "isSidechain": False, "type": "system",
          "subtype": "compact_boundary", "content": "Conversation compacted", "level": "info",
          "compactMetadata": {"trigger": "auto", "preTokens": 2000, "postTokens": 60,
                              "durationMs": 5}}


@unittest.skipIf(serve is None, "serve.py dependencies are not installed")
class Engine(unittest.TestCase):

  def solve(self, runs, **kw):
    return engine.SolveTest.solve(self, runs, **kw)

  def test_a_compaction_in_the_stream_brings_a_reread_turn(self):
    e = engine
    done = lambda text: ([e.init(), e.result(text)], 0)
    answer, calls, s = self.solve(
        [([e.init(), BOUNDARY, STORED, e.result("First.")], 0), done("Reread."),
         done("Reviewed.")], PLE_FLOW="plain3")
    self.assertEqual((answer, len(calls)), ("Reviewed.", 3))
    self.assertIn("The conversation was compacted", calls[1].stdin.decode())
    self.assertEqual(calls[1].argv[-2:], ["--resume", e.SID])
    self.assertIn("compaction: number 1, in run 0, trigger auto, tokens 1,000 before, 50"
                  " after", s.logs)
    self.assertIn("compaction: number 2, in run 0, trigger auto, tokens 2,000 before, 60"
                  " after", s.logs)
    servers = json.loads(calls[0].files["mcp.json"])["mcpServers"]
    self.assertEqual(servers["task"]["env"]["TASK_PAGED"], "1")

  def test_plain2_neither_pages_nor_reacts(self):
    e = engine
    _, calls, s = self.solve([([e.init(), BOUNDARY, e.result("First.")], 0),
                              ([e.init(), e.result("Reviewed.")], 0)], PLE_FLOW="plain2")
    self.assertEqual(len(calls), 2)
    self.assertFalse([x for x in s.logs if x.startswith("compaction")])
    self.assertNotIn("TASK_PAGED", calls[0].files["mcp.json"])

  def test_agy_runs_without_detection(self):
    start = {"event": "init", "conversation_id": "c1"}
    done = {"event": "result", "result": {"status": "SUCCESS", "response": "Done."}}
    _, calls, _ = self.solve([([start, done], 0)] * 2, engine="agy", PLE_FLOW="plain3")
    self.assertEqual(len(calls), 2)
    self.assertIn("record.csv", calls[0].argv[2])
    self.assertIn("0. Unread sources", calls[1].argv[2])


if __name__ == "__main__":
  unittest.main()
