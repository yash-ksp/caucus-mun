# CAUCUS

**Committee Allocation Using Constraints and User Specifications**

An open-source position allocation tool for Model United Nations conferences. CAUCUS assigns committee positions to schools rather than individual students. It was designed around the practical problems of conference administration: category requirements, committee preferences, double delegations, joint crisis committees, special requests and changes after assignments have been released.

## For conference organizers

Download the package for your operating system from the repository's **Releases** section once a release is available. Extract it, open `Instructions.pdf`, and follow Step 1 (Setup) and Step 2 (Launch). Python 3.12 and an internet connection are required for initial setup. The application then runs locally in your browser. No VS Code, paid API, Google account or cloud server is needed.

The included Excel template contains fictional example data. Collect registrations and committee preferences using your existing separate forms, then transfer the relevant information into the workbook. Retain original registration timestamps. Blue cells are editable; grey cells are calculated. The application does not import Google Forms directly in the organizer interface.

Review proposed special requests, generate and inspect a draft, pin any manual assignments, and lock the reviewed allocation. Export individual school assignment workbooks and committee rosters. Advisors choose which students fill their school's positions. Later additions and withdrawals use the Changes workflow. Keep private backups of your projects.

## Implementation

CAUCUS uses Python, OR-Tools CP-SAT, Pydantic, openpyxl and Streamlit. Mandatory constraints cover exact delegation headcounts, capacity, whole positions, paired committees, approved hard requests and released assignments. The optimizer minimizes category deviations first, then approved soft-request deviations, then maximizes seat-weighted committee ranking satisfaction. Registration priority is a tie-breaker. Diversity and occupancy are descriptive statistics. Rule-based request interpretation is advisory and requires human approval. An optional experimental embedding fallback is not needed for regular use.

## Synthetic benchmarks

The following are local macOS results supplied by the maintainer for the final audited optimizer, with a 30-second optimization budget per synthetic conference. These are not results from live conferences. All three allocations passed independent validation and had zero category moves.

| Delegates | Schools | Solver time | First choice | Top three | Solver status |
| ---: | ---: | ---: | ---: | ---: | --- |
| 500 | 50 | 4.56 s | 79.60% | 100% | OPTIMAL |
| 1,000 | 100 | 27.04 s | 82.30% | 100% | OPTIMAL |
| 2,000 | 200 | 30.02 s | 84.25% | 100% | FEASIBLE |

The category minimum and preference optimum were proven in all three cases; the overall 2,000-delegate solve returned FEASIBLE because not every objective stage was proven. The latest complete local test run before subsequent presentation and packaging changes returned 376 passed and one documented expected failure. Re-run tests for the release commit. These results depend on the input, hardware and time budget. See [evaluation notes](docs/evaluation.md) and [final audit](docs/final_audit.md).

## Development

From the source repository with Python 3.12:

```sh
python -m venv .venv
# macOS/Linux: source .venv/bin/activate
# Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt -r requirements-app.txt -r requirements-dev.txt -r requirements-sheets.txt
python -m pip install numpy
python -m pytest -q
python -m streamlit run app.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

Run the synthetic scale benchmark:

```sh
python -m allocator.audit_scale data/sample/Conference_Allocator_Input.xlsm --delegates 500 1000 2000 --seconds 30 --output-dir outputs/final_audit_scale
```

The source repository retains legacy optional integration modules for compatibility and testing; these are not part of the recommended organizer workflow.

## Limitations and privacy

CAUCUS is a local, single-administrator application, not a hosted collaboration service. Previously recorded Pending schools cannot be promoted to Confirmed after locking. Some post-release exchanges and changes outside configured dates require separate handling. Complex requests need manual interpretation. Fresh Windows installation and independent organizer usability testing remain unverified. Do not commit real conference records, credentials, backups or assignment exports; backups are not encrypted. The examples are synthetic.

## Development credits and license

Designed by Yash Kashyap, drawing on experience organizing Model United Nations conferences. AI-assisted programming was used in implementation, debugging, documentation and testing.

[MIT License](LICENSE). Third-party dependencies retain their own licenses.
