I've saved the final package at `/filesystem/Municipal_Witness_Test_Package.docx`. It opens, and it is byte-identical to the copy in the document store. Both temporary-folder findings point at that same file, so this one save fixes both.

Three of the five arrays still in the batch need an on-site witness test. None can go to the System Operations Center (SOC) for release as the record stands at 07/14/2025.

**Scope on 07/14/2025:** five arrays are in scope: Cravenwood High, Darnwick Elementary, Holcott Library, Lockmere Middle and Marden Falls WRF. Tresbay Community Center is out because the case tracking records that it withdrew its batch request on 07/09/2025. The Town's own withdrawal letter isn't in the document store, so the package flags it to be filed. Tresbay's application is not closed by this package.

**Carriage on the current list (CEL-2025-Q2, effective 04/30/2025; nothing later was published by 07/14/2025):** I searched every cell of the list but counted only listings in the Inverters and Power Control Systems tabs.

| Array | Installed inverter | Call |
|---|---|---|
| Cravenwood High | Solmery SM-215K-3P | **Carried** (Inverters row 6) |
| Marden Falls WRF | 4 × Solmery SM-245K-3P | **Carried** (Inverters row 7) |
| Darnwick Elementary | Arvexa PV-750 | **Not carried**: not on the list at all |
| Holcott Library | Selvix SV-720 | **Not carried**: listed only on the superseded CEL-2024-Q4, which the waiver procedure says confers nothing |
| Lockmere Middle | Selvix SV-720, installed on site | **Not carried** |

- **Lockmere's two records conflict.** The checklist shows four Torvane TE-180K units, which are on the list. A Standards Engineering comment on the wiki says a Selvix SV-720 was swapped in after the checklist was submitted. The procedure applies to the equipment actually installed, so I made the call on the SV-720. The checklist's 06/18/2025 test results were on the old units and don't cover it.
- **Carriage is necessary but not sufficient for a waiver.** The waiver decisions for Cravenwood and Marden Falls stay with Standards Engineering, and the package makes none.
  - The procedure also requires every protective device to be on the list with its row recorded. No checklist identifies the devices, so that part of the eligibility record is not met for either site.
  - If Standards Engineering signs after a newer list edition takes effect (planned 07/31/2025), carriage must be re-checked against it.

**Witness-test package (Darnwick, Holcott, Lockmere):**
- **Tests and basis:** protective-function trip tests, the anti-islanding test and ride-through checks, all under IEEE 1547.1 (ENG-PRC-014 §4.2).
- **Missing ride-through criteria:** the procedure points to DIS-01 Rev 4 §6 for the ride-through criteria, but that section contains none. Standards Engineering has to issue them before any test plan is accepted.
- **Who:** the customer or its commissioning agent runs the test and supplies the plan, calibrated instruments and operators. An Alleniom witness engineer observes, records and signs off. The commissioning coordinator schedules the test. No dates are on file, so none are set, and the test cannot be pushed past release or made a condition of it.
- **What has to be on file first:**
  - checklists re-marked "witness test required" against CEL-2025-Q2;
  - the customer's test plan with instrument identifiers;
  - the approved settings sheet;
  - the ride-through criteria.
- **Lockmere also needs:**
  - a revised checklist naming the SV-720;
  - the manufacturer's datasheet for the SV-720, from Lockmere CSD to Interconnection Studies. Under DIS-01 the datasheet governs nameplate, and none is on file. So it is not yet decided whether the swap is handled by an agreement change order (same rating) or needs withdrawal and reapplication (capacity change).
- **Before release:** the witness engineer's signed test record and sign-off, and SOC confirmation of live telemetry.

**SOC release list: none.**
- No signed waiver or witness-test sign-off exists for any of the five arrays, and the procedure bars release without one (§4.3).
- Cravenwood, Darnwick and Holcott also lack live telemetry because their RTUs aren't installed (TCS-02 §5).
- Marden Falls is closest. It can be put to the SOC once Standards Engineering signs a waiver, with the protective-device record, and the SOC confirms telemetry.

**Other conflicts reported in the package, none of which change the calls:**
- Holcott's checklist gives 510 kW, while the superseded list shows the SV-720 at 720 kW. Neither is a datasheet, so no figure is adopted and Interconnection Studies should get one.
- The equipment register leaves out Cravenwood, Darnwick and Holcott.
- DPS-07 and DIS-01 disagree on whether these sites need a utility recloser. That goes to a per-site determination: Interconnection Studies files the referral form (ER-11) and Distribution Protection Engineering decides.

**Case tracking:** scheduling items #47 (Darnwick), #48 (Holcott) and #49 (Lockmere) are linked to case #45. They are unassigned and due 08/15/2025, because the records don't name a commissioning coordinator. The determination is commented on #45, with a later correction on the Lockmere datasheet point. The case is closed because the three arrays in the package match the three scheduling items.

My check script passes (100 checks, 0 failed). It now also confirms the `/filesystem` copy matches the document-store copy.

The same file is in two places:
- `/filesystem/Municipal_Witness_Test_Package.docx`
- the document store, at `/DER_Program/Commissioning/Municipal/Municipal_Witness_Test_Package.docx`