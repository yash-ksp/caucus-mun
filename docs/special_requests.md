# Structured special requests (development sandbox)

Use `python -m allocator.special_requests WORKBOOK --requests CSV --validate-only` to check the approval table. Remove `--validate-only` and supply `--output NEW.xlsx` to generate a standalone draft report. `--scope all` is a simultaneous experiment, not late-round allocation. Only rows explicitly marked `Approved` are eligible; `Pending` and `Rejected` rows are retained for review. The approval table is a trusted local administrator input, not an authenticated approval workflow. Never mark real school requests approved without reviewing them.

- Target type: `Committee` (one committee/side), `JCC group` (sum across both sides), `Category` (sum across category).
- Relation: `Minimum`, `Maximum`, `Exact`. An exclusion is `Maximum` of zero.
- Unit: `People` or `Positions`. A WHO position is two people in the sample conference. A group or category sums the requested unit across constituent committees.
- Strength: `Hard` means mandatory; `Soft` means minimize total deviation from approved quantities after category deviation and before general quality. Each unit of deviation has equal weight regardless of whether the row uses People or Positions. This is an experimental policy, not a calibrated weighting scheme.
- Status: `Approved`, `Pending`, `Rejected`. Pending rows may have missing details; approved rows require an explicit school, target, relation, unit, strength, integer quantity, and approval reason. Request IDs must be unique. Approved constraints for other confirmed schools outside the selected scope are reported but not applied.

Structural limits are never relaxed; hard requests can make a draft infeasible. The diagnostic output for infeasible hard requests lists active hard request IDs, not a minimal conflicting set; structural-only shortfall analysis would be misleading and is not run in that case. If a stage times out, later stages only run when the earlier minimum is proven. All reports are drafts. The provided CSV contains simulated approvals, not decisions made by a real administrator.

This module does not yet persist request approval history, apply requests to lifecycle/revisions/reservations, interpret comments, or implement conditional alternatives or ranking overrides. Existing entry points continue to behave as before. The standalone workflow deliberately has no release functionality.
