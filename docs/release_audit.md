# Release-candidate stress audit (round 1)

Do not publish solely because the normal test suite passes. This patch tightens the request parser and input validation and adds reproducible stress tests. It does not introduce a new dependency or alter the solver objectives.

## Reproduced findings and fixes

- Cross-sentence corrections and qualifications could leave an earlier hard request looking ready. The new conservative guard defers dependent clauses and conflicting/repeated target statements to manual review, including the optional semantic fallback. This cannot guarantee correct interpretation of unrestricted natural language.
- Added explicit common committee aliases (WHO, DISEC, UNODC, EU, ICJ and Security Council) and narrow informal request syntax. Configured exact names take priority; no arbitrary fuzzy acronym guessing. Rankings still require configured names. Ambiguous people-versus-position quantities still require clarification.
- Reject bools masquerading as numeric values and timestamps carrying UTC offsets. Enter local conference wall time. The mixed-aware/naive datetime crash is prevented.
- Duplicate detection also checks Unicode normalization, internal whitespace and zero-width format characters. Names are not rewritten or automatically merged, preserving existing identifiers and fingerprints.
- Guard local resource usage: 10,000 people per committee or registration or individual amendment category; 100,000 aggregate registered delegates, 100,000 aggregate seats, 100,000 school/committee combinations. These are conservative provisional input limits, not supported performance claims.

## Measurements

Using the reconstructed sample project and 53 manually specified comment cases, the original parser matched expected structured-or-abstain outcomes for 28/53 cases, and the patched parser matched 53/53. The original produced 13 misleading structured outputs; the patched parser produced none on these cases. In a separate systematic matrix of 360 ambiguous/corrective comment combinations, 140 produced a structured proposal before the patch, versus zero after. All proposals were Pending in both versions; no NLP-generated request was activated automatically. These are development stress tests selected to investigate known weaknesses, not independent generalization estimates or guarantees.

The new test module: 87 passes, 22 skips (real solver unavailable in audit environment), one strict expected failure. The broader regression run before adding the expected-failure case: 270 passed, 28 skipped, 22 failed because OR-Tools is missing. The original ingestion source was not available directly from the user's local repository; a reconstructed ingestion implementation from earlier artifacts was used. Streamlit rendering and actual semantic model inference were not exercised here. Run locally with the real repository and dependencies:

```bash
python -m pytest tests/test_release_stress.py -v
python -m pytest -v
```

## Known release blocker

A school already present in the frozen workbook with Pending status cannot be changed to Confirmed after the initial lock. This conflicts with the Forms import default. Reproduced through `registration_update`; the explicit expected-failure test keeps it visible. Need a separately audited status-transition history that preserves original registration data and existing locks, rather than permitting arbitrary row edits. Until fixed, do not place unconfirmed late school rows in a locked project's frozen baseline. Keep them in a separate registration collection sheet and import them as new Confirmed rows only after acceptance. Existing frozen Pending rows require a proper migration, not manual snapshot edits.

## Next release gates

- Actual local OR-Tools stress tests: 20 seeded feasible synthetic conferences, impossible odd double and contradictory hard requests. Each valid result is independently checked for exact counts, excluded categories, school caps, paired JCC and committee capacity.
- Additional end-to-end stress: multiple revisions, partial withdrawal, contradictory pins and approvals, cancelled or pending registrations, failed recalculation atomicity, backup transfer, export privacy, corrupt workbook and CSV handling, malformed headers, formula cells, excessively large workbooks, filesystem failures, and duplicate browser sessions. Single-administrator operation remains the supported mode.
- Inspect actual workbooks/ingestion source and full repository; test fresh installation on Windows and Mac; verify backup restoration into an empty workspace. Do not assume that these paths have passed merely because unit tests pass.
- Test the review UX using real-world paraphrases and non-English comments; never silently guess. For previous saved review rows, new parser behavior does not revoke an existing approval. Review existing approved constraints manually; do not alter locked snapshots. Recalculate new drafts to use new proposals. Back up before installing.
