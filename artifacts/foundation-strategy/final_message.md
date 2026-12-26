I updated the deliverable and ran my own check script (`/tmp/ple/checks.py`) on the final archive: 1,907 checks, 0 failed. No official verifier is available in this workspace, so that is the only check run.

## Deliverable
`/filesystem/dc_structural__foundation_strategy__blind/output/submission.zip` holds exactly six files at the archive root:

| File | Content |
|---|---|
| `foundation_geometry.json` | All 6 pads × 6 foundations in the owner's BIM standard shape: 3-in grid, no nulls, one bearing depth per pad, stability values on each shear-wall footing |
| `ground_improvement_plan.json` | Stress ratio 10, 30-in piers, 2 rigs with their pads, $80,000 mobilisation, one modulus test per improved pad, stiffness modulus, treatment depth and pier length per pad |
| `foundation_schedule.xlsx` | Owner template, 36 rows, value-for-value equal to the geometry file |
| `foundation_feasibility_matrix.md` | Each pad and foundation: load, bearing check, settlement, shear-wall stability, governing constraint, and the cost of both alternatives |
| `constraint_register.xlsx` | Owner template, 112 rows; all required requirement families are in the first 96; cancelled and superseded documents are marked as set aside |
| `design_basis.md` | Opens with the JSON block, then the narrative: governing and set-aside documents, methods and factors of safety, movement and stability criteria, pier parameters, conflict resolutions, and the reasoning for the programme |

## Results
- **Campus cost: $578,293.12.** That is the six pad costs plus $80,000 for two rigs at $40,000 each.
- **Improved pads:** CR-P1 and CR-P2 on RIG-1; CR-P4 and CR-P6 on RIG-2. CR-P3 and CR-P5 stay on spread footings. All 64 combinations of improved pads were tried.
- **Next-best programme:** improving only P1, P2 and P6 costs $587,569, which is $9,276 more. P4 is worth improving because it fills the free second slot on rig 2.

| Pad | Spread only | Improved | Decision | Bearing depth | Concrete |
|---|---|---|---|---|---|
| CR-P1 | $244,904.89 | $123,638.44 | Improved | 60 in | 4,000 psi, w/cm 0.50 (sulfate class S1) |
| CR-P2 | $277,204.11 | $131,554.99 | Improved | 60 in | 4,500 psi, w/cm 0.45 (S2) |
| CR-P3 | $38,328.18 | $67,063.52 | Spread | 48 in | 4,000 psi, w/cm 0.50 (S0) |
| CR-P4 | $65,783.54 | $56,507.88 | Improved | 45 in | 4,000 psi, w/cm 0.50 (S1) |
| CR-P5 | $19,757.32 | $39,888.56 | Spread | 45 in | 5,000 psi, w/cm 0.40 (freeze-thaw class F3) |
| CR-P6 | $230,048.42 | $128,506.31 | Improved | 60 in | 4,500 psi, w/cm 0.45 (S2) |

Pad costs exclude mobilisation, which is carried once at campus level.

- **Frost:** the current 1981–2010 freezing index at station USC00444909 is 556 °F-days; the superseded 1951–80 value of 416 is set aside. Under the county letter that requires 42 in, and every pad bears deeper, in Stratum I.
- **Governing constraint:** bearing, on every pad.
- **Bearing:** reported as the lowest of three methods (Terzaghi, Meyerhof, Hansen), as RFI-021 allows. Factors of safety come from UFC 3-220-01 Table 2-3: 3.5 at P1, P2, P3 and P6; 3.0 at P4; 2.5 at P5.
- **Settlement:** layered elastic method as RFI-019 directs. The largest is 0.98 in against the 1 in limit. Differential settlement between neighbouring foundations stays within 0.98 × 1/500, checked both ways the soil stiffness can be assigned to layers.
- **Aggregate piers:**
  - Stress ratio 10, from FHWA GEC 13 as RFI-011 directs.
  - Pier area ratio 0.335–0.395 (minimum 0.33).
  - Top-of-pier stress at most 15,400 psf (limit 18,000).
  - Treatment depth 8 ft, with each pad's tested stiffness modulus.
- **Shear-wall footings:** sliding factor of safety 2.30 (minimum 2.0), load offset 7.4–8.7 in (well within the middle third), uplift factor of safety 2.72.
- **Footing design:** ACI 318-19 as adopted by UFC 3-301-01, including the size-effect factor for shear. Reinforcement ratio is at least 0.0018 with No. 4 bars or larger at no more than 12 in.

## Decisions and assumptions
- **Size-effect factor:** applying it, as the adopted code requires, costs about $140,000 more across the campus than an older ACI 318-14-style shear check would.
- **Footing spacing:** the 1.5B spacing in UFC 3-220-01 2-4.8.1 is not met at several bays. I followed RFI-017: each foundation is sized and priced on its own with no overlap reduction, and combined footings are left to the construction documents.
- **Sliding criterion:** the 1.5 sliding factor in EM 1110-2-2502 is rejected in favour of the UFC's 2.0.
- **Excavation:** cuts deeper than 4.0 ft are sloped at 1.5H:1V with 1 ft of working room on each side. No pad needs dewatering.
- **Shear wall:** the wall runs along column line A, with wind shear and moment acting along its length.
- **Uplift minimum (my own choice):** no document sets one, so I adopted 1.5.
- **Reported stability values:** sliding and uplift are reported without the footing and soil weight. That makes them lower than the memo's method gives (2.6–2.8 and 3.2–3.3), and those memo values are shown in the matrix.
- **Pier count:** the pier area ratio is kept at 0.335 or more, a small margin over 0.33. This adds one pier to each of the shear-wall footings at P1, P2 and P6.

The working record (`/tmp/ple/record.csv`) and the check script are kept with the build scripts in `/tmp/ple/`.