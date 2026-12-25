# Final hardening pass

Scope: school ownership of whole positions, not student assignment or payment management.

## Optimization

- Hard constraints (including approved hard exclusions, representation caps, exact total seats, JCC pairs, locks and pins) are never relaxed. Zero requested categories remain excluded.
- Minimize category deviation first; minimize approved soft-request deviation next; maximize seat-weighted rank points (100, 80, 60, 40, 20, 10 thereafter, unranked 5); registration priority remains a tie-breaker. If no soft requests intervene, the first objective combines category deviation and rank points using an integer coefficient greater than the full range of rank points. A timeout is not proof of optimality or infeasibility.
- Diversity, worst-school satisfaction and occupancy balance remain descriptive diagnostics; they no longer compete with preferences. `quality` is now average rank points per assigned seat; `legacy_quality` retains the earlier composite score solely for historical comparisons. Rank percentages are across all assigned seats, including schools that supplied no rankings.
- Existing approved snapshots remain readable and are not reallocated. New snapshots identify the scoring objective; old proof flags refer to the historical objective. Nonzero category deviations cannot be locked unless their minimum is proven. Even proven deviations should be reviewed by the organizer.

## State protection

Local GUI project operations are serialized via nonblocking OS file locks, including approval, draft generation, archive, recalculation, export generation and backup. An interrupted process releases the lock; the lock file is deliberately not removed and is excluded from backups. Stale revision actions in the UI compare the displayed revision or parent with current saved history. Previously valid drafts and locks are preserved. This is not a multi-user service: direct CLI commands, other programs editing project files, concurrent imports into the same project root and downloads already rendered in the browser are not governed by the full GUI guard. Windows locking and browser interactions require local verification.

## Verification and limits

The prior local run passed 368 tests with one expected failure; real OR-Tools solving produced independently valid, zero-category-move allocations for 500, 1,000 and 2,000 delegates under 30-second budgets. Those results used the previous objective. The new solver needs local verification with OR-Tools. No new performance claim is made.

Run `python -m pytest -q`. The known expected failure concerns Pending-to-Confirmed promotion after locking; it is not a payment workflow. Other limits: complex or contradictory requests require human approval, released positions can only be replaced using the supported surrender/change workflow and available reservations, post-final additions remain restricted by configured dates, no automatic student assignment or email, no guarantee of global optimum at timeout. Keep a backup before changes, distribute locked recipient files only, and use a single administrator session.
