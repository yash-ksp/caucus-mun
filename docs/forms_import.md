# Import registrations from Google Forms (offline)

No Google Cloud project, credentials, or paid service is required. Set up your conference spreadsheet first. Use a Google Form to collect **one response per school**, not per delegate. Google adds the Timestamp column automatically. Use these exact question titles (short answer unless noted):

| Question title | Required | Instructions |
|---|---|---|
| School name | Yes | Consistent unique school name |
| Total delegates | Yes | Whole number, greater than zero |
| Crisis requested | Yes | Whole number, zero allowed |
| GA requested | Yes | Whole number, zero allowed |
| Spec/JCC requested | Yes | Whole number, zero allowed |
| Crisis rankings (best first) | No | Comma-separated exact committee names, best first |
| GA rankings (best first) | No | Comma-separated exact committee names, best first |
| Spec/JCC rankings (best first) | No | Comma-separated committee names; use JCC group names, not side names |
| Comments / concerns | No | Paragraph response |

Set each count question's response validation to a nonnegative number (total greater than zero). The importer additionally enforces integers and that category counts sum to the total. Include the available committee names in each question's description. Schools can leave rankings incomplete. A category requested at zero remains excluded.

In the Form's Responses section, link to a Google Sheet. Ensure the response spreadsheet timezone is the conference timezone and note the date format. Download the response tab as CSV (File > Download > CSV). Alternatively use the provided CSV template in a spreadsheet. Do not put school identities or responses in a public repository.

In the local app, select **Import registrations** in the sidebar. Upload the latest conference workbook and response CSV. Select month/day/year or day/month/year; ISO local timestamps also work. New valid responses are marked Confirmed by default in the application. Uncheck the option only if a registration has not yet been accepted or needs clarification. Payments and individual student identities are outside the assignment tool. Click Prepare updated workbook, review the results, and download the new .xlsx. No input workbook is overwritten. Macros are not retained. Existing rows, including statuses and notes, are preserved; identical submissions already present are skipped. A changed or duplicate response is rejected instead of silently choosing which submission is correct. Changes to known schools should use the Changes tab. The import validates the complete workbook, including exact ranking names and registration dates. Workbook input cells must be literal values; formulas in calculated/check columns are ignored. Missing optional response headers produce warnings. A previously Pending registration is not silently promoted by importing the same response again.

Before initial allocation, open the new workbook in Assignments. After initial locking, keep the original project and upload the latest updated workbook in Changes. New rows in later revisions must be Confirmed and within the selected later registration round. If imported as Pending, confirm those new rows in Excel before uploading them to Changes. Never modify a frozen original or previously recorded registration. Keep prior confirmed changes in the latest workbook. The importer does not automatically create changes, synchronize Google Forms, or generate the online form itself.

Test: use `data/sample/forms_responses_test.csv` with the sample conference workbook. It adds Sample School 32 (2 GA delegates). With the untouched sample, 31 confirmed schools and 554 delegates result if Confirmed is selected. If you have already added School 31 and confirmed amendments, use your latest workbook instead; totals differ accordingly.
