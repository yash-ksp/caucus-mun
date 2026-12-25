# Delegate Assignment Tool

A local, spreadsheet-driven Model United Nations delegate assignment utility. It assigns schools to committees and positions while respecting capacities, registration quantities, preference rankings, school representation limits, double delegations, paired joint crisis committees, approved special requests and existing locked assignments.

## Getting started

1. Install [Python 3.12](https://www.python.org/downloads/). On Windows, enable the Python launcher during installation.
2. Download and extract the repository into a folder you can keep. Do not move or delete the folder while managing a conference.
3. Run **Setup Conference Allocator.command** (macOS) or **Setup Conference Allocator.bat** (Windows). If macOS removes execution permissions, open Terminal in the folder and run `chmod +x "Setup Conference Allocator.command" "Launch Conference Allocator.command"`. Use the scripts only from a trusted copy of this project.
4. Run the corresponding **Launch Conference Allocator** file. Open the local address printed in the terminal in Chrome if the browser does not open automatically. Leave the terminal running while using the application.

Alternative terminal setup (macOS/Linux):

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-app.txt
python -m streamlit run app.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

Python, internet access for initial package installation, and sufficient local disk space are required. Core assignment operations run locally. No Google Cloud account, LLM, paid API or external server is required.

## Use the application

- Make a copy of `data/sample/Conference_Allocator_Input.xlsm` and replace the synthetic conference name, dates, committees, registrations and changes with your own information. Retain column headers, categories and supported rules. Delete sample rows and ensure any real changes are entered only after the initial allocation. Use Excel or Google Sheets exported as Excel.
- Select **Assignments → New workbook**, upload the original workbook and review validation messages. An existing project can be opened via **Saved conference**.
- In **Requests**, approve only requests you understand and can express as a minimum, maximum or exact quantity. Leave uncertain requests pending. The program proposes interpretations, never approves them automatically.
- Generate a draft, review the results and pin manual changes before recalculating. Save and lock only when ready to distribute. A lock is a local record; no emails are sent.
- For late registrations and amendments, use **Changes** in the existing project, upload the latest workbook and preserve existing registrations and confirmed changes. Add new schools as rows. Use explicit change records for existing schools. Partial withdrawals after locking require surrendered position IDs.
- Download the combined assignment ZIP. Send each school or chair only its individual workbook. Keep the administrator workbook private.
- For Google Forms, select **Import registrations** and import CSV responses. New valid submissions are Confirmed by default in the local interface; uncheck the confirmation option if a registration is not yet accepted. Payment and student identities are not tracked. Use the latest workbook and do not replace the original saved project after locking.
- Select **Projects & backups** to export a complete private project backup. Restore into a different installation that does not already contain that project.

More details: [workflow guide](docs/user_guide.md), [registration import](docs/forms_import.md), [request lifecycle](docs/request_lifecycle.md), [later-round editing](docs/revision_editing.md), [exports](docs/distribution.md).

## Implementation

Python, OR-Tools CP-SAT, Pydantic, openpyxl and Streamlit. The solver first establishes mandatory feasibility and minimizes category reallocations; approved soft-request deviations are minimized before maximizing the seat-weighted committee-ranking score. Diversity and occupancy are reported, not optimized. Registration priority is a tie-breaker. The tool assigns whole positions to schools; advisors choose the students. It does not track payments. A category mismatch cannot be locked unless its minimum is proven; review even proven deviations before release. The engine independently checks assignments, preserves exact released positions and uses seeded randomization for available characters. Rule-based NLP is the default; sentence embeddings are an optional experimental extension, not required by the local app.

## Historical benchmark results (previous composite objective)

The included synthetic conference has 30 schools, 17 committees and 589 seats. The initial round includes 440 delegates; the full simultaneous experiment includes 552 delegates.

| Scope | Category-fit baseline | Multi-objective optimizer | Relative score improvement | Runtime (baseline / optimizer) |
| --- | ---: | ---: | ---: | ---: |
| Initial (440 delegates) | 55.1944 | 78.9840 | 43.10% | 0.794 s / 60.009 s |
| All (552 delegates) | 57.9112 | 78.8758 | 36.20% | 0.834 s / 60.010 s |

These historical results predate the current category-first preference objective and must not be used as current performance claims. The previous score combined mean school preference satisfaction (45%), worst-school preference satisfaction (20%), representation across eligible committees (25%) and within-category occupancy balance (10%). These are single-run measurements from December 25, 2026, on macOS with Python 3.12.1 and a 60-second per-method solver budget. All four allocations passed independent validation. The baseline reached OPTIMAL for its own objective; the multi-objective solver returned FEASIBLE, not a proven global optimum. The baseline is another constraint-programming model, not a human allocator. No special requests or release locks were applied in these comparisons. These results do not establish performance on real conferences.

The optional embedding fallback increased constraint-extraction F1 from 0.857 to 0.957 on 15 synthetic development comments (9 to 11 true positives, zero false positives in either method). It did not recover any additional requests on the sample conference workbook. This is exploratory development evidence, not held-out validation. Rule-based extraction remains the default.

## Development and evaluation

```sh
python -m pip install -r requirements.txt -r requirements-app.txt -r requirements-dev.txt -r requirements-sheets.txt
python -m pip install numpy
python -m pytest -v
python -m allocator.benchmark data/sample/Conference_Allocator_Input.xlsm --scope initial --seconds 60 --repeats 1 --output outputs/benchmark_initial.csv
```

The prior audit returned **368 passing tests and one documented expected failure** on macOS. The final audit changes the objective and adds concurrency tests; rerun the suite before release. The repository includes a GitHub Actions workflow for clean-environment Linux tests; real browser interactions and Windows installation still require separate testing. Semantic unit tests use controlled encoders and do not require downloading the model.

The current benchmark compares category-fit optimization against the category-first preference solver with equal time budgets on synthetic inputs. Results depend on the solver version, hardware and runtime budget. A feasible result is not necessarily a proven optimum. The NLP development benchmark is synthetic and not held-out evidence. See [evaluation notes](docs/evaluation.md).

## Limitations and privacy

This is a single-administrator local tool, not a hosted multi-user service. Local UI operations use an OS-level project lock and stale-draft checks; use one session per project. Direct CLI operations and external file editors are not coordinated. Do not edit saved JSON or the original stored workbook. The solver supports the supplied rule schema, not arbitrary changes to every rule. Complex conditional special requests need manual interpretation. The program does not automatically send assignments, create Google Forms, or sync Google Sheets. Initial packaging has been exercised on macOS; Windows launchers require independent testing. Backups contain private data and are not encrypted. Previously Pending registrations cannot be promoted to Confirmed after locking; accept registrations before the relevant release or use the documented late-registration workflow. Keep `data/private/`, exports, credentials and actual conference files out of version control.

The included example workbook and benchmark cases are synthetic. Do not upload real registrations, assignment outputs or private project backups to the repository.

## License

[MIT](LICENSE). Third-party dependencies retain their respective licenses.
