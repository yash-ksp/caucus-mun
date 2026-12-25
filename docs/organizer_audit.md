# Release-candidate audit 2: realistic organizer mistakes

Status: release candidate, not certified production-ready. The software allocates whole positions to schools; advisors decide which students fill those positions. No student identities, payment, attendance or invoicing in scope. Do not publish merely because a test count is high.

## Reproduced issues and fixes

| Scenario | Prior behavior / risk | Patch |
|---|---|---|
| Deleted, renamed, duplicate or shifted optional column header | Comments or rankings could silently disappear | Reject modified input headers, identify tab and expected headers |
| Formula in a comment or count cell | Formula cache could be empty or stale | Reject formula/error cells inside editable input ranges; calculated template columns are unaffected |
| Duplicate conference-name setup row | Last value silently won | Require exactly one detail field |
| Blank row inside phase section | Rows after the blank could be dropped | Reject interrupted populated sections |
| Damaged or non-Excel upload | Low-level BadZipFile exception | Readable error, no project saved |
| Re-save original workbook with only formatting differences | New project by raw byte hash | Reuse project when validated model fingerprint is identical |
| Upload updated workbook as new project after locking | Could create independent history and ignore released positions | Refuse same normalized name and identical schedule if a saved matching conference has a lock; use Changes |
| Interrupted initial snapshot write | Could leave incomplete official JSON | Flush complete temporary file before atomic non-overwriting link; revision engine already does this |
| Delete original draft but leave approved snapshot | Lock discovery could overlook it | Refuse new allocations until restored |
| Initial lock missing but revision directory exists | Could treat project as new | Refuse regeneration; restore backup |
| Forms duplicate names with Unicode/spacing variants | Casefold-only check | Use same normalized identity comparison as workbook validation |
| Optional Forms questions omitted/renamed | Blank preferences/comments without explanation | Show missing optional headers as warnings |
| Identical previously Pending form reimported as Confirmed | Quietly skipped, not confirmed | Explicit error; keep frozen history intact |
| Advisor returns a double position after category reallocation | A legitimate removal could exceed original requested category quantity | Actual owned position IDs and seat counts authoritative; if subtraction is impossible, reconcile effective quotas to retained released positions plus unallocated requests, visibly recorded in preview and master audit |
| Cancel addition in same batch before it is allocated | Previously released school forced to surrender an existing position | Allow removal without position IDs only when fully covered by unallocated requests in the same category; existing locks remain unchanged |

Changes are conservative: previously valid withdrawal histories retain their original arithmetic. If old logic would fail because a category count becomes negative or excludes remaining locks at the end of a batch, reconciliation records the before/after effective categories without changing the original registration. A mixed return of released positions and cancellation of unallocated additions should use separate change rows. A whole double cannot be split between schools. JCC pairing remains mandatory. Review the category reconciliation before locking. The UI marks new valid registrations Confirmed by default; the Python import API retains its previous Pending default for compatibility. Payment is not involved. An updated workbook with changed name or schedule can still be mistaken for a separate conference, so always reopen the saved project before revisions. Manual deletion of every historical copy is not recoverable without a backup. Single administrator only; hard links require a local filesystem that supports them (ordinary APFS/NTFS are expected, Windows not tested).

## Measured checks

Reconstructed from the previous release archives plus audit 1; not a direct clone of the user's Mac repository. In this environment:
- Audit 2: 40 passed, 8 skipped (actual OR-Tools comparisons). Includes 1,944 owner combinations (8 quota patterns x 3^5 position owner configurations) checked against an independent exhaustive feasibility oracle.
- Entire reconstructed suite: 369 collected; 310 passed, 36 skipped, 22 failed due solely to unavailable OR-Tools, 1 expected failure (Pending-to-Confirmed transition after lock). No new non-dependency failures observed. Do not present the skipped/failed tests as passes.
- Synthetic scale workloads: 500, 1,000, 2,000 people; 50, 100, 200 schools; 16 committees each with mixed single, double and JCC positions. Generated workbook round trips, known feasible assignment inventory, master exports, every school export and every committee roster tested. Reopened recipient files and reconciled each position ID, seat count, ownership, and expected sheets. 398 recipient files total (350 schools + 48 committees). No OR-Tools inference was performed for those scale runs. Witness export times in one environment: 1.122 s, 2.210 s, 4.392 s respectively (not allocation times).
- Repeated revision/withdrawal/backup restoration exercise uses a controlled feasible witness and a deterministic fixture solver, not CP-SAT. Prior state, surviving locks and restored chain compared exactly.
- The separate audit workbook pack contains 9 synthetic scenarios, with actual validation outcomes included. Browser rendering/download behavior not executed here.

## Run locally

```bash
python -m pytest tests/test_release_stress.py tests/test_organizer_audit.py -q
python -m pytest -q
python -m allocator.audit_scale data/sample/Conference_Allocator_Input.xlsm --delegates 500 1000 2000 --seconds 30 --output-dir outputs/organizer_audit_scale
```

The scale command writes synthetic workbooks, witness export packages and `results.json`. The optimizer is run separately and timed. `UNKNOWN` means no solution found within the chosen budget, not proof of infeasibility. A known feasible workload reported as `INFEASIBLE` or `MODEL_INVALID` is a release blocker. The `--witness-only` switch runs without OR-Tools. All output folders must be new. Run locally with the existing dependencies; no LLM or cloud needed.

## Remaining release gates

1. Actual local solver tests (including exhaustive differential comparisons and 20 seeded small feasible cases), then 500/1,000/2,000-person timings. Compare solver status, exact position owners and category deviation, not just a quality score. Retest existing saved projects after backup.
2. Run the nine manual workbook scenarios in Chrome. Confirm invalid files never create new projects; overcapacity produces no draft; all NLP proposals Pending. Review ambiguity/acroynms and normal language without forcing uncertain requests into hard constraints.
3. Simulate realistic live workflow in a disposable project: initial lock, additions, partial returns, late new school, withdrawal, failed conflicting pin/request, multiple clicks, restart, backup restored into a fresh directory or second machine. Send only intended school/committee exports. Verify the master still agrees.
4. Remaining known limitation: existing Pending school cannot be promoted to Confirmed after initial lock. For conferences where registration acceptance is immediate, keep pending candidates in the intake spreadsheet outside the locked project until accepted; do not edit historical JSON. This is an acceptance-status issue, not payment. Need a migration/transition design if supported before release.
5. Existing approved NLP decisions are never automatically reinterpreted after a parser update. Review them. Request IDs include proposed fields; newer parser may generate additional Pending proposals for old source comments. Avoid duplicate approvals; review of upgrade behavior remains necessary.
6. Fresh Mac/Windows install, multi-session/double-click behavior (single administrator supported), filesystem recovery on actual OS, security/privacy review, and browser usability trial with a nontechnical person. No claim of being bulletproof.
