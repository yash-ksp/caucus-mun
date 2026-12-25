# Evaluation protocol

Use the synthetic sample workbook and record the Git revision, Python and OR-Tools versions, OS and hardware. Run both scopes using the same per-method budget and record all runs, including infeasible or timed-out runs. The all scope is a simultaneous experiment, not the chronological release workflow. The baseline is a constraint-programming category-fit baseline, not a manual or random allocator. Only independently valid solutions are scored. Compare validity, category moves, seat-weighted preference score, ranked and top-three seat percentages, elapsed time and proof flags. Worst-school preference, diversity, occupancy and legacy composite quality are descriptive metrics. Do not claim global optimality unless the solver proves it. Use additional independently designed synthetic workloads before generalizing results.

```sh
python -m allocator.benchmark data/sample/Conference_Allocator_Input.xlsm --scope initial --seconds 60 --repeats 3 --output outputs/benchmark_initial.csv
python -m allocator.benchmark data/sample/Conference_Allocator_Input.xlsm --scope all --seconds 60 --repeats 3 --output outputs/benchmark_all.csv
python -m allocator.nlp_benchmark --help
```

## Historical results (legacy composite objective)

These runs precede the final preference-only objective and are not current benchmark results.

December 25, 2026; local macOS, Python 3.12.1. One run per method and scope, with `--seconds 60 --repeats 1`. Exact CPU and dependency versions were not recorded in the supplied terminal output.

| Scope | Method | Status | Valid | Quality | Elapsed seconds |
| --- | --- | --- | --- | ---: | ---: |
| Initial | Category-fit baseline | OPTIMAL | True | 55.1944 | 0.794 |
| Initial | Multi-objective | FEASIBLE | True | 78.9840 | 60.009 |
| All | Category-fit baseline | OPTIMAL | True | 57.9112 | 0.834 |
| All | Multi-objective | FEASIBLE | True | 78.8758 | 60.010 |

Relative score increases were 43.10% and 36.20%, respectively. These scores reflect the defined objective, not a measured reduction in administrative workload. The run did not include release locks or special requests. No confidence intervals or real-data evaluation were performed.

The 15-case synthetic NLP development benchmark measured precision 1.0 for both methods, recall 0.75 and 0.9167, and F1 0.8571 and 0.9565 (rules and hybrid, respectively). On the sample workbook both methods structured 11 of 29 proposals. All proposals required human approval. The semantic thresholds were provisional and these results are not independent test-set measurements.
