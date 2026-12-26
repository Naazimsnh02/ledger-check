I've written the complete package to `output/submission.zip` with the five files at the top level. My check script (`/tmp/ple/checks.py`) reopens the zip from disk and recomputes everything from the project documents: 1,653 checks run, 0 failed. Nothing could be checked against the real grader.

**Result:** all 32 circuits sized; installed cost **$150,967.08** ($97,187.54 material, $53,779.54 labour).
- **Cost split:** conductor $93,579.78, terminations $9,671.70, rigid steel conduit $47,715.60.
- **Quantity break:** the package uses 40,888 ft of conductor including grounding conductors, so the 6 % discount for reaching 38,000 ft applies. It is shown as its own ledger line.

**Key engineering results**
- **Codes of record:** NFPA 70 2023 and IBC 2024, adopted by UFC 1-200-01 (Change 4), per sheet G-001. Where documents differ, the most restrictive requirement governs. The superseded design standard (Rev 2), the superseded one-line (Rev A) and the Meridian cable datasheet were not used.
- **Environment:** outdoor design dry-bulb 42 °C from the Yuma normals (106.8 °F rounded up), roof 46 °C. Earth ambient is 27.446 °C. Ground resistivity is 0.60 K·m/W for the thermal backfill; the native soil's 0.95 was rejected because the geotechnical report says the backfill is what surrounds the duct banks.
- **Service entrance:** sized for the 2000 A main bus, not the 1600 A breaker: 6 sets of 500 kcmil copper in ducts D1, D2, D5, D6, D9, D10, giving 2088.7 A.
  - Aluminium and 5 × 500 Cu fail under the heating from neighbouring ducts.
  - This layout lets the ATS-1 feeder (F-10) be 2 × 500 kcmil aluminium in D4 and D8. That saves $2,141.88 against the next feasible pairing.
  - The largest duct heating rise is 31.09 K.
- **Voltage drop:** counted from the T-1 secondary lugs, with no restart at the small transformers. Feeder chains end at 1.04 – 2.78 % against the 3 % limit; the worst total at a load is 4.928 % (B-17) against 5 %. The fire pump sees 2.71 % at locked rotor and 1.34 % running.
- **Size limit:** the package uses only 4 distinct sizes above #1, and also stays within 5 distinct size-and-material combinations (the stricter reading of the 5-size rule).
- **Raceway and tray:** no conduit had to go above the reference size. The roof tray holds 12.206 in of cable against a 16.2 in limit.

**Judgement calls that could move the score**
1. **Spare capacity is not multiplied into feeder currents.** The procured buses already carry the required 15 % spare (e.g. MSB-1 2000 A ≥ 1.15 × 1732 A), and the UFC note says not to add it again. Adding it anyway would cost about $6,400 more.
2. **Service voltage drop is calculated at the 1600 A breaker rating.** The design standard accepts either this or the 2000 A bus; it is stated on the schedule. If a reviewer used 2000 A instead, the ATS-1 feeder chain and B-17 would exceed their limits.
3. **Grounding-conductor upsizing uses the smallest ampacity-only size**, same material and number of sets, which gives the larger grounding conductor. On F-05 this means 250 kcmil copper.
4. **No reduced-size splices at terminations.** Using one on B-17 could save about $3,200, but the scheduled size would then exceed what the compressor terminal accepts.
5. **The F-10 duct-bank ampacity margin is only 0.75 %.** I judged that enough given the method is fully specified.
6. **Not included in the cost:**
   - neutral conductors (the design standard records no line-to-neutral loads);
   - outside diameters for the copper grounding conductors in fill checks, taken from the larger XHHW-2 table because THHN data is not in the data room.
7. **Duct D12 holds an existing site-lighting feeder but is drawn as reserved,** so its heat is excluded as the design standard directs. If Public Works wants it counted, it must be shown as a loaded duct on E-619 and the duct bank recalculated.

The constraint register has 272 rows, each tied to one clause. Supporting scripts and the decision record are in `/tmp/ple/`.

Files are in `output/` (packed in `submission.zip`):
- wire_schedule.csv
- E-621_wire_schedule.dxf
- calc_book.xlsx
- design_basis.md
- constraint_register.xlsx