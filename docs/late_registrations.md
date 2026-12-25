# Adding schools after assignments are locked

Continue to open the original workbook in the sidebar. That file identifies the saved project; do not replace it with an updated workbook there.

1. Make a copy of the latest registration workbook. Keep the original registration rows, conference setup, committees and previously confirmed changes unchanged.
2. Append a new row to **Registrations** for each newly confirmed school. Fill in the existing columns, including actual registration timestamp, category quantities and committee rankings. The timestamp must fall inside the configured later registration round; the total must equal the category quantities.
3. Use **Changes** for amendments to existing schools, not edits to their original registration rows. Do not remove withdrawn schools from the registration history.
4. Open **Changes** in the local app. If a draft revision already exists, archive it or lock it after review before creating another. Upload the updated workbook and choose the appropriate round.
5. Check the new registrations and effective delegate totals in the preview. Generate a revision, inspect it, download the report and lock only if satisfied.
6. Keep using the latest workbook for subsequent changes. The saved revision history also retains new registrations, so if no workbook is uploaded the app can reconstruct all accepted registrations and already-applied changes.

New registrations are append-only after a revision is locked. Duplicate names (case-insensitive), edits to earlier rows, incomplete registrations, out-of-round dates and changes to the conference configuration are rejected. A failed optimization never writes a revision or changes previous locks. All positions still owned by previously assigned schools are preserved unless explicitly surrendered through a confirmed withdrawal. New rows are recorded in revision history and exported in the Late Registrations report tab. Older revision files without added registrations remain compatible.

Sample: `data/sample/late_registration_test.xlsx` contains the original 30 registrations, the two confirmed sample changes (School 01 adds three delegates; School 19 withdraws 34) and a new school, Sample School 31, with two GA delegates registered February 3, 2027. For the earlier 521-delegate revision, this means 523 delegates and 30 active schools, if feasible. If your own test history differs, use your own latest workbook instead.

Scope: confirmed new schools in a configured later round only. A previously listed pending school cannot be converted to confirmed through this append-only path. New schools' free-text requests are not automatically applied; the revision UI for reviewing new requests and pinning positions is a separate milestone. This remains a local single-administrator simulation; no external messages are sent.
