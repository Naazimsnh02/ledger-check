I've drafted the memo to Lena and opened the work package. The memo's answer is **no: Permission to Operate cannot issue on 08/04/2025, and she should hold it.** My check script passes all 59 checks on the saved memo and on my snapshot of the work package (OpenProject's API needs credentials, so the script can't read it live).

**What stands in the way.** One of the four ISA §6.2 conditions, live telemetry at the SOC (TCS-02 §5), can't be met on 08/04:
- **Where the RTU gets its power.** The contractor's equipment schedule feeds the Company's RTU from Corwyn's auxiliary panel PP-1. PP-1 is fed from the PV switchboard, which sits behind the POI recloser.
- **Why that matters now.** ISA §6.1 keeps that recloser open until Permission to Operate. It has been open since 15:35 on 07/08/2025, and by 08/04 that will be 632.42 h against a stated UPS runtime of 5.5 h. So the RTU has had no power since about 21:05 that evening. TCS-02 §5 requires valid points at the moment of issue, and the RTU can't provide them.
- **The 07/08 sign-off doesn't carry forward.** The SOC confirmed live telemetry on 07/08 while the recloser was closed for the witness test.
- **The problem would outlast PTO.** After any later opening longer than the UPS runtime, the RTU would go dark again. The SOC would lose the site online/offline point and would have to release reconnection with no telemetry.
- **No shortcut.** Closing the recloser early to power the RTU isn't allowed: ISA §6.1 forbids it, and ISA §12.1 permits no waiver except in writing signed by both parties. The backlog-review directive DIR-2025-0627 and OG-17 §5 also rule out interim energization.

**What is met.** The other three ISA §6.2 conditions are met on the record:
- The Company's facilities are accepted: meter RM-0629 tested 07/08; the RTU and recloser as recorded on the checklist, under separate review.
- The witness test WT-0629-01 passed, signed by M. Halbrook, P.E.
- The City of Wrenford gave final approval on 07/02/2025.

The ISA is executed (09/12/2024), the inverters are on the current certified equipment list (row 18), and there is no payment hold.

**What has to be done, and by whom:**
1. SCADA/EMS Engineering (Marcus Deele) specifies an RTU power circuit that the recloser can't cut off, with at least 4 h of UPS backup at the actual RTU load.
2. Corwyn Realty Partners, through Brantley Electric, builds it under a City of Wrenford permit and doesn't energize it until the City gives final approval.
3. If that work changes any of the customer equipment listed in the ISA, Corwyn needs the Company's written consent by change order from DER Program Office — Contracts. Withdrawal and reapplication don't apply, because capacity and the point of interconnection are unchanged.
4. SCADA/EMS powers the RTU from the new circuit with the recloser open and confirms all points are valid.
5. The Office revises the commissioning checklist and reissues its determination in writing.
6. The SOC Shift Supervisor on shift confirms live telemetry at the moment of issue and observes the first parallel operation.

**Can it be done before 08/04?** No, not on the record as it stands. Nothing for the fix was on file at 07/14: no circuit specification, no permit or work by Corwyn, and no point check. Steps 2 and 3 depend on Corwyn, its contractor and the City, which the Office doesn't control. If steps 1 to 5 are on file before 08/04, the Office will reissue its determination in writing, and PTO can then issue on Lena's confirmation.

The memo also reports conflicts between records that don't change the answer: DIS-01 and DPS-07 disagree on whether this site needs a POI recloser, and a cross-reference in the witness-test procedure points to a section that isn't there. It lists the four matters under separate review as not assessed.

**Assumptions and limits:**
- The memo has a blank signature line for the reviewing engineer, because no P.E. is named in the record.
- I assumed the recloser has stayed open since the witness test, as ISA §6.1 requires; no later switching order is on file.
- I didn't verify the 5.5 h UPS runtime: the schedule names no UPS model and no RTU load. The memo asks SCADA/EMS to confirm it.

**Files:**
- **Memo:** `/filesystem/Corwyn_PTO_Memo.docx` (6 pages)
- **OpenProject work package #47** in DER Program Backlog Review: Task, High priority, assigned to S. Rennick, 07/14–08/01/2025. It records the determination and the six steps with owners, including Corwyn's two.
- **Working files:** `/tmp/ple/record.csv`, `/tmp/ple/checks.py`