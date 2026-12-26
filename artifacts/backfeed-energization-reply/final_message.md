I've drafted the reply letter and opened work package #47 in DER Program Backlog Review. The letter tells Imogen Strathe plainly that **we cannot confirm energizing on 07/29/2025** on the records as they stood on 07/14/2025. The check script passes all 60 checks.

**What stands in the way**
1. **No final approval from Kelloway Township (not met).** Permit EP-25-0418 says: "No permitted work shall be energized before final approval." No final approval is on file; the final inspection is only booked for 07/24/2025. The backfeed would energize permitted work: transformer T-1, switchboard CSB-1, collection feeders C-1 to C-4 and the skid panels and disconnects. Through its 30 A breaker in CSB-1, it would also energize panelboard AUX-1, tracker controllers TC-1 to TC-8 and their drive circuits.
   - Tamsworth Electrical Constructors (the permit holder) must pass the inspection.
   - The Township Building Department (Graham Telford, Electrical Inspector) must issue written final approval.
   - Halbray must send us a copy before 07/29/2025.
2. **Three code breaches in Tamsworth's Rev B schedules** (the permit adopts the 2023 NEC). Tamsworth must correct each one before the 07/24/2025 inspection:
   - **(a) Enamel-painted steel supports outdoors (NEC 300.6(A)(1)).** AUX-1 and TC-1 to TC-8 sit on "1-5/8 in. steel strut, green enamel finish" at the array edge. This affects all 9 items.
   - **(b) Type TC cable run "along the row piles" with no raceway, tray or messenger wire recorded (NEC 336.12).** Each 48 V dc, 0.25 kW drive draws 5.21 A, so these are power circuits. This affects all 96 drive circuits (12 rows in each of Blocks 1 to 8).
   - **(c) CSB-1 main breaker too small (NEC 705.30(B)).** The four skids put out 2,300 kW at 800 V, which is 1,659.88 A continuous. The code requires the main to be at least 125% of that, 2,074.85 A, and the main is 2,000 A. The schedule records it only as a "2,000 A main breaker", not as a 100%-rated assembly, which is the only exception. Tamsworth must bring the main into line or show the inspector the manufacturer's 100% rating listing.

**What the records do establish**
- The agreement was executed on 11/18/2024 and has a backfeed term. Her written request of 07/09/2025 meets it, with the inverters staying disabled and no parallel operation.
- The checklist records:
  - SCADA/EMS Engineering accepted the RTU on 07/02/2025.
  - Distribution Protection Engineering issued the recloser settings and coordination study on 06/16/2025 and accepted the recloser site tests on 07/07/2025.
  - Alleniom Metering set meter RM-0002 on 07/08/2025.
- These and the other separately reviewed items stay with their owners and are not obstacles here.
- The NG-XT-225 and NG-XT-125 inverters are listed on the current CEL (CEL-2025-Q2), which matters at permission to operate, not for the backfeed.
- The other ratings I checked conform:
  - T-1 gives 109.3 A primary, 1,804.2 A secondary and 31.38 kA of fault current at CSB-1, within the 65 kA equipment ratings.
  - The inverter and feeder breakers are each at least 125% of the current they carry.
  - The grounding conductors meet the code table.

Once the final approval reaches us, Distribution Operations schedules the switching under its own switching order and we confirm the date in writing. If that happens before 07/29/2025, the date can still be held. A backfeed is not permission to operate; the witness-test decision and live-telemetry confirmation are taken up when Halbray requests it.

**Points to check before sending:**
- **NEC citations:** the code text isn't in the records, so the article numbers and their paraphrases come from my own knowledge of the 2023 NEC. Please verify them.
- **Breaker finding:** the CSB-1 breaker problem is my own calculation, not something a record states outright.
- **Sign-off and dates:** the letter is dated 07/14/2025 and signed for S. Rennick, the commissioning coordinator on the checklist. The work package is assigned to S. Rennick and runs 2025-07-14 to 2025-07-28.

**Files:**
- `/filesystem/Halbray_Backfeed_Reply.docx`
- `/tmp/ple/record.csv`
- `/tmp/ple/checks.py`

The work package is #47 in DER Program Backlog Review.