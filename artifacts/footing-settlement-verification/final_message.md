I've issued the Item 051 memo and recommend **NOT VERIFIED**: the item stays Open. It is saved as `/filesystem/Thelbridge_Verification_Memo_Item051_BlockC.docx`, on the template with all five sections, from you to Adrian Vance, cc Rachel Marlbeck, dated 07/20/2026. The check script passes (66 checks, 0 failed), and I reopened the saved file to proofread it.

**Why it can't be verified**
- **No long-term settlement calculation.** The EOR's settlement calculation (CB-GEO-007) leaves its consolidation sheet blank ("Not computed"). It concludes "satisfactory" on immediate settlement alone, 0.9009 in. The geotechnical report §9.1 requires the EOR to compute the clay's consolidation for each governing footing, so this is not met and the analysis is not on file.
- **Its own inputs exceed the limit more than six times over.** Using the geotechnical report's equation with the calculation's 900 psf stress increase, consolidation comes to 5.4231 in. Adding the 0.9009 in immediate settlement gives 6.3240 in, against the 1.0 in total limit in Spec 31 20 00 Art. 3.6.A.
  - Consolidation alone passes 1.0 in at a stress increase of only 140.3 psf, so a different footing geometry won't rescue the result.
  - Two refinements of my own are shown separately and don't change the outcome.
- **That result triggers Art. 3.6.B.** The EOR must be notified in writing, and no additional load may go on the Block C footings until the EOR issues a written disposition. Neither the notification nor a disposition is on file.
- **The calculation doesn't match the current drawings.** It uses 10.5 ft interior footings with the underside at El. 740.5, citing an S-101 Rev.2 dated 09/12/2025 that the revision block doesn't show. S-201 Rev.4 Detail 3 shows 7'-6" footings with the underside at El. 746.0. The Design Basis Memorandum §1 governs the conflict, and its §9 bearing level (El. 748 ± 2 ft) matches S-201, not the calculation.
  - S-101 Rev.4 shows 30 Block C footing positions; the calculation analyses 12 and the monitoring covers 12, on a grid that doesn't exist on S-101.
  - No as-built footing schedule is on file.
- **Monitoring.** All 12 points were within the limits at 06/26/2026: maximum 0.61 in at MP-7, and the largest difference between adjacent points 0.23 in, at both MP-3/MP-7 and MP-8/MP-12. But the rate is still rising (0.03 in per round at the start, 0.07 in in the latest round), and consolidation takes about 4.6 years to reach 90%. So the readings to date don't show what the final settlement will be. No reading after 06/26/2026 is on file.

**What has to be produced to close it**
1. **Gregory Nash, PE (EOR):** a revised, sealed CB-GEO-007 with the consolidation computed for the as-constructed footings and checked against 1.0 in total and 0.5 in over 30 ft.
2. **Adrian Vance:** written notice to Nash under Art. 3.6.B. **Gregory Nash:** a written disposition in reply. Until then, the Contractor should be told in writing not to add load to the Block C foundations.
3. **Rowan Bay (survey crew):** all Block C readings taken after 06/26/2026.

**On the 07/22/2026 pour:** the register doesn't list Item 051 as a condition of the Level-3 hold-point, which it records as Block A/B. So the memo neither releases nor withholds the pour; it only states the Art. 3.6.B bar on loading Block C.

**Assumptions:**
- I dated the memo 07/20/2026, the due date.
- I added a "cc:" line because the template has no copy field.
- I used the 900 psf stress increase only as the calculation states it and didn't work out my own, since the geotechnical report makes that the EOR's call.

The working files are in `/tmp/ple/`: the decision record (`record.csv`), the check script (`checks.py`) and the calculation and build scripts.