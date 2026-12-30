"""Local UI adapter for the append-only revision engine (single administrator)."""
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from datetime import datetime, timezone
import os

from . import local_workspace as ws, lifecycle as lc, revisions as rev
from .project_guard import exclusive


@exclusive
def history_directory(project, conf):
    locked = ws.locked_attempt(project, conf)
    if locked is None:
        raise ValueError('Lock initial assignments before starting subsequent rounds.')
    directory = Path(project) / 'revisions'
    if not rev.path_for(directory, 0, 'locked').exists():
        rev.initial_state(conf, locked, ws.initial_order(conf), directory)
    chain = rev.load_chain(conf, directory)
    original = lc.read_snapshot(conf, locked, ws.initial_order(conf), 'locked', {})
    if chain[0]['owners'] != original['owners'] or chain[0].get('requests', []) != original.get('requests', []):
        raise ValueError('Revision history does not match the initial approved assignments.')
    return directory


@exclusive
def state(project, conf):
    directory = history_directory(project, conf)
    chain = rev.load_chain(conf, directory)
    parent = chain[-1]
    path = rev.path_for(directory, parent['revision']+1, 'draft')
    draft = rev.read_json(path) if path.exists() else None
    if draft is not None:
        rev.verify_draft(conf, parent, draft)
    return directory, chain, draft


def read_updates(conf, filename, content, parent=None):
    suffix = Path(filename).suffix.lower()
    if suffix not in ('.xlsx', '.xlsm') or not content:
        raise ValueError('Select an Excel workbook (.xlsx or .xlsm).')
    with TemporaryDirectory() as tmp:
        p = Path(tmp) / ('updates'+suffix)
        p.write_bytes(content)
        updated, _ = ws.read_input(p)
    rev.registration_update(conf, parent or {}, updated)
    return updated


def allowed_orders(conf, parent):
    orders = sorted(r.order for r in conf.rounds)
    i = orders.index(parent['round'])
    return orders[i:i+2]


def preview(conf, parent, updated, order, *, requests=None):
    _, schools, surviving, audit, _, _ = rev.prepare_revision(conf, parent, updated, order, review_changed=requests is not None and requests != parent.get('requests', []))
    return schools, surviving, audit


@exclusive
def generate(project, conf, updated, order, time_limit=60, *, requests=None, expected_parent=None):
    directory, chain, draft = state(project, conf)
    if expected_parent is not None and chain[-1] != expected_parent:
        raise ValueError('Saved history changed; reopen before generating.')
    if draft is not None:
        raise ValueError('An unapproved revision exists. Review, lock, or archive it before calculating another.')
    return rev.create_draft(conf, updated, directory, order, time_limit=time_limit, requests=requests)


@exclusive
def archive(project, conf, *, expected=None):
    directory, chain, draft = state(project, conf)
    if draft is None:
        raise ValueError('No unapproved revision to archive.')
    if expected is not None and draft != expected:
        raise ValueError('Saved draft changed; reopen it before archiving.')
    folder = Path(project) / 'archived_revisions'
    folder.mkdir(exist_ok=True)
    source = rev.path_for(directory, draft['revision'], 'draft')
    target = folder / f"revision_{draft['revision']:03d}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}_{uuid4().hex[:8]}.json"
    # Atomic rename within this single-user project. Never touches locked files.
    os.rename(source, target)
    return target


@exclusive
def approve(project, conf, *, expected=None):
    directory, _, draft = state(project, conf)
    if draft is None:
        raise ValueError('Generate a revision before locking it.')
    if expected is not None and draft != expected:
        raise ValueError('Saved draft changed; reopen it before locking.')
    return rev.lock_revision(conf, directory)


@exclusive
def report_bytes(project, conf, number, *, expected=None):
    directory, chain, draft = state(project, conf)
    if expected is not None and draft != expected:
        raise ValueError('Saved draft changed; reopen it before exporting.')
    if number == 0:
        return ws.report_bytes(conf, ws.locked_attempt(project, conf))
    with TemporaryDirectory() as tmp:
        p = Path(tmp) / 'revision.xlsx'
        rev.export_revision(conf, directory, number, p)
        return p.read_bytes()


def positions(conf, data):
    return [{'Position ID': p.id, 'Committee': p.committee, 'Character / country': p.name,
             'People': p.seats, 'Assigned school': data['owners'].get(p.id, ''),
             'Previously locked': p.id in data.get('surviving', {})}
            for p in lc.inventory(conf)]


def review_register(conf, saved):
    """Merge fresh proposals without resetting any previous decisions."""
    rows = [dict(r) for r in saved]
    ids = {r['Request ID'] for r in rows}
    for row in ws.proposals(conf):
        if row['Request ID'] not in ids:
            rows.append(row)
            ids.add(row['Request ID'])
    return rows


def draft_input(conf, draft):
    from .models import Change
    return rev.registered_baseline(conf, draft).model_copy(update={
        'changes': [Change.model_validate(e) for e in draft['events']]})


# The table for a later round should show only positions that can still be moved. Previously
# released positions are not up for grabs.
def editable_positions(conf, draft):
    pinned = {r['Position ID'] for r in draft.get('reservations', [])}
    return [dict(r, Pin=r['Position ID'] in pinned) for r in positions(conf, draft)
            if not r['Previously locked']]


def make_reservations(conf, draft, edited):
    from .reservations import reservation_owners
    original = {r['Position ID']: r for r in editable_positions(conf, draft)}
    seen = set()
    records = []
    for row in edited:
        pid = row['Position ID']
        if pid not in original or pid in seen:
            raise ValueError('Editor includes a locked, duplicate or unknown position.')
        seen.add(pid)
        school = row['Assigned school'] or ''
        if not isinstance(school, str):
            raise ValueError('Invalid school in assignment editor.')
        if not school and (original[pid]['Assigned school'] or row['Pin']):
            raise ValueError(f'{pid}: unpin the position instead of clearing its school.')
        if school and (row['Pin'] or school != original[pid]['Assigned school']):
            records.append({'Position ID':pid,'School':school,'Reason':'Administrator revision edit / pin'})
    if seen != set(original):
        raise ValueError('Editor must contain all flexible positions.')
    reservation_owners(conf, rev.parse_regs(draft), draft['surviving'], records)
    return records


@exclusive
# Check that we are still editing the same draft. Another tab might have recalculated it since
# the organizer opened this page.
def recalculate(project, conf, expected, rows, reservations, time_limit=60):
    """Solve in a temporary fork; only replace the active draft on success.

    Single-administrator assumption. Prior valid draft archived before atomic
    replacement. Locks and original workbook are never modified.
    """
    directory, chain, draft = state(project, conf)
    if draft is None or draft != expected:
        raise ValueError('Saved draft changed; reopen it before recalculating.')
    updated = draft_input(conf, draft)
    rows = rev.review_rows(updated, draft.get('requests', []), rows)
    with TemporaryDirectory(dir=directory.parent) as tmp:
        fork = rev.fork_revision(conf, directory, Path(tmp)/'fork')
        result, candidate = rev.create_draft(conf, updated, fork, draft['round'],
                                             time_limit=time_limit, reservations=reservations, requests=rows)
        if candidate is None:
            return result, None
        new_data = rev.read_json(candidate)
        rev.verify_draft(conf, chain[-1], new_data)
        _, latest, current = state(project, conf)
        if latest != chain or current != draft:
            raise ValueError('Saved history changed during calculation; no draft replaced.')
        folder = Path(project)/'archived_revisions'
        archive_path = folder / f"revision_{draft['revision']:03d}_before_edit_{uuid4().hex}.json"
        rev.write_once(archive_path, draft)
        target = rev.path_for(directory, draft['revision'], 'draft')
        os.replace(candidate, target)
        return result, target
