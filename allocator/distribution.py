"""Build one distribution ZIP from an already validated saved allocation.

No solver, network access, or automatic sending. Private master report stays
separate from the recipient workbooks. All recipient cells are literal text.
"""
from collections import defaultdict
from io import BytesIO
import re
import unicodedata
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from .project_guard import exclusive
from . import lifecycle as lc, local_workspace as ws, local_revisions as rw
from .reporting import _table


def _filename(name, used):
    # Windows and macOS-safe, case-insensitive and normalization-aware.
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '_', unicodedata.normalize('NFC', name)).strip(' .')[:90].rstrip(' .') or 'Unnamed'
    if re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?', stem):
        stem = '_' + stem
    candidate = stem + '.xlsx'
    n = 2
    while candidate.casefold() in used:
        candidate = f'{stem} ({n}).xlsx'
        n += 1
    used.add(candidate.casefold())
    return candidate


def _xlsx(conference, recipient, scope, locked, headers, rows, widths, totals, title):
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = f'{recipient} — {title}'
    _table(wb, 'Summary', ['Item', 'Value'], [
        ['Conference', conference], ['Recipient', recipient], ['Allocation', scope],
        ['Status', 'LOCKED — local simulation' if locked else 'DRAFT — not approved'],
        *totals], [30, 56])
    _table(wb, title, headers, rows, widths)
    wb.active = 1
    stream = BytesIO()
    wb.save(stream)
    wb.close()
    return stream.getvalue()


# One ZIP for the organizer, but separate files for the recipients. A school only needs its own
# positions, whereas the chair needs the whole inventory for their committee, including the ones
# that are still free.
def build_bundle(conf, owners, master, *, scope, locked):
    """Require master report and exact owner mapping from the same saved state."""
    inventory = lc.inventory(conf)
    positions = {p.id: p for p in inventory}
    if set(owners) - set(positions) or any(not isinstance(s, str) or not s for s in owners.values()):
        raise ValueError('Invalid saved position owners.')
    # Cross-check master rather than trusting two independently supplied data sets.
    wb = load_workbook(BytesIO(master), read_only=True, data_only=True)
    try:
        it = wb['By Committee'].values
        headers = list(next(it))
        seen = set()
        actual = {}
        for raw in it:
            row = dict(zip(headers, raw))
            pid = row['Position ID']
            p = positions.get(pid)
            if p is None or pid in seen or (row['Committee'],row['Character / country'],row['People capacity']) != (p.committee,p.name,p.seats):
                raise ValueError('Master report does not match saved inventory.')
            seen.add(pid)
            if row.get('School'):
                actual[pid] = row['School']
                if row.get('People assigned') != p.seats:
                    raise ValueError('Master report does not match saved seat counts.')
            elif row.get('People assigned', 0) not in (None, 0):
                raise ValueError('Master report contains assigned seats without a school.')
        if seen != set(positions) or actual != owners:
            raise ValueError('Master report does not match saved assignments.')
    finally:
        wb.close()
    schools = defaultdict(list)
    committees = defaultdict(list)
    for p in inventory:
        committees[p.committee].append(p)
        if p.id in owners:
            schools[owners[p.id]].append(p)
    output = BytesIO()
    with ZipFile(output, 'w', compression=ZIP_DEFLATED) as z:
        z.writestr('READ ME.txt', 'ADMINISTRATOR ONLY — do not send this entire ZIP to schools or chairs.\n'
            + ('Locked local simulation; verify before distribution.\n' if locked else 'DRAFT — review and lock before distribution.\n')
            + 'Send each school only its own workbook from School Assignments. Send each chair only their own roster from Committee Rosters. The Administrator folder contains private information.\n'
            + f'{len(schools)} active schools; {len(committees)} committees; {sum(positions[p].seats for p in owners)} assigned delegates.\n')
        z.writestr('Administrator/Master Assignments.xlsx', master)
        used = set()
        for school in sorted(schools, key=str.casefold):
            rows = schools[school]
            z.writestr('School Assignments/'+_filename(school, used), _xlsx(conf.name, school, scope, locked,
                ['Committee','Category','JCC group','Position ID','Character / country','Delegates'],
                [[p.committee,p.category,p.jcc_group,p.id,p.name,p.seats] for p in rows], [30,17,24,18,34,13],
                [['Assigned delegates',sum(p.seats for p in rows)],['Assigned positions',len(rows)]], 'Assignments'))
        used = set()
        for committee in conf.committees:
            rows = committees[committee.name]
            assigned = sum(p.seats for p in rows if p.id in owners)
            z.writestr('Committee Rosters/'+_filename(committee.name, used), _xlsx(conf.name, committee.name, scope, locked,
                ['Position ID','Character / country','Assigned school','People capacity','People assigned','Status'],
                [[p.id,p.name,owners.get(p.id,''),p.seats,p.seats if p.id in owners else 0,'Assigned' if p.id in owners else 'Available'] for p in rows], [18,34,34,18,18,16],
                [['Category',committee.category],['JCC group',committee.jcc_group or ''],['Assigned delegates',assigned],['Available seats',sum(p.seats for p in rows)-assigned]], 'Roster'))
    return output.getvalue()


@exclusive
def initial_bundle(project, conf, directory, master=None):
    draft = ws.read_draft(conf, directory)
    locked = ws.locked_attempt(project, conf) == directory
    # Generate the existing independently verified report if not supplied by UI.
    master = ws.report_bytes(conf, directory) if master is None else master
    return build_bundle(conf, draft['owners'], master, scope='Initial allocation', locked=locked)


@exclusive
def revision_bundle(project, conf, number, master=None, *, expected=None):
    _, chain, draft = rw.state(project, conf)
    if expected is not None and draft != expected:
        raise ValueError('Saved draft changed; reopen it before exporting.')
    if number < 0:
        raise ValueError('Select an existing revision.')
    if number < len(chain):
        data = chain[number]
        locked = True
    elif draft is not None and draft['revision'] == number:
        data = draft
        locked = False
    else:
        raise ValueError('Select an existing revision.')
    master = rw.report_bytes(project, conf, number) if master is None else master
    return build_bundle(conf, data['owners'], master, scope=f'Revision {number}', locked=locked)
