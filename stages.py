"""Prompts of each stage, and the checks code makes between them.

The agent leaves its reasoning in small files under the work folder; the
functions here read those files and the saved deliverables and return what is
wrong in plain words. No task is named here, and nothing reads a grader or a
reference answer. `PLAIN4_RULES` and `gate_prompt` belong to the plain4 flow.
"""

from __future__ import annotations

import csv
import io
import json
import posixpath
import re
import zipfile

import plain5

ROUTES = ("calculation", "model", "memo")
MAX_SHOWN = 40

# --- reading what the agent wrote ------------------------------------------


def table(data: bytes | None) -> list[dict[str, str]]:
  """Rows of a CSV with lower-case headers; empty when it cannot be read."""
  if not data:
    return []
  rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig", "replace")))
  return [
      {str(k).strip().lower(): str(v or "").strip() for k, v in r.items() if k}
      for r in rows
  ]


def load_json(data: bytes | None):
  try:
    return json.loads((data or b"").decode("utf-8-sig", "replace"))
  except ValueError:
    return None


def _norm(name: str) -> str:
  return re.sub(r"[^a-z0-9]+", "", str(name).lower())


def _words(text: str) -> str:
  return re.sub(r"\s+", " ", text)


# --- the contract ----------------------------------------------------------


def brief_names(brief: str) -> set[str]:
  """Field-like names the brief prints as code: snake_case words."""
  code = " ".join(re.findall(r"```.*?```|`[^`\n]+`", brief, re.S))
  return {w for w in re.findall(r"(?<![\w./-])[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+(?![\w/.-]|\.\w)", code)}


def contract_problems(contract, brief: str) -> list[str]:
  """What is wrong with the contract, checked against the brief's own words."""
  if not isinstance(contract, dict):
    return ["contract.json is missing or is not a JSON object"]
  out = []
  if contract.get("route") not in ROUTES:
    out.append(f"route must be one of {', '.join(ROUTES)}")
  files = contract.get("files")
  if not isinstance(files, list) or not all(isinstance(f, dict) and f.get("path") for f in files):
    return out + ["files must be a list of objects, each with a path"]
  low = brief.lower()
  for f in files:
    name = posixpath.basename(str(f.get("inside") or f["path"]))
    if name.lower() not in low:
      out.append(f"the brief does not name a file {name}")
    if not isinstance(f.get("fields", []), list) or not isinstance(f.get("decisions", {}), dict):
      out.append(f"{name}: fields must be a list and decisions an object")
      continue
    for field in f.get("fields", []):
      if str(field).lower() not in low:
        out.append(f"{name}: the brief does not print a field {field}")
    for field in f.get("decisions", {}):
      if field not in f.get("fields", []):
        out.append(f"{name}: decision {field} is not one of its fields")
  said = _norm(json.dumps(contract))
  missed = sorted(n for n in brief_names(brief) if _norm(n) not in said)
  if missed:
    out.append("the brief prints these names, and the contract has none of them: "
               + ", ".join(missed[:MAX_SHOWN])
               + ". Add each as a field or allowed value, or list it under"
               " \"not_fields\" when it is neither")
  if contract.get("route") == "memo" and not contract.get("questions"):
    out.append("a memo needs its questions listed under questions")
  return out


# --- the saved files against the contract ----------------------------------


def unpack(files: dict[str, bytes]) -> dict[str, bytes]:
  """Files by base name, with the members of any zip added."""
  out = {}
  for path, data in files.items():
    out.setdefault(posixpath.basename(path).lower(), data)
    if path.lower().endswith(".zip"):
      try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
          for info in z.infolist():
            if not info.is_dir() and info.file_size < 50_000_000:
              out.setdefault(posixpath.basename(info.filename).lower(), z.read(info))
      except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError):
        pass
  return out


def _json_keys(value, out: set[str]) -> set[str]:
  if isinstance(value, dict):
    for k, v in value.items():
      out.add(_norm(k))
      _json_keys(v, out)
  elif isinstance(value, list):
    for v in value:
      _json_keys(v, out)
  return out


def _sheet_names(data: bytes) -> set[str] | None:
  import openpyxl  # pylint: disable=g-import-not-at-top

  try:
    book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    return {_norm(n) for n in book.sheetnames} | {_norm(v) for s in book for row in s.iter_rows(max_row=2000, values_only=True)
            for v in row if isinstance(v, str)}
  except Exception:  # pylint: disable=broad-exception-caught
    return None


def file_problems(contract: dict, files: dict[str, bytes]) -> tuple[list[str], list[str]]:
  """(problems, notices) of the saved files against the contract."""
  have, problems, notices = unpack(files), [], []
  for f in contract.get("files", []):
    name = posixpath.basename(str(f.get("inside") or f["path"]))
    data = have.get(name.lower())
    if data is None:
      problems.append(f"MISSING {name}")
      continue
    fields = [str(x) for x in f.get("fields", [])]
    if not fields:
      continue
    ext = posixpath.splitext(name.lower())[1]
    if ext in (".csv", ".tsv"):
      rows = table(data)
      heads = {_norm(k): k for k in (rows[0] if rows else {})}
      absent = [x for x in fields if _norm(x) not in heads]
      extra = [k for n, k in heads.items() if n not in {_norm(x) for x in fields}]
      if not rows:
        problems.append(f"{name}: it has no data rows")
      if extra and rows:
        notices.append(
            f"{name}: the brief does not name the column(s) {', '.join(extra[:20])}."
            " A reader who follows the brief never sees them. If any holds part of a"
            " decision, change the design or the plan so that the named fields alone"
            " say it")
      for field, allowed in (f.get("decisions") or {}).items():
        if not isinstance(allowed, list) or not allowed or not rows:
          continue
        ok = {_norm(a) for a in allowed}
        bad = sorted({r.get(field.lower(), "") for r in rows if r.get(field.lower())
                      and _norm(r[field.lower()]) not in ok})
        if bad:
          problems.append(f"{name}: {field} holds {', '.join(bad[:5])}; the brief"
                          f" allows {', '.join(map(str, allowed[:12]))}")
    elif ext == ".json":
      keys = _json_keys(load_json(data), set())
      absent = [x for x in fields if _norm(x) not in keys]
    elif ext in (".xlsx", ".xlsm"):
      seen = _sheet_names(data)
      absent = [] if seen is None else [x for x in fields if _norm(x) not in seen]
    else:
      continue
    if absent:
      problems.append(f"{name}: these fields of the brief are not in it: "
                      + ", ".join(absent[:MAX_SHOWN]))
  return problems, notices


# --- the work record -------------------------------------------------------


def record_problems(contract: dict, record: dict[str, bytes | None]) -> list[str]:
  """What the agent's own record still leaves open."""
  out = []
  if contract.get("route") == "memo":
    rows = table(record.get("decisions.csv"))
    if not rows:
      return ["decisions.csv is missing or empty: one row for each question of the task"]
    if len(table(record.get("compare.csv"))) < 5:
      out.append("compare.csv is missing or nearly empty: compare each value, date and"
                 " name you rely on with every other place that prints it")
    if len(rows) < len(contract.get("questions") or []):
      out.append(f"decisions.csv has {len(rows)} rows for"
                 f" {len(contract['questions'])} questions")
    for r in rows:
      name, result = r.get("question", "?")[:80], r.get("result", "").upper()
      if result not in ("SETTLED", "CONDITIONAL", "WITHHELD"):
        out.append(f"{name}: result must be SETTLED, CONDITIONAL or WITHHELD")
      elif result != "SETTLED" and not (r.get("missing") and r.get("who_acts")):
        out.append(f"{name}: {result} needs the missing record and who must act")
      if not r.get("governing_record"):
        out.append(f"{name}: no governing record is named")
    return out

  checks = table(record.get("checks.csv"))
  if not checks:
    out.append("checks.csv is missing or empty: one row for each limit, item and stage")
  open_rows, bare = [], []
  for r in checks:
    result = r.get("result", "").upper()
    where = " / ".join(x for x in (r.get("limit"), r.get("item"), r.get("stage")) if x)
    if result in ("FAIL", "OPEN"):
      open_rows.append(f"{result}: {where[:160]} {r.get('note', '')[:160]}".strip())
    elif result not in ("PASS", "NA") or (result == "NA" and not r.get("note")):
      bare.append(where[:100])
  out += open_rows[:MAX_SHOWN]
  if bare:
    out.append("these checks have no result, or NA without a reason: " + "; ".join(bare[:15]))
  stages = [str(s) for s in contract.get("stages") or []]
  seen = {_norm(r.get("stage", "")) for r in checks}
  unseen = [s for s in stages if _norm(s) not in seen]
  if checks and unseen:
    out.append("no check covers the stage(s) " + ", ".join(unseen))
  decisions = {d for f in contract.get("files", []) for d in (f.get("decisions") or {})}
  if contract.get("objective") and decisions:
    search = {_norm(r.get("field", "")): r for r in table(record.get("search.csv"))}
    dull = []
    for d in sorted(decisions):
      r = search.get(_norm(d))
      if not r or (len(re.split(r"[;|]", r.get("tried", ""))) < 2 and not r.get("why_fixed")):
        dull.append(d)
    if dull:
      out.append("search.csv must show at least two values tried, or why the value is"
                 " fixed, for: " + ", ".join(dull[:MAX_SHOWN]))
  return out


# --- the challenge ---------------------------------------------------------


def challenge_result(data: bytes | None) -> dict | None:
  """The checker's report, or None when it cannot be used."""
  got = load_json(data)
  if not isinstance(got, dict) or not isinstance(got.get("findings"), list):
    return None
  rows = [f for f in got["findings"] if isinstance(f, dict)]
  kind = lambda f: str(f.get("result", "")).upper()
  try:
    value = float((got.get("objective") or {}).get("value"))
  except (TypeError, ValueError, AttributeError):
    value = None
  planted = [p for p in got.get("planted") or [] if isinstance(p, dict)]
  return {
      "fail": [f for f in rows if kind(f) in ("FAIL", "OPEN")],
      "objective": value,
      "caught": sum(p.get("caught") is True for p in planted),
  }


def finding_line(f: dict) -> str:
  parts = [str(f.get("result", "")).upper(), str(f.get("item", "")), str(f.get("stage", "")),
           str(f.get("limit", "")), f"({f['source']})" if f.get("source") else ""]
  tail = f"computed {f.get('computed', '?')}, allowed {f.get('allowed', '?')}"
  return (" ".join(p for p in parts if p) + ": " + tail + ". " + str(f.get("why", "")))[:700]


def accept(best: dict | None, new: dict) -> tuple[bool, str]:
  """Whether a changed version replaces the best saved one: only with fewer failures.

  A better objective is no reason. In the blind runs of 24-25 December every saving
  taken after the check gained little or broke a mandatory limit.
  """
  if best is None:
    return True, "first checked version"
  a, b = len(best["fail"]), len(new["fail"])
  return b < a, f"{b} failed or open checks against {a}"


# --- prompts ---------------------------------------------------------------

COMMON = """\
- Follow the requested format, paths, file names and field names exactly.
- Read every input file, drawings and images included. Read each value taken from a
  drawing twice, the second time zoomed in, and compare it with the schedule or table
  that also gives it.
- A statement in a record is a claim until its source supports it. Use the current
  revision, never a superseded one, and say which document governs a conflict.
- A decision counts only where the brief asks for it. Never put part of an answer in
  an extra column, a note or another file.
- Write Python to script files and run those, on Python 3.
- When you finish, reopen the saved files as the reader will get them."""

# Added to COMMON in the plain2 flow.
PLAIN2_RULES = """\
- Keep a list of every doubt, assumption and risk you write down. Settle each before you
  finish: read the source, compute it, or change the deliverable so that it holds either
  way. State one that stays open in the deliverable, not only in your final message.
- When you find that an input, a document or an assumption does not apply, list everything
  that depends on it. Recompute each from the right value or mark it undetermined; never
  carry it on as provisional.
- Apply each rule to every item it covers, not only where you first noticed it. Take a
  required list of checks or items from the document that governs it, and give every one a
  result: pass, fail or inconclusive, with the basis.
- Where requirements are to be listed, write one row for each requirement used, with its
  clause, table or label as printed in the source. Nothing you used may be missing.
- A self-check tests the brief's sentence exactly as it is worded. Add no exemption,
  tolerance or skip that the brief does not state. Test every hard limit on the saved files,
  not on your working data. If a check fails, change the deliverable, not the check.
- Give an approval, release or other go-ahead only when the records show that each stated
  condition is met. Otherwise withhold it and say what is missing. This is about go-aheads
  only: always complete the designs and calculations you were asked for.
- Report every conflict between records and every permission the work needs that no record
  gives, even when it does not change the result, and say what a reported figure leaves
  out. Put this in the deliverable where its format has room for text, never by adding
  fields to a fixed format.
- When the least-cost or best design is asked for, search every variable you are free to
  choose until a finer step gains nothing. Add no margin the brief does not ask for.
- In headline numbers make only the changes the brief calls for. Give refinements of your
  own separately, with their effect.
- When you start from a template or an earlier document, decide on every paragraph: keep it
  because it applies, replace it, or delete it. Leave no placeholder or guidance text.
- Answer each thing asked with a specific value, name or verdict, not with a summary."""

_NO_MARGIN = "Add no margin the brief does not ask for."
# The plain2 rules as plain3 gives them, with the margin rule for its own case only.
PLAIN3_BASE = PLAIN2_RULES.replace(
    "choose until a finer step gains nothing. " + _NO_MARGIN,
    """choose until a finer step gains nothing. For a design scored on least cost, add no
  margin beyond the brief's, allowing only for rounding to the stated precision.""")

# Added to PLAIN3_BASE in the plain3 flow.
PLAIN3_RULES = """\
- Satisfy every hard constraint on every item before you optimise anything. After each
  change, rerun all checks on the exported files.
- Justify every component, clause and recommendation you add from a source. Remove what has
  none.
- A memo opens with the verdict. Then give each condition as met, not met or not on file,
  with the rule behind the conclusion.
- Sort your doubts: first those that touch a hard requirement or the final decision. Settle
  those before any other.
- Save every hard requirement as one check script, {contract}
  Write it before you optimise and complete it as you find requirements. The harness runs it
  itself when you stop. While it reports a failure the job is not finished: change the
  deliverable, not the check.
- When a tool result ends with a line that says it was SHORTENED, fetch the rest with the
  call it gives before you rely on that source.
- Never convert or reformat a source document in a way that drops its notes, comments or
  footnotes. Read the original.
- Keep one record file from the start: {record}, a CSV with the columns kind, text, source,
  applies_to, basis, status. Write it with a script, so that commas and quotes stay
  intact, and add each row as soon as it arises:
  - requirement: text is the clause wording copied exactly, source its document and clause,
    applies_to the items it covers, or ALL; status open or met.
  - decision: text is what you chose, basis the alternative you rejected and why.
  - number: text is the quantity and its value, basis either "required by the brief" or
    "my own choice". A margin, tolerance or limit you set yourself is your own choice.
  - doubt: text is the question, status open or settled, basis what settled it.
- Reread the whole record file, the rows for ALL items included, before each major section
  of the work.
- A long conversation may be compacted: earlier messages are replaced by a summary, which
  can drop a rule, change its wording or turn a doubt into a decision. Whenever you find
  yourself working from such a summary, first reread the whole of {record} and the task,
  which is saved in {brief}, before you go on."""

# The rules of the plain4 flow, added to COMMON: those of plain2 and plain3 without what
# served the finish review, and with the doubt gate and the register in their place.
PLAIN4_RULES = """\
Requirements and design
- Satisfy every hard constraint on every item before you optimise anything.
- Apply each rule to the objects its text names. Before you apply a rule to a class of
  items, copy into the record the words of the source that define what it covers. Then apply
  it to every such item, not only where you first noticed it.
- A tolerance or limit in the brief is for checking, never an allowance to design into.
  Parts that join meet exactly, with no overlap and no gap.
  A check for interference between solids tests every pair, joined parts of one run
  included, and counts any overlap above zero as a failure. Fix what it finds; do not
  note it as a risk and deliver.
- Keep the final design slightly inside every hard limit, by about 1-2%. Where the brief
  sets a margin, use that one. Where it scores the design on least cost or a minimum, stay
  inside by at least the rounding of the reported value, and add no more.
- When the least-cost or best design is asked for, search every variable you are free to
  choose until a finer step gains nothing.
- After the last change, whatever it was, test the final exported design against every
  limit again.
- Justify every component, clause and recommendation you add from a source. Remove what has
  none.
- In headline numbers make only the changes the brief calls for. Give refinements of your
  own separately, with their effect.
- Report values unrounded, to the precision of the source or the computation, with units.

Doubts
- Settle each doubt before you finish: read the original source and quote it, or compute
  the answer. Writing a doubt down in the deliverable does not settle it. Take first those
  that touch a hard requirement or the final decision.
- When a source contradicts an assumption or an input you started from, void everything
  computed from it: list it, and redo every number, item and sentence from the right value.
  Never carry the old value forward "provisionally".
- Every doubt that touches a hard requirement or the final decision ends in one firm
  position, of exactly these kinds:
  - settled: a quoted source or a computation decides it.
  - not on file: the governing document requires a record, test, approval or determination,
    and none is on file for this item. Then the requirement is NOT MET. Say so plainly, and
    name the one thing that must be produced and by whom. Do not compute, state or apply
    values from a substitute, a similar item, an earlier project or an assumption, not even
    conditionally or provisionally.
  - conflict: two sources differ. Apply the governing document's own rule of precedence,
    quote it, and report the conflict.
  A doubt that touches neither may stay open.
- The absence of a required record is itself the finding. The decision does not wait for the
  record and does not work around it.

Verdicts and reports
- Give every item of a required list of checks or items a result, with its basis. A clear
  pass or a clear breach is stated as such. Write "inconclusive" or "cannot determine" only
  when no governing rule decides the case. Where a required record is not on file the rule
  does decide it: not met.
- State plainly what the records do establish, that is what was done, passed or satisfied,
  as well as what they do not. Never downgrade an established fact to "not established".
- Give an approval, release or other go-ahead only when the records show that each stated
  condition is met. Otherwise withhold it and say what is missing. This is about go-aheads
  only: always complete the designs and calculations you were asked for.
- Report plainly every conflict between records and every permission, approval or record the
  work needs that is not on file, even when it does not change the result, and say what a
  reported figure leaves out. Put this in the deliverable where its format has room for
  text, never by adding fields to a fixed format.
- With every obstacle you report, give the route through it that the governing procedure
  provides: who acts, and by which instrument. Do not answer it with a redesign that nobody
  asked for.
- A memo opens with the verdict. Then give each condition as met or not met, with the rule
  behind the conclusion. A condition whose required record is not on file is not met.
- Answer each thing asked with a specific value, name or verdict, not with a summary.
- When you start from a template or an earlier document, decide on every paragraph: keep it
  because it applies, replace it, or delete it. Leave no placeholder or guidance text.

Sources
- When a tool result ends with a line that says it was SHORTENED, fetch the rest with the
  call it gives before you rely on that source.
- The last line of a document read counts what the text leaves out: comments, tracked
  changes, hidden rows and the like. Fetch it for every document you rely on, with
  read_document and `include`. For a document that governs the work, read it with
  include="all" from the start. A comment or a tracked change can alter what the text says.
- Never convert or reformat a source document in a way that drops its notes, comments or
  footnotes. Read the original.
- Decide early which documents govern the work: those whose rules the deliverable must
  satisfy. Reference works, inputs and background do not govern. List them in the record
  with the parts that apply to this job, no wider than they do. Call list_clauses for each,
  and give every listed unit inside those parts a requirement row. Units elsewhere need none.
- When a deliverable is itself a register, schedule or list of requirements, build it by
  script from the output of list_clauses for its governing document, so that no unit is
  missed.

Check script
- Save every hard requirement as one check script, {contract}
  Write it before you optimise and complete it as you find requirements. The harness runs it
  itself when you stop. While it reports a failure the job is not finished: change the
  deliverable, not the check.

Record
- Keep one record file from the start: {record}, a CSV with the columns kind, text, source,
  applies_to, basis, status, touches, settled_by, redone, needed, id, depends_on. Write it
  with a script, so that commas and quotes stay intact, and add each row as soon as it
  arises. The harness reads it when you stop and sends you back for what is not settled.
  - governing: one row for each document that governs the work. source is its path, basis why
    it governs, applies_to the parts that apply, as ids or headings that list_clauses gives,
    separated by semicolons, or ALL; status is applies. A part inside them that does not
    apply gets one row of its own, with status does not apply and the reason in basis. If no
    source document governs the work, write one row with source none.
  - requirement: text is the clause wording copied exactly; source is the document's file
    name and the id exactly as list_clauses gives it; applies_to the items it covers, or ALL;
    status is applies or does not apply; basis is the result where it applies, and the reason
    where it does not. One id for each row; units that do not apply, for one and the same
    reason, may share a row, with every id written out, never as a range. Rows of a register
    you deliver hold one value in each numeric cell, and list the inputs used as well as the
    results.
  - decision: text is what you chose, basis the alternative you rejected and why.
  - number: text is the quantity and its value, basis either "required by the brief" or
    "my own choice". A margin, tolerance or limit you set yourself is your own choice.
    status is used or void; depends_on is the id of each doubt it rests on.
  - doubt: id is a short name such as D1; text is the question; touches is hard requirement,
    final decision or neither; status is settled, not on file or conflict, and open only
    until you have one of these. settled_by is the source file and the words quoted from it,
    or the computation; for not on file the quoted rule that requires the record, for
    conflict the quoted rule of precedence. redone is what was recomputed, rewritten or taken
    out because of it. For not on file, needed names the one thing to be produced and by
    whom, and every number that depends on the doubt is void and out of the deliverable.
  - assumption: text is what you took as given; status is holds or contradicted, with
    touches, settled_by and redone as for a doubt.
- Reread the whole record file, the rows for ALL items included, before each major section
  of the work.
- A long conversation may be compacted: earlier messages are replaced by a summary, which
  can drop a rule, change its wording or turn a doubt into a decision. Whenever you find
  yourself working from such a summary, first reread the whole of {record} and the task,
  which is saved in {brief}, before you go on."""

CALCULATION = """\
Work in this order and keep the record files in {work}/ as you go.

1. Values. Put every number the job uses in {work}/values.csv: id, value, unit, document,
   clause, note. Take it from the document that governs. Your scripts read numbers from
   this file and hold none of their own. Settle how each limit is to be read before you
   design: what it applies to, whether it is inclusive, which quantity it limits.
2. First version. Solve the job with those values, save a complete valid deliverable,
   then improve it.
3. Checks. {work}/checks.csv has one row for each limit, item and stage of the work:
   limit, source, item, stage, demand, capacity, unit, result, note. Walk every
   document clause by clause so that no limit is missed, and every stage, not only the
   main one. result is PASS, FAIL, OPEN or NA. A doubt, a caution, an assumption the
   records do not support or "to be confirmed on site" about a mandatory limit is OPEN,
   and an OPEN row is a failed check: change the design until the limit is met whichever
   way the doubt falls.
4. Search. When something is to be minimised or maximised, every field you are free to
   choose is a variable, settings and set points as well as sizes and counts. Search them
   together by script, not one at a time. Record it in {work}/search.csv: field, tried
   (values separated by ;), chosen, why_fixed (only when it was not free). Where a
   limit is compared with an estimate or a calculation another engineer could do slightly
   differently, such as settlement, temperature, flow or strength, stay about 5% inside it:
   one broken limit costs far more than the last few percent of the objective.
5. Requirement lists. Where a deliverable lists the requirements applied, export it by
   script from values.csv: one row for one document, one clause and one quantity, with the
   value and unit printed there and the clause or row label printed there. Include raw
   inputs, coefficients, factors, every capacity compared, limits, and requirements stated
   in words. A value the documents only imply goes in as computed, under its clause. A
   requirement you met but did not list counts as missed. When rows are limited, drop
   repeats and your own results first.
6. Recalculate from the final version, so that every file gives the same values."""

MODEL = CALCULATION + """
7. The deliverable is a drawing or model. Build it by script, then open the saved file
   with a separate script and measure it: positions, clearances, counts, names and types.
   checks.csv holds what was measured in the file, not what was intended."""

MEMO = """\
Before writing, complete {work}/decisions.csv, one row for each question, check or item
the task asks you to settle, and for each one its governing procedure makes necessary:
question, governing_record, facts, conflicts, missing, conclusion, result, who_acts.

- facts: the values with units and where each is printed. conflicts: every place where two
  records disagree, or where a premise given in the request or in a record is not what its
  source shows, and which one governs.
- missing: the record that would settle it and is not on file, is outdated or is for
  another item. Look for what is absent as carefully as for what is there.
- result: SETTLED when the records decide it, and then decide it firmly. WITHHELD when the
  record it needs is missing: give no figure, pass or approval in its place, and do not
  build one from indirect evidence. CONDITIONAL when it holds only if something named is
  done first. who_acts names the person or party who must supply or decide.

Next compare the records with each other in {work}/compare.csv: quantity, value_1, place_1,
value_2, place_2, agree. Take every value, date, revision, elevation, dimension, material
property, name and recipient that bears on the matter, find each other place in the files
that prints it, and record both. Compare the text of a report with its own tables, a
calculation's stated basis with the drawing it cites, and who was sent a record with who
should have been. State each disagreement in the document, with both values and places.

Then write the document from these tables. Put the decisions first, each with its evidence,
its limit and its source. State what your conclusion does not cover, carry each effect into
the items that depend on it, and end with the open items: what is missing, what that
prevents and who must supply it. Work through the numbers yourself and show them."""

RULES = {"calculation": CALCULATION, "model": MODEL, "memo": MEMO}

CONTRACT = """\
Read the task and the brief it points to. Do not solve anything yet. Write
{work}/contract.json, which states exactly what must be handed over:

{{"route": "calculation" | "model" | "memo",
 "files": [{{"path": "file to save", "inside": "name within the archive, or null",
            "fields": ["every column, key or parameter name the brief prints for it"],
            "decisions": {{"field you are free to choose": ["allowed values, if listed"]}}}}],
 "not_fields": ["names the brief prints that are neither"],
 "items": ["what is graded separately: each plant, circuit, zone, wall ..."],
 "stages": ["each stage or state the brief or the work passes through"],
 "objective": {{"name": "...", "direction": "min" | "max"}} or null,
 "questions": ["memo only: each thing to be settled"]}}

route is calculation when numbers must be worked out or a design chosen, model when the
main result is a drawing or building model, memo when it is a written review or decision.
Copy names exactly as printed. In decisions list every field whose value is your choice,
settings and set points included. {index}

Stop when the file is saved."""


def review_prompt(work: str, problems: list[str], minutes: int | None,
                  sources: str = "", record: str = "",
                  brief: str = "", findings: str = "") -> str:
  """The finish review of the plain2 flow, sent to the conversation that did the work.

  The plain3 flow adds `sources` (step 0), `record` (step 3), `brief`, the saved text
  of the task, which a compacted conversation no longer starts with, and `findings`:
  what the check script and the text checks found.
  """
  found = ("\n\nThe harness opened the output files and found these problems; fix them as"
           " well:\n" + "\n".join(f"- {p}" for p in problems)) if problems else ""
  clock = f" You have about {minutes} minutes for this." if minutes else ""
  return f"""\
Before this job is closed, review it once against the brief as a strict checker would.{clock}
Read the task again{f", in {brief}" if brief else " from the start of this conversation"}, then do these steps in order.

{sources}1. Open points. Go through your notes, your scripts' output, the saved files and your last
   message, and list every doubt, assumption, risk, caveat, provisional value and "if" you
   wrote in any of them. For each one do the first of these that is possible:
   a. settle it: read the governing source or compute it, and correct whatever depends on it;
   b. change the deliverable so that it holds under both readings;
   c. state it plainly in the deliverable, with what is missing and what it affects.
   Work each point out again from the evidence. Do not reverse a sound result merely because
   it was doubted, and do not add caveats to a point that is settled.
2. Requirements. From the brief, and from the documents it makes binding, take every sentence
   with shall, must, required or the like, and every item, case, file or stage it applies to.
   Save the table as {work}/review.csv with the columns requirement, source, item, result, basis:
   one row for each requirement and item, no blank results. Take each result from the saved
   files, reopened, with a script wherever a script can test it. Test the exact wording of the
   brief, with no exemption, tolerance or skip that it does not state.
{record}{4 if record else 3}. Fixes. Correct every failure in the deliverable itself, then test the affected rows again.
   If you cannot tell whether a row passes, settle it as in step 1.

Protect what is already saved. Never replace a complete, valid file with an incomplete one:
write the new version beside it under {work}/, open and check it, then move it into place. Do not
delete or rename an output file. If nothing needs changing, leave the files as they are.
The review table is your working record and not a deliverable.{found}{findings}

End with the complete final answer to the task, in the form the task asks for, as if the
earlier one had not been sent. Do not describe this review in it."""


_WHICH_SOURCES = """\
Many files on a shared store belong to other matters. Read only those that could govern
   or change this job, judged from the brief, the file's name and folder, and references to
   it in documents you have already read. Read those in the original and to the end, and
   carry what they change into the work."""


def sources_step(work: str, unread: dict | None, most: int) -> str:
  """Step 0 of the plain3 review: source files that were not shown in full."""
  note = ("Files that the brief names come first, then those that documents you read refer"
          " to, then those whose names suggest that they govern work, then the rest. Counted is what read_file, read_document and view"
          " returned and what a shell command plainly printed. What your scripts read is"
          " not tracked.")
  if unread is None:
    return ("0. Unread sources. The harness could not list the source files. List them"
            f" yourself. {_WHICH_SOURCES}\n")
  if unread["cut"]:
    note += (f" There are more source files than the {unread['tracked']:,} tracked; look"
             " through the rest yourself.")
  cannot = unread["unreadable"]
  if cannot:
    note += (" Not readable with these tools: " + ", ".join(cannot[:most])
             + (f" and {len(cannot) - most} more" if len(cannot) > most else "") + ".")
  gaps = unread["gaps"]
  if not gaps:
    return (f"0. Unread sources. The {unread['tracked']:,} source files on record were all"
            f" shown to you in full, or cannot be read with these tools. {note}\n")
  listed = "\n".join(f"   - {path}: {what}" for path, what in gaps[:most])
  if len(gaps) > most:
    listed += f"\n   - and {len(gaps) - most} more files, further down in the order below"
  return f"""\
0. Unread sources. These source files, or parts of them, were never shown to you:
{listed}
   {note}
   {_WHICH_SOURCES}
   Dispose of all the others together in ONE row of {work}/review.csv, with result
   NOT APPLICABLE or READ and one reason. Do not open a file only to rule it out, and do not
   write a row for each.
"""


def record_state(data: bytes | None) -> tuple[str, bool]:
  """What the record file of the plain3 flow holds, and whether it is too thin to use."""
  if not data or not data.strip():
    return "missing", True
  try:
    rows = table(data)
  except csv.Error:
    rows = []
  if not rows or "kind" not in rows[0]:
    lines = len(data.splitlines())
    return f"{len(data):,} bytes, {lines} lines, rows not readable", len(data) < 300
  kinds = [r["kind"].lower() for r in rows]
  has = lambda kind, column, word: sum(
      r["kind"].lower().startswith(kind) and word in r.get(column, "").lower() for r in rows)
  count = ", ".join(f"{sum(k.startswith(kind) for k in kinds)} {kind}"
                    for kind in ("requirement", "decision", "number", "doubt"))
  return (f"{len(data):,} bytes, {len(rows)} rows ({count};"
          f" {has('doubt', 'status', 'open')} doubts open,"
          f" {has('number', 'basis', 'own choice')} numbers of its own choice)",
          len(rows) < 5 or not any(k.startswith("requirement") for k in kinds))


def record_step(record: str, thin: bool) -> str:
  """The step of the plain3 review that compares the files with the record."""
  first = (" The harness found this file missing or nearly empty. First rebuild it from the"
           " brief and the sources, not from memory: every requirement in its exact words,"
           " every decision, every number you chose and every doubt." if thin else "")
  return f"""\
3. Record.{first} Read the whole of {record} and compare the delivered files with it row
   by row, the rows for ALL items included. Test each row on the saved files:
   - requirement: the files satisfy it as it is worded, for every item it covers;
   - number of "my own choice": it is not presented as required, and it is not in a
     headline figure unless the brief calls for it;
   - doubt still open: settle it, or state it in the deliverable;
   - decision: the files follow it, and its reason still holds.
   Add any requirement from step 2 that the record lacks.
"""


def compacted_prompt(instruction: str, work: str, record: str, thin: bool,
                     minutes: int | None) -> str:
  """Sent after a turn in which the engine compacted the conversation (plain3)."""
  clock = f" You have about {minutes} minutes for this." if minutes else ""
  missing = (" It is missing or nearly empty: rebuild it first from the task and the"
             " sources, not from the summary." if thin else "")
  return f"""\
The conversation was compacted while you worked: earlier messages were replaced by a
summary. A summary can drop a rule, change its wording or turn a doubt into a decision, so
do not finish on its word alone.{clock} Do these steps in order.

1. Reread the whole record file, {record}, to its last row.{missing}
2. Reread the task, repeated in full below, and the brief or other governing documents it
   points to.
3. Compare the record with what is saved, row by row. Where the summary and the record or a
   source differ, the source decides. Correct what does not match, and add to the record
   any requirement that it lacks.
4. Finish any work that is still open, including checks you had planned.

Protect what is already saved. Never replace a complete, valid file with an incomplete one:
write the new version beside it under {work}/, open and check it, then move it into place. Do
not delete or rename an output file. If nothing needs changing, leave the files as they are.

End with the complete final answer to the task, in the form the task asks for, as if the
earlier one had not been sent. Do not describe this check in it.

The task, unchanged:

{instruction}"""


PROTECT = """\
Protect what is already saved. Never replace a complete, valid file with an incomplete one:
write the new version beside it under {work}/, open and check it, then move it into place. Do
not delete or rename an output file."""

FINAL = """\
End with the complete final answer to the task, in the form the task asks for, as if the
earlier one had not been sent. Do not describe this step in it."""


def _bullets(lines: list[str], most: int) -> str:
  text = "\n".join(f"- {x}" for x in lines[:most])
  return text + (f"\n- and {len(lines) - most} more" if len(lines) > most else "")


def check_findings(contract: str, script: str, *, why: str = "", total: int = 0,
                   failed: int = 0, lines: list[str] = (), removed: list[str] = (),
                   scan: list[str] = (), undone: str = "", most: int = 30,
                   epsilon: bool = False, broken: list[str] = ()) -> str:
  """What the harness found when it ran the check script; "" when there is nothing.

  `epsilon` says that a floating-point epsilon may stay in the script (plain4). `broken`
  are lines of the earlier script that passed before the last change and fail now (plain5).
  """
  parts = []
  if undone:
    parts.append(undone)
  if why:
    parts.append(f"The harness could not use your check script: {why}. Write or repair it,"
                 f" run it, and correct every failure it finds. It is {contract}")
  if failed:
    parts.append(
        f"The job is not finished. The harness ran {script} on the saved files:"
        f" {failed} of {total} checks failed.\n{_bullets(list(lines), most)}\n"
        "Change the deliverables until every check passes on every item. Do this before"
        " anything else, and take it before cost or any other objective. When a small change"
        " does not help, rework the design for the items concerned. Change a check only when"
        " its wording is not the source's, and quote the source's sentence beside it.")
  if removed:
    parts.append(
        "These checks failed before your last change, and your check script no longer"
        f" has them, so they do not count as passed:\n{_bullets(list(removed), most)}\n"
        "Put each one back and make the deliverable pass it, or quote in a comment in the"
        " script the sentence of the brief that makes it not apply.")
  if broken:
    parts.append(
        "These checks of your earlier script passed before your last change. The earlier script"
        " fails them on the files as they are now, and your present script does not report"
        f" them:\n{_bullets(list(broken), most)}\n"
        "For each one, find out what your change did to the deliverable. Where a required"
        " result, part, row or statement was lost, restore it. Where the earlier check was wrong"
        " or only its wording is out of date, quote in a comment in the script the sentence of"
        " the source that shows it, and test the requirement in its present form.")
  if scan:
    parts.append(
        "These lines of your check script may let a failure pass:\n"
        f"{_bullets(list(scan), most)}\nFor each one, quote in a comment beside it the"
        " sentence of the brief that allows it. Where there is none, remove the exemption"
        " and run the script again. A line that lets nothing pass can stay."
        + (" So can a floating-point epsilon of at most 1e-6, relative." if epsilon else ""))
  return "\n\n".join(parts)


# The lists of one gate turn, at most this long each.
MAX_GATE_ROWS, MAX_GATE_IDS = 40, 25

# The rule blocks of plain5 (plain5.py), each of which a turn can send by itself.
P5_NAMES = tuple(plain5.BLOCKS)
p5_block = plain5.block


def register_findings(missing: dict[str, list[dict]], cut: dict[str, str],
                      most: int = MAX_GATE_IDS, bare: list[str] | None = None) -> str:
  """What the plain4 gate says about the governing documents and their units.

  Args:
    missing: Units in applying parts that have no row, by document.
    cut: Governing documents whose list was not read to its end, and what is left.
    most: How many units to quote.
    bare: Parts that the record marks as not applying without a reason.
  """
  parts = []
  total = sum(map(len, missing.values()))
  if total:
    lines, left = [], most
    for path, units in missing.items():
      if left <= 0:
        break
      lines += [f"- {path}: {u['id']}" + (f" ({u['text'][:60]})" if u.get("text") else "")
                for u in units[:left]]
      left -= len(units[:left])
    if total > most:
      lines.append(f"- and {total - most} more; compare the output of list_clauses with the"
                   " record by script")
    parts.append(
        f"In the parts that you marked as governing, {total} unit(s) from list_clauses have no"
        " requirement row in your record:\n"
        + "\n".join(lines) + "\nAdd a row for each, with the file name and the id in"
        " `source`: whether it applies, and if not why; where it applies, the items it covers"
        " and the result. Then correct the deliverable where a row shows that something was"
        " missed. If a part does not govern this job after all, correct its governing row"
        " instead, with the reason.")
  if bare:
    parts.append("These parts are marked as not applying, without a reason in `basis`:\n"
                 + _bullets(bare, most))
  if cut:
    parts.append("list_clauses was not read to its end for: " + "; ".join(
        f"{path} ({what})" for path, what in list(cut.items())[:10])
                 + ". Fetch the rest, and give the units in applying parts their rows.")
  return "\n\n".join(parts)


def unread_findings(unread: dict | None, most: int) -> str:
  """What the plain4 gate says about source files that were not shown in full."""
  gaps = (unread or {}).get("gaps") or []
  if not gaps:
    return ""
  return ("These source files, or parts of them, were never shown to you:\n"
          + _bullets([f"{path}: {what}" for path, what in gaps], most)
          + "\nRead those that could govern or change this job, judged from the brief and the"
          " file's name, and carry what they change into the work. Leave the others.")


NO_GOVERNING = (
    "Your record has no governing row. Add one for each source document whose rules the"
    " deliverable must satisfy: its path in `source`, why it governs in `basis`, and in"
    " `applies_to` only the parts that apply to this job. Reference works, inputs and"
    " background do not govern. Call list_clauses for those documents, give each listed unit"
    " inside the parts that apply a requirement row, and correct the deliverable where a row"
    " shows that something was missed. If no source document governs the work, add one"
    " governing row with source none.")


def governing_notes(notes: list[str]) -> str:
  """What the gate could not compare; said only when a turn is sent anyway."""
  return ("The governing rows of your record could not be compared with the documents here:\n"
          + _bullets(notes, 10) + "\nCall list_clauses where it is missing, and name the parts"
          " by the ids it gives.") if notes else ""


def gate_prompt(doubts: list[str], register: str, others: list[str], work: str, brief: str,
                record: str, script: str, minutes: int | None) -> str:
  """Sends the agent back for what its record leaves unsettled (plain4).

  Args:
    doubts: The rows of the record that block the finish, one line each.
    register: What is missing from the requirement rows, or "".
    others: Further findings: the check script, the text checks, unread sources.
    work: The folder for working files.
    brief: The saved text of the task.
    record: The record file.
    script: The check script.
    minutes: Time for the turn.
  """
  clock = f" You have about {minutes} minutes for this." if minutes else ""
  parts = []
  if doubts:
    parts.append(f"""\
These points of {record} are not settled:
{_bullets(doubts, MAX_GATE_ROWS)}
For each one, in this order:
1. Settle it. Open the original source, quote in `settled_by` the file and the words that
   decide it, or compute the answer and give the computation. An assumption, a cautious
   reading or a remark in the deliverable settles nothing.
2. Redo every number, item and sentence that depends on it, in every file, and say in
   `redone` what you redid. A value that rested on a wrong assumption is void.
3. Where a governing document requires a record, test, approval or determination and none is
   on file for this item, that decides it: the requirement is not met. Set the status to "not
   on file", quote the rule in `settled_by`, and name in `needed` the one thing to be produced
   and by whom. Take every value from a substitute, a similar item, an earlier project or an
   assumption out of the deliverable, conditional ones too, and mark its number rows void.
4. Where two sources differ, set the status to "conflict", apply the governing document's own
   rule of precedence, quote it in `settled_by`, and report the conflict.
No doubt that touches a hard requirement or the final decision may stay open, and the
deliverable takes one firm position on each. Do not reverse a sound result merely because it
was doubted, and do not add caveats to a point that is settled.""")
  if register:
    parts.append(register)
  parts += [x for x in others if x]
  findings = "\n\n".join(parts)
  return f"""\
The job is not closed yet. The harness read your record and the saved files and found the
points below.{clock} The task is saved in {brief}; read again the parts that concern them.

{findings}

Then bring the files, the record and the check script into line with each other, and run
{script} yourself on the final saved files, all checks. The harness reads the record and runs
the script again when you stop, and puts the earlier files back if more checks fail than
before.

{PROTECT.format(work=work)}

{FINAL}"""


def lint_findings(lines: list[str]) -> str:
  return ("Possible defects that a simple text check found. Verify each one against the file"
          " and its source before you change anything; some will be harmless:\n"
          + "\n".join(f"- {x}" for x in lines)) if lines else ""


def repair_prompt(findings: str, work: str, brief: str, script: str,
                  minutes: int | None) -> str:
  """Sends the agent back to a job whose own checks fail (plain3)."""
  clock = f" You have about {minutes} minutes for this." if minutes else ""
  return f"""\
{findings}

The task is saved in {brief}; read again the parts that concern these points.{clock}
Then run {script} yourself on the saved files, all checks and not only the ones above. The
harness runs it again when you stop, and puts the earlier files back if more checks fail
than before.

{PROTECT.format(work=work)}

{FINAL}"""


NO_FINDINGS = "NO FINDINGS"


def reviewer_prompt(instruction: str, deliverables: list[str], scratch: str, report: str,
                    sources: str = "", avoid: str = "") -> str:
  """The task for a reviewer in a new conversation, who knows nothing of the work.

  Args:
    instruction: The brief.
    deliverables: Where the delivered files are.
    scratch: The folder the reviewer may write in.
    report: The file for the findings; "" when the closing message is the report.
    sources: Where the source files are, when the brief does not say so.
    avoid: Folders with the working notes of whoever did the job.
  """
  listed = "\n".join(f"- {p}" for p in deliverables)
  where = f"\nThe source files are in {sources}.\n" if sources else ""
  keep_out = (f" Do not open anything under {avoid}, nor scripts and notes left by whoever"
              " did the job: their reasoning must not steer you." if avoid else "")
  save = (f"Save the report in {report} and give the same text as your closing message."
          if report else "Give the report as your closing message.")
  return f"""\
Below is a job that someone else has done. You are the independent reviewer. Do not do the
job again and do not write to anyone: check whether the delivered files meet the brief.

=== The brief, as it was given to them ===
{instruction}
=== End of the brief ===

The delivered files:
{listed}
{where}
How to work:
- Read the brief, then the source files it makes binding, then the delivered files as they
  are on disk. List each hard requirement: a sentence with shall, must, required or the
  like, a format, a limit, an item that has to be covered.
- Test each one on every item it covers, with a script wherever a script can test it. Take
  values from the delivered files and from the sources, never from memory.
- Change nothing: you must not edit, replace, move or delete a delivered file or a source.
  Write only in {scratch}/.{keep_out}

Report only a failure of a requirement that the brief or a binding source states, and only
when someone else can reproduce it. Never report a saving, an optimisation, a matter of
style or a preference, nor something you could not confirm. For each failure give:
1. Requirement: the file, its printed clause, table or label, and the quoted wording.
2. Affected items: every one, by name.
3. How it was reproduced: the values found, where, and the calculation or the command.
4. Smallest fix: the least change to the delivered files that meets the requirement.

If there is no such failure, the report is the single line {NO_FINDINGS}. That is a good
answer when the work is right. {save}"""


def findings_prompt(report: str, path: str, brief: str) -> str:
  """Hands a reviewer's findings to the conversation that did the work."""
  return f"""\
An independent reviewer, who saw the brief, the sources and the saved files but not your
reasoning, reports the failures below (saved in {path}).

{report}

Reproduce each one first, on the saved files and in the source it cites; the task is in
{brief}. Where it is right, correct the deliverable with the smallest change that meets the
requirement on every item it covers. Where it is wrong, change nothing for it."""


def contract_prompt(instruction: str, work: str, index: str) -> str:
  return (f"{instruction}\n\n---\nThis job is done in steps. Step 1 only:\n\n"
          + CONTRACT.format(work=work, index=index))


def contract_fix_prompt(problems: list[str], work: str) -> str:
  return (f"{work}/contract.json does not match the brief:\n"
          + "\n".join(f"- {p}" for p in problems[:MAX_SHOWN])
          + "\nCorrect it, then stop.")


def work_prompt(route: str, work: str) -> str:
  return ("Step 2: do the whole job now and save the deliverables.\n\n"
          + RULES[route].format(work=work) + "\n\nThroughout:\n" + COMMON
          + "\n\nWhen you stop, the harness opens the saved files, compares them with the"
          " contract and reads your record. End with the final summary the task asks for.")


def return_prompt(problems: list[str], notices: list[str]) -> str:
  text = ("The harness checked the saved files and your record and found:\n"
          + "\n".join(f"- {p}" for p in problems[:MAX_SHOWN]))
  if notices:
    text += "\n\nAlso look at:\n" + "\n".join(f"- {n}" for n in notices)
  return text + ("\n\nSettle each one in the work itself. A failed or open check is closed"
                 " by changing the design, not the check or its wording. If an entry is"
                 " mistaken, show it from the source in the record. Then update every file"
                 " that depends on the change and end with the complete final summary.")


CHALLENGE = """\
---
Another engineer has done the task above and saved the files. You are the checker. Your
job is to find what is wrong before the client does.

- Read the brief, the project documents and the saved deliverables. Take every design
  value from the deliverables, reading only the fields the brief names. Do not open
  {work}/, except {work}/contract.json and {index}; the engineer's own calculations are
  there and would steer you.
- Do not change any deliverable. Keep your scripts in {work}/check/.
- Write your own calculation from the documents. For every item, every stage and every
  mandatory limit, recompute the demand and compare. Walk the documents clause by clause to
  find the limits, and look hardest at stages, states and side effects that are easy to
  pass over: start-up, draining, temporary conditions, part load, what leaves the site.
- Recompute every reported total from the files. Check that files agree with each other
  and that no decision sits outside the field the brief names for it.
- Before you trust your checker, copy the files, plant at least three different errors
  that break a limit or make files disagree, and confirm that it catches each.
- Report as OPEN a calculated limit that is met by less than the error of the method, such
  as a settlement at 98% of its limit. Do not look for savings.

Write {work}/challenge.json:
{{"planted": [{{"error": "...", "caught": true}}],
 "objective": {{"value": number recomputed from the files}},
 "findings": [{{"result": "FAIL" | "OPEN", "item": "", "stage": "", "limit": "",
              "source": "document, clause", "computed": "", "allowed": "",
              "why": "one or two sentences, with the change that would settle it"}}]}}

FAIL is a mandatory limit or stated requirement that is broken. OPEN is one the documents
leave in doubt for this design. List only these, not what
passes, and nothing that is a matter of taste. An empty list is a good answer when the
work is right. Then stop."""


def challenge_prompt(instruction: str, work: str, index: str, again: bool, few: bool = False) -> str:
  if few:
    return (f"{work}/challenge.json is missing, is not valid, or shows fewer than three"
            " planted errors caught. Complete it as asked, then stop.")
  if again:
    return ("The engineer has changed the files. Run your whole checker again on the files"
            f" as they are saved now, and write {work}/challenge.json afresh with every"
            " finding that still holds or is new. The engineer's answers to your last"
            f" findings, if any, are in {work}/replies.md: accept one only when the source"
            " it cites bears it out. Then stop.")
  return instruction + "\n\n" + CHALLENGE.format(work=work, index=index or "the clause index")


def close_prompt(findings: list[dict], work: str) -> str:
  return ("Step 3: a second engineer checked your saved files with an independent"
          " calculation and reports:\n"
          + "\n".join(f"- {finding_line(f)}" for f in findings[:MAX_SHOWN])
          + "\n\nFirst verify each one against the source. If it is right, or the doubt is"
          " real, change the design or the file so that the limit is met whichever way the"
          " doubt falls, in the fields the brief names. If it is wrong, change nothing for"
          f" it and give the source in {work}/replies.md. Do not use the"
          " occasion to save cost or to relax how a limit is read. Change nothing else."
          " Then recalculate, bring every file that depends on a change into line, update"
          f" {work}/checks.csv and end with the complete final summary of the task.")
