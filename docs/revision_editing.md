# Editing later allocations

Open the original workbook and select Changes. After locking initial assignments,
load the latest updated workbook and select the desired round. Review special
requests before generating a revision; existing decisions carry forward and new
registration comments appear as pending suggestions. Only active schools appear
in the review editor; the full register is preserved in saved history. Request-only
revisions are supported, but an approved hard constraint that contradicts an
existing release cannot be satisfied by moving the released positions.

After generating a revision, expand **Edit and pin available positions**. Only
positions not covered by surviving release locks appear. Change a school's
assignment or tick Pin, then choose **Recalculate revised assignments**. An
occupied position can be made flexible by unpinning it, not by clearing its school.
All positions, including those not visible in the filtered read-only table, are
validated. A calculation that fails leaves the previous draft unchanged. On
success the old draft is archived and the new verified draft replaces it atomically.
The archived copies are retained on disk for audit, not exposed as a restore menu.

Use the special-request editor again if required, and recalculate before export
or locking whenever there are unapplied decisions or assignment edits. Clicking
one of the review decision buttons applies the form fields; just changing fields
without clicking a decision button does not. Decisions persist with a successful
calculation; unapplied edits are session-local. Locking preserves exact owners.

This remains a local, single-administrator simulation. Do not run two concurrent
sessions on the same project. No cloud or additional dependencies are needed.
Existing locked history and draft formats are unchanged.

Testing: `python -m pytest tests/test_revision_editing.py -v`.
