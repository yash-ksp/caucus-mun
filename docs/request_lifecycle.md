# Approved special requests in saved simulations

The rule-based extractor remains the default recommendation; semantic extraction is optional. No LLM or Ollama is required. The extractor produces Pending rows, never approvals.

`allocator.lifecycle draft --requests FILE` accepts the existing complete special-request review CSV. The solver applies only Approved rows for active schools, before general quality optimization and after the structural constraints (hard requests) or category quota stage (soft requests). The complete register and independently recomputed soft deviation travel with the saved draft, lock and subsequent revision. A subsequent draft without `--requests` inherits the prior register. A replacement file must retain previously recorded IDs; mark a retired request Rejected rather than dropping its row. Keep the original school identity for each ID. Earlier locked snapshots are not edited. Requests for withdrawn or not-yet-in-scope schools remain in the register and are inactive. Requests do not override released positions. An approved hard request inconsistent with surviving locks may make the new draft infeasible; the existing lock is preserved. A changed review register can trigger a same-round revision, but cannot move released positions.

The `allocator.revisions init` command imports the validated round lock including its requests. `draft --requests FILE` uses the same review semantics. Reports include the Special Requests audit if the register is nonempty; the term Outside selected scope includes withdrawn schools. Existing snapshots with no request fields remain supported. The older standalone `allocator.changes` experiment is not the persistent request-aware workflow; use `allocator.revisions` instead. No authenticated release, concurrent writes or Google integration exists yet. As before, proof flags are stored solver metadata, not independently verified optimality certificates. Local JSON integrity checks do not constitute authentication.

Example (from project root; choose new output directories):

```sh
python -m allocator.lifecycle data/sample/Conference_Allocator_Input.xlsm draft --state-dir outputs/request_rounds --round 1 --requests templates/special_requests_example.csv
python -m allocator.lifecycle data/sample/Conference_Allocator_Input.xlsm lock --state-dir outputs/request_rounds --round 1 --confirm-simulation
python -m allocator.revisions data/sample/Conference_Allocator_Input.xlsm init --from-state-dir outputs/request_rounds --state-dir outputs/request_revisions --round 1
python -m allocator.revisions data/sample/Conference_Allocator_Input.xlsm draft --updates data/sample/revision_test_1.xlsx --state-dir outputs/request_revisions --round 2
python -m allocator.revisions data/sample/Conference_Allocator_Input.xlsm report --state-dir outputs/request_revisions --revision 1 --output outputs/request_revision_report.xlsx
```

Review the report before locking. No production release is performed. A sequential allocation can be infeasible even if a simultaneous allocation is feasible.
