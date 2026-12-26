The takeoff and priced bill are in `/filesystem/final_batch4__electrical_task17_ec_0205_d100__blind/output/submission.zip`. The basket total is **$18,218.54**, priced on the quantities the work requires at each item's band rate. No verifier was available, so the only testing is my own check script. It ran 1,081 checks with none failing, comparing totals to the cent. It confirms the files agree with each other and with the price list, but it cannot confirm that the counts read off the drawings are right.

## What's in the zip
- **`takeoff.csv`**: 17 type marks, 240 devices in total.
- **`locations.csv`**: counts by sheet, type mark, grid bay and condition. Bays are named as legend note 7 on E-001 says (letter first, e.g. "B3"; A1 is the south-west corner).
- **`bom.csv`**: one row per item for each (type mark, condition) pair, then one purchase row per catalogue item, 17 items in all.
- **`register.csv`**: every clause in the criteria manual, with the document it was satisfied against.
- **`basis.md`**: method, conventions, counts by sheet, governing issue, condition split, assemblies with their clauses, exclusions, spare and carton method, and the total.

## Quantities
| Mark | Qty | Mark | Qty | Mark | Qty |
|---|---|---|---|---|---|
| R1 | 51 | R7 | 8 | F3 | 3 |
| R2 | 8 | J1 | 38 | F4 | 6 |
| R3 | 8 | P1 | 7 | F5 | 30 |
| R4 | 6 | F1 | 12 | D1 | 27 |
| R5 | 29 | F2 | 4 | R8, F6 | 0 |
| R6 | 3 | | | | |

- **How the 240 is made up:** 200 devices are drawn on the plans, including the enlarged plans. Keyed notes add 46 devices that are drawn nowhere:
  - **28 R5**, one per cooling unit. A-101 and M-101 both draw and tag 4 perimeter units and 24 in-row units.
  - **6 R7**, one per power distribution unit. A-601's schedule lists PDU-01 to PDU-06, and A-101 tags the same six.
  - **8 F1**, one per column bay on the north and south walls.
  - **4 F1**, one per exit door. The A-102 door schedule marks D-01, D-02, D-04 and D-05 as egress doors.
- **Addendum ADD-02** (dated after every sheet's revision, so it governs): it deletes 8 duplex receptacles in the clouded bay A1 on E-201 (R1×4, R5×3, R6×1). It adds two R2 at the two southernmost deleted positions.
- **Symbols not in the legend:** none found, so nothing is listed as unresolved.

## Pricing
- Unit prices come from each item's own break points on the price list, using the quantity the work requires.
- What is bought is that quantity plus the owner's 5% spare, rounded up to whole cartons. For example, 169 outlet boxes are required and 200 are bought.

## Decisions you may want to review
1. **Cooling-unit count:** I counted 28 units from the drawn plans. The A-601 schedule and the M-101 consumer table were not updated and show 16. I followed the drawings, since the brief makes the count a census of geometry, and reported the conflict. If 16 is right, R5 and its items fall by 12.
2. **Four R5s in the electrical/entry strip on E-201:** these are counted, though the general note says that area is drawn empty. They do not appear on the enlarged plans, so they are not duplicates. I've reported the conflict.
3. **One pull box on E-201** sits almost exactly between a wet area and the 2-hour rated wall. Measured off the drawing, it is just outside the wet area and nearest the rated wall, so I carried it as 2-hour rated.
4. **Damp areas:** every device in a damp area gets the wet-listed GFCI receptacle, including the J1, P1 and F2 in the entry vestibule. No dry-only box is used there, because no catalogue box is listed for damp locations.
5. **Missing hood:** the catalogue has no extra-duty while-in-use hood. The basis says so and carries no line for it, which means E-13 is met only in part. The specification's route is a substitution request to the architect/engineer.
6. **Keyed-note devices drawn nowhere** take the wall the note names (or the wall the door is in), otherwise DRY-STUD. That gives: column-bay strobes on masonry; D-01 and D-02 strobes on the 2-hour wall; D-04 and D-05 strobes on stud walls; cooling-unit receptacles on stud walls.
7. **Duct detectors** are carried under ceiling mounting as installation only, with a 4-inch box. The detector itself is supplied under Division 23 and is not on this bill.
8. **Price bands:** clause E-20 quotes fixed bands (1–24, 25–99, 100+). The manual's pricing section and the price list use each item's own break points, and I followed the price list. I've reported this conflict.
9. **Standards PDFs:** I did not read the files in `standards/` in full. The project specifications restate the paragraphs that matter here word for word, and the brief says the manual's restatement governs.