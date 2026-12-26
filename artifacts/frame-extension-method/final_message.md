The method package is finished and zipped at `output/submission.zip`, with all six files. My check script (`/tmp/ple/checks.py`) reads them back from the zip and reports **6031 checks run, 0 failed**. No verifier was available, so those checks are my own reading of the brief and TWP-09.

**Programme**
- All 294 issued activities for the 42 zone-lifts are programmed with their issued durations and logic, including all 308 links.
- The last activity finishes on **day 194**, against the day-250 completion date.
- The yard's 3600 sf of shoring is the limit that binds. I ran a search that minimises the sum of zone-lift finish days, which is what the pricing charges (4 units per day); the sum is **3899**.
- Peak daily use against each limit:

| limit | peak |
|---|---|
| crane, 10 h | 9.54 h |
| gangs, 8 | 5 |
| yard shoring, 3600 sf | 3583.2 sf |
| scaffold face, 120 ft | 109.86 ft |
| laydown, 16 units | 15 |
| stair-core zones shored, 1 | 1 |

**Striking and reshoring:** every slab is struck at its mix's early-strike age (7 days for M40-PUMP, 4 for M50-HE), counted from the pour's finish day. RS-16 reshores go in at 8 ft centres on the strike day and stay until 28 days after the pour. Leaving the forms in for 28 days instead would make day 250 unreachable.

**Temporary works**
- **Shoring:** SP-16 posts everywhere; the shorter posts lack the extension (13.826 ft needed at L2 and L4, 13.836 ft at L3). The grid is 4.0 ft where the design load is 372.6 psf (5961.6 lb per post against 6000), and 3.5 ft at 387.6 psf (L2 bands A–C, with the protective deck) and 397.6 psf (bands E–G, crane and bucket). Posts are counted as area ÷ spacing², rounded up, since each post carries one spacing² of soffit.
- **Scaffold:** SF-3 for light and medium duty; SF-5 for bands E–G, which are heavy duty and need 5 planks per bay that won't fit the 36 in SF-3 frame.
  - L4 scaffolds are 9 frame lifts, because 8 lifts reach 52.0 ft against 52.08 ft.
  - Rest platforms are provided above 35 ft, with hook-on ladder access.
  - Guardrails are set at 42 in and the front edge sits 12 in from the work.
  - Ties follow the 4:1 rule: SF-3 at 13 / 32.5 / 52 ft and SF-5 at 19.5 / 45.5 ft.
- **Mud sills:** none are in the catalogues, so I chose a 2×12 × 36 in pad under each leg. The worst case (L4-Z-E-N) bears 536.2 psf in service and 1469.5 psf at 4× the intended load, both under 2000 psf.
- **Lateral bracing:** temporary XB-1 cross-bracing in every zone-lift; the 2 % of vertical load governs over wind in all of them. I didn't use the adjacent-slab option because the corpus gives no capacity figure for a slab diaphragm. It would save 6–9 units per zone-lift.
- **Crane:** standing position CP-C for all zones, since there is one tower crane. The longest reach is 105.14 ft, rated 9403.2 lb against an 8752 lb pick. Option (3) is used for the 34.5 kV line (10 ft minimum approach) and the work zone is fenced at 140 ft, inside the 145 ft limit.

**Where the documents disagree**
- TWP-09 rev C governs over the superseded rev B, by its own precedence clause.
- The activity list governs over the superseded rev A baseline, which has SHOR at 4 days instead of 2.
- The precedence index matches the activity list exactly: 308 links each, none missing from either.
- The facade method statement (MS-14) is another scope and is not used.

**Readings that could differ from the verifier's**
- **`shored_to_day`:** reported as the strike activity's finish day. The report must match exactly, so if the verifier uses the strike start day instead, every row is off by one.
- **"A zone has to be struck before the next can be shored":** read as re-using yard stock. Read as one zone shored at a time across the site, the work would need 471 days in series.
- **Stair cores:** count as shored only from the start of shoring to the strike. Counting the reshore period as well would need 300 days in series.
- **Designer:** the issuing construction engineer is named as the qualified designer.

The method note carries the LivingBIM CC BY 4.0 attribution. The record of decisions and settled doubts is `/tmp/ple/record.csv`, and the scripts that rebuild the package are in `/tmp/ple/work/` (`pack.sh` regenerates everything and the zip).