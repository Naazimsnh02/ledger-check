The final package is in `/filesystem/final_batch4__electrical_task8_electrical_specs__blind/output/submission.zip`. My check script, `/tmp/ple/checks.py`, reopens that zip and the project record and runs 2,975 checks with 0 failures. No outside verifier was available, so these checks are my own, built from the project documents.

**What's in the zip**
- **`specs/`**: the six sections the scope of work lists, each numbered and titled as its guide specification and edited from its text.
  - The sections are 26 05 73 Power System Studies, 26 20 00 Interior Distribution System, 26 24 13 Switchboards, 26 32 15 Engine-Generator Set Stationary 15-2500 kW, with Auxiliaries, 26 36 23 Automatic Transfer Switches and By-Pass/Isolation Switch, and 26 51 00 Interior Lighting.
  - Each has the required number, title, date line, the three parts, typed article and list numbering, and ends with `-- End of Section --`.
  - No brackets, blanks or notes to the specifier remain. Part 2 of 26 05 73 reads "Not used." because the guide specification has no products part.
- **`design_basis.xlsx`**: Sections (6 rows), Feeders (17), ShortCircuit (11), Photometric (36), StepLoad (3), Register (159) and Findings (22). Calculated values are stored at full precision, so they match an independent recalculation exactly.

**Key results**
- **Feeders** (feeder design memo FDB-01 method): every feeder passes ampacity, voltage drop and raceway fill.
  - The worst voltage drop is 1.576 % on the main switchboard service, against a 3 % limit. The generator feeder to the life-safety transfer switch is 1.447 % against the 2 % emergency limit.
  - The coordination model shows a 1.25 in raceway for the LE1 feeder, which can't work. The smallest conductor that carries the load fills it to 51.3 %, over the 40 % limit. LE1 needs 1.5 in EMT (fill 37.67 %, voltage drop 0.166 %); this is finding F01.
- **Short-circuit ratings** (Rev 2 utility letter, as directive DD-03 requires):

| Equipment | Specified rating |
|---|---|
| Main switchboard MSB, panelboards H1A and HE1, standby transfer switch ATS-E | 18 kA |
| Panelboards HM1 and H2A, life-safety transfer switch ATS-L | 14 kA |
| 208 V panelboards | 10 kA |

- **Lighting:** every space meets its illuminance and uniformity target within the allowed 10 % margin. The whole building is 0.2605 W/ft² against a 0.285 limit.
  - Luminaire efficacy, from the photometric files: troffers and linear types 123.5 to 126.7 lm/W against 120, downlights 101.8 lm/W against 90.
- **Generator load steps:** three steps, the fewest that work.
  - Life-safety loads go first; standby loads can't join them because their switch transfers 30 s later.
  - Putting all standby loads in a single step would give a 16.94 % voltage dip, over the 15 % limit.
  - The largest dip is 9.14 % and the slowest recovery is 1.33 s, against 15 % and 3 s.
  - The total running load is 115.2 kW on a 150 kW set.
- **Generator schedule (26 32 15):**
  - Nonlinear load is 74 kVA: the two air-handler drives (52 kVA) plus the communications and mass-notification equipment (22 kVA). This corrects the load calculation's "30 %" note (finding F21).
  - Maximum step load is set at 40 % of service load, just above the largest actual step of 39.6 %.

**Changes made in this pass**
- **Fire-alarm circuits** (UFC 3-520-01 3-2.7, since the building is 38,400 sf): lock-on breakers identified in red for the fire alarm and mass-notification circuits, including the switchboard breaker feeding ATS-L. Red "Fire Protection/Life safety Equipment" labels on ATS-L, T-E1 and LE1.
- **Other UFC 3-520-01 items:**
  - A sign on each transfer switch warning of two power sources.
  - Wording that requires the Contractor to resize conductors if the coordination study changes breaker trip settings.
  - Two ground rods at opposite corners of the ground ring.
- **Seismic:** bracing and anchorage are now stated as a Contractor-delegated design sealed by a registered engineer (scope of work 3.4).
- **Guide-text error in 26 51 00:** the LED driver paragraph said efficacy must "not exceed the minimum". It now reads "meets or exceeds" (finding F22).
- **Numbers read as headings:** table cells in 26 32 15 that began with values such as "7.2 kW" could be misread as article numbers, so I reworded them.

**Decisions and open items**
- **Not on file:** no project document gives the site elevation. I deleted that item from 26 32 15 rather than assume a value. The Government (Fort Calder public works) needs to furnish it through the Contracting Officer (finding F20).
- **Conflicts settled by the scope of work's order of precedence, where the scope of work governs:**
  - The air handlers get variable-frequency drives as the scope requires, although the mechanical schedule shows across-the-line starters (finding F15). The step-load calculation keeps the scheduled starting kVA, because the step-load method says to.
  - UFC 3-520-01 sizes circuits of 100 A or less on the 60 °C ampacity. The scope of work requires the feeder memo's method, which uses the 75 °C column, and no 60 °C data were furnished, so the feeders stay on the 75 °C basis.
  - The SPD warranty, the switchgear and other extended warranty periods (5, 5, 5 and 10 years) stand on the Owner's Project Requirements Rev B, which records the Contracting Officer's approval. The cited memo CO-4410-07 was not furnished, but the format standard requires written approval only for added warranty terms, not longer periods.
- **Possible competition limit:** in the DOE certification data only Powersmiths models meet the 2029 transformer efficiency levels that the owner's requirements call for (19 of 581 models at 45 kVA, 45 of 691 at 75 kVA, 44 of 241 at 112.5 kVA). The specification states the regulatory value with no brand named.

The record `/tmp/ple/record.csv` has a settled row for every doubt and a row for every clause of each governing document. `/tmp/ple/package.sh` rebuilds the package and checks the staged zip before copying it to `output/`.