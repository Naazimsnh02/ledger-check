I've finished the conveyance study for C01–C07 and saved it as `output/submission.zip`. The zip holds `conveyance_study.xlsx`, laid out on the Government template's 11 sheets, and `conveyance_study_report.md`. My check script ran 1,738 checks on the saved zip with no failures. One required record is not on file: the PE-sealed directional-bore calculation for C01, C02, C04 and C07.

## Recommendations
| Item | Circuit | Recommended | Cable / sets | Route (ft) | Total project cost | $/LF |
|---|---|---|---|---|---|---|
| C01 | SS-1 F1 → MB-1 MSG-A | Concrete-encased ductbank (CEDB) | 500 kcmil × 2 | 825.6 | $270,426.50 | 327.55 |
| C02 | SS-1 F2 → MB-1 MSG-B | CEDB | 500 kcmil × 2 | 1,191.7 | $394,695.44 | 331.21 |
| C03 | SS-1 F3 → CUP-1 SWG-C1 | CEDB | 350 kcmil × 1 | 511.2 | $106,106.57 | 207.56 |
| C04 | CUP-1 CF-2 → TX-LS2 | Overhead (OH), 1/0 ACSR | 250 kcmil riser | 1,512.6 | $212,420.01 | 140.43 |
| C05 | MSG-A A-3 → USS-A1 | Rigid metal conduit (RMC) | 250 kcmil × 2 | 400.0 | $208,769.36 | 521.92 |
| C06 | SS-1 F4 → TX-GH1 | OH, 1/0 ACSR | 250 kcmil riser | 2,001.4 | $119,178.68 | 59.55 |
| C07 | CUP-1 CF-1 → TX-W3 | CEDB | 250 kcmil × 1 | 680.0 | $170,044.92 | 250.07 |

The seven recommended designs total **$1,481,641.48**. Every raceway type is priced for every circuit. Each one is marked admissible or not, with the clause that decides it, and the recommendation is the cheapest admissible type. The cost roll-up in the Alternatives sheet and the loaded labor rates are live formulas.

## Key design points
- **Cable size:** the smallest is 250 kcmil. At 0.5 s backup clearing it withstands 16.6 kA, against fault currents up to 16.5 kA; 4/0 withstands only 14.1 kA.
- **Ampacity:** taken from the manufacturer's tables (TD-15AL-133), stepping up to the next tabulated soil resistivity, depth and number of circuits, then applying the depth and 25 °C ambient factors.
- **Cable pulls:** tension, sidewall pressure (limit 600 lb/ft) and jam ratio are calculated in both directions. Raceway fill is held to 40 %, or 30 % in bores.
- **Pavement crossings:** C01 and C02 cross pavement by directional bore. The C01 bore ends 10 ft beyond the pavement, so its 120 in cover requirement is met.
- **Reroutes:**
  - C02 runs west of the end of the T-2 telecom ductbank, so it doesn't cross it.
  - The C04 manhole is at x=1090 to keep 5 ft from the G-4 line.
  - The C06 overhead line follows Perimeter Rd, because UFC 3-550-01 3-10 calls for lines along roadways. The report includes a sag-tension table for each span and current-limiting fuses at the riser pole.
- **C05 (inside the building):** it keeps at least 10 ft from the SCIF. Firestops, seismic bracing and bends between pull points (270° maximum) are counted.

## Errors in Government documents (corrections used)
- **Wage determination:** I used CA20260022 Modification 5 instead of Mod 2 in Attachment J-3. Under 29 CFR 1.6(c)(2)(ii)(A), a revision issued at least 10 days before bid opening is effective. Mod 5 was published 2026-08-06; bid opening is 2026-10-08.
- **Other conflicts:** where documents disagree, I applied the precedence order in IEDS Rev 3 1.3:
  - the settings schedule Rev D over the one-line diagram;
  - the utility (SUE) survey over the drawings, for example water line W-12 at 56 in;
  - the boring logs over the report's summary tables;
  - the arborist survey over the drawings.
- **Bond:** recomputed from the Class B schedule as 1.268944 % ($16,409.88).

## Not on file
- **What's needed:** UFC 3-550-01 B-2.3.2 requires a PE-sealed pulling calculation for directional bores. It is not in the solicitation documents and affects C01, C02, C04 and C07.
- **What I did:** the study carries the bores using its own pulling calculations, which comply.
- **Who must supply it:** the contractor's PE, with the pulling plan.

## Assumptions
- **Labor and materials:**
  - Labor units are PCEC 2026.1 with the published conversion factors.
  - Materials are quote price × (1 + waste) × PPI escalation (494.096/482.612, for items marked as indexed) × 1.095 sales tax.
  - Equipment rates are EP 1110-1-8 Region VII, with fuel adjusted to jobsite prices, plus the rental quote.
- **Markups:**
  - JOOH 9.5 %, HOOH 4.5 %, profit 7.949418 % (weighted guidelines).
  - Escalation 1.0193876, contingency 5 %, SIOH 5.7 %, area cost factor 1.
- **Railroad crossing:** treated as needing no separate permit, based on condition 3 of permit PJB-8817 and RFP 3.5.