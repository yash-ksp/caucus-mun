# Google Sheets connection (development preview)

Phase 16 adds an optional, initial-round-only bridge to Google Sheets. The engine
runs on the developer's computer. A hosted backend, Forms intake, manual editing,
revision state, buttons, and release actions are not implemented in this bridge.
It does not bypass or replace the existing offline lifecycle.

## Configure a private synthetic test sheet

1. Upload `data/sample/Conference_Allocator_Input.xlsm` to Google Drive. Open it
   in Sheets and use File > Save as Google Sheets if it remains an Excel file.
   Work on a separate Google-format copy, not a live conference. Keep it private.
2. Keep the exact four input tab names and header names. Set File > Settings >
   Time zone to match Conference Setup (America/New_York in the sample).
3. Create a Google Cloud project you are permitted to use, enable Google Sheets
   API, and create a service account. No project-level broad IAM role or
   domain-wide delegation is needed for direct access to a shared file.
4. If key creation is allowed, create a JSON service account key. Keep it OUTSIDE
   this repository, e.g. `~/.config/conference-allocator/service_account.json`.
   Never commit the key, upload it in chat, or share it. If your organization
   prohibits keys, do not bypass that policy; use a permitted authentication
   mechanism instead. A hosted production deployment should use keyless
   credentials where possible. Delete the test key when no longer needed.
5. Share the private Google spreadsheet with the service account email as Editor
   (Viewer is enough to validate only). No public-link sharing is required.
   The bridge requests the Sheets scope, not a Drive scope. That scope covers
   all spreadsheets accessible to this service account; share only the test file.
6. `python -m pip install -r requirements-sheets.txt`

Useful official documentation:
- https://developers.google.com/workspace/guides/create-credentials
- https://docs.cloud.google.com/iam/docs/keys-create-delete
- https://docs.gspread.org/en/master/oauth2.html

## Commands

In the project root, use the private Google Sheets URL or ID. In zsh/bash:

```bash
SHEET_URL='https://docs.google.com/spreadsheets/d/YOUR_ID/edit'
python -m allocator.sheets "$SHEET_URL" validate
python -m allocator.sheets "$SHEET_URL" review
python -m allocator.sheets "$SHEET_URL" draft
```

Add `--credentials /path/to/private/service_account.json` if not using the
standard path. The default review tab is `Request Review`. After `review`, use
its Status dropdown to mark a proposal Approved or Rejected, or keep it Pending.
Verify all fields, especially the quantity and people/positions unit. Ambiguous
proposals must be completed before approval. Do not edit request IDs or school
identities. Only approved requests count; approval is not a promise of feasibility.

The initial draft creates `Draft 01 - Overview`, `Draft 01 - Assignments`,
`Draft 01 - Schools`, and `Draft 01 - Requests`. These are review-only outputs.
The assignment tab shows all position inventory and can be filtered by school
or committee. A draft is never released and never becomes a saved lock. Editing
output cells does not alter the backend's assignment decisions. Use
`--prefix 'Draft 02'` for another attempt. The program never clears or replaces
existing tabs. To make a fresh review after a changed registration comment, use
`review --review-sheet 'Request Review 02'` and then `draft --review-sheet
'Request Review 02' --prefix 'Draft 02'`; deliberately re-review old decisions.

## Scope and safeguards

- Read four input ranges in one batch, normalize dates using Sheets serial
  numbers, reject unexpected headers and invalid data, and run existing validation.
- No confirmed Changes are allowed in this initial-only preview. Raw comments
  do not affect optimization. Pending and rejected review rows remain inactive.
- Re-read validated inputs and approvals before publication to catch changes
  during optimization. This is a best-effort guard, not a transaction across
  reads and writes: use one administrator during the preview. Write all newly
  created output sheets, literal cell values, and formatting in a single atomic
  Sheets batch. Existing input tabs and existing review tabs are not modified.
- No automatic approval, release, notification, Forms collection, shared-state
  persistence or automatic optimization is provided by this version.
- The source workbook is synthetic; do not test with personally identifiable
  or confidential school data yet. Do not place credentials in the repository.

## Testing

`python -m pytest tests/test_sheets.py -v` runs offline tests with a simulated
Google Sheets client and an optional real CP-SAT integration test. No test
contacts Google or needs credentials. Real Google API access must be verified
with the CLI and your own private sheet. Full suite: `python -m pytest -v`.
