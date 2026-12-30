"""Administrator-approved quantity requests. Free text never creates constraints.

This standalone draft workflow is deliberately separate from released state.
The same typed constraints can later be used in the lifecycle and NLP review UI.
"""
import argparse
import csv
from dataclasses import dataclass
from pathlib import Path

HEADERS = ['Request ID', 'School', 'Target type', 'Target', 'Relation', 'Quantity',
           'Unit', 'Strength', 'Status', 'Reason']


@dataclass(frozen=True)
class Request:
    id: str
    school: str
    target_type: str
    target: str
    relation: str
    quantity: int
    unit: str
    strength: str
    reason: str

    def __post_init__(self):
        if not all(isinstance(v, str) and v.strip() for v in (self.id, self.school, self.target, self.reason)):
            raise ValueError('Request requires nonempty ID, school, target and approval reason')
        if self.target_type not in ('Committee', 'JCC group', 'Category'):
            raise ValueError(f'{self.id}: invalid target type')
        if self.relation not in ('Minimum', 'Maximum', 'Exact') or self.unit not in ('People', 'Positions') or self.strength not in ('Hard', 'Soft'):
            raise ValueError(f'{self.id}: invalid relation, unit or strength')
        if type(self.quantity) is not int or not 0 <= self.quantity <= 1_000_000:
            raise ValueError(f'{self.id}: quantity must be a supported nonnegative integer')


def read_requests(path):
    with open(path, encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != HEADERS:
            raise ValueError('Special requests CSV requires headers: ' + ', '.join(HEADERS))
        rows = []
        for line, row in enumerate(reader, 2):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f'Malformed special request row {line}')
            row = {key: value.strip() for key, value in row.items()}
            if any(row.values()):
                rows.append(row)
        return rows


def targets(conf, request):
    if request.target_type == 'Committee':
        return [c for c in conf.committees if c.name == request.target]
    if request.target_type == 'JCC group':
        return [c for c in conf.committees if c.jcc_group == request.target]
    if request.target_type == 'Category':
        return [c for c in conf.committees if c.category == request.target]
    raise ValueError(f'{request.id}: invalid target type')


def validate_requests(conf, rows):
    """Return only explicitly approved, well-formed requests; retain other rows for audit."""
    ids, seen, approved = set(), set(), []
    confirmed = {r.school for r in conf.registrations if r.status == 'Confirmed'}
    for row in rows:
        if set(row) != set(HEADERS) or any(not isinstance(v, str) for v in row.values()):
            raise ValueError('Invalid special request record')
        rid = row['Request ID']
        if not rid or rid.casefold() in ids:
            raise ValueError(f'Missing or duplicate request ID: {rid}')
        ids.add(rid.casefold())
        if row['Status'] not in ('Approved', 'Pending', 'Rejected'):
            raise ValueError(f'{rid}: status must be Approved, Pending or Rejected')
        # A pending comment can be incomplete. Only an actual approval has to contain all the
        # fields needed by the solver.
        if row['Status'] != 'Approved':
            continue
        if row['School'] not in confirmed:
            raise ValueError(f'{rid}: unknown or unconfirmed school: {row["School"]}')
        if row['Relation'] not in ('Minimum', 'Maximum', 'Exact'):
            raise ValueError(f'{rid}: relation must be Minimum, Maximum or Exact')
        if row['Unit'] not in ('People', 'Positions'):
            raise ValueError(f'{rid}: unit must be People or Positions')
        if row['Strength'] not in ('Hard', 'Soft'):
            raise ValueError(f'{rid}: strength must be Hard or Soft')
        if not row['Reason']:
            raise ValueError(f'{rid}: approval reason required')
        if not row['Quantity'].isascii() or not row['Quantity'].isdigit():
            raise ValueError(f'{rid}: quantity must be a nonnegative integer')
        q = int(row['Quantity'])
        # Guard CP-SAT integer domains against unreasonable accidental inputs.
        if q > 1_000_000:
            raise ValueError(f'{rid}: quantity exceeds supported limit')
        req = Request(rid, row['School'], row['Target type'], row['Target'],
                      row['Relation'], q, row['Unit'], row['Strength'], row['Reason'])
        if not targets(conf, req):
            raise ValueError(f'{rid}: unknown target: {req.target}')
        key = (req.school, req.target_type, req.target, req.relation, q, req.unit, req.strength)
        if key in seen:
            raise ValueError(f'{rid}: duplicate approved constraint')
        seen.add(key)
        approved.append(req)
    if approved and conf.rules.get('Approve special requests first') != 'Yes':
        raise ValueError('Unsupported special request approval rule')
    return approved


# Same distinction between seats and positions again. A request for two WHO positions can mean
# four people depending on the committee setup.
def value(conf, allocation, req):
    return sum(allocation.get((req.school, c.name), 0) *
               (c.delegates_per_position if req.unit == 'People' else 1)
               for c in targets(conf, req))


# For a minimum, being above the request is fine. For a maximum, being below it is fine. Exact
# requests are penalized on either side.
def violation(actual, req):
    if req.relation == 'Minimum':
        return max(0, req.quantity - actual)
    if req.relation == 'Maximum':
        return max(0, actual - req.quantity)
    return abs(actual - req.quantity)


def evaluate(conf, allocation, requests):
    return [(r, value(conf, allocation, r), violation(value(conf, allocation, r), r))
            for r in requests]


def hard_errors(conf, allocation, requests):
    return [f'{r.id}: approved hard request violated (actual {actual}, {r.relation} {r.quantity} {r.unit})'
            for r, actual, gap in evaluate(conf, allocation, requests) if r.strength == 'Hard' and gap]


def soft_penalty(conf, allocation, requests):
    return sum(gap for r, _, gap in evaluate(conf, allocation, requests) if r.strength == 'Soft')


def add_constraints(model, conf, schools, x, requests):
    """Hard bounds and exact soft deviations on whole-position decision variables."""
    school_names = {r.school for r in schools}
    if requests and conf.rules.get("Approve special requests first") != "Yes":
        raise ValueError("Unsupported special request approval rule")
    penalties = []
    for i, r in enumerate(requests):
        if r.school not in school_names:
            raise ValueError(f'{r.id}: request school outside solver scope')
        committees = targets(conf, r)
        if not committees:
            raise ValueError(f'{r.id}: unknown target')
        factor = lambda c: c.delegates_per_position if r.unit == 'People' else 1
        expr = sum(x[r.school,c.name]*factor(c) for c in committees)
        if r.strength == 'Hard':
            if r.relation == 'Minimum': model.add(expr >= r.quantity)
            elif r.relation == 'Maximum': model.add(expr <= r.quantity)
            else: model.add(expr == r.quantity)
        else:
            upper = sum(c.positions*factor(c) for c in committees) + r.quantity
            gap = model.new_int_var(0, upper, f'special_gap_{i}')
            if r.relation == 'Minimum': model.add_max_equality(gap, [0, r.quantity-expr])
            elif r.relation == 'Maximum': model.add_max_equality(gap, [0, expr-r.quantity])
            else: model.add_abs_equality(gap, expr-r.quantity)
            penalties.append(gap)
    return penalties


def add_report(wb, conf, schools, result, rows, approved):
    from .reporting import _table
    active = {r.school for r in schools}
    by_id = {r.id: (r, actual, gap) for r, actual, gap in evaluate(
        conf, result.allocations, [r for r in approved if r.school in active])}
    records = []
    for row in rows:
        rid = row['Request ID']
        item = by_id.get(rid)
        if item:
            _, actual, gap = item
            records.append([row[k] for k in HEADERS] + [actual, gap, 'Met' if not gap else 'Not met'])
        else:
            records.append([row[k] for k in HEADERS] + [None, None,
                'Outside selected scope' if row['Status'] == 'Approved' else 'Not applied'])
    _table(wb, 'Special Requests', HEADERS + ['Actual', 'Deviation', 'Outcome'], records,
           [18,30,20,26,16,12,14,14,14,65,12,14,25])
    overview = wb['Draft Overview']
    for cells in overview.iter_rows(min_row=2):
        if cells[0].value == 'Limitations':
            cells[1].value = 'Free-text comments not interpreted; only explicit approved structured requests applied. Changes, manual reservations and release locks not applied.'
    overview.append(['Approved soft request deviation', result.soft_deviation])
    overview.append(['Soft request minimum proven', str(result.soft_proven)])


def main():
    from .ingestion import load_conference
    from .validation import validate
    from .optimizer import select_registrations
    from .quality import solve_quality
    from .diagnostics import print_diagnostics
    from .reporting import build_report
    p = argparse.ArgumentParser(description='Validate or apply administrator-approved requests in a standalone draft')
    p.add_argument('workbook', type=Path)
    p.add_argument('--requests', required=True, type=Path)
    p.add_argument('--scope', choices=('initial','all'), default='initial')
    p.add_argument('--validate-only', action='store_true')
    p.add_argument('--output', type=Path)
    p.add_argument('--time-limit', type=float, default=60)
    a = p.parse_args()
    try:
        conf, errors, _ = validate(load_conference(a.workbook))
        if errors: raise ValueError('; '.join(errors))
        rows = read_requests(a.requests)
        approved = validate_requests(conf, rows)
        schools = select_registrations(conf, a.scope)
        names = {r.school for r in schools}
        active = [r for r in approved if r.school in names]
        print('DRAFT ONLY — explicit approvals; no free-text interpretation or release.')
        print(f'Approved: {len(approved)} | In scope: {len(active)} | Outside scope: {len(approved)-len(active)} | Pending/rejected: {len(rows)-len(approved)}')
        if a.validate_only:
            print('Request schema and references: PASS (not a feasibility proof)')
            return 0
        if not a.output or a.output.suffix.lower() != '.xlsx':
            raise ValueError('Provide --output with a new .xlsx filename')
        if a.output.exists(): raise ValueError(f'Output already exists: {a.output}')
        result = solve_quality(conf, a.scope, a.time_limit, special_requests=active)
        print('Solver status:', result.status)
        if result.status not in ('OPTIMAL','FEASIBLE'):
            print_diagnostics(result.diagnostics)
            print('No export; no valid allocation established.')
            return 2 if result.status == 'INFEASIBLE' else 3
        print('Category reallocations:', result.moved, '| Minimum proven:', result.category_proven)
        print('Soft request deviation:', result.soft_deviation, '| Minimum proven:', result.soft_proven)
        print('Quality optimum proven:', result.quality_proven)
        for r, actual, gap in evaluate(conf, result.allocations, active):
            print(f'{r.id}: {r.school} | {r.target} | {r.relation} {r.quantity} {r.unit} | actual {actual} | {r.strength}: {"MET" if gap == 0 else "NOT MET"}')
        wb = build_report(conf, schools, result, a.scope)
        add_report(wb, conf, schools, result, rows, approved)
        a.output.parent.mkdir(parents=True, exist_ok=True)
        with a.output.open('xb') as stream:
            try: wb.save(stream)
            except Exception:
                stream.close()
                a.output.unlink()
                raise
        print('Independent structural, position and hard-request checks: PASS')
        print('Draft report:', a.output)
        return 0
    except (OSError, ValueError, KeyError, RuntimeError, StopIteration) as exc:
        print('ERROR:', exc)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
