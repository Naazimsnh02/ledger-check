I've saved the memo to Callaway, dated 10/31/2026, for your signature, at `/filesystem/Memo_to_Callaway_Spillway_2026-10-31.docx` (7 pages). It opens with the verdict and then lists each condition as met or not met. My check script runs 88 checks against the saved memo, and none fail.

**Can we answer G-4 with what's on C-9 today? No. The spillway as drawn does not hold up.**
- **No sizing calculation or design discharge.** C-9 has no sizing calc and no spillway section, and its "design overflow discharge" bullet gives no flow. G-4 requires the calc to follow the CCRFCD drainage design manual, and neither the calc nor the manual is on file. The drainage lead has to produce it and Kessler has to seal it.
- **Freeboard callouts are both wrong.** The elevations give a crest 0.59 ft above the 100-year water surface (2,858.50 − 2,857.91 ft). The spillway detail says 0.71 ft and the basin notes say 0.60 ft.
- **Capacity is too small.** With 0.70 ft between the crest and the top of berm, the 20 ft weir can pass at most 36.17996171 cfs, even with no losses. The master study's Phase 3 peak inflow to the basin is 88.4 cfs (Table C-2). I did not state a required spillway flow or width, because that criterion is in the manual we don't have.
- **The apron is short.** Dropping from the crest to the 2,853.00 ft grade on the sheets' 3H:1V exterior slope takes 16.50 ft of horizontal run; the apron is 15 ft. The three records also give three different rip-rap callouts: C-6, C-9 and item 2.42 of the Engineer's Estimate.
- **What is fine:** the 1.29 ft freeboard from the 100-year water surface to the top of berm, and the storage. I rechecked the storage at 6.401474977 ac-ft against the 6.4 ac-ft allocation.

**Do the revisions trigger an amendment? Yes.** The 09/25/2026 preliminary detention calc changes Phase 3's:
- impervious cover: 65% vs 42%
- criteria: the current manual vs the edition in force when the study was prepared
- 6-hour rainfall depth: 2.42 in vs 2.38 in
- tributary area: 66.5 ac vs 40.0 ac
- release: a 6.0 cfs Phase 3-only release, which the study says phase plans may not compute
- required storage: 8.1 ac-ft vs 6.4 ac-ft

The flood control district's 02/28/2022 letter names each of these as needing a formal amendment, and none is on file. The disposition in the memo is that the revised C-9 stays on the accepted Rev. 1 study (6.4 ac-ft at 2,857.91 ft, 78 cfs cap at the shared outfall). If Kessler concludes the 42% figure no longer holds, he submits an amendment to Anders at the district, and it must be accepted before C-9 can be approved. The G-4 fixes on their own don't need an amendment, provided the crest, the storage below 2,857.91 ft and the outlet rating stay as they are.

**Revised C-9.** Section 5 lists what the revised sheet must say, item by item: S1–S5 for the spillway detail and B1–B6 for the basin notes. Two of the basin-note items cover problems outside the spillway:
- **Outlet weir stage:** the study's outlet rating relies on an orifice plus a weir stage that C-9 doesn't show.
- **Outfall stub invert:** the "2,850.75 ft per Phase 2 as-builts" isn't in the as-builts; that number is a Roadway A grade there. It needs a field survey.

**Where the overflow goes.** It leaves over the east berm into an undrawn "open swale" in Parcel E and exits at the Windmill Lane gutter. That bypasses the shared southwest outfall, which the master study treats as the site's only discharge point. It also lands where Dale's G-6 already says the gutter spread is too wide, and no record follows the flow beyond the gutter line.

The memo also lists conflicts in other records: QA/QC checklist items 26, 27 and 29, two statements in the HGL worksheet, the headwall height and the clearance log.

I assumed the memo is from Max Braddock, Project Manager, to Garrett Nokes at Callaway; change the FROM line and signature block if that's wrong. The project record is in `/tmp/ple/record.csv` and the check script is `/tmp/ple/checks.py`.