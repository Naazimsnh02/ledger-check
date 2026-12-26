I've written the note: `/filesystem/CFDME-2025-041_resolution_note_revA.docx` (4 pages). It opens with the verdict: **checklist item 4 cannot close on rev B**. I reopened the saved file to confirm it reads correctly, and the check script passes (49 checks, 0 failed).

**Where the index lands.** For the result the report rests on (the fine-grid LES from the 10/09/2025 three-grid study), D*/dx = **29.938**. That is from D* = **3.7423 m** and dx = **0.125 m**. Our 5–10 band is **not met**; the index is above it.
- **Cell size.** The fire-source zone of the fine grid is refined two levels below the 0.5 m background, giving 0.125 m. The mesh check's smallest cell volume confirms that size. The report's 7.5 used the 0.5 m background cell, but our standard (§2 and §5.1) defines dx as the fire-region cell.
- **Length scale.** The record states D* = 3.76 m. Its own inputs give 3.7423 m, so 3.76 m is an arithmetic slip.
- **Other grids.** None of the three grids is in band: coarse is 14.969 and medium is 21.385.
- **Direction.** Above 10 means the plume is over-resolved, not under-resolved, but the band is still not met.

**What acceptance rests on.** Only the Pope resolved-energy criterion: 84 % against the 80 % minimum, so it passes by 4 percentage points. It is averaged over 8–40 s, which is 27.8 puffing cycles; ten are required. §5 accepts either criterion alone. However, it makes both criteria the default expectation for work with an authority-having-jurisdiction (AHJ) or life-safety end use. The report is meant to back public fire-performance claims for residential homes, and nothing on file classifies its end use. **That needs a decision from Marguerite:** is this a life-safety end use, and if so, does she accept the single-criterion basis? If she requires both, the item cannot close on what is on file, because no grid qualifies.

**Was the resolved-energy figure taken in the region the index describes?** No. The 84 % comes from a probe on the plume axis about 2.8 m above the source, which is inside the 0.125 m fire-source zone. There the index is 29.938, not 7.5. The two Appendix C figures describe different regions.

**Do the ambient values represent the site?** No. 1.204 kg/m³ and 293.15 K are sea-level standard air at 20 °C. The site is 35–42 °C, 10–25 % humidity, at about 750 m elevation (from the stamped wind-load memo).
- The heat on its own changes nothing, because D* depends on density times temperature, which is set by pressure.
- The elevation does matter. No measured site pressure is on file, so I used the standard-atmosphere pressure at 750 m (92,634 Pa). That raises D* to 3.8737–3.8774 m (+3.5 % to +3.6 %) and the index to about 31.0.
- No verdict changes.

**What would settle the item.** No new run is needed unless Marguerite requires both criteria.
1. Marguerite records her end-use decision on checklist item 4.
2. Renata Ellsworth produces a record of which sub-grid-scale closure the fine-grid LES used. It is not named anywhere on file, and the standard requires the Verification section to state it.
3. Gordon issues rev C with the corrected values in the Verification body. The note gives the exact acceptance sentence to use, and moves the three-grid table to an appendix labelled as a sensitivity study.
4. Marguerite confirms on item 4.

The note also lists four side findings that don't change the verdict:
- The only solve log on file is a steady k-ε run on the production mesh, not the LES.
- The production mesh log labels the plume core inconsistently with its own refinement settings.
- Change order CO-002 records a mesh-refinement pass with no output on file.
- The wind-load memo's "1.2 kg/m³" site density doesn't match site conditions.

The record is in `/tmp/ple/record.csv` and the check script is `/tmp/ple/checks.py`.