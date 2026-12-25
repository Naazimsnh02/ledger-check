"""What `PLE_FLOW=plain5` adds to plain4: named switches, their rules and prompt edits.

Each switch is on in plain5 and is turned off by `PLE_P5_<NAME>=0`. With all of them off
plain5 sends what plain4 sends. A switch may bring

  a block   A few rules that also stand alone, so that a later turn can send one by itself.
  edits     Sentences of the plain4 prompts that the block replaces, so that no two rules
            contradict each other.
  code      Behaviour of the harness, marked below; it lives in the module named there.

Nothing here knows any task.
"""

from __future__ import annotations

import os
from typing import Iterable

PREFIX = "PLE_P5_"

# Switch: what it does in code, beside its block; "" for a rule alone.
SWITCHES = {
    "settled": "quotes.py looks the quoted words up in the files that were opened",
    "onfile": "doubts.py no longer asks what was taken out of the work",
    "regress": "flow.py sends old checks that newly fail back once",
    "stage": "",
    "triggers": "doubts.py and register.py drop findings that only a wording caused",
    "decisions": "",
    "derived": "",
    "limits": "",
    "exceptions": "",
    "indoc": "",
    "columns": "",
    "classes": "",
    "assumptions": "",
    "register": "regtools.py: the tools register_rows and compare_register",
    "template": "",
    "search": "",
    "reading": "shellreads.py: a keyword search is not a read",
    "format": "",
}

BLOCKS = {
    "settled": """\
- Call a doubt settled only when you quote, word for word, the clause that answers it, from
  a file you have opened. Give the file and the clause in `settled_by`, the words in
  quotation marks.
- Where the requirement has a number, also show the calculation: numbers from the files, for
  the stage or item in question, against the limit. A plan to test or check later settles
  nothing.
- The documents supplied for the job govern over anything you remember. Where a cited
  standard is not supplied, work from the supplied document that covers the point, and say
  so.""",
    "onfile": """\
- When a required record, test, approval or determination is not on file, withhold only the
  conclusion that needs it. State the outcome in the governing document's own word for that
  case; write "not met" where it gives none. Name the one thing to be produced and by whom.
- Still compute and state everything that the filed documents do support, and what follows
  from it. Do not let a similar item, an earlier project or an assumption stand in for the
  missing record.
- Never take a part, row or component out of a design, count or register because a record is
  missing or no listed product fits in full. Carry it, and state the gap.""",
    "stage": """\
- The check of a numeric limit takes the demand, the limit and every input from the source
  documents again, for the actual stage, and compares them with the delivered value. It
  never reuses a number or an assumption of the design.
- Where the work has stages, operating states or configurations, list for each what is
  connected, removed, open or running. Then make a table that evaluates each limit at every
  stage. Carry a result from one stage to another only when nothing in that list changed.""",
    "decisions": """\
- Before you write a decision, review, reply or acceptance, make a decision table: one row
  for each condition and each decision asked for, with its own verdict, the clause that
  decides it, and the action. Never merge two verdicts into one.
- Decide wherever the standard gives the answer. Escalate only what it leaves open.
- Withhold the go-ahead while any condition is unmet.""",
    "derived": """\
- A condition or restriction on a figure applies to every figure derived from it. Say so at
  each of them.""",
    "limits": """\
- State the limits of each conclusion: what is not granted, what is not added, what is not
  proven, and what drives each number.""",
    "exceptions": """\
- Read a clause that you quote to its end, with its exceptions, notes and conditions, and say
  whether an exception applies.""",
    "indoc": """\
- Put every decision, condition and deciding figure in the text of the document that the
  recipient reads. An attachment or a table may repeat it but never be the only place.""",
    "columns": """\
- For each schedule or table that a decision rests on, go through every column and test its
  values against the governing rules, not only the column you came for.""",
    "classes": """\
- Before you apply a rule to a class of items, quote in the record the words that define the
  class. Then build a table of items by rules, and test every item against every rule and on
  every ground that the rule gives. Leave no cell empty.""",
    "assumptions": """\
- When you find that an assumption or an input is wrong, list every number, item and sentence
  that rests on it, in every file. Redo each one from the right value. Never carry the old
  value forward.""",
    "register": """\
- Build a register, schedule or list of requirements by script, from the clause list of its
  governing documents (register_rows, where you have that tool). Give each row one value,
  with its unit, and the clause as printed in the document that supplies it. File the inputs
  as well as the results.
- Then compare every document, clause, id and figure found anywhere in the package with the
  saved register, and the reverse (compare_register, where you have that tool). Add or
  correct a row for each difference, or know why it needs none.""",
    "template": """\
- When you start from a template or an earlier document, decide on every paragraph: keep it
  because it applies to this job, replace it, or delete it. Strip guidance to the author,
  options not chosen and requirements for work that is not in this job. Leave no
  placeholder.""",
    "search": """\
- Where cost or another objective is scored, first pass every hard limit. Then search each
  variable you are free to choose, alone and together, until a finer step gains nothing, and
  test every limit again on the result. Keep the headroom that the brief states.""",
    "reading": """\
- Open and read the documents that govern the work, the parts that apply from start to end. A
  keyword search finds a place; it is not a read.""",
    "format": """\
- Respect every limit that the brief sets on the deliverable itself, such as how many rows,
  pages or words are read. Put the governing rows and decisions inside that limit, ahead of
  background.""",
}

# How the first prompt groups the blocks.
GROUPS = (
    ("Settling, missing records and stages", ("settled", "onfile", "stage", "assumptions")),
    ("Decisions, reviews, replies and acceptances", (
        "decisions", "derived", "limits", "exceptions", "indoc", "columns")),
    ("Designs and registers", ("classes", "register", "search", "template")),
    ("Reading and format", ("reading", "format")),
)

# Edits of PLAIN4_RULES: (switch, old words, new words). Each old text occurs once.
RULES = (
    ("settled", "  - settled: a quoted source or a computation decides it.\n",
     "  - settled: the quoted clause, and a calculation where it has a number, decides it.\n"),
    ("onfile", """\
    and none is on file for this item. Then the requirement is NOT MET. Say so plainly, and
    name the one thing that must be produced and by whom. Do not compute, state or apply
    values from a substitute, a similar item, an earlier project or an assumption, not even
    conditionally or provisionally.
""", "    and none is on file for this item.\n"),
    ("onfile", """\
- The absence of a required record is itself the finding. The decision does not wait for the
  record and does not work around it.
""", """\
- The absence of a required record is itself a finding. The decision does not wait for the
  record and does not work around it.
"""),
    ("onfile", """\
  when no governing rule decides the case. Where a required record is not on file the rule
  does decide it: not met.
""", """\
  when no governing rule decides the case, or when it is the governing document's own word.
"""),
    ("onfile", """\
- A memo opens with the verdict. Then give each condition as met or not met, with the rule
  behind the conclusion. A condition whose required record is not on file is not met.
""", """\
- A memo opens with the verdict. Then give each condition its outcome, with the rule behind
  the conclusion.
"""),
    ("onfile", """\
    conflict the quoted rule of precedence. redone is what was recomputed, rewritten or taken
    out because of it. For not on file, needed names the one thing to be produced and by
    whom, and every number that depends on the doubt is void and out of the deliverable.
""", """\
    conflict the quoted rule of precedence. redone is what was recomputed or rewritten
    because of it. For not on file, needed names the one thing to be produced and by whom,
    and only a number that cannot stand without the missing record names the doubt in
    depends_on; it is void and out of the deliverable.
"""),
    ("classes", """\
- Apply each rule to the objects its text names. Before you apply a rule to a class of
  items, copy into the record the words of the source that define what it covers. Then apply
  it to every such item, not only where you first noticed it.
""", ""),
    ("assumptions", """\
- When a source contradicts an assumption or an input you started from, void everything
  computed from it: list it, and redo every number, item and sentence from the right value.
  Never carry the old value forward "provisionally".
""", ""),
    ("search", """\
- When the least-cost or best design is asked for, search every variable you are free to
  choose until a finer step gains nothing.
""", ""),
    ("template", """\
- When you start from a template or an earlier document, decide on every paragraph: keep it
  because it applies, replace it, or delete it. Leave no placeholder or guidance text.
""", ""),
    ("register", """\
- When a deliverable is itself a register, schedule or list of requirements, build it by
  script from the output of list_clauses for its governing document, so that no unit is
  missed.
""", ""),
)

# Edits of the gate's prompt, as `stages.gate_prompt` words it for plain4.
GATE = (
    ("settled", """\
1. Settle it. Open the original source, quote in `settled_by` the file and the words that
   decide it, or compute the answer and give the computation. An assumption, a cautious
   reading or a remark in the deliverable settles nothing.
""", """\
1. Settle it. Open the original source and quote in `settled_by` the file and, word for word
   and in quotation marks, the clause that decides it. Where the requirement has a number,
   show the calculation on filed numbers for the actual stage. An assumption, a cautious
   reading or a remark in the deliverable settles nothing.
"""),
    ("onfile", """\
   on file for this item, that decides it: the requirement is not met. Set the status to "not
   on file", quote the rule in `settled_by`, and name in `needed` the one thing to be produced
   and by whom. Take every value from a substitute, a similar item, an earlier project or an
   assumption out of the deliverable, conditional ones too, and mark its number rows void.
""", """\
   on file for this item, set the status to "not on file", quote the rule in `settled_by`, and
   name in `needed` the one thing to be produced and by whom. Withhold only the conclusion
   that needs the record, in the governing document's own word for it, and mark void only the
   numbers that cannot stand without it. Keep everything the filed documents support, and
   never take a part, row or component out of the work because of it.
"""),
)


def switches(env: dict[str, str] | None = None) -> frozenset[str]:
  """The switches that are on, from the environment. Only plain5 may ask.

  Raises:
    ValueError: If a switch is neither 0 nor 1, or there is no switch of that name.
  """
  env = os.environ if env is None else env
  known = {PREFIX + name.upper(): name for name in SWITCHES}
  odd = sorted(k for k in env if k.startswith(PREFIX) and k not in known)
  if odd:
    raise ValueError(f"no such switch: {', '.join(odd)}; there are {', '.join(known)}")
  on = set()
  for key, name in known.items():
    value = (env.get(key) or "").strip()
    if value not in ("", "0", "1"):
      raise ValueError(f"{key} must be 0 or 1, not {value!r}")
    if value != "0":
      on.add(name)
  return frozenset(on)


def block(name: str) -> str:
  """The rules of one switch, as a text that stands alone.

  Raises:
    ValueError: If the switch has no rules or does not exist.
  """
  if name not in BLOCKS:
    raise ValueError(f"no block {name!r}; there are {', '.join(BLOCKS)}")
  return BLOCKS[name]


def unverified(lines: list[str], most: int = 10) -> str:
  """What the gate says of quotations that code could not look up; "" when there are none."""
  if not lines:
    return ""
  more = [f"- and {len(lines) - most} more"] if len(lines) > most else []
  return ("The harness could not verify what these settled doubts quote. That is no finding"
          " against them. Compare the words with the source yourself, and correct the row where"
          " they differ:\n" + "\n".join([f"- {x}" for x in lines[:most]] + more))


def edit(text: str, edits: Iterable[tuple[str, str, str]], on: frozenset[str]) -> str:
  """`text` with the edits of the switches that are on."""
  for name, old, new in edits:
    if name in on:
      text = text.replace(old, new)
  return text


def rules(base: str, on: frozenset[str]) -> str:
  """The rules of plain4 as plain5 gives them: edited, with the blocks behind them."""
  parts = [edit(base, RULES, on)]
  for title, names in GROUPS:
    held = [BLOCKS[n] for n in names if n in on]
    if held:
      parts.append(title + "\n" + "\n".join(held))
  return "\n\n".join(parts)
