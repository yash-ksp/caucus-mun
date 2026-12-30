"""First-round or all-registration sandbox: feasibility and category fit only.

No release, position IDs, special requests, or registration changes are applied.
The shared model optionally accepts fixed lower bounds for round simulations.
"""
import argparse
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .ingestion import load_conference
from .models import CATEGORIES, Conference
from .validation import validate

# Fail closed for hard rules that this version assumes rather than configures.
SUPPORTED = {
    'Use school representation limits': 'Yes',
    'Allow multiple positions per school': 'Yes',
    'Allow split double delegations': 'No',
    'Pair JCC sides': 'Yes',
    'Require equal JCC representation': 'No',
    'Move between requested categories': 'Only if necessary',
    'Allow unranked committees': 'Yes',
    'Assign every confirmed delegate': 'Required',
    'Late capacity reservation': 'None',
}


@dataclass
class Result:
    status: str
    allocations: dict[tuple[str, str], int]
    moved: int | None = None
    diagnostics: object | None = None


def select_registrations(conf: Conference, scope: str):
    active = [r for r in conf.registrations if r.status == 'Confirmed']
    if scope == 'all':
        return active
    if scope != 'initial':
        raise ValueError('Scope must be initial or all')
    first = min(conf.rounds, key=lambda r: r.order)
    return [r for r in active if any(
        p.round_name == first.name and p.start <= r.timestamp.date() <= p.end
        for p in conf.phases)]


def jcc_groups(conf):
    groups = defaultdict(list)
    for c in conf.committees:
        if c.jcc_group:
            groups[c.jcc_group].append(c)
    return groups


def check_solution(conf, schools, allocations):
    """Independent arithmetic checks; returns a list of violations."""
    # This check is separate from the model on purpose. I want to be able to check the saved
    # result by counting positions, without having to run the optimizer a second time.
    errors = []
    valid_keys = {(r.school, c.name) for r in schools for c in conf.committees}
    for key, count in allocations.items():
        if key not in valid_keys or type(count) is not int or count < 0:
            errors.append(f'Invalid assignment: {key}: {count}')
    if errors:
        return errors
    for c in conf.committees:
        if sum(allocations.get((r.school, c.name), 0) for r in schools) > c.positions:
            errors.append(f'{c.name}: capacity exceeded')
    for r in schools:
        people = 0
        for c in conf.committees:
            n = allocations.get((r.school, c.name), 0)
            people += n * c.delegates_per_position
            if n > c.max_positions_per_school:
                errors.append(f'{r.school}: representation limit in {c.name}')
            if n and not r.quotas[c.category]:
                errors.append(f'{r.school}: excluded category {c.category}')
        if people != r.total:
            errors.append(f'{r.school}: assigned {people}, expected {r.total}')
        for group, sides in jcc_groups(conf).items():
            used = [allocations.get((r.school, c.name), 0) > 0 for c in sides]
            if any(used) and not all(used):
                errors.append(f'{r.school}: incomplete JCC {group}')
    return errors


def category_moves(conf, schools, allocations):
    """Half L1 distance, equal to the number moved when totals are exact."""
    return sum(abs(sum(allocations.get((r.school, c.name), 0)
                       * c.delegates_per_position for c in conf.committees
                       if c.category == cat) - r.quotas[cat])
               for r in schools for cat in CATEGORIES) // 2


def build_model(conf: Conference, scope='initial', *, schools=None, locked_counts=None,
                partial=False, demand_assumptions=None):
    """Shared structural constraints for baseline and quality optimization."""
    from ortools.sat.python import cp_model
    for rule, expected in SUPPORTED.items():
        if conf.rules.get(rule) != expected:
            raise ValueError(f'Unsupported rule for this prototype: {rule} (requires {expected})')
    if any(ch.status == 'Confirmed' for ch in conf.changes):
        raise ValueError('Confirmed changes exist. This baseline cannot apply them yet.')
    schools = select_registrations(conf, scope) if schools is None else schools
    if not schools:
        raise ValueError('No confirmed registrations in selected scope')
    if partial and demand_assumptions is not None:
        raise ValueError('Choose partial demand or demand assumptions, not both')
    model = cp_model.CpModel()
    x = {}
    deviations = []
    # x[school, committee] is a count of positions, not a count of students. For WHO with two
    # people per position, x = 3 means six seats belonging to that school.
    for i, r in enumerate(schools):
        for j, c in enumerate(conf.committees):
            upper = min(c.positions, c.max_positions_per_school,
                        r.total // c.delegates_per_position)
            # Zero is different from just ranking a committee last. It means this entire
            # category is off limits for this school.
            if r.quotas[c.category] == 0:
                upper = 0
            x[r.school, c.name] = model.new_int_var(0, upper, f'x_{i}_{j}')
        total = sum(c.delegates_per_position * x[r.school, c.name] for c in conf.committees)
        if partial or demand_assumptions is not None:
            model.add(total <= r.total)
            if demand_assumptions is not None:
                flag = model.new_bool_var(f'full_demand_{i}')
                model.add(total == r.total).only_enforce_if(flag)
                model.add_assumption(flag)
                demand_assumptions[flag.index] = r.school
        else:
            # We still need the full headcount even if we cannot get the exact requested
            # breakdown. The deviation variables below measure how far off that breakdown is.
            model.add(total == r.total)
            for cat in CATEGORIES:
                assigned = sum(c.delegates_per_position * x[r.school, c.name]
                               for c in conf.committees if c.category == cat)
                dev = model.new_int_var(0, r.total, f'dev_{i}_{cat}')
                model.add_abs_equality(dev, assigned - r.quotas[cat])
                deviations.append(dev)
        for k, (group, sides) in enumerate(jcc_groups(conf).items()):
            if len(sides) != 2:
                raise ValueError(f'Invalid JCC: {group}')
            # A school can be on neither side or both sides of a JCC. It does not have to have
            # the same number on each side.
            used = model.new_bool_var(f'jcc_{i}_{k}')
            for c in sides:
                var = x[r.school, c.name]
                model.add(var >= 1).only_enforce_if(used)
                model.add(var == 0).only_enforce_if(used.Not())
    for c in conf.committees:
        model.add(sum(x[r.school, c.name] for r in schools) <= c.positions)
    # Already released positions take up capacity too. The lower bound is necessary because
    # these seats are part of the total, not additional seats on top of it.
    for key, count in (locked_counts or {}).items():
        if key not in x or type(count) is not int or count < 0:
            raise ValueError(f'Invalid locked count: {key}: {count}')
        model.add(x[key] >= count)
    return model, schools, x, deviations


def solve(conf: Conference, scope='initial', time_limit=30.0):
    from ortools.sat.python import cp_model
    if time_limit <= 0:
        raise ValueError('Time limit must be positive')
    model, schools, x, deviations = build_model(conf, scope)
    model.minimize(sum(deviations))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 42
    status = solver.solve(model)
    name = solver.status_name(status)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        if name == 'INFEASIBLE':
            from .diagnostics import safe_diagnose
            return Result(name, {}, diagnostics=safe_diagnose(conf, schools))
        return Result(name, {})
    allocations = {key: solver.value(var) for key, var in x.items()}
    violations = check_solution(conf, schools, allocations)
    if violations:
        raise RuntimeError('Solver output failed independent checks: ' + '; '.join(violations))
    return Result(name, allocations, category_moves(conf, schools, allocations))


def main():
    parser = argparse.ArgumentParser(description='Draft allocation feasibility (no release or exports)')
    parser.add_argument('workbook', type=Path)
    parser.add_argument('--scope', choices=('initial', 'all'), default='initial',
                        help='First round or all registrations as a simultaneous sandbox')
    parser.add_argument('--time-limit', type=float, default=30.0)
    args = parser.parse_args()
    try:
        conf, errors, warnings = validate(load_conference(args.workbook))
        if errors:
            for error in errors:
                print('ERROR:', error)
            return 1
        for warning in warnings:
            print('WARNING:', warning)
        print('DRAFT ONLY — comments and preference rankings are not applied.')
        print('Scope:', args.scope, '(no released assignments or changes processed)')
        schools = select_registrations(conf, args.scope)
        print('Schools:', len(schools), '| Requested delegates:', sum(r.total for r in schools))
        result = solve(conf, args.scope, args.time_limit)
    except (OSError, ValueError, KeyError, StopIteration) as exc:
        print('ERROR:', exc)
        return 1
    print('Solver status:', result.status)
    if result.status == 'INFEASIBLE':
        print('No valid allocation exists under the modeled rules; no assignments generated.')
        from .diagnostics import print_diagnostics
        print_diagnostics(result.diagnostics)
        return 2
    if result.status not in ('FEASIBLE', 'OPTIMAL'):
        print('No solution established; this is not proof of infeasibility.')
        return 3
    print('Category reallocations:', result.moved,
          '(proven minimum)' if result.status == 'OPTIMAL' else '(not proven minimum)')
    print('Independent constraint checks: PASS')
    for c in conf.committees:
        positions = sum(result.allocations[r.school, c.name] for r in schools)
        print(f'{c.name:24} {positions*c.delegates_per_position:3}/{c.capacity:<3} people')
    print('No assignments released or workbook changes made.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
