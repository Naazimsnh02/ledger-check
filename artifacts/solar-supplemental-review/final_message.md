I've written the superseding supplemental review memo for Bramwick Commons Solar (IS-BRAM-2025-07-14, v2, dated 07/14/2025). The earlier memo's Screen D failure does not stand, but the recommended disposition is still **advance to study agreement**. The reason is different: the other four screens can't be decided from the records on file. The memo isn't the memo of record until the reviewer signs it.

**Screen D passes.** SRP-3 Rev 3 §4 uses the lowest feeder load between 10:00 and 16:00, at 15-minute intervals, over the most recent 12 complete calendar months. On 07/14/2025 that window is 07/01/2024–06/30/2025. The AMI export covers all of it: 35,040 intervals (rows 5 to 35,044), with no gaps, duplicates or non-numeric values.
- **Daytime minimum:** 2,400 kW, at 02/12/2025 11:30, from 8,760 intervals.
- **Exclusions:** none. No outage, load transfer or switching record for ALN-214 is on file, and §4 only excludes known events.
- **Result:** 1,800 kW requested ≤ 2,400 kW, so the screen is passed.
- **Earlier memo's figure:** the 1.1 MW it used is one overnight reading at 03:45 on 03/23/2025, which §4 says "shall NOT be used". It also stated a 60-minute cadence and a window that isn't whole calendar months.

**The earlier memo is superseded.** §4 says that when a recomputed figure disagrees with an earlier memo's, the earlier memo is superseded. It makes no exception for a countersigned memo. The failed-screen flag the earlier memo put on ALN-214 is withdrawn.

**Why the disposition is still a study agreement.** SRP-3 §3 requires all five screens. Screens A, B, C and E are not met because the record each one needs isn't on file:

| Screen | What's missing | Who has to produce it |
|---|---|---|
| A | DIS-01 Rev 4 sets no penetration threshold | Standards Engineering (Evan Solberg) |
| B | The ALN-214 planning study (dated 12/2023 in the hosting-capacity map) | Distribution Planning (June Halloway) |
| C | The ALN-214 feeder-specific protection settings sheet; DPS-07 itself gives no numeric margin | Distribution Protection Engineering |
| E | The Larkspur Ridge transformer's reverse-power capability and settings | Distribution Planning |

SRP-3 §2 decides the outcome: a screen that can't be concluded on the record sends the application to a study agreement. So "advance without study agreement" is withheld. The study agreement rests on Screens A, B, C and E, not on Screen D.

**Other findings in the memo:**
- **No application identifier.** Bramwick has no PXA number and doesn't appear on the 07/14/2025 active or on-hold queue registers. Under tariff §12.3 and SRP-3 §5(c) the registers are the record of queue position, so §6(a) is not met. The DER Program Office queue administrator (Meera Vellanki) needs to enter the application and issue its identifier.
- **Conflicting AMI records.** The wiki page for the AMI export shows a different, hourly dataset covering 07/14/2024–07/13/2025. The xlsx governs, because SRP-3 §4 and §5(a) require complete 15-minute data. The memo lists this and the other record conflicts with the rule that settles each.

**Assumptions:**
- I took the 1.8 MW requested capacity from the earlier memo; the application form isn't in the program files.
- The export's timestamps carry no time-zone note. The result is the same with a daylight-saving shift and for any plausible offset.

**Left for you to do:** I didn't sign anything or change any external system. The memo sets out these steps for Interconnection Studies:
- The reviewer signs the memo and files it by 07/21/2025, which is five business days.
- Flag the earlier memo as superseded and add a cross-reference on its cover.
- Remove the ALN-214 flag.
- Tell the applicant that Screen D passes, and offer the study agreement under §2.

The check script (`/tmp/ple/checks.py`) reopens the saved memo and recomputes Screen D from the export: 53 checks run, 0 failed.

File:
- `/filesystem/Bramwick_Commons_Screen_Memo.docx`