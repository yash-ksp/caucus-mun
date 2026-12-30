"""Generate draft position assignments and Excel reports from the quality solver.

No real release, request interpretation, or changes are applied. Reports can
accept exact position rows from a frozen-input round simulation. Position IDs
are derived from committee order. Never use these IDs across edited inputs.
"""
import argparse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .ingestion import load_conference
from .models import CATEGORIES
from .optimizer import check_solution, select_registrations
from .quality import metrics, preference_points, priority_order, solve_quality
from .validation import validate
from .position_randomization import DEFAULT_POSITION_SEED, shuffled_position_ids


@dataclass(frozen=True)
class Position:
    id: str
    committee: str
    category: str
    jcc_group: str | None
    name: str
    seats: int
    school: str | None


def assign_positions(conf, schools, allocation, *, seed=DEFAULT_POSITION_SEED):
    """Map committee counts to seeded, pseudorandom positions; retain inventory order."""
    errors = check_solution(conf, schools, allocation)
    if errors:
        raise ValueError('Invalid allocation: ' + '; '.join(errors))
    ordered = priority_order(conf, schools)
    rows = []
    for i, c in enumerate(conf.committees, 1):
        names = ([n.strip() for n in c.position_names.split(';')]
                 if c.position_names else
                 [f'{"Country" if c.category == "GA" else "Character"} {n}'
                  for n in range(1, c.positions + 1)])
        if len(names) != c.positions or len(set(n.casefold() for n in names)) != c.positions or not all(names):
            raise ValueError(f'{c.name}: invalid position inventory')
        owners = [r.school for r in ordered
                  for _ in range(allocation.get((r.school, c.name), 0))]
        ids = [f'C{i:02d}-P{j:03d}' for j in range(1, c.positions + 1)]
        assigned = dict(zip(shuffled_position_ids(ids, c.name, seed=seed), owners))
        for pid, name in zip(ids, names):
            rows.append(Position(pid, c.name, c.category, c.jcc_group, name,
                                 c.delegates_per_position, assigned.get(pid)))
    errors = check_positions(conf, schools, allocation, rows)
    if errors:
        raise ValueError('Invalid position assignments: ' + '; '.join(errors))
    return rows


# Check the exact country/character list against the counts from the optimizer. A correct total
# alone would not catch two schools owning the same position.
def check_positions(conf, schools, allocation, rows):
    """Verify inventory, unique IDs, people counts and exact committee totals."""
    errors = []
    committees = {c.name: c for c in conf.committees}
    school_names = {r.school for r in schools}
    expected = {}
    for i, c in enumerate(conf.committees, 1):
        names = ([n.strip() for n in c.position_names.split(';')]
                 if c.position_names else
                 [f'{"Country" if c.category == "GA" else "Character"} {j}'
                  for j in range(1, c.positions + 1)])
        for j, name in enumerate(names, 1):
            expected[f'C{i:02d}-P{j:03d}'] = (c.name, c.category, c.jcc_group,
                                               name, c.delegates_per_position)
    counts, people = Counter(), Counter()
    seen = set()
    for p in rows:
        if p.id in seen:
            errors.append(f'Duplicate position: {p.id}')
        seen.add(p.id)
        if expected.get(p.id) != (p.committee, p.category, p.jcc_group, p.name, p.seats):
            errors.append(f'Inventory mismatch: {p.id}')
        if p.committee not in committees or p.seats <= 0:
            errors.append(f'Invalid position: {p.id}')
        if p.school is not None:
            if p.school not in school_names:
                errors.append(f'Unknown school: {p.school}')
            counts[p.school, p.committee] += 1
            people[p.school] += p.seats
    if seen != set(expected):
        errors.append('Position inventory incomplete or contains unknown IDs')
    for r in schools:
        if people[r.school] != r.total:
            errors.append(f'{r.school}: incorrect delegate total')
        for c in conf.committees:
            if counts[r.school, c.name] != allocation.get((r.school, c.name), 0):
                errors.append(f'{r.school}: position count mismatch in {c.name}')
    return errors


def _table(wb, name, headers, rows, widths, numeric_formats=None):
    ws = wb.create_sheet(name)
    ws.append(headers)
    for row in rows:
        ws.append(list(row))
    # Treat all source text as literal; prevent formula injection from registrations.
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = 's'
            cell.alignment = Alignment(vertical='top', wrap_text=True)
            if cell.row == 1:
                cell.fill = PatternFill('solid', fgColor='183E50')
                cell.font = Font(color='FFFFFF', bold=True)
            elif cell.row % 2 == 0:
                cell.fill = PatternFill('solid', fgColor='EFF5F6')
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    ws.sheet_view.showGridLines = False
    ws.row_dimensions[1].height = 32
    for j, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = width
    for column, fmt in (numeric_formats or {}).items():
        for cell in ws[column][1:]:
            cell.number_format = fmt
    return ws


# The report is a view of a particular allocation. It should not make new assignment decisions
# while preparing the spreadsheet.
def build_report(conf, schools, result, scope, *, rows=None, locked_ids=()):
    """Build a new workbook; all tables are derived from one validated inventory."""
    if result.status not in ('OPTIMAL', 'FEASIBLE') or not result.allocations:
        raise ValueError('Cannot export without a valid feasible allocation')
    simulation = rows is not None
    if rows is None:
        rows = assign_positions(conf, schools, result.allocations)
    errors = check_solution(conf, schools, result.allocations) + check_positions(conf, schools, result.allocations, rows)
    if errors:
        raise ValueError('Invalid report allocation: ' + '; '.join(errors))
    locked_ids = set(locked_ids)
    q = metrics(conf, schools, result.allocations)
    if result.moved != q['category_moves']:
        raise ValueError('Solver and independent category deviation disagree')
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = 'DRAFT - Conference allocation'
    assigned = [p for p in rows if p.school is not None]
    registered = sum(r.total for r in schools)
    summary = [
        ('Conference', conf.name), ('Status', 'DRAFT — NOT RELEASED'),
        ('Scope', scope if simulation else ('Initial round' if scope == 'initial' else 'All registrations — simultaneous experiment, NOT late-round allocation')),
        ('Solver status', result.status), ('Category minimum proven', str(result.category_proven)),
        ('Quality optimum proven', str(result.quality_proven)),
        ('Registration priority stages proven', f'{result.ties_completed}/{result.total_ties}'),
        ('Independent structural and inventory checks', 'PASS'),
        ('Schools in scope', len(schools)), ('Requested people', registered),
        ('Assigned people', sum(p.seats for p in assigned)),
        ('Total seat capacity', sum(p.seats for p in rows)),
        ('Total positions', len(rows)), ('Assigned positions', len(assigned)),
        ('Available positions', len(rows)-len(assigned)),
        ('Available people capacity', sum(p.seats for p in rows if p.school is None)),
        ('Category reallocations', q['category_moves']),
        ('Preference satisfaction /100', round(q['preference'], 2)),
        ('Worst school satisfaction /100', round(q['worst_school'], 2)),
        ('Committee diversity /100', round(q['diversity'], 2)),
        ('Occupancy balance /100', round(q['occupancy_balance'], 2)),
        ('Seat-weighted preference /100', round(q['quality'], 2)),
        ('Seats in ranked committees (%)', round(q['ranked_seat_percent'], 2)),
        ('Seats in top three choices (%)', round(q['top_three_seat_percent'], 2)),
        ('Saved optimization objective', result.objective_version),
        ('Limitations', 'SIMULATION ONLY: local assignment snapshot; see request, reservation and change history where present.' if simulation else 'Standalone draft; no approved requests, changes or release locks applied.'),
        ('Position IDs', 'Stable within this frozen workbook simulation only; do not edit the source.' if simulation else 'Draft IDs depend on committee order; not persistent across edited inputs.'),
        ('Usage', 'Review only. Do not distribute as confirmed assignments.'),
    ]
    ws = _table(wb, 'Draft Overview', ['Metric', 'Value'], summary, [42, 92])
    for i in (4, 24, 25, 26):
        ws.row_dimensions[i].height = 34
    committees = {c.name: c for c in conf.committees}
    regs = {r.school: r for r in schools}
    school_rows = []
    for r in priority_order(conf, schools):
        owned = [p for p in assigned if p.school == r.school]
        cat = [sum(p.seats for p in owned if p.category == k) for k in CATEGORIES]
        school_rows.append([r.school, r.total, sum(cat), r.crisis, cat[0], r.ga, cat[1], r.spec, cat[2],
                            len({p.committee for p in owned}), q['raw_preferences'][r.school]/r.total])
    _table(wb, 'School Summary', ['School', 'Requested people', 'Assigned people', 'Crisis requested',
           'Crisis assigned', 'GA requested', 'GA assigned', 'Spec/JCC requested', 'Spec/JCC assigned',
           'Distinct committees', 'Preference score /100'], school_rows,
           [30, 16, 16, 16, 16, 16, 16, 19, 19, 18, 20], {'K':'0.00'})
    def label(p):
        return 'Available' if p.school is None else ('Simulated lock' if p.id in locked_ids else 'DRAFT')
    def detail(p):
        return [p.school, p.committee, p.category, p.jcc_group, p.id, p.name, p.seats,
                preference_points(regs[p.school], committees[p.committee]), label(p)]
    ordered = sorted(assigned, key=lambda p: (p.school.casefold(), p.committee.casefold(), p.id))
    _table(wb, 'By School', ['School', 'Committee', 'Category', 'JCC group', 'Position ID',
           'Character / country', 'People', 'Preference points per person', 'Status'],
           [detail(p) for p in ordered], [30, 26, 15, 20, 17, 28, 12, 22, 15])
    _table(wb, 'By Committee', ['Committee', 'Category', 'JCC group', 'Position ID', 'Character / country',
           'School', 'People capacity', 'People assigned', 'Status'],
           [[p.committee, p.category, p.jcc_group, p.id, p.name, p.school, p.seats,
             p.seats if p.school is not None else 0, label(p)] for p in rows],
           [26, 15, 20, 17, 28, 30, 17, 17, 15])
    _table(wb, 'Committee Summary', ['Committee', 'Category', 'People capacity', 'People assigned', 'People available',
           'Position capacity', 'Positions assigned', 'Occupancy'],
           [[c.name, c.category, c.capacity, q['people'][c.name], c.capacity-q['people'][c.name], c.positions,
             q['people'][c.name]//c.delegates_per_position, q['people'][c.name]/c.capacity] for c in conf.committees],
           [26, 15, 17, 17, 17, 17, 18, 15], {'H':'0.0%'})
    comments = [[r.school, r.comments, 'Not interpreted or applied'] for r in schools if r.comments]
    ws = _table(wb, 'Requests to Review', ['School', 'Original comment', 'Review status'], comments, [30, 90, 32])
    for i in range(2, ws.max_row+1):
        ws.row_dimensions[i].height = 42
    return wb


def export_report(conf, schools, result, scope, path, *, rows=None, locked_ids=(), reservations=(), requests=()):
    path = Path(path)
    if path.suffix.lower() != '.xlsx':
        raise ValueError('Report filename must end in .xlsx')
    wb = build_report(conf, schools, result, scope, rows=rows, locked_ids=locked_ids)
    from .reservations import add_reservation_report
    add_reservation_report(wb, reservations)
    if requests:
        from .request_state import add_state_report
        add_state_report(wb, conf, conf, schools, result, requests,
                         'SIMULATION ONLY: approved structured requests and any listed reservations applied; prior locks preserved; raw comments and registration changes not applied.')
    path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation: never overwrite an existing report or input workbook.
    with path.open('xb') as stream:
        try:
            wb.save(stream)
        except Exception:
            stream.close()
            path.unlink()
            raise
    return path


def main():
    parser = argparse.ArgumentParser(description='Export draft assignments to a new Excel workbook')
    parser.add_argument('workbook', type=Path)
    parser.add_argument('--scope', choices=('initial', 'all'), default='initial')
    parser.add_argument('--time-limit', type=float, default=60.0)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.workbook.resolve() == args.output.resolve():
            raise ValueError('Output cannot be the source workbook')
        if args.output.exists():
            raise FileExistsError(f'Output already exists: {args.output}. Choose a new filename.')
        conf, errors, warnings = validate(load_conference(args.workbook))
        if errors:
            for e in errors:
                print('ERROR:', e)
            return 1
        for w in warnings:
            print('WARNING:', w)
        result = solve_quality(conf, args.scope, args.time_limit)
        print('Solver status:', result.status)
        if not result.allocations:
            print('No export: no valid allocation established.')
            from .diagnostics import print_diagnostics
            print_diagnostics(result.diagnostics)
            return 2 if result.status == 'INFEASIBLE' else 3
        schools = select_registrations(conf, args.scope)
        path = export_report(conf, schools, result, args.scope, args.output)
        print('Independent position checks: PASS')
        print(f'Draft report: {path}')
        print('DRAFT ONLY — comments, changes and release locks are not applied.')
        return 0
    except (OSError, ValueError, KeyError, StopIteration, RuntimeError) as exc:
        print('ERROR:', exc)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
