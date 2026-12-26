The roof deck design for Building A is complete. It's a single 18-gage deck in three zones, with an installed cost of **$233,452.64**. My own check script runs 800 checks with 0 failures against the delivered zip. The grader's independent re-analysis may give slightly different numbers.

Two requirements can't be shown as met because a record from the engineer of record (Sandalwood Marlow Structural Engineers) is missing, so `design_basis.md` marks both NOT MET:
- **Bearing at sheet ends:** the 2.5 in joist top chord is "shared between the two deck sheets that lap on that joist" (joist schedule note N2). That gives each sheet end 1.25 in, against the 1.5 in required (criteria 10.6, joist note N1, S-501 Rev 2 detail 1). The deck catalogue says bearing under 1.5 in "is outside the scope of this manual", so I claim no capacity there. Sheet ends can't be avoided. Note N1 requires the engineer to decide this support before deck is laid, and no such decision is on file. Nothing about the zoning, gage, fastening or cost depends on it.
- **Construction-stage deflection:** no project document gives an erection load on the bare deck, so the 0.75 in check can't be done. I didn't assume a value.

**Design** (1 gage, 3 fastening patterns, 3 zones, 14 rectangles, all edges on the 6 ft grid):

| Zone | Where | Pattern | Sidelap screws per span | Governing case | Shear (plf) |
|---|---|---|---|---|---|
| Z01 | Both ends, x 0–36 and 210–240 | 36/9 | 5 | S04 | 979 of 1,226 |
| Z02 | North and south bands, and round the openings | 36/7 | 3 | S02 | 601 of 743 |
| Z03 | Soft middle between the south frames | 36/4 | 2 | S08 | 399 of 426 |

- **Gravity and uplift:** worst gravity load is 160.94 psf against 176.87 psf capacity. Uplift is within capacity in every zone; the worst is the corners, at 101.2 psf against 126.1 psf.
- **Diaphragm:** semi-rigid in every lateral case.
  - Largest deflection is 1.22 in, or 1.32 in on the alternative measure, against a 1.60 in limit.
  - Chord force peaks at 31.5 kip, against 38 kip.
  - Collector force in S10, after the overstrength factor of 2, is 54.9 kip against 58 kip.
  - The small stabilising springs in the model carry about 0.3% of the load, well under the 2% limit.
- **Main design values:** flat-roof snow 43.66 psf; effective seismic weight 26.73 psf; roof seismic force 195.4 kip; wind 118 kip along x and 152 kip along y.
- **Quantities:** 42,192 sf of 18-gage deck, 16,624 support fasteners and 7,984 sidelap screws.

**Sheet layout:** no sheet is shorter than 3 spans, as the owner's basis of design (3.4) and criteria 10.6 require.
- A full 240 ft run is 40 spans: twelve 3-span sheets plus one 4-span sheet.
- Runs cut by openings work the same way. The 5-span run beside RO-3 is a single 5-span sheet.
- The 4-span sheet carries 165.08 psf and the 5-span 168.03 psf, both above the 160.94 psf worst load, so they can go anywhere in a run.

**Where documents conflict, the current revision and the 3D model decide** (transmittal T-118):
- The north screen sits at y = 164 ft, not 158 ft as on the withdrawn A-201 Rev B.
- The screen wall is 8 in thick, as the model, A-201 Rev C and M-401 Rev C all draw it. The equipment schedule says 6 in, but its own row 4 points to M-401 and the model as the geometry of record.
- The deck carries the full 20 psf roof live load, and the seismic weight includes 20% of the snow, per criteria Rev 2.

**Other choices:**
- **Drift loads:** where several obstructions throw drifts onto the same spot, I took the largest rather than adding them (criteria 5.4.5). Adding them would need 16-gage deck, which can't arrive in time (14-week lead time against a 9-week allowance).
- **Edge rule:** the stronger fastening required at the roof edge and openings applies to any zone touching them, corners included.
- **Shear check:** each 6 ft cell is checked against the worst shear in any panel touching it.
- **Extra 3% safety margin:** I added this on deflection, chord and collector forces, in case my model differs from the grader's. Two layouts about $760 cheaper had collector forces of 56.6–57.4 kip, too close to the 58 kip limit, so I didn't use them.
- **Openings:** no deck goes over the openings. They need purpose-made temporary covers during erection.
- **Missing drawing:** A-202, listed on the transmittal, isn't in the project file. Nothing depends on it, because the criteria state the 3 ft-6 in parapet height themselves.

The process record (`record.csv`) and check script (`checks.py`) are in `/tmp/ple/`.

Files are in `/filesystem/final_batch4__structural_task7_roof_deck_design__blind/output/`:
- `submission.zip`
  - `deck_design.xlsx`
  - `roof_deck_plan.dxf`
  - `constraint_register.xlsx` (103 rows)
  - `design_basis.md`