I've written `output/submission.zip` with the seven required files for both packages. My own check script reports `CHECKS: 916 run, 0 failed` on the saved zip, and a scan of all seven files found no 16-word run copied from any shipped standard. There is no official verifier in this workspace, so these are the only checks run.

## Result for each package

| | BP-2 Central Utility Plant | BP-3 Data Hall 210 |
|---|---|---|
| Issue state | Amendment 0003 (it was advertised on 6 Jul 2026, so this is the only lawful course) | Corrections built into the design before advertising; no change number, no continuation sheet |
| Sheets re-issued | 14, plus 2 added (S-201A, M-502A) | 15, plus 2 added (A-402, M-502) |
| Delivered PDFs | `74213Amend0003dwg1of3`–`3of3` (largest 46.0 MB) | `74213dwg1of2`, `74213dwg2of2` (largest 45.7 MB) |
| Review window applied | 15 days for backchecking before bid opening (ER 415-1-11 paragraph 6.e(4)): 28 Sep less 15 = 13 Sep | 30 days before advertising (paragraph 6.g): 9 Nov less 30 = 10 Oct |
| Production | 14 days, finishing 14 Sep, so 1 day late ($2,740) | 12 days, finishing 12 Sep, no delay |
| **Total cost** | **$57,839.60** | **$46,499.12** |

- **Void markups (8).** Each is closed and recorded with its ground:
  - EOR-2-017 and EOR-3-022: the authors aren't on the reviewer roster.
  - EOR-2-019 and EOR-3-020: the markups carry no timestamp.
  - EOR-2-021 and EOR-3-012: drawn on superseded earlier prints.
  - EOR-2-033 and EOR-3-036: already closed as escalated at the 60% review and never reopened.
- **Non-concurrence.** Two preference comments get a documented non-concurrence: EOR-2-011 and EOR-3-030. I priced every combination of preference comments; these two choices give the lowest cost in each package. All the other preference comments are cheaper to incorporate.
- **Revision-graphics layers: Z-ANNO-REVC and Z-ANNO-REVS.** FC 1-300-09N paragraph 12-3.3.4 ranks its own chapter 12 ahead of the A/E/C CAD standard, which uses G-ANNO-REVC/REVS. There is a counter-argument, set out in the design basis:
  - The chapter 12 rule sits under the record-drawing heading.
  - The current BP-2 sheets carry the G- layers.

  I followed the brief, which says the precedence clause settles the disagreement. The new graphics go on the Z- layers and the existing G- entries stay where they are. BP-3 has no revision graphics.
- **Full revision blocks on BP-2.** Each block holds 8 rows, and six sheets are already full. I applied Option 2 (spill above row 8) across the whole set, at $1,760. Option 1 would cost $3,120: $520 on each full sheet, where Option 2 charges only sheets with three or more drawing blocks.
- **Title blocks to fix before signing:**
  - BP-2 S-301: the checker's initials equal the drafter's.
  - BP-2 E-501: it carries a mechanical seal on an electrical sheet.
  - BP-3 A-501: the checker's initials equal the designer's.
  - BP-3 M-101: it carries a seal from the wrong discipline.
- **BP-3 advertisement date.** I used 9 Nov 2026 from the Contracting Officer's memo rather than 12 Oct from the earlier schedule export, as the brief directs.

## Assumptions and open items

- I measured markup area from each annotation's rectangle at 72 points per inch.
- Added sheets carry no revision mark, and they aren't charged the per-sheet re-issue rate (only the added-sheet rate).
- Two items aren't on file and are listed as open in the continuation sheet and the design basis:
  - **NAVFAC drawing numbers for the added sheets.** They have to come from the Government Design Manager.
  - **A construction cost estimate for Amendment 0003.** FC 1-300-09N paragraph 18-4 requires one (or a supported no-change statement) with the amendment.
- None of the four entries in the pre-proposal inquiry and RFI log asks for an amendment, so nothing from it is folded into Amendment 0003.

Files are in `/filesystem/dc_structural__eor_revision__blind/output/`:
- `submission.zip`, containing:
  - `disposition_register.csv`
  - `sheet_index.csv`
  - `revision_log.csv`
  - `issue_plan.csv`
  - `continuation_sheet.md`
  - `constraint_register.xlsx`
  - `design_basis.md`