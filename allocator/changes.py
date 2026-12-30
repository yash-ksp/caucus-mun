"""Controlled change simulation branching from a frozen Phase 6 snapshot.

Only the Changes tab may differ between the base and updated workbook. No actual
release, external communication, or source edits. Output is a separate branch,
not an input to the old lifecycle lock command.
"""
import argparse
from collections import Counter
from dataclasses import replace
from pathlib import Path
import json
import shutil

from .ingestion import load_conference
from .validation import validate
from .models import CATEGORIES, Registration
from .optimizer import jcc_groups
from .quality import solve_quality
from .lifecycle import (check_supported, fingerprint, prior_owners, rounds_through,
                        schools_through, inventory, counts_from_owners,
                        fill_positions, assert_preserved, write_new)
from .reporting import build_report, _table

CHANGE_RULES = {'Additional delegates': 'Allowed', 'Withdrawals before release': 'Reoptimize',
                'Withdrawals after release': 'School selects positions',
                'Release surrendered positions': 'Yes'}


def prepare_changes(base, updated, order, previous, *, active_registrations=None,
                    allow_post_final_withdrawals=False, allow_empty=False):
    """Return effective conference, active schools, surviving locks, audit, batches."""
    check_supported(base)
    for key, value in CHANGE_RULES.items():
        if base.rules.get(key) != value:
            raise ValueError(f'Unsupported change rule: {key}')
    if fingerprint(base.model_copy(update={'changes': []})) != fingerprint(updated.model_copy(update={'changes': []})):
        raise ValueError('Only the Changes tab may differ from the frozen baseline')
    target = rounds_through(base, order)[-1].name
    current = {r.school: r for r in (schools_through(base, order) if active_registrations is None else active_registrations)}
    names = {r.school.casefold(): r.school for r in current.values()}
    effective = {r.school: dict(r.quotas) for r in current.values()}
    positions = {p.id: p for p in inventory(base)}
    # Work on a copy. If a withdrawal turns out to be invalid, we should not have changed the
    # previous set of released positions.
    surviving = dict(previous)
    prior_schools = set(previous.values())
    if not prior_schools.issubset(current):
        raise ValueError('Prior locks reference schools outside this round')
    batches = {name: [] for name in current}
    for name, r in current.items():
        if name not in prior_schools:
            batches[name].append([r.timestamp, dict(r.quotas)])
        elif sum(positions[p].seats for p, owner in previous.items() if owner == name) != r.total:
            raise ValueError(f'Incomplete prior lock for {name}')
    audit = []
    seen = set()
    # Process confirmed changes in date order. A school could add seats and then cancel those
    # additions, so the order matters.
    events = sorted((ch for ch in updated.changes if ch.status == 'Confirmed'), key=lambda ch: ch.timestamp)
    for ch in events:
        event_key = (ch.school.casefold(), ch.timestamp)
        if event_key in seen:
            raise ValueError('Duplicate or ambiguous confirmed changes at the same school/timestamp')
        seen.add(event_key)
        phase = next((p for p in base.phases if p.start <= ch.timestamp.date() <= p.end), None)
        post_final = (allow_post_final_withdrawals and ch.kind != 'Add delegates'
                      and order == max(r.order for r in base.rounds)
                      and ch.timestamp.date() > max(p.end for p in base.phases))
        if not post_final and (phase is None or phase.round_name != target):
            raise ValueError(f'{ch.school}: confirmed change must belong to selected round {target}')
        name = names.get(ch.school.casefold())
        if name not in effective:
            raise ValueError(f'{ch.school}: change for inactive or already withdrawn school')
        if ch.timestamp < current[name].timestamp:
            raise ValueError(f'{name}: change predates registration')
        qty = dict(zip(CATEGORIES, (ch.crisis or 0, ch.ga or 0, ch.spec or 0)))
        q = effective[name]
        released = []
        reconciliation = None
        before = sum(q.values())
        owned = {pid for pid, owner in surviving.items() if owner == name}
        if ch.kind == 'Add delegates':
            if ch.surrendered:
                raise ValueError(f'{name}: addition cannot surrender positions')
            for cat in CATEGORIES:
                q[cat] += qty[cat]
            batches[name].append([ch.timestamp, qty.copy()])
        elif ch.kind == 'Withdraw school':
            if ch.surrendered:
                raise ValueError(f'{name}: full withdrawal releases every position; leave position list blank')
            released = sorted(owned)
            for pid in released:
                del surviving[pid]
            del effective[name]
            batches[name] = []
        elif ch.kind == 'Remove delegates':
            if ch.surrendered:
                # Released positions, not originally requested headcounts, are
                # authoritative when an advisor returns named positions.
                if name not in prior_schools:
                    raise ValueError(f'{name}: no released positions to surrender')
                ids = [x.strip() for x in ch.surrendered.replace(',', ';').split(';') if x.strip()]
                if not ids or len(set(ids)) != len(ids) or not set(ids).issubset(owned):
                    raise ValueError(f'{name}: invalid, repeated or not-owned surrendered position IDs')
                # Count actual seats from the returned positions. The advisor is returning a
                # country/character, not a list of individual students.
                seats = Counter()
                for pid in ids:
                    seats[positions[pid].category] += positions[pid].seats
                if any(seats[cat] != qty[cat] for cat in CATEGORIES):
                    raise ValueError(f'{name}: surrendered seats do not match removal counts; double positions must be surrendered in full')
                retained = owned - set(ids)
                retained_committees = {positions[pid].committee for pid in retained}
                for group, sides in jcc_groups(base).items():
                    used = [c.name in retained_committees for c in sides]
                    if any(used) and not all(used):
                        raise ValueError(f'{name}: surrender remaining positions in JCC {group} and confirm revised counts')
                released = sorted(ids)
                candidate = {cat:q[cat]-qty[cat] for cat in CATEGORIES}
                retained_counts = Counter()
                for pid in retained:
                    retained_counts[positions[pid].category] += positions[pid].seats
                # Preserve old behavior for every previously valid history. Only
                # reconcile immediately if subtracting actual returned positions
                # would create a negative quota. Check exclusions after the
                # entire batch (a later addition may restore eligibility).
                if any(candidate[cat] < 0 for cat in CATEGORIES):
                    candidate = {cat:retained_counts[cat]+sum(counts[cat] for _,counts in batches[name]) for cat in CATEGORIES}
                    if sum(candidate.values()) != before-sum(qty.values()):
                        raise ValueError(f'{name}: cannot reconcile returned positions with pending requests')
                    reconciliation = {'previous_requested':dict(q),'returned':dict(qty),'remaining_requested':dict(candidate)}
                q.update(candidate)
                for pid in ids:
                    del surviving[pid]
            else:
                # Even for a previously released school, unallocated additions
                # in this revision may be cancelled without surrendering a lock.
                available = {cat:sum(counts[cat] for _,counts in batches[name]) for cat in CATEGORIES}
                if any(qty[cat] > available[cat] or qty[cat] > q[cat] for cat in CATEGORIES):
                    if name in prior_schools:
                        raise ValueError(f'{name}: specify school-selected position IDs for released seats, or reduce only unallocated additions')
                    raise ValueError(f'{name}: removal exceeds unallocated requests; review category counts')
                # Remove the newest unallocated requests first. There is no need to take back a
                # released position just because an advisor cancelled a new request.
                for cat in CATEGORIES:
                    left = qty[cat]
                    for _, counts in reversed(batches[name]):
                        take = min(left, counts[cat])
                        counts[cat] -= take
                        left -= take
                    q[cat] -= qty[cat]
            if sum(q.values()) == 0:
                raise ValueError(f'{name}: use Withdraw school for complete cancellation')
        else:
            raise ValueError('Unsupported change type')
        after = sum(effective[name].values()) if name in effective else 0
        audit.append({'school': name, 'timestamp': ch.timestamp.isoformat(), 'type': ch.kind,
                      'before': before, 'after': after, 'released': released, 'comments': ch.comments,
                      **({'quota_reconciliation': reconciliation} if reconciliation is not None else {})})
    schools = []
    for name, q in effective.items():
        r = current[name]
        retained_counts = Counter()
        for pid, owner in surviving.items():
            if owner == name:
                retained_counts[positions[pid].category] += positions[pid].seats
        if any(retained_counts[cat] and not q[cat] for cat in CATEGORIES):
            # Old code rejected this at the end of the batch. A legitimate
            # surrender can leave a retained position in a category that had
            # fewer originally requested seats. Reconcile only when necessary.
            candidate = {cat:retained_counts[cat]+sum(counts[cat] for _,counts in batches[name]) for cat in CATEGORIES}
            if sum(candidate.values()) != sum(q.values()):
                raise ValueError(f'{name}: cannot reconcile retained positions and category totals')
            last = next((a for a in reversed(audit) if a['school']==name and a['type']=='Remove delegates'), None)
            if last is None:
                raise ValueError(f'{name}: retained positions are in an excluded category')
            # The original requested values are preserved in the immutable
            # registration; the adjustment is visible in this audit record.
            returned = Counter()
            for pid in last['released']:
                returned[positions[pid].category] += positions[pid].seats
            last['quota_reconciliation'] = {'previous_requested':dict(q), 'returned':dict(returned), 'remaining_requested':dict(candidate), 'basis':'End-of-batch quantities before reconciliation'}
            q.update(candidate)
        # Revalidate rather than relying on Pydantic model_copy for constraints.
        fields = r.model_dump(by_alias=True)
        fields.update({'Total delegates': sum(q.values()), 'Crisis requested': q['Crisis'],
                       'GA requested': q['GA'], 'Spec/JCC requested': q['Spec/JCC']})
        r = Registration.model_validate(fields)
        for pid, owner in surviving.items():
            if owner == name and not q[positions[pid].category]:
                raise ValueError(f'{name}: removal would exclude a category with retained locks; review category counts')
        schools.append(r)
    if not schools and not allow_empty:
        raise ValueError('No active schools remain; no allocation to generate')
    priority = [(name, stamp, sum(q.values())) for name in effective
                for stamp, q in batches[name] if sum(q.values())]
    for r in schools:
        locked = sum(positions[p].seats for p, owner in surviving.items() if owner == r.school)
        if locked + sum(n for name, _, n in priority if name == r.school) != r.total:
            raise ValueError(f'{r.school}: remaining locked seats and new requests do not match total')
    conf = base.model_copy(update={'registrations': schools, 'changes': []})
    return conf, schools, surviving, audit, priority


def run_changes(base, updated, state_dir, order, output_dir, time_limit=60):
    output_dir = Path(output_dir)
    if output_dir.exists():
        raise FileExistsError('Choose a new output directory; existing results are never overwritten')
    previous = prior_owners(base, state_dir, order)
    conf, schools, surviving, audit, batches = prepare_changes(base, updated, order, previous)
    result = solve_quality(conf, time_limit=time_limit, schools=schools,
                           locked_counts=counts_from_owners(conf, surviving), priority_batches=batches)
    if not result.allocations:
        return result, None
    owners = fill_positions(conf, schools, result.allocations, surviving)
    assert_preserved(surviving, owners)
    rows = [replace(p, school=owners.get(p.id)) for p in inventory(conf)]
    wb = build_report(conf, schools, result, f'Simulation — changed round {order}', rows=rows, locked_ids=surviving)
    for row in wb['Draft Overview'].iter_rows(min_row=2):
        if row[0].value == 'Limitations':
            row[1].value = 'SIMULATION ONLY: approved spreadsheet changes applied; comments and manual reservations NOT applied. Not releasable.'
        if row[0].value == 'Registration priority stages proven':
            row[0].value = 'Registration batch priority stages proven'
    _table(wb, 'Changes Applied', ['School', 'Timestamp', 'Change', 'Before', 'After', 'Released position IDs', 'Original comment'],
           [[a['school'], a['timestamp'], a['type'], a['before'], a['after'], '; '.join(a['released']), a['comments']] for a in audit],
           [28, 25, 23, 12, 12, 55, 75])
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(exist_ok=False)
    try:
        wb.save(output_dir/'allocation.xlsx')
        write_new(output_dir/'state.json', {'mode': 'CHANGE_SIMULATION', 'round': order,
                  'base': fingerprint(base), 'updated': fingerprint(updated), 'prior_owners': previous,
                  'surviving_locks': surviving, 'owners': owners, 'changes_applied': audit,
                  'effective_registrations': [r.model_dump(mode='json') for r in schools],
                  'priority_batches': [[name, stamp.isoformat(), n] for name, stamp, n in batches],
                  'solver': {'status': result.status, 'moved': result.moved, 'category_proven': result.category_proven,
                             'quality_proven': result.quality_proven, 'ties_completed': result.ties_completed,
                             'total_ties': result.total_ties}})
    except Exception:
        shutil.rmtree(output_dir)
        raise
    return result, output_dir


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('workbook', type=Path, help='Original frozen input')
    p.add_argument('--updates', type=Path, required=True, help='Copy with edited Changes tab only')
    p.add_argument('--state-dir', type=Path, required=True)
    p.add_argument('--round', type=int, required=True)
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--time-limit', type=float, default=60)
    a = p.parse_args()
    try:
        base, errors, _ = validate(load_conference(a.workbook))
        if errors:
            raise ValueError('; '.join(errors))
        updated, errors, _ = validate(load_conference(a.updates))
        if errors:
            raise ValueError('; '.join(errors))
        result, path = run_changes(base, updated, a.state_dir, a.round, a.output_dir, a.time_limit)
        print('SIMULATION ONLY — comments not interpreted; no real release.')
        print('Solver status:', result.status)
        if path is None:
            print('No output saved; previous locks unchanged.')
            from .diagnostics import print_diagnostics
            print_diagnostics(result.diagnostics)
            return 2 if result.status == 'INFEASIBLE' else 3
        print('Category reallocations:', result.moved, '| Minimum proven:', result.category_proven)
        print('Quality optimum proven:', result.quality_proven)
        print(f'Registration batch priority stages proven: {result.ties_completed}/{result.total_ties}')
        print('Independent allocation, inventory and surviving lock checks: PASS')
        print('Report and state:', path)
        return 0
    except (OSError, ValueError, KeyError, StopIteration, RuntimeError, TypeError) as exc:
        print('ERROR:', exc)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
