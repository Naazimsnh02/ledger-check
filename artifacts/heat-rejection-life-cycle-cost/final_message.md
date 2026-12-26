I've built the full package at `/filesystem/final_batch4__mechanical_task3_ct_heat_lcc__blind/output/submission.zip`. It holds the three DXF schedules, the three calculation workbooks, `constraint_register.csv` (150 rows) and `design_basis.md`. My check script (`/tmp/ple/checks.py`) reopens every file from the zip and recomputes the hard requirements with my copy of the adopted simulation basis: 663 checks, 0 failures. It holds every workbook figure to a 1e-6 relative tolerance, not the brief's grading tolerances. There is no grader in the workspace, so nothing has been tested against the real one.

**The designs**

| Plant | Cells | Total flow | Reset floor / offset | COC (allowable) | Net savings vs basic design | Governing constraint (margin) |
|---|---|---|---|---|---|---|
| CUP | 4 × CTX-0600-S | 1802 gpm | 65.5 °F / 11.45 °F | 4.14 (4.1432) | $245,237 | electrical capacity (0.0248) |
| ANNEX | 4 × CTX-0600-S | 1802 gpm | 79.4 °F / 11.6 °F | 4.00 (4.0021) | $260,574 | water allocation (0.0016) |
| LAB | 3 × CTX-0900-H | 2027 gpm | 57.35 °F / 8.75 °F | 3.88 (3.8805) | $296,421 | electrical capacity (0.0109) |

All three use SS-304 casings, DE-2 drift eliminators (0.002 %) and premium 20 hp motors at 91.7 %. VD-01 states the cells are CTI-certified across the whole range. Each design came from my own search for the highest net savings, so it may not match the best design the grader knows. A plant more than 1 % short of that fails the net-savings family.

**Key findings and choices**
- **Design conditions:** design wet bulb 80 °F (75 + 5, UFC 3-410-01 2-4.2.4), redundancy wet bulb 81 °F (P100 5.1.3 plus the same adder). The 99.6 % dry bulb is 41 °F, so no basin heater. Mean station pressure is 97,264 Pa.
- **Evaporation:** saturated-exit for all three plants. With the loss-factor formulation, ANNEX cannot meet its 12,600 kgal/yr allocation at any allowable COC.
- **Water analysis:** the 2022-07-26 sample (dissolved Ca 109 mg/L, TDS 1,720 mg/L measured by residue on evaporation, silica 16.0 mg/L). Silica alone would allow 9.375 cycles.
- **COC limit:** set by the scaling index (minimum 5.60). WT-01 §4 says to take it at the return temperature the cells actually produce at the design point, "not a scheduled figure". At that temperature each plant's COC is at or below its allowable value.
- **Options ruled out:**
  - Two-cell plants can't keep each cell's flow within its limits.
  - The CTX-1800-S is too loud.
  - Galvanised steel is prohibited.
  - The economy motors fail 10 CFR 431.
  - LAB with standard 0900 cells exceeds its motor control centre's spare capacity.
- **Margins:** the motor control centre and water limits are held 0.1 % inside, and design flows sit 0.1 % above the minimum per-cell flow. Being more cautious costs real money: at a 1 % margin, ANNEX net savings fall from about $260.6k to $243.6k.

**Thin margins worth knowing**
- ANNEX's water margin is 0.0016.
- LAB's peak demand is about 1 % below its spare capacity (634.1 vs 641.137 kW, after the loads retained under RFI-034).
- Allowable COC drops about 0.1 per 1 °F of design return temperature. If the grader's recomputed return temperature is more than about 0.1 °F warmer than mine, the COC check would fail on that plant.

**Conflicts recorded in the design basis**
1. Adopted UFC 3-410-01 2-4.2.4; set aside PBS-P100 5.3.1.
2. Adopted UFM 3-230-13 (5 February 2026 edition); set aside UFC 3-230-13 (1 March 2023 edition).
3. Adopted M-401 Revision C; set aside M-401 Revision B.

The design basis also reports four other disagreements and how each was resolved:
- P100's 1,500 ppm TDS cap is set aside for this supply by DC-02 §2.
- E-501 note 1 limits the plant's connected load, but E-601 and DC-02 6.10 limit its peak coincident demand. DC-02 6.10 governs.
- UFC 3-410-01 2-4.2 points to 14th Weather Squadron data; DC-02 5.1 and RFI-031 require the Phoenix station record instead.
- The ANNEX allocation is reduced by PW-LTR-019, and the MCC-R3 spare by RFI-034.

**Assumptions**
- Fan power follows the cube law, divided by motor efficiency and a 0.97 drive efficiency.
- The tower's nominal flow is the reference flow for the performance model.
- Study period is 26 years (1 year construction plus the 25-year stainless-steel life); the real discount rate is 3 %. Present-value factors are 15.335223 (electricity), 21.777005 (water) and 16.905969 (non-fuel O&M).
- Water escalation of 3.5 % is converted to a real rate of 1.97 % using the 1.5 % implied inflation in the NIST tables.
- P100 7.11.5 requires the towers to meet NFPA 214. That standard isn't in the library, and the requirement doesn't change the selection.

My working record is in `/tmp/ple/record.csv` (385 rows).