The memo is written. The short answer for Bianca is no: the companion run fails the firm's acceptance criterion, so it can't be called "validated against the certified test." The memo is saved as a Word file and passes my check script with no failures.

**Rollup (Validation Procedure §3):** S = 131 min | D = 118 min | E = +13 min | u_val = ±9 min (8.77 min before rounding)
- **Criterion:** 10 % of D = 11.8 min. |E| = 13 min exceeds it by 1.2 min, so not met.
- **Against u_val:** 13 min exceeds ±9 min by 4 min, so this is a model error rather than scatter.
- **Sign:** positive. The model predicts a longer endurance than the test showed, which is the unsafe direction.
- **Largest prediction that would have cleared:** 129.8 min (129 min as a whole minute).

**Your questions in order:**
- **Same assembly?** Yes. All nine rows of Ironwood's certified-geometry table match the run's geometry file (revC) and the drawing. This rests on comparing the parameters themselves, not on the report's statement that the drawing and revC are the same assembly. The aggregate (siliceous) is on the drawing only. Panel size and edge closures differ from the test specimen, but neither is in the certified table.
- **Governing criterion:** single-point, in both test and run. The run reaches the single-point limit at 131 min and the average limit at 176 min (the first sample past the average limit is 177 min, but the crossing is 176 min). The 131 min in the section 7 stub stands.
- **Bianca's 129 min:** rejected as D. The procedure (§6) needs a reissued Red Butte report, a calibration certificate and a supersession statement, and none is on file. I didn't compute an error against it.
- **The two comparisons:**
  - The gap between the two criteria is 45 min in both test and run.
  - The governing point sits about 85 °C above the nine-point mean in the test and 91.2 °C in the run.
  - Both criteria are reached exactly 13 min late, so the tie thermal bridge is modelled correctly and the whole wall heats too slowly.
- **Where the rework belongs:** in the bulk through-wall model: the furnace-side boundary condition, the concrete properties and the cavity heat exchange. It doesn't belong in the tie refinement, and it isn't a change to D. Nothing on file shows any rework has started.
- **Rest of Phase 1:**
  - The six wildfire cases use the same through-wall treatment, so their unexposed-face and tie temperatures are unvalidated, with a bias in the unsafe direction.
  - The 11/07 validation milestone needs a reworked run.
  - The 10/27 Red Butte window is an E119 test under the SOW, although the draft report calls it a wildfire test. Either way it can't close the wildfire gap.
- **Wildfire claim:** the memo sets out what the E119 data shows, what it doesn't, and what would close the gap, plus the S, D, E, u_val form any future comparison must use.
- **Rating:** if 129 min were ever substantiated, it would clear the 120 min two-hour rung by 9 min. Only Ironwood can change the rating, and only after Red Butte reissues the report. Today the rating is one hour.
- **Stamp language:** "CFD thermal analysis only. Fire-resistance rating certified separately by others."
- **Checklist:** the memo lets you close item 6. Items 2, 3, 4, 5, 7, 9 and 10 stay open.
  - Item 7 stays open because the geometry hash in the mesh log doesn't match the revC file on the server. Renata needs to reconcile it.
  - The case-setup record on file is the Dry Wash steady template with no conjugate regions, which keeps items 3 and 5 open.

The paragraph for Bianca is section 13 of the memo.

**Before the memo is issued:**
- The procedure says the uncertainty breakdown (±4, ±6 and ±5 min, procedure defaults; Table A in the memo) must be filed in a project QA folder before u_val is published. There is no QA folder for this project yet.
- The companion run's own setup record (solver, mesh, boundary conditions, properties) isn't on file. Only its results file is, and the report needs to document the setup before section 7 issues.
- The Modeling Standard contradicts itself on material properties. §3.5 bans constant solid properties, while Appendix A holds them constant. That is yours to resolve as the standard's owner.

I treated the memo as from Gordon to you, dated 10/10/2025, and changed nothing else on the server.

Files are in `/app/files/output/`:
- CFDME-2025-041_E119_validation_memo.docx