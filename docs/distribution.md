# Combined distribution export

Open the original workbook and select a saved allocation. In **Export & lock** (initial round) or **Changes** (subsequent rounds), download **all assignments (.zip)**. For previously approved revisions select the desired number in Locked revision history. There is also a master-workbook-only download.

The ZIP contains School Assignments (one workbook per active assigned school), Committee Rosters (one per committee, including available positions), Administrator/Master Assignments.xlsx and READ ME.txt. School and committee workbooks contain a Summary and a recipient-specific assignment table. Double delegations occupy one row with two people. Filenames are sanitized and collisions disambiguated; the original names appear in the Summary. Withdrawn schools are excluded. No allocation is rerun, and unsaved edits block draft export as before.

**The whole archive is for administrators only.** Do not share it with schools or chairs. Send each recipient just their own file. Drafts are labeled unapproved; locked files are labeled local simulation, consistent with existing project semantics. There is no automated distribution or external access.

No extra dependency is required. Existing saved projects are unchanged. The current implementation supports single-administrator use only. Test with `python -m pytest tests/test_distribution.py -v`.
