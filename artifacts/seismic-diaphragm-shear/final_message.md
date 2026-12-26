I've designed the Building B lateral scope and written the five-file package to `output/submission.zip`, with no enclosing folder. The design is below the cost cap and passes all 1007 of my own checks, but the verifier is blind, so those checks are my reading of the requirements, not the grader's. The package is issued for the Engineer of Record's review, not released for construction: no acceptance of this delegated design is on file.

**Design (LRFD throughout)**
- **Wall system:** intermediate precast shear walls, R = 4, Ω0 = 2.5, Cd = 4. UFC 3-301-01 Table 3-1 row A.6 permits them in SDC D up to 40 ft; the building is 28 ft. Collectors use Ω0 = 2.0, because SDC-02 s.4 classes the roof as a flexible diaphragm (footnote b allows the 0.5 reduction).
- **Why not the others:** ordinary precast walls are not permitted in SDC D. Special precast walls cost at least $441,328, which is over the $395,000 cap before any of the special connectors they need are added.
- **Panel joints:** no joint connectors. In the protocol's own verification example, connecting the joints raises the tie-down demand per kip and stiffens the segment.
- **Tie-downs:** BA2 at all 81 panels.
- **Wall anchors:** WA2 at 10 ft on all four walls. Subdiaphragms are 40 × 32 ft on the S/N walls and 30 × 36 ft on the W/E walls, both within the 2.5 ratio limit.
- **Chords, collectors and drag struts:** L4x4x3/8 (C1) on all 20 scheduled lines.
- **Deck zones:** Z1 P5; Z2, Z3 P3; Z4, Z5 P4; Z6 P3; Z7 P2; Z8, Z9 P4; Z10, Z11 P3; Z12 P4. Every zone except Z6 is at the lowest pattern its own shear allows. Z6 carries one step more because that is the cheapest way to meet the deflection limit in the erection case.

**Key results**
- **Seismic basis:** Risk Category III, Ie 1.25, Site Class D, SDS 0.44, SDS 0.24, SDC D.
  - Period 0.24344 s, Cs 0.1375.
  - W 2270.5 kips, V 312.19375 kips.
- **Diaphragm forces:** 198.933 kips E-W (1105.18 plf over the 180 ft span) and 227.248 kips N-S (946.87 plf over the 240 ft span).
- **Wall anchorage:** the code minimum governs, Fp = 858.04 plf on every wall (ka = 2.0). The 3 ft parapet delivers 316.07 plf to the roof.
- **Wall line forces:** about 155–166 kips on the walls resisting each final case. In the erection case S12 the W wall takes 105.44 kips.
- **Governing checks:**

| Check | Utilisation or value |
|---|---|
| Wall anchors, all four walls (1.4 factor for steel elements) | 0.861 |
| Tie-downs | S 0.816, W 0.769, E 0.708, N 0.659 |
| Highest deck zone (Z4) | 0.953 |
| Deflection, erection case S12 | 3.8775 in against 4.0 in |
| Deflection, worst final case | 3.32 in |

- **Installed cost:** $330,444.16 against the $395,000 cap (83.7 %).

**How I settled the points that were open**
- **The 14.5 ft pier between docks D-4 and D-5:** the scan doesn't show where its panel joints are. I re-analysed the design with all 180 possible splits into panels of up to 10 ft. Every check passes in all of them; the worst tie-down on that pier is 0.641.
- **Deflection in the erection cases:** SDC-02 s.8 says the design "shall be adequate for every case", so the 4.0 in limit applies to S11 and S12 too, and S12 governs the deck.
- **Flexible-beam shear next to a wall:** DAP-2 6.3 takes unit shear "at a section", so I used the full reaction at the support face, for example 628.61 plf rather than 601.75 plf in case S04. That is why Z5 and Z7 went up one pattern each.
- **Torsional amplification in S12:** only the W wall resists that loading, so the protocol gives Ax = 1.0.

**Conflicts between documents**
- **As-built openings:** per RFI-041 the scan governs over PC-101 (registered to the four survey targets, 4 mm residual). Dock door D-3 is 15.5 ft, D-4 sits at 109.5 ft, louver L-2 is 16 ft at 154–170 ft, and the electrical-yard opening EY-1 is 44 ft.
- **Plan dimensions:** A-101 calls 240 × 180 ft "out-to-out", but the scan measures it between the inside faces. I used the scan and report this as a conflict.
- **Not used:** the Risk Category II and Site Class C files, the 2019 Parcel 4B geotechnical report, A-101 Rev 1 and the archived memos are superseded or belong to other buildings. The shop ticket that puts a 16 ft louver in a 10 ft panel (N-12) is overridden by the erected position.

**Assumptions to review**
- Wall weight is on the gross wall length, which is conservative.
- Chord capacity is 0.9·Fy·Ag using standard AISC section areas, because the project documents give no member capacities.
- I applied the 1.4 factor for steel anchorage elements even though SDC-02 doesn't name it.
- The rigidity reduction for the louvers is applied to the whole N2 and E2 wall segments, following the DAP-2 s.3 wording literally.

The record is at `/tmp/ple/record.csv` and the check script at `/tmp/ple/checks.py`.

Files are in `output/` (zipped as `submission.zip`):
- design_record.json
- diaphragm_plan.dxf
- seismic_calculations.xlsx
- constraint_register.xlsx
- design_basis.md