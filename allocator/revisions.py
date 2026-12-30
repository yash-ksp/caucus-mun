"""Append-only, administrator-confirmed SIMULATION revisions over a frozen workbook.

Bootstrap from a Phase 6 lock; apply cumulative confirmed change rows exactly once.
Explicit administrator draft reservations are optional. No actual releases,
communication, special-request interpretation or Google writes.
Single administrator/process; not a concurrent or tamper-proof database.
"""
import argparse
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import os
import tempfile

from .changes import prepare_changes
from .ingestion import load_conference
from .validation import validate
from .models import Change, Registration
from .lifecycle import (fingerprint, check_supported, prior_owners, read_snapshot,
                        schools_through, rounds_through, inventory, counts_from_owners,
                        fill_positions, assert_preserved)
from .optimizer import check_solution, category_moves
from .quality import solve_quality, QualityResult, OBJECTIVE_VERSION, LEGACY_OBJECTIVE
from .reporting import build_report, check_positions, _table
from .reservations import read_reservations, reservation_owners, add_reservation_report

from .special_requests import read_requests
from .request_state import review_rows, active_requests, saved_fields, verify_requests, add_state_report

VERSION = 1
MODE = 'REVISION_SIMULATION'


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def stamp():
    return datetime.now(timezone.utc).isoformat()


def path_for(directory, number, kind):
    return Path(directory) / f'revision_{number:03d}_{kind}.json'


def write_once(path, data):
    """Atomically publish a complete file without replacing an existing one."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.revision-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, indent=2, sort_keys=True, ensure_ascii=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.link(tmp, path)
    finally:
        os.unlink(tmp)


def dump_models(items):
    return [item.model_dump(mode='json', by_alias=True) for item in items]


def parse_regs(data):
    return [Registration.model_validate(r) for r in data['registrations']]


def event_key(event):
    return event.school.casefold(), event.timestamp.isoformat()


def solver_meta(result):
    return {k: getattr(result, k) for k in ('status', 'moved', 'category_proven',
                                             'quality_proven', 'ties_completed', 'total_ties', 'objective_version')}


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def check_allocation(base, data, schools, surviving, batch_count):
    owners = data['owners']
    counts = counts_from_owners(base, owners)
    assert_preserved(surviving, owners)
    errors = check_solution(base, schools, counts)
    rows = [replace(p, school=owners.get(p.id)) for p in inventory(base)]
    errors += check_positions(base, schools, counts, rows)
    if errors:
        raise ValueError('Invalid revision allocation: ' + '; '.join(errors))
    meta = data['solver']
    if meta['status'] not in ('OPTIMAL', 'FEASIBLE') or meta['moved'] != category_moves(base, schools, counts):
        raise ValueError('Invalid revision solver metadata')
    if any(type(meta[k]) is not bool for k in ('category_proven', 'quality_proven')):
        raise ValueError('Invalid proof metadata')
    a, b = meta['ties_completed'], meta['total_ties']
    if type(a) is not int or type(b) is not int or not 0 <= a <= b == batch_count:
        raise ValueError('Invalid revision priority metadata')
    if (meta['quality_proven'] and not meta['category_proven'] or a and not meta['quality_proven']
            or meta['status'] == 'OPTIMAL' and not (meta['category_proven'] and meta['quality_proven'] and a == b)):
        raise ValueError('Inconsistent solver proof metadata')
    result = QualityResult(meta['status'], counts, meta['moved'], meta['category_proven'],
                           meta['quality_proven'], a, b)
    result.objective_version = meta.get('objective_version', LEGACY_OBJECTIVE)
    if result.objective_version not in (OBJECTIVE_VERSION, LEGACY_OBJECTIVE):
        raise ValueError('Unknown saved optimization objective')
    return rows, result


def validate_header(base, data, number, kind):
    if (data.get('version') != VERSION or data.get('mode') != MODE or
        data.get('base') != fingerprint(base) or data.get('revision') != number or data.get('kind') != kind):
        raise ValueError('Revision identity or frozen baseline mismatch')
    rounds_through(base, data['round'])


def initial_state(base, legacy_dir, order, directory):
    check_supported(base)
    if Path(directory).exists() and any(Path(directory).iterdir()):
        raise FileExistsError('Revision directory must be new or empty')
    prior = prior_owners(base, legacy_dir, order)
    locked = read_snapshot(base, legacy_dir, order, 'locked', prior)
    draft = read_snapshot(base, legacy_dir, order, 'draft', prior)
    if draft['owners'] != locked['owners'] or draft['solver'] != locked['solver'] or draft.get('reservations', []) != locked.get('reservations', []) or draft.get('requests', []) != locked.get('requests', []) or draft.get('request_proof') != locked.get('request_proof'):
        raise ValueError('Legacy lock differs from its draft')
    schools = schools_through(base, order)
    data = {'version': VERSION, 'mode': MODE, 'base': fingerprint(base), 'revision': 0,
            'kind': 'locked', 'round': order, 'parent': None, 'created_at': stamp(),
            'locked_at': stamp(), 'registrations': dump_models(schools), 'owners': locked['owners'],
            'events': [], 'audit': [], 'surviving': {}, 'solver': locked['solver'],
            **({'reservations': locked['reservations']} if locked.get('reservations') else {}),
            **({k: locked[k] for k in ('requests', 'request_proof')} if locked.get('requests') else {})}
    check_root(base, data)
    path = path_for(directory, 0, 'locked')
    write_once(path, data)
    return path


def check_root(base, data):
    validate_header(base, data, 0, 'locked')
    schools = schools_through(base, data['round'])
    if (data['registrations'] != dump_models(schools) or data['events'] or data['audit']
            or data['parent'] is not None or data['surviving'] or data.get('added_registrations')):
        raise ValueError('Invalid initial revision')
    reserved = reservation_owners(base, schools, {}, data.get('reservations', []))
    assert_preserved(reserved, data['owners'])
    _, result = check_allocation(base, data, schools, {}, len(schools))
    verify_requests(base, base, schools, data, result)


# The uploaded workbook includes old amendments as well as new ones. Only apply changes that
# have not already been recorded, and do not silently accept an edited history.
def new_events(parent, updated):
    old = [Change.model_validate(e) for e in parent['events']]
    confirmed = [e for e in updated.changes if e.status == 'Confirmed']
    by_key = {}
    for e in confirmed:
        key = event_key(e)
        if key in by_key:
            raise ValueError('Duplicate confirmed change school/timestamp')
        by_key[key] = e
    for e in old:
        if by_key.get(event_key(e)) != e:
            raise ValueError('Previously applied change was edited, removed or unconfirmed')
    previous_keys = {event_key(e) for e in old}
    fresh = sorted((e for e in confirmed if event_key(e) not in previous_keys),
                   key=lambda e: (e.timestamp, e.school.casefold()))
    if old and fresh and fresh[0].timestamp < max(e.timestamp for e in old):
        raise ValueError('New confirmed change is backdated before an applied event')
    return old, fresh


def registered_baseline(base, state):
    """Original registrations plus cumulative, immutable late additions."""
    records = state.get('added_registrations', [])
    if not isinstance(records, list):
        raise ValueError('Invalid added registration history')
    additions = [Registration.model_validate(r) for r in records]
    if dump_models(additions) != records:
        raise ValueError('Invalid saved late registration records')
    return base.model_copy(update={'registrations': base.registrations + additions})


# New schools can appear after round one. The existing registrations, however, are the basis of
# the released assignments and cannot simply be replaced.
def registration_update(base, parent, updated, order=None):
    """Only append new confirmed registrations; never edit or erase known schools."""
    known = registered_baseline(base, parent)
    if fingerprint(known.model_copy(update={'changes': [], 'registrations': []})) != fingerprint(updated.model_copy(update={'changes': [], 'registrations': []})):
        raise ValueError('Only the Changes tab and new registration rows may differ from the frozen baseline')
    before = {r.school.casefold(): r for r in known.registrations}
    after = {r.school.casefold(): r for r in updated.registrations}
    if len(after) != len(updated.registrations):
        raise ValueError('Duplicate school in updated registrations')
    for name, r in before.items():
        if after.get(name) != r:
            raise ValueError(f'Only the Changes tab and new registration rows may be edited: {r.school} was changed or removed. Use Changes for existing schools.')
    fresh = [r for r in updated.registrations if r.school.casefold() not in before]
    rounds = {r.name:r.order for r in base.rounds}
    initial = min(rounds.values())
    for r in fresh:
        phase = next((p for p in base.phases if p.start <= r.timestamp.date() <= p.end), None)
        target = rounds.get(phase.round_name) if phase else None
        if r.status != 'Confirmed' or target is None or target <= initial or (order is not None and target != order):
            raise ValueError(f'{r.school}: new registration must be Confirmed and dated within the selected later round')
    records = known.registrations + fresh
    # Replay the same cross-record checks as workbook ingestion, even when loading JSON.
    if fresh:
        raw = {'details': {'Conference name':base.name, 'Registration timezone':base.timezone},
               'rules':[{'Rule':k,'Current choice':v} for k,v in base.rules.items()],
               'registrations':dump_models(records), 'changes':[],
               **{k:dump_models(getattr(base,k)) for k in ('committees','phases','rounds')}}
        _, errors, _ = validate(raw)
        if errors:
            raise ValueError('; '.join(errors))
    expanded = base.model_copy(update={'registrations': records})
    return known, expanded, fresh


def prepare_revision(base, parent, updated, order, *, review_changed=False):
    check_supported(base)
    known, expanded, fresh_regs = registration_update(base, parent, updated, order)
    old_round = parent['round']
    orders = [r.order for r in sorted(base.rounds, key=lambda r:r.order)]
    index = orders.index(old_round)
    allowed = orders[index:index+2]
    if order not in allowed:
        raise ValueError('Revision must stay in the current round or advance one configured round')
    old, fresh = new_events(parent, updated)
    if not fresh and not fresh_regs and order == old_round and not review_changed:
        raise ValueError('No new confirmed changes for this round')
    # Schools already withdrawn must not be reintroduced from the original workbook.
    original_scope = {r.school for r in schools_through(known, old_round)}
    active = parse_regs(parent) + [r for r in schools_through(expanded, order) if r.school not in original_scope]
    only_new = expanded.model_copy(update={'changes': fresh})
    conf, schools, surviving, audit, batches = prepare_changes(
        expanded, only_new, order, parent['owners'], active_registrations=active,
        allow_post_final_withdrawals=True, allow_empty=True)
    return conf, schools, surviving, audit, batches, dump_models(old + fresh)


# Validate the draft against its actual parent, not just against the list of positions by
# itself.
def verify_draft(base, parent, data):
    validate_header(base, data, parent['revision']+1, 'draft')
    if data['parent'] != digest(parent):
        raise ValueError('Revision parent does not match current lock')
    expanded = registered_baseline(base, data)
    updated = expanded.model_copy(update={'changes': [Change.model_validate(e) for e in data['events']]})
    _, canonical, _ = registration_update(base, parent, updated, data['round'])
    if dump_models(canonical.registrations) != dump_models(expanded.registrations):
        raise ValueError('Saved late registration history is not append-only')
    rows_review = review_rows(expanded, parent.get('requests', []), data.get('requests', []))
    conf, schools, surviving, audit, batches, events = prepare_revision(base, parent, updated, data['round'], review_changed=rows_review != parent.get('requests', []))
    if (data['registrations'] != dump_models(schools) or data['surviving'] != surviving
            or data['audit'] != audit or data['events'] != events):
        raise ValueError('Saved revision differs from replayed changes')
    reserved = reservation_owners(conf, schools, surviving, data.get('reservations', []))
    rows, result = check_allocation(conf, data, schools, dict(surviving, **reserved), len(batches))
    verify_requests(expanded, conf, schools, data, result)
    return conf, schools, rows, result


# Read the released history in sequence. A later revision is only meaningful if the earlier ones
# are still there.
def load_chain(base, directory):
    """Replay each committed revision and reject missing or inconsistent links."""
    directory = Path(directory)
    root = read_json(path_for(directory, 0, 'locked'))
    check_root(base, root)
    locked_numbers = sorted(int(m.group(1)) for p in directory.iterdir()
                            if (m := re.fullmatch(r'revision_(\d+)_locked\.json', p.name)))
    if locked_numbers != list(range(len(locked_numbers))):
        raise ValueError('Revision history has gaps or duplicate locks')
    chain = [root]
    for i in locked_numbers[1:]:
        draft = read_json(path_for(directory, i, 'draft'))
        verify_draft(base, chain[-1], draft)
        lock = read_json(path_for(directory, i, 'locked'))
        if not lock.get('locked_at') or lock != dict(draft, kind='locked', locked_at=lock['locked_at']):
            raise ValueError('Locked revision differs from its validated draft')
        chain.append(lock)
    return chain


def create_draft(base, updated, directory, order, time_limit=60, *, reservations=None, requests=None):
    parent = load_chain(base, directory)[-1]
    number = parent['revision']+1
    path = path_for(directory, number, 'draft')
    if path.exists():
        raise FileExistsError('An uncommitted draft exists; lock it or use a separate simulation directory')
    _, expanded, _ = registration_update(base, parent, updated, order)
    requests = review_rows(expanded, parent.get('requests', []), requests)
    conf, schools, surviving, audit, batches, events = prepare_revision(base, parent, updated, order, review_changed=requests != parent.get('requests', []))
    active = active_requests(expanded, schools, requests)
    reserved = reservation_owners(conf, schools, surviving, reservations or [])
    if schools:
        extra = {'reserved_counts': counts_from_owners(conf, reserved)} if reserved else {}
        if active: extra['special_requests'] = active
        result = solve_quality(conf, time_limit=time_limit, schools=schools,
                               locked_counts=counts_from_owners(conf, surviving), priority_batches=batches, **extra)
        if not result.allocations:
            return result, None
        owners = fill_positions(conf, schools, result.allocations, dict(surviving, **reserved))
    else:
        # All schools withdrawn: an empty valid allocation; no quality optimization required.
        result = QualityResult('OPTIMAL', {}, 0, True, True, 0, 0, soft_deviation=0, soft_proven=True)
        owners = {}
    data = {'version': VERSION, 'mode': MODE, 'base': fingerprint(base), 'revision': number,
            'kind': 'draft', 'round': order, 'parent': digest(parent), 'created_at': stamp(),
            'registrations': dump_models(schools), 'owners': owners, 'events': events,
            'audit': audit, 'surviving': surviving, 'solver': solver_meta(result),
            **({'added_registrations': dump_models(expanded.registrations[len(base.registrations):])} if len(expanded.registrations)>len(base.registrations) else {}),
            **({'reservations': reservations} if reservations else {}), **saved_fields(requests, result)}
    verify_draft(base, parent, data)
    write_once(path, data)
    return result, path


def fork_revision(base, source, destination):
    """Branch from latest validated committed revision; omit any uncommitted draft."""
    chain = load_chain(base, source)
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    try:
        for lock in chain:
            number = lock['revision']
            if number:
                write_once(path_for(destination, number, 'draft'), read_json(path_for(source, number, 'draft')))
            write_once(path_for(destination, number, 'locked'), lock)
        load_chain(base, destination)
    except Exception:
        import shutil
        shutil.rmtree(destination)
        raise
    return destination


def lock_revision(base, directory):
    parent = load_chain(base, directory)[-1]
    number = parent['revision']+1
    data = read_json(path_for(directory, number, 'draft'))
    verify_draft(base, parent, data)
    if data['solver']['moved'] and not data['solver']['category_proven']:
        raise ValueError('Category quantities differ and the minimum has not been proven. Recalculate before locking.')
    path = path_for(directory, number, 'locked')
    write_once(path, dict(data, kind='locked', locked_at=stamp()))
    return path


def export_revision(base, directory, number, output):
    from openpyxl import Workbook
    chain = load_chain(base, directory)
    if number < 1 or number > len(chain):
        raise ValueError('Report requires an existing revision draft (number >= 1)')
    data = read_json(path_for(directory, number, 'draft'))
    conf, schools, rows, result = verify_draft(base, chain[number-1], data)
    locked = number < len(chain)
    if schools:
        wb = build_report(conf, schools, result, f'Simulation revision {number}', rows=rows,
                          locked_ids=data['owners'] if locked else data['surviving'])
        for row in wb['Draft Overview'].iter_rows(min_row=2):
            if row[0].value == 'Limitations':
                row[1].value = 'SIMULATION ONLY: confirmed changes applied; comments and manual reservations NOT applied. Not releasable.'
            if row[0].value == 'Registration priority stages proven':
                row[0].value = 'Registration batch priority stages proven'
    else:
        wb = Workbook()
        wb.remove(wb.active)
        _table(wb, 'Draft Overview', ['Metric','Value'], [['Status','SIMULATION ONLY — all schools withdrawn'],
               ['Assigned people',0], ['Available people capacity',sum(p.seats for p in rows)],
               ['Quality metrics','Not applicable']], [36,75])
        _table(wb, 'By Committee', ['Committee','Position ID','Character / country','People capacity','Status'],
               [[p.committee,p.id,p.name,p.seats,'Available'] for p in rows], [30,20,30,18,20])
    history = [a for entry in chain[1:number] for a in entry['audit']] + data['audit']
    _table(wb, 'Change History', ['School','Timestamp','Change','Before','After','Released position IDs','Comments'],
           [[a['school'],a['timestamp'],a['type'],a['before'],a['after'],'; '.join(a['released']),a['comments']] for a in history],
           [28,25,22,12,12,55,70])
    reconciled = [a for a in history if a.get('quota_reconciliation')]
    if reconciled:
        _table(wb, 'Category Reconciliation', ['School','Timestamp','Quantities before reconciliation','Returned seats','Remaining requested quantities'],
               [[a['school'],a['timestamp'],json.dumps(a['quota_reconciliation']['previous_requested']),json.dumps(a['quota_reconciliation']['returned']),json.dumps(a['quota_reconciliation']['remaining_requested'])] for a in reconciled], [30,25,55,55,55])
    add_reservation_report(wb, data.get('reservations', []))
    if data.get('added_registrations'):
        _table(wb, 'Late Registrations', ['School','Registration timestamp','Registered delegates'],
               [[r.school,r.timestamp.isoformat(),r.total] for r in registered_baseline(base,data).registrations[len(base.registrations):]], [35,28,22])
    add_state_report(wb, registered_baseline(base,data), conf, schools, result, data.get('requests', []),
                     'SIMULATION ONLY: confirmed changes and approved structured requests applied; listed reservations and surviving locks preserved; raw comments not interpreted. Not releasable.')
    output = Path(output)
    if output.suffix.lower() != '.xlsx':
        raise ValueError('Report must be an .xlsx file')
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as f:
        try: wb.save(f)
        except Exception:
            f.close()
            output.unlink()
            raise
    return output


def print_state(data, base):
    people = sum(r.total for r in parse_regs(data))
    print(f"Revision {data['revision']} | Round {data['round']} | {data['kind'].upper()}")
    print('Active schools:', len(data['registrations']), '| Assigned delegates:', people,
          '| Remaining capacity:', sum(c.capacity for c in base.committees)-people)
    print('Changes applied this revision:', len(data['audit']), '| Cumulative confirmed changes:', len(data['events']))
    meta = data['solver']
    print('Solver status:', meta['status'], '| Category reallocations:', meta['moved'],
          '| Minimum proven:', meta['category_proven'])
    print('Quality optimum proven:', meta['quality_proven'],
          '| Registration batch priority stages proven:', f"{meta['ties_completed']}/{meta['total_ties']}")
    for a in data['audit']:
        print(f"  {a['school']}: {a['type']} ({a['before']} -> {a['after']}); released {len(a['released'])} positions")
    print('Manual reservations applied this revision:', len(data.get('reservations', [])))
    print('Approved special requests in scope:', len(active_requests(registered_baseline(base,data), parse_regs(data), data.get('requests', []))))
    if data.get('requests'):
        print('Soft request deviation:', data['request_proof']['soft_deviation'], '| Minimum proven:', data['request_proof']['soft_proven'])
    print('Independent allocation, inventory, hard request and surviving lock checks: PASS')


def load_input(path):
    conf, errors, _ = validate(load_conference(path))
    if errors:
        raise ValueError('; '.join(errors))
    return conf


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('workbook', type=Path)
    p.add_argument('action', choices=('init','draft','lock','status','report','fork'))
    p.add_argument('--state-dir', type=Path, required=True)
    p.add_argument('--from-state-dir', type=Path)
    p.add_argument('--updates', type=Path)
    p.add_argument('--requests', type=Path, help='Full administrator review CSV; omit to inherit')
    p.add_argument('--reservations', type=Path, help='Approved draft reservations CSV')
    p.add_argument('--round', type=int)
    p.add_argument('--revision', type=int)
    p.add_argument('--output', type=Path)
    p.add_argument('--time-limit', type=float, default=60)
    p.add_argument('--confirm-simulation', action='store_true')
    a = p.parse_args()
    try:
        base = load_input(a.workbook)
        print('SIMULATION ONLY — comments not interpreted; no real release.')
        if a.requests and a.action != 'draft':
            raise ValueError('--requests is only supported for draft')
        if a.reservations and a.action != 'draft':
            raise ValueError('--reservations is only supported for draft')
        if a.action == 'init':
            if a.from_state_dir is None or a.round is None:
                raise ValueError('Provide --from-state-dir and --round for init')
            print('Initialized:', initial_state(base,a.from_state_dir,a.round,a.state_dir))
        elif a.action == 'fork':
            if a.from_state_dir is None:
                raise ValueError('Provide --from-state-dir for fork')
            print('Forked committed state:', fork_revision(base, a.from_state_dir, a.state_dir))
        elif a.action == 'draft':
            if a.updates is None or a.round is None:
                raise ValueError('Provide --updates and --round for draft')
            updated = load_input(a.updates)
            records = read_reservations(a.reservations) if a.reservations else []
            result, path = create_draft(base,updated,a.state_dir,a.round,a.time_limit,reservations=records, requests=read_requests(a.requests) if a.requests else None)
            if path is None:
                print('Solver status:',result.status)
                print('No new state saved; previous locks unchanged.')
                from .diagnostics import print_diagnostics
                print_diagnostics(result.diagnostics)
                return 2 if result.status == 'INFEASIBLE' else 3
            print_state(read_json(path),base)
            print('Saved draft:',path)
        elif a.action == 'lock':
            if not a.confirm_simulation:
                raise ValueError('Use --confirm-simulation after reviewing the draft')
            print('Saved simulated lock:',lock_revision(base,a.state_dir))
        elif a.action == 'status':
            parent=load_chain(base,a.state_dir)[-1]
            print_state(parent,base)
            candidate=path_for(a.state_dir,parent['revision']+1,'draft')
            if candidate.exists():
                data=read_json(candidate)
                verify_draft(base,parent,data)
                print('Uncommitted draft:')
                print_state(data,base)
        else:
            if a.revision is None or a.output is None:
                raise ValueError('Provide --revision and --output for report')
            print('Report:',export_revision(base,a.state_dir,a.revision,a.output))
        return 0
    except (OSError,ValueError,KeyError,TypeError,StopIteration,RuntimeError) as exc:
        print('ERROR:',exc)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
