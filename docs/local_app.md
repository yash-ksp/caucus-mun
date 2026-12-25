# Local administrator interface — first milestone

No Google Cloud, API key, Ollama, account or spreadsheet publishing needed. The app runs only on the local computer. Install Python 3.12 and the core and application requirements once. Optional NLP and Google Sheets API dependencies are not required.

## Start

From the project root, with your virtual environment active:

```sh
python -m pip install -r requirements-app.txt
python -m streamlit run app.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

Alternatively, use the included setup and launch files for macOS (.command) or Windows (.bat). On macOS, use `chmod +x "Setup Conference Allocator.command" "Launch Conference Allocator.command"` if permissions are lost when extracting. The scripts require the project's existing `requirements.txt`. Windows setup expects Python 3.12 and the `py` launcher. Close the terminal that runs the app to stop it. Keep the server bound to localhost; this prototype is not a network service or a multi-user app.

## Initial allocation

1. Upload the provided sample Excel workbook. To use Google Sheets, download the workbook as Microsoft Excel first. Input is validated; source bytes are never edited.
2. Review proposed requests. Pending and rejected requests never affect optimization. Confirm unclear comments with the school. Only supported, explicitly approved quantity constraints are enforced.
3. Generate initial assignments. The solver may return a feasible draft without proving global optimality. No valid solution means no new draft is saved.
4. Inspect the assignments. Change a school to pin the new assignment, or tick Pin on an unchanged assignment. Clear a pin (without changing the owner) to make it flexible. Reoptimization creates a new draft and keeps the old one. An empty-position reservation is not supported. Do not clear an assigned school to try to force a vacancy.
5. Download the Excel workbook or select an earlier saved draft. Reoptimize unapplied changes before exporting or locking.
6. Confirm and lock only when happy with the saved draft. The approved draft's exact positions are preserved; the app refuses further initial allocation generation. This is a simulation lock, not an automatic release or email.

The workspace is saved under `data/private/local_projects/<workbook SHA-256>/`. Reupload the identical original file to reopen it. Back up this whole folder. Do not put it into Git. Edited workbook bytes create a different project in this milestone; they must not be used to modify a locked conference. Review edits are saved with successful drafts, not automatically before a solve.

## Scope and limitations

This first UI supports the initial round only; the command-line engine already supports sequential rounds and registration revisions but those workflows are not exposed in the UI yet. Confirmed changes in the uploaded workbook are rejected. No live Google Sheets synchronization, automatic form ingestion, exports per individual school or real release are implemented. Do not use this as a production multi-user application. It has no authentication or concurrency handling; run one local app session at a time. The next UI milestone is to connect late registrations and amendments safely to the existing saved state. For now a fixed workbook is required; adding registration rows to a locked project is not supported.

## Tests

`python -m pytest -v` includes tests for local project storage, review gating, pins, versioned drafts, report exports, lock protection, failed solves and real solver integration. Browser behavior should be checked manually until a Streamlit AppTest suite can be run.
