Attempt 3 is rejected, and a fourth steady attempt should not go ahead: no steady solution exists for this problem. I've set the transient run's time-control block, but the run can't be released until seven setup conditions are closed. I can't give a solver wall-clock figure yet on the firm's projection basis, because the run it needs isn't on file.

The Word note is saved at `/filesystem/CFDME-2025-041_transient_solve_disposition_revA.docx`. It is on letterhead, dated 10/10/2025, with Falk as reviewer, Selby as stamp, and the stamp boundary "CFD thermal analysis only. Fire-resistance rating certified separately by others." The signature lines are blank for signing. The check script (`/tmp/ple/checks.py`) passes on the saved file: 235 checks, 0 failed.

**Residual plateau.** Standard §4 gives f = 1.5 · D^(−1/2) Hz with D = 3.0 m, so this plume should puff at 0.87 Hz, a period of 1.15 s. The run showed a 1.15 s period (0.87 Hz), within 0.41 % of that. The plateau is the plume's physical puffing, not a convergence fault. §4 states that no time-invariant flow field exists for such a plume, so none of the operator's three fixes for a fourth try can work. The 0.41 % is a comparison with the §4 correlation, not a validation claim.

**Rest of the delivered setup.**
- **Conforms:** fireFoam v2312, EDC combustion, the fluid property data, the inlet boundary-condition type, and geometry OAS-WUI-01_revC.
- **Does not conform, and what it should be:**
  - The steady SIMPLE loop and k-ε RANS should be replaced by a transient LES with WALE. The standard prefers WALE where solid walls carry much of the thermal load; dynamic Smagorinsky is the permitted alternative.
  - Radiation used 32 rays and one grey band. The firm table (Appendix A) calls for 4 directions and 2 bands split at 2.5 µm.
  - The run read no solid regions. The wall leaves, cavity and each tie must be coupled solid/fluid regions with temperature-dependent solid properties.
  - The mesh refines the tie–concrete interface only 2× finer than the leaf (0.03125 m against 0.0625 m); the standard requires at least 4×.
  - The roughness length z0 = 0.03 m has no source in the site met data.
  - The flow direction is written as a maths angle. A wind from 240° in compass convention needs (sin 60°, cos 60°, 0), i.e. 0.8660 / 0.5000 / 0.
  - The archived case bundle was built from the Dry Wash aerospace case, which the standard prohibits (§7).

**Time-control block as authorized** (SOW case B: 240°, 8 m/s at 20 ft; it applies unchanged to all six cases):

| Entry | Authorized | Mulshi delivered (only where different) |
|---|---|---|
| application | fireFoam | |
| startFrom / startTime | startTime / 0.00 s | |
| stopAt | endTime | |
| endTime | 31.10 s (8.00 s start-up + 23.09 s for 20 periods) | 2000 (outer iterations) |
| deltaT | 0.001 s initial | 0.01 s |
| adjustTimeStep | yes | no |
| maxCo | 0.9 (dimensionless) | absent |
| maxDeltaT | 0.01 s (reference dictionary ceiling) | absent |
| writeControl | adjustableRunTime | timeStep |
| writeInterval | 0.0461 s (25.05 samples per period; 0.0462 s would give 24.99) | 100 time steps |
| writePrecision | 8 significant digits | 6 significant digits |
| purgeWrite, writeFormat, writeCompression, timeFormat, runTimeModifiable | 0, ascii, off, general, true | |

- **Start time:** the reference dictionary's latestTime is not used. It would restart from the attempt-3 iteration folders 100 to 800.
- **Start-up:** the 8.00 s comes from the firm's study record. If the transient hasn't cleared by then on the production mesh, extend endTime.
- **Mismatch:** the delivered controlDict doesn't match what the log shows actually ran (it reached endTime 800 outer iterations).

**Release conditions.** Each one has an owner and a document:
1. LES setup memo recording the regime, the turbulence model choice and the wall treatment (Selby, reviewed by Falk).
2. Mulshi's corrected case, with a transmittal listing the deviations.
3. Temperature-dependent concrete and steel property tables (Falk).
4. Sourced roughness length (Selby).
5. Rebuilt tie-interface mesh refinement (Ellsworth).
6. Corrected flow direction (Mulshi).
7. Attempt-3 time folders archived out of the case (Mulshi).

**Mesh and verification.** Attempt 3 ran on the 11,214,862-cell production mesh: its log statistics match the snappyHexMesh log exactly, and it started at 10:35:00 after meshing ended at 10:26:53 on 10/09/2025. The study's fine grid is a separate 11,196,000-cell mesh.
- **Covered:** mesh quality passes (non-orthogonality 58.34° against 65°, skewness 2.14 against 4). The fluid-only study meets both resolution criteria: D*/dx of 7.52 recorded (7.48 when recomputed) against the 5–10 band, and resolved turbulence (Pope) of 84 % against 80 %.
- **Not covered:** the Pope criterion on the production mesh, the solid wall regions, the 40 m vs 60 m domain height, the tie refinement, the wall y+ check, and time-step behaviour on this mesh.

**What carries forward:** the revC geometry, the production mesh (once the tie refinement is fixed), fireFoam, EDC, fvDOM, the fluid property data, the centreline probes and the inlet type. The inlet as delivered:

| Setting | Delivered | Standing |
|---|---|---|
| Uref | 8.0 m/s | carries forward |
| Zref | 6.1 m (20 ft = 6.096 m) | carries forward |
| z0 | 0.03 m | no source on file |
| d | 0.0 m | carries forward |
| flowDir | (cos(240) sin(240) 0) | must be corrected |

**Cost.** Solver wall clock for one authorized case, and for the 6-case matrix: not issued. The firm's basis (Falk, 10/09/2025) cannot be met:
- **Rate from this mesh:** not met. There is no transient LES run on the production mesh, and attempt 3 used a different solver setup and covered 0.00 s of physical time.
- **Same grid only:** not met. The only transient timing, 5 h 45 min for 40.00 s, comes from the study grid.
- **Number of cases:** settled at 6; there is no per-case figure to multiply.
- **Solver time only:** can't be shown. The study figure has no recorded core count and may include cloud-burst wait.
- **Linear-scaling assumption:** stated in the note.

On the study grid the average time step was 0.0022 s, a factor of 4.55 below the 0.01 s ceiling. The maximum Courant number sat at the 0.9 limit, a 0 % margin. So the Courant limit set the time step, not the ceiling. The production mesh's smallest cells are about 8.62× smaller and it adds solid regions, so a figure taken from the study grid would understate the cost. It is "a correct answer to a different question" and is not given. To produce it, Ellsworth needs a timed run of the authorized LES on the production mesh at a fixed core count.

**Attempt 3** used 6 h 41 min of wall clock on 64 cores (424.3 CPU-hours, 427.7 core-hours, 26.7 node-hours) for 800 outer iterations. It covered 0.00 s of physical time, which is 0 % of the 31.10 s one authorized case needs. An unexplained 1 h 30 min jump between iterations 775 and 800 is included in that wall clock. None of its fields, timing or starting state is usable downstream.

**Conflicts noted in the document:**
- Appendix A of the standard (constant solid properties) conflicts with §3.5 (temperature-dependent); §3.5 governs.
- The recorded D* of 3.76 m recomputes to 3.74 m; the resolution result is unchanged.
- Geometry revD has no change order, so revC stands.

The record file is `/tmp/ple/record.csv`.