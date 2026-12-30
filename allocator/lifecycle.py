"""Persistent multi-round simulation using a frozen conference workbook.

This is NOT a production release mechanism. Comments, amendments and withdrawals
are not applied. Explicit draft reservations are optional. Simulated locks are append-only JSON
snapshots, not a database or a substitute for administrator-approved release.
"""
import argparse
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
import os
import tempfile
from pathlib import Path
from datetime import datetime, timezone

from .ingestion import load_conference
from .optimizer import check_solution, category_moves
from .quality import QualityResult, priority_order, solve_quality, OBJECTIVE_VERSION, LEGACY_OBJECTIVE
from .reporting import assign_positions, check_positions, export_report
from .validation import validate
from .position_randomization import DEFAULT_POSITION_SEED, shuffled_position_ids
from .reservations import read_reservations, reservation_owners
from .special_requests import read_requests
from .request_state import review_rows, active_requests, saved_fields, verify_requests

VERSION = 1


# Compare the conference inputs rather than just the name of the file. The name alone tells us
# very little about whether someone has edited the data.
def fingerprint(conf):
    """Freeze parsed inputs (including order), not Excel styling or cached formulas."""
    payload = json.dumps(conf.model_dump(mode='json'), sort_keys=True, ensure_ascii=False)
    return sha256(payload.encode('utf-8')).hexdigest()


def check_supported(conf):
    if any(c.status == 'Confirmed' for c in conf.changes):
        raise ValueError('Confirmed changes are not supported in this frozen simulation')
    if any(r.lock_on_release != 'Yes' for r in conf.rounds):
        raise ValueError('All rounds must lock on release for this simulation')
    if conf.rules.get('Late capacity reservation') != 'None':
        raise ValueError('Capacity reservation is not supported')


def rounds_through(conf, order):
    rounds = sorted(conf.rounds, key=lambda r: r.order)
    if order not in {r.order for r in rounds}:
        raise ValueError(f'Unknown round order: {order}')
    return [r for r in rounds if r.order <= order]


def schools_through(conf, order):
    names = {r.name for r in rounds_through(conf, order)}
    return [r for r in conf.registrations if r.status == 'Confirmed' and any(
        p.round_name in names and p.start <= r.timestamp.date() <= p.end
        for p in conf.phases)]


def inventory(conf):
    # Existing stable-in-frozen-input IDs, with no owners.
    return assign_positions(conf, [], {})


# The optimizer uses counts. The advisor receives exact positions, so we need to be able to
# convert the saved list back into counts.
def counts_from_owners(conf, owners):
    valid = {p.id: p for p in inventory(conf)}
    if not isinstance(owners, dict):
        raise ValueError('Position owners must be a dictionary')
    counts = Counter()
    for pid, school in owners.items():
        if pid not in valid or not isinstance(school, str) or not school:
            raise ValueError(f'Invalid position owner: {pid}')
        counts[school, valid[pid].committee] += 1
    return dict(counts)


def assert_preserved(previous, current):
    for pid, school in previous.items():
        if current.get(pid) != school:
            raise ValueError(f'Simulated lock violated: {pid} ({school})')


# This is where counts become named positions. Previously released characters are retained; the
# remaining ones are assigned from the available inventory.
def fill_positions(conf, schools, allocation, previous, *, seed=DEFAULT_POSITION_SEED):
    """Reserve exact prior positions before assigning any remaining ones."""
    errors = check_solution(conf, schools, allocation)
    if errors:
        raise ValueError('Invalid allocation: ' + '; '.join(errors))
    locked_counts = counts_from_owners(conf, previous)
    remaining = dict(allocation)
    for key, n in locked_counts.items():
        if remaining.get(key, 0) < n:
            raise ValueError(f'Allocation cannot preserve locked counts: {key}')
        remaining[key] -= n
    owners = dict(previous)
    rows = inventory(conf)
    for committee in conf.committees:
        free = iter(shuffled_position_ids(
            (p.id for p in rows if p.committee == committee.name and p.id not in owners),
            committee.name, seed=seed))
        for school in priority_order(conf, schools):
            for _ in range(remaining.get((school.school, committee.name), 0)):
                pid = next(free, None)
                if pid is None:
                    raise ValueError('No position remains despite valid counts')
                owners[pid] = school.school
    assert_preserved(previous, owners)
    filled = [replace(p, school=owners.get(p.id)) for p in rows]
    errors = check_positions(conf, schools, allocation, filled)
    if errors:
        raise ValueError('Invalid position allocation: ' + '; '.join(errors))
    return owners


def snapshot_path(state_dir, order, kind):
    return Path(state_dir) / f'round_{order:03d}_{kind}.json'


# Saving a new draft and overwriting a released allocation are very different operations. Never
# do the latter.
def write_new(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Never overwrite a saved draft or lock. Serialize before creating file.
    payload = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + '\n'
    # Flush a temporary file before publishing its name. Interrupted writes
    # cannot leave a half-written draft/lock at the official snapshot path.
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.snapshot-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.link(temp, path)  # atomic, non-overwriting publication
    finally:
        os.unlink(temp)


def make_snapshot(conf, order, result, previous, *, reservations=None, requests=None):
    if result.status not in ('FEASIBLE', 'OPTIMAL') or not result.allocations:
        raise ValueError('Cannot save a draft without a valid allocation')
    schools = schools_through(conf, order)
    reserved = reservation_owners(conf, schools, previous, reservations or [])
    owners = fill_positions(conf, schools, result.allocations, dict(previous, **reserved))
    moved = category_moves(conf, schools, result.allocations)
    if result.moved != moved:
        raise ValueError('Category movement disagrees with allocation')
    return {'version': VERSION, 'mode': 'SIMULATION', 'kind': 'draft',
            'conference': fingerprint(conf), 'round': order,
            'created_at': datetime.now(timezone.utc).isoformat(),
            'owners': owners, **({'reservations': reservations} if reservations else {}), **saved_fields(requests or [], result), 'solver': {'status': result.status, 'moved': moved,
            'category_proven': result.category_proven, 'quality_proven': result.quality_proven,
            'objective_version': result.objective_version,
            'ties_completed': result.ties_completed, 'total_ties': result.total_ties}}


# Do not assume a JSON file is correct just because our own program created it. Check it again
# when opening it.
def check_snapshot(conf, data, order, kind, previous):
    if not isinstance(data, dict) or data.get('version') != VERSION or data.get('mode') != 'SIMULATION':
        raise ValueError('Unsupported simulation snapshot')
    if data.get('conference') != fingerprint(conf):
        raise ValueError('Workbook inputs changed since snapshot; use a new simulation directory')
    if data.get('round') != order or data.get('kind') != kind:
        raise ValueError('Snapshot round or kind mismatch')
    owners = data.get('owners')
    counts = counts_from_owners(conf, owners)
    assert_preserved(previous, owners)
    schools = schools_through(conf, order)
    reserved = reservation_owners(conf, schools, previous, data.get('reservations', []))
    assert_preserved(reserved, owners)
    errors = check_solution(conf, schools, counts)
    if errors:
        raise ValueError('Invalid saved allocation: ' + '; '.join(errors))
    rows = [replace(p, school=owners.get(p.id)) for p in inventory(conf)]
    errors = check_positions(conf, schools, counts, rows)
    if errors:
        raise ValueError('Invalid saved inventory: ' + '; '.join(errors))
    meta = data.get('solver', {})
    if not isinstance(meta, dict):
        raise ValueError('Invalid saved solver metadata')
    if (meta.get('status') not in ('FEASIBLE', 'OPTIMAL') or
            meta.get('moved') != category_moves(conf, schools, counts)):
        raise ValueError('Saved solver metadata disagrees with allocation')
    for key in ('category_proven', 'quality_proven'):
        if type(meta.get(key)) is not bool:
            raise ValueError('Invalid proof status')
    if (type(meta.get('ties_completed')) is not int or type(meta.get('total_ties')) is not int
            or not 0 <= meta['ties_completed'] <= meta['total_ties'] == len(schools)):
        raise ValueError('Invalid saved tie-break metadata')
    result = QualityResult(meta['status'], counts, meta['moved'], meta['category_proven'],
                           meta['quality_proven'], meta['ties_completed'], meta['total_ties'])
    result.objective_version = meta.get('objective_version', LEGACY_OBJECTIVE)
    if result.objective_version not in (OBJECTIVE_VERSION, LEGACY_OBJECTIVE):
        raise ValueError('Unknown saved optimization objective')
    verify_requests(conf, conf, schools, data, result)
    return schools, rows, result


def read_snapshot(conf, state_dir, order, kind, previous):
    path = snapshot_path(state_dir, order, kind)
    if not path.is_file():
        raise ValueError(f'Missing {kind} for round {order}: {path}')
    data = json.loads(path.read_text(encoding='utf-8'))
    check_snapshot(conf, data, order, kind, previous)
    return data


def prior_owners(conf, state_dir, order):
    previous = {}
    previous_requests = []
    for r in rounds_through(conf, order)[:-1]:
        data = read_snapshot(conf, state_dir, r.order, 'locked', previous)
        # Lock must match the saved draft; no silent changes at lock time.
        draft = read_snapshot(conf, state_dir, r.order, 'draft', previous)
        if draft['owners'] != data['owners'] or draft['solver'] != data['solver'] or draft.get('reservations', []) != data.get('reservations', []) or draft.get('requests', []) != data.get('requests', []) or draft.get('request_proof') != data.get('request_proof'):
            raise ValueError(f'Round {r.order}: lock differs from original draft')
        previous_requests = review_rows(conf, previous_requests, data.get('requests', []))
        previous = data['owners']
    return previous


def save_draft(conf, state_dir, order, time_limit=60.0, *, reservations=None, requests=None):
    check_supported(conf)
    path = snapshot_path(state_dir, order, 'draft')
    if path.exists() or snapshot_path(state_dir, order, 'locked').exists():
        raise FileExistsError('Round already saved; choose a new simulation directory to rerun')
    previous = prior_owners(conf, state_dir, order)
    schools = schools_through(conf, order)
    prior_rounds = rounds_through(conf, order)[:-1]
    previous_rows = (json.loads(snapshot_path(state_dir, prior_rounds[-1].order, 'locked').read_text())
                     .get('requests', []) if prior_rounds else [])
    requests = review_rows(conf, previous_rows, requests)
    active = active_requests(conf, schools, requests)
    reserved = reservation_owners(conf, schools, previous, reservations or [])
    extra = {'reserved_counts': counts_from_owners(conf, reserved)} if reserved else {}
    if active: extra['special_requests'] = active
    result = solve_quality(conf, time_limit=time_limit, schools=schools,
                           locked_counts=counts_from_owners(conf, previous), **extra)
    if not result.allocations:
        return result, None
    data = make_snapshot(conf, order, result, previous, reservations=reservations, requests=requests)
    check_snapshot(conf, data, order, 'draft', previous)
    write_new(path, data)
    return result, path


def check_request_history(conf, state_dir, order, draft):
    earlier = rounds_through(conf, order)[:-1]
    prior = (json.loads(snapshot_path(state_dir, earlier[-1].order, 'locked').read_text()).get('requests', [])
             if earlier else [])
    review_rows(conf, prior, draft.get('requests', []))


def lock_draft(conf, state_dir, order):
    check_supported(conf)
    previous = prior_owners(conf, state_dir, order)
    draft = read_snapshot(conf, state_dir, order, 'draft', previous)
    check_request_history(conf, state_dir, order, draft)
    if draft['solver']['moved'] and not draft['solver']['category_proven']:
        raise ValueError('Category quantities differ and the minimum has not been proven. Recalculate with a longer budget before locking.')
    lock = dict(draft, kind='locked', locked_at=datetime.now(timezone.utc).isoformat())
    path = snapshot_path(state_dir, order, 'locked')
    write_new(path, lock)
    return path


def report_draft(conf, state_dir, order, output):
    check_supported(conf)
    previous = prior_owners(conf, state_dir, order)
    draft = read_snapshot(conf, state_dir, order, 'draft', previous)
    check_request_history(conf, state_dir, order, draft)
    schools, rows, result = check_snapshot(conf, draft, order, 'draft', previous)
    lock_path = snapshot_path(state_dir, order, 'locked')
    if lock_path.exists():
        lock = read_snapshot(conf, state_dir, order, 'locked', previous)
        if lock['owners'] != draft['owners'] or lock['solver'] != draft['solver'] or lock.get('reservations', []) != draft.get('reservations', []) or lock.get('requests', []) != draft.get('requests', []) or lock.get('request_proof') != draft.get('request_proof'):
            raise ValueError('Lock differs from original draft')
        previous = lock['owners']
    name = rounds_through(conf, order)[-1].name
    return export_report(conf, schools, result, f'Simulation — round {order}: {name}', output,
                         rows=rows, locked_ids=previous, reservations=draft.get('reservations', []), requests=draft.get('requests', []))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workbook', type=Path)
    parser.add_argument('action', choices=('draft', 'lock', 'report'))
    parser.add_argument('--state-dir', type=Path, required=True)
    parser.add_argument('--round', type=int, required=True, dest='order')
    parser.add_argument('--time-limit', type=float, default=60.0)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--requests', type=Path, help='Full administrator review CSV; omit to inherit prior decisions')
    parser.add_argument('--reservations', type=Path, help='Approved draft reservations CSV')
    parser.add_argument('--confirm-simulation', action='store_true')
    args = parser.parse_args()
    try:
        conf, errors, warnings = validate(load_conference(args.workbook))
        if errors:
            raise ValueError('; '.join(errors))
        check_supported(conf)
        for w in warnings:
            print('WARNING:', w)
        print('SIMULATION ONLY — no real release; comments and changes not applied.')
        if args.requests and args.action != 'draft':
            raise ValueError('--requests is only supported for draft')
        if args.reservations and args.action != 'draft':
            raise ValueError('--reservations is only supported for draft')
        if args.action == 'draft':
            records = read_reservations(args.reservations) if args.reservations else []
            result, path = save_draft(conf, args.state_dir, args.order, args.time_limit, reservations=records, requests=read_requests(args.requests) if args.requests else None)
            print('Solver status:', result.status)
            if path is None:
                print('No snapshot saved. ' + ('Infeasible with current simulated locks.' if result.status == 'INFEASIBLE' else 'No valid solution established; not proof of infeasibility.'))
                from .diagnostics import print_diagnostics
                print_diagnostics(result.diagnostics)
                return 2 if result.status == 'INFEASIBLE' else 3
            print('Cumulative people:', sum(r.total for r in schools_through(conf, args.order)))
            print('Category reallocations:', result.moved, '| Minimum proven:', result.category_proven)
            print('Quality optimum proven:', result.quality_proven)
            print(f'Registration priority stages proven: {result.ties_completed}/{result.total_ties}')
            print('Independent allocation, inventory and prior lock checks: PASS')
            print('Manual reservations applied:', len(records))
            print('Approved special requests in scope:', len(active_requests(conf, schools_through(conf, args.order), json.loads(path.read_text()).get('requests', []))))
            print('Saved draft:', path)
        elif args.action == 'lock':
            if not args.confirm_simulation:
                raise ValueError('Use --confirm-simulation to lock this experimental draft')
            print('Saved simulated lock:', lock_draft(conf, args.state_dir, args.order))
        else:
            if args.output is None:
                raise ValueError('Provide --output for report')
            if args.output.resolve() == args.workbook.resolve():
                raise ValueError('Cannot overwrite input workbook')
            print('Draft report:', report_draft(conf, args.state_dir, args.order, args.output))
        return 0
    except (OSError, ValueError, KeyError, StopIteration, RuntimeError, TypeError) as exc:
        print('ERROR:', exc)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
