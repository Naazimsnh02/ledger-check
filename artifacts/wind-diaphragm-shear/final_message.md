I've finished the Building A2 lateral package and written it to `output/submission.zip`. The design meets every hard limit for all twelve wind scenarios, W01 to W12, at the reporting mesh level L2. Installed cost is **$203,683.73**, under the $310,000 cap. My check script reopens the delivered files and re-runs the analysis: 3,190 checks, 0 failed. Those checks use my own implementation of the criteria's diaphragm analysis (DIAPH-MT). It reproduces the criteria's verification example VE-1 exactly (240/273 elements/nodes, 10.00/10.00 kip reactions, 185.2 plf, 2.57 kips, 0.1669 in), but the Engineer of Record's re-run itself has not been done.

**Inputs**
- **Wind:** basic wind speed 115 mph from the AHJ letter, topographic factor Kzt 1.19, ground elevation factor Ke 0.867044546 (benchmark BM-2 at 3,941.02 ft). The velocity pressure at the 28 ft deck is q_h = 28.7447184 psf.
- **As-built geometry:**
  - The roof is L-shaped around the generator yard and has the mechanical well cut out of it.
  - Panels N108–N111 form the screen wall and stand 36 ft high; the 2024 schedule shows 31 ft.
  - Panel S14 has an opening cut after erection that is on none of PC-S01, PC-S02 Rev 2 or the A-301 elevation. The 1.5 ft strip of panel beside it is too narrow to count (under the criteria's 2 ft minimum).

**Design**

| Zones | Deck type |
|---|---|
| Z12, Z33 | D20-36/9-4 |
| Z23, Z41 | D20-36/7-2 |
| Z42 | D22-36/4-4 |
| Other seven zones | D22-36/4-2 |

- **Deck:** four types, the most the owner allows. Zone Z22 uses 1.15 × the catalogue stiffness because its deck span is 4 ft.
- **Chords and collectors:** C-E2 is PL12x1; the other eleven lines are PL3x3/8.
- **Connections:** 147 deck-to-panel embeds and base tie-downs on 7 panels (E201–E204, N201, N202, N112). No panel exceeds its base-connection capacity; E201 is the closest at 13.66 of 14.0 kips.

**Checks**

| Check | Result | Limit |
|---|---|---|
| Diaphragm deflection, Y (governs the deck choice) | 0.539 in | 0.55 in |
| Diaphragm deflection, X | 0.362 in | 0.55 in |
| Change in wall W reaction between meshes L2 and L3 | 0.17 % | 5 % |

**Cost search:** several search methods (greedy, annealing, step-by-step refinement) ended between $203.7k and $211.7k. This design is the cheapest I found, not a proven minimum.

**Choices the Engineer of Record might read differently**
- **Torsional line loads:** for W09–W12 I report the applied line loads, already multiplied by 0.75. If the EOR expects the unfactored values, those 24 rows will be 25 % off.
- **Station ties:** every quarter-point station falls exactly between two elements, and I take the first one in mesh order. For 14 of the 216 reported values the other element would differ by more than the acceptance tolerance.
- **Embeds:** I schedule floor(L/8)+1 per panel, which gives 4 on each 24 ft panel. That is never fewer than the 8 ft spacing rule needs and costs $1,295 more than the minimum reading.
- **Margin:** I kept about 2 % inside every hard limit.

**Conflicts between documents** are resolved in the design basis, each with the clause that governs:
- the 2024 precast schedule against the as-built model (screen wall height and the S14 opening);
- the superseded A-101 Rev A roof plan, criteria Rev 0, the 2024 AHJ memo and the Hall B study (a different building);
- the wind study's text against its data file for parapet coefficients at 45°. The text describes reduced values; I used the data file's full values as issued, and the wind consultant should confirm this through the EOR.
- the 4 ft deck span in zone Z22;
- UFC Table 2-1, which has no entry for precast walls or diaphragms, so the 0.55 in and h/400 limits govern.

**Release:** neither the EOR review nor the Building Division's review of the analysis model, which the AHJ letter requires, is on file. I have therefore not released the package for construction.

Files are in `output/submission.zip`:
- lateral_schedule.xlsx
- diaphragm_plan.dxf
- constraint_register.xlsx
- calculations.pdf
- design_basis.md