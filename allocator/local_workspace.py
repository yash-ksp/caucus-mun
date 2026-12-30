"""Local, single-administrator initial-round workspace. No network or credentials."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime, timezone
from uuid import uuid4
import shutil

from . import lifecycle as lc
from .project_guard import exclusive
from .ingestion import load_conference
from .validation import validate, identity_key
from .request_nlp import extract
from .request_state import review_rows
from .reservations import reservation_owners


def read_input(path):
    try:
        conf, errors, warnings = validate(load_conference(path))
    except (OSError, KeyError, StopIteration, ValueError) as exc:
        raise ValueError(f'Cannot read conference workbook: {exc}') from exc
    if errors:
        raise ValueError('\n'.join(errors))
    return conf, warnings


def import_workbook(root, filename, content):
    """Retain immutable original bytes; repeated uploads reopen the same project."""
    suffix = Path(filename).suffix.lower()
    if suffix not in ('.xlsx', '.xlsm') or not content:
        raise ValueError('Select a nonempty Excel .xlsx or .xlsm workbook')
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    # The file name can change when someone downloads it again. Use the contents to identify the
    # original workbook.
    project = root / sha256(content).hexdigest()
    if project.exists():
        return project, *load_project(project)
    with TemporaryDirectory(dir=root) as tmp:
        source = Path(tmp) / ('input' + suffix)
        source.write_bytes(content)
        conf, warnings = read_input(source)
        lc.check_supported(conf)
        # A workbook re-saved by Excel/Sheets can have different bytes but the
        # same inputs. Reopen that project, rather than silently creating a new
        # allocation history. Guard the common mistaken upload of an edited
        # registrations workbook after assignments have been released.
        for existing in sorted(root.iterdir()):
            if not existing.is_dir() or len(existing.name) != 64 or existing.is_symlink():
                continue
            try:
                previous, previous_warnings = load_project(existing)
            except ValueError:
                continue
            if lc.fingerprint(previous) == lc.fingerprint(conf):
                return existing, previous, previous_warnings
            if (identity_key(previous.name) == identity_key(conf.name)
                    and previous.phases == conf.phases and previous.rounds == conf.rounds
                    and locked_attempt(existing, previous)):
                raise ValueError('A saved conference with this name and schedule already has locked assignments. Open it from Saved conference, then upload your updated workbook in Changes. For a genuinely different conference, use a distinct conference name.')
        project.mkdir()
        try:
            shutil.copyfile(source, project / source.name)
        except Exception:
            shutil.rmtree(project)
            raise
    return project, conf, warnings


def load_project(project):
    project = Path(project)
    inputs = [p for p in project.glob('input.*') if p.suffix in ('.xlsx', '.xlsm')]
    if len(inputs) != 1:
        raise ValueError('Project must contain exactly one original workbook')
    if sha256(inputs[0].read_bytes()).hexdigest() != project.name:
        raise ValueError('Original workbook changed; reopen the original file')
    conf, warnings = read_input(inputs[0])
    lc.check_supported(conf)
    return conf, warnings


def initial_order(conf):
    return min(r.order for r in conf.rounds)


def attempts(project, conf):
    return sorted(p for p in (Path(project) / 'drafts').glob('*')
                  if p.is_dir() and lc.snapshot_path(p, initial_order(conf), 'draft').is_file())


def locked_attempt(project, conf):
    order = initial_order(conf)
    # Inspect lock files even when the corresponding draft has been deleted.
    # Otherwise an orphaned release would be treated as a brand-new project.
    locks = [p for p in (Path(project) / 'drafts').glob('*')
             if p.is_dir() and lc.snapshot_path(p, order, 'locked').exists()]
    if any(not lc.snapshot_path(p, order, 'draft').is_file() for p in locks):
        raise ValueError('An approved assignment is missing its original draft. Restore a backup; no new assignments will be generated.')
    history = Path(project) / 'revisions'
    if not locks and history.is_dir() and any(history.iterdir()):
        raise ValueError('Revision history exists but the initial approval is missing. Restore a backup; no new assignments will be generated.')
    if len(locks) > 1:
        raise ValueError('Multiple approved drafts found; project needs manual review')
    if locks:
        order = initial_order(conf)
        draft = lc.read_snapshot(conf, locks[0], order, 'draft', {})
        lock = lc.read_snapshot(conf, locks[0], order, 'locked', {})
        if lock != dict(draft, kind='locked', locked_at=lock.get('locked_at')) or not lock.get('locked_at'):
            raise ValueError('Approved snapshot differs from original draft')
        return locks[0]
    return None


def proposals(conf):
    return [p.row() for p in extract(conf)]


def validate_review(conf, previous, rows):
    return review_rows(conf, previous, rows)


def read_draft(conf, directory):
    return lc.read_snapshot(conf, directory, initial_order(conf), 'draft', {})


def position_rows(conf, draft):
    reserved = {r['Position ID'] for r in draft.get('reservations', [])}
    return [{'Position ID': p.id, 'Committee': p.committee, 'Character / country': p.name,
             'People': p.seats, 'Assigned school': draft['owners'].get(p.id, ''),
             'Pin': p.id in reserved} for p in lc.inventory(conf)]


# Translate what the organizer changed in the table into pins that the engine understands.
# Editing a row is not the same as releasing that position.
def make_reservations(conf, draft, edited):
    original = {r['Position ID']: r for r in position_rows(conf, draft)}
    seen = set()
    reservations = []
    for row in edited:
        pid = row['Position ID']
        if pid not in original or pid in seen:
            raise ValueError('Duplicate or unknown position in editor')
        seen.add(pid)
        old = original[pid]['Assigned school']
        new = row['Assigned school'] or ''
        if not isinstance(new, str):
            raise ValueError('Invalid school in assignment editor')
        if not new and (old or row['Pin']):
            raise ValueError(f'{pid}: leaving a particular position empty is not yet supported; unpin it instead')
        if new and (row['Pin'] or new != old):
            reservations.append({'Position ID': pid, 'School': new, 'Reason': 'Administrator draft edit / pin'})
    if seen != set(original):
        raise ValueError('Assignment editor must include all positions')
    reservation_owners(conf, lc.schools_through(conf, initial_order(conf)), {}, reservations)
    return reservations


@exclusive
# Each successful run is a new draft, so trying something out does not destroy the earlier
# version.
def generate(project, conf, rows, *, previous=None, reservations=None, time_limit=60):
    if locked_attempt(project, conf):
        raise ValueError('Initial assignments already locked; cannot regenerate them')
    validate_review(conf, previous or [], rows)
    order = initial_order(conf)
    if not lc.schools_through(conf, order):
        raise ValueError('No confirmed schools in the initial allocation round')
    directory = Path(project) / 'drafts' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f') + '-' + uuid4().hex[:8])
    result, path = lc.save_draft(conf, directory, order, time_limit, reservations=reservations or [], requests=rows)
    return result, directory if path else None


@exclusive
def approve(project, conf, directory):
    if Path(directory) not in attempts(project, conf):
        raise ValueError('Select a saved draft belonging to this project')
    if locked_attempt(project, conf):
        raise ValueError('Initial assignments already locked')
    return lc.lock_draft(conf, directory, initial_order(conf))


def report_bytes(conf, directory):
    # Generate from saved validated exact assignments, never rerun solver for export.
    with TemporaryDirectory() as tmp:
        output = Path(tmp) / 'assignments.xlsx'
        lc.report_draft(conf, directory, initial_order(conf), output)
        return output.read_bytes()
