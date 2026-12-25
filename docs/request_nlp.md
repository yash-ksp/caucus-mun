# Offline special-request extraction

Run from the project root:

```sh
python -m allocator.request_nlp data/sample/Conference_Allocator_Input.xlsm \
  --output outputs/nlp_review.csv --audit outputs/nlp_audit.json
python -m allocator.special_requests data/sample/Conference_Allocator_Input.xlsm \
  --requests outputs/nlp_review.csv --validate-only
```

The extractor uses configured committee and JCC names, bounded regular expressions,
number words/digits, quantity units, and a limited set of intent patterns. It uses
confirmed registration comments only. It preserves the complete source comment and
individual clause in the JSON audit. The CSV matches the existing structured-request
schema. Every row is Pending; nothing is applied by running extraction. An
administrator must review the complete source, correct the fields if necessary,
record the approval reason and explicitly select Approved. A structured proposal
is not proof of feasibility. Read the full comment even if multiple sentences
produce separate rows. For unresolved rows, fill in every required field before
approval, or reject them. Do not treat a missing field as zero.

The JSON audit is the preferred raw review representation for later Google Sheets
integration; the CSV is a machine-exchange format. When importing CSV into a
spreadsheet, import untrusted text as literal text, not formulas. Output paths must
be new files so existing review decisions cannot be overwritten.

Current limits: English only, exact configured names (no inferred aliases),
limited quantity grammar, no conditional or multi-target interpretation, no
ranking overrides, no change-form comments, no automatic approval, no revision
integration. An apparently complete row can still misinterpret context or contain
an infeasible request. Human review remains required. Counts in the CLI are review
items, not unique constraints, and unresolved items may contain non-actionable
remarks. A position is a whole single/double delegation; people count delegates.

## Development evaluation

```sh
python -m allocator.nlp_benchmark data/sample/Conference_Allocator_Input.xlsm \
  --cases benchmarks/request_nlp_dev.json
```

Each synthetic case specifies expected tuples (target type, target, relation,
quantity, unit, strength) and whether a review-only item is expected. The evaluator
counts exact tuple matches, false proposals and missed expected proposals using
multiset matching within each comment. Comment exact accuracy additionally requires
correct review flag. An abstention on a supported-intent example is a false
negative, not a successful extraction. The small author-labelled development set
is not independent, not representative of real registration language and not a
held-out test. It includes paraphrases that the current grammar misses. For a
credible future comparison, freeze a separately annotated test set, use the same
scoring for each extractor, document annotation disagreements and keep private
registration comments out of public Git history.
