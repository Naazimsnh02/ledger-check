I've rebuilt and verified the package at `/filesystem/final_batch4__mechanical_task5_pcw_flush_mop__blind/output/submission.zip`. It holds the seven required files: `flush_plan.csv`, `chemistry_plan.csv`, `acceptance_matrix.csv`, `schedule.csv`, `resources.json`, `constraint_register.csv` and `MOP.md`. My own check script, run on the delivered zip, gives **1,286 checks run, 0 failed**. No official verifier was available, so that is the only check. The plan meets every hard limit, but hydrostatic tests on C3, C5, C6 and C7 must be redone before cleaning them.

**Total cost: $46,295.23**

| Item | Cost |
|---|---|
| Skid rental (FS-600-A 7 days, FS-1200-A 6 days) | $7,750.00 |
| Crews (21 shifts × $820) | $17,220.00 |
| Water | $4,811.57 |
| Effluent (sewer and tanker) | $9,819.66 |
| Chemicals (whole packages per row) | $6,694.00 |

**Plan**
- **Skids:** FS-1200-A runs C1–C3 and FS-600-A runs C4–C8; FS-600-B is never used. Flows are set about 3% inside each skid's head curve (C5 2.7%). C8 is held to 242 gpm so its strainer stays under its 25 ft pressure-drop limit.
- **Sequence:** FS-600-A first does the four hydro retests at 127.5 psig for 120 min (hours 0–8). It then runs C5, C4, C8, C6 and C7 on days 0–5. FS-1200-A runs C1, C3 and C2 on days 16–20 and also does part of the C4–C8 final fills; the C1–C3 fills are on day 35. The last activity ends at hour 841.6, against the hour-1128 turnover deadline.
- **Chemistry:**
  - Cleaning: CL-100 on C1–C5 and C7; CL-210 on C6 (aluminium) and C8 (galvanized). Each charge carries 4.5 ppm of the PD-45 dispersant and circulates for 24 hours.
  - Treatment: polysilicate-azole on every circuit, with tolyltriazole (TTA) only on the copper circuits C4–C7. Nitrite treatments are ruled out by the makeup water (chloride plus sulphate 860 ppm, over the 800 limit).
  - Passivation and hold: 42 ppm silica, 12 ppm TTA, then a 14-day hold.
  - Turnover: the passivation charge is kept and topped up to 84 ppm silica. The turnover pH band is 7.5–7.9 on C4–C7, which is the overlap of the silica and TTA ranges. It is 7.5–8.9 on C1–C3 and 7.5–8.5 on C8.
- **Rinse:** 6 displacements on C1, C2, C3 and C8; 8 on C4–C7.
- **Rinse water reuse:** each circuit's last rinse water feeds the next in two chains, C1→C3→C2 and C5→C4→C8→C6→C7.
- **Discharge:**
  - 498,604 gal goes to sewer against the 500,000 gal cap (margin 0.0028). Without the reuse chains it would be 534,550 gal.
  - 30,552 gal is hauled by tanker: the spent cleaner from C4–C8, which carries copper or zinc above the local limit, and C7's initial flush.
- **Daily water:** the busiest day draws 78,608 gal against the 92,000 gal limit.
- **Tightest limit:** the `MOP.md` design basis names the sewer cap for every circuit, with margin 0.0028. It is one programme-wide figure, and it leaves less room than skid head, rinse endpoint, daily water or panel power on every circuit.

**Assumptions and judgement calls (all recorded in `MOP.md`):**
- The hydro results for C3, C5, C6 and C7 are treated as not accepted, because the charts they cite (TR-0414, -0416, -0417, -0418) are not on file. They are retested, and cleaning each one waits until its new chart is filed.
- I applied the 500,000 gal sewer cap from SW-03 Rev B, not the 540,000 gal in Rev A and RFI-031.
- I used the Rev C drawing of M-PID-103, which puts line 4033 in C5.
- Rinse water goes to sewer, with each batch sampled and sent to the tanker if it exceeds a local limit.
- Softened water is used only for the turnover top-up, filled in three groups (C4+C6, C5+C7+C8, C1+C2+C3) to stay within the softener's daily capacity.
- All effluent is taken as 68 °F, the makeup water temperature.
- The constraint register cites only current documents; the superseded and rejected ones are listed in `MOP.md` instead.