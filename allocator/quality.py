"""Category-first position allocation with seat-weighted ranking preferences.

Mandatory constraints and approved requests take precedence. Diversity and
occupancy are descriptive diagnostics, not optimization objectives.
"""
import argparse
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from .ingestion import load_conference
from .validation import validate
from .optimizer import build_model, check_solution, category_moves, select_registrations, solve
from .models import CATEGORIES

SCALE = 10_000  # basis points (100.00%)
LEGACY_WEIGHTS = (45, 20, 25, 10)
OBJECTIVE_VERSION = "seat-preference-v1"
LEGACY_OBJECTIVE = "legacy-composite-v1"
QUALITY_RULES = {
    'Count JCC sides separately for diversity': 'Yes',
    'Committee diversity vs. rankings': 'Balanced',
    'Preference satisfaction vs. fairness': 'Balanced',
    'Committee occupancy': 'Balanced',
    'Earlier registration priority': 'Tie-breaker only',
    'Score preferences by': 'Delegate',
}


def preference_points(registration, committee):
    """100, 80, 60, 40, 20, then a floor of 10; unranked = 5."""
    # Rank the JCC as a group, since the schools rank the paired committee and not the two sides
    # individually.
    target = (committee.jcc_group or committee.name).casefold()
    names = [name.casefold() for name in registration.rankings[committee.category]]
    if target not in names:
        return 5
    return max(10, 100 - 20 * names.index(target))


def diversity_denominator(conf, school):
    # Upper bound, not necessarily achievable (e.g. because of JCC pairing).
    return max(1, min(school.total, sum(bool(school.quotas[c.category])
                                        for c in conf.committees)))


def priority_order(conf, schools):
    def key(r):
        phase = next(p for p in conf.phases if p.start <= r.timestamp.date() <= p.end)
        return phase.priority, r.timestamp, r.school.casefold()
    return sorted(schools, key=key)


def metrics(conf, schools, allocation):
    """Independent integer arithmetic matching the solver's quality terms."""
    people = {c.name: sum(allocation.get((r.school, c.name), 0) for r in schools)
              * c.delegates_per_position for c in conf.committees}
    cat_people = {cat: sum(people[c.name] for c in conf.committees if c.category == cat)
                  for cat in CATEGORIES}
    cat_cap = {cat: sum(c.capacity for c in conf.committees if c.category == cat)
               for cat in CATEGORIES}
    raw = {}
    prefs, diversity, balance = [], [], []
    for r in schools:
        raw[r.school] = sum(allocation.get((r.school, c.name), 0) * c.delegates_per_position
                            * preference_points(r, c) for c in conf.committees)
        prefs.append(raw[r.school] * 100 // r.total)
        diversity.append(sum(allocation.get((r.school, c.name), 0) > 0 for c in conf.committees)
                         * SCALE // diversity_denominator(conf, r))
    for c in conf.committees:
        diff = abs(cat_cap[c.category] * people[c.name] - c.capacity * cat_people[c.category])
        balance.append(SCALE - diff * SCALE // (c.capacity * cat_cap[c.category]))
    n, m = len(schools), len(conf.committees)
    a, b, d, e = LEGACY_WEIGHTS
    legacy = a*m*sum(prefs) + b*n*m*min(prefs) + d*m*sum(diversity) + e*n*sum(balance)
    # The old composite score is still useful for reading old reports, but the score we use now
    # is based on seats and their committee rankings. They are not interchangeable.
    objective = sum(raw.values())
    total = sum(r.total for r in schools)
    ranked = top_three = first_choice = 0
    for r in schools:
        for c in conf.committees:
            target = (c.jcc_group or c.name).casefold()
            names = [name.casefold() for name in r.rankings[c.category]]
            if target in names:
                seats = allocation.get((r.school, c.name), 0) * c.delegates_per_position
                ranked += seats
                top_three += seats if names.index(target) < 3 else 0
                first_choice += seats if names.index(target) == 0 else 0
    return {
        'preference': sum(prefs)/n/100,
        'worst_school': min(prefs)/100,
        'diversity': sum(diversity)/n/100,
        'occupancy_balance': sum(balance)/m/100,
        'quality': objective/total,
        'legacy_quality': legacy/(n*m*SCALE),
        'ranked_seat_percent': 100*ranked/total,
        'top_three_seat_percent': 100*top_three/total,
        'first_choice_seat_percent': 100*first_choice/total,
        'objective': objective,
        'raw_preferences': raw,
        'people': people,
        'category_moves': category_moves(conf, schools, allocation),
    }


@dataclass
class QualityResult:
    status: str
    allocations: dict
    moved: int | None = None
    category_proven: bool = False
    quality_proven: bool = False
    ties_completed: int = 0
    total_ties: int = 0
    diagnostics: object | None = None
    soft_deviation: int | None = None
    soft_proven: bool = False
    objective_version: str = OBJECTIVE_VERSION


def solve_quality(conf, scope='initial', time_limit=60.0, *, schools=None, locked_counts=None, priority_batches=None, reserved_counts=None, special_requests=()):
    """One shared time budget; preserve feasible incumbent if a stage times out."""
    from ortools.sat.python import cp_model
    if time_limit <= 0:
        raise ValueError('Time limit must be positive')
    for name, expected in QUALITY_RULES.items():
        if conf.rules.get(name) != expected:
            raise ValueError(f'Unsupported quality rule: {name} (requires {expected})')
    # One time limit for the whole calculation. Otherwise a 60 second setting could end up
    # taking 60 seconds for every school when doing the tie breaks.
    deadline = monotonic() + time_limit
    # Reservations are newly allocated seats, unlike previously released locks.
    # Both impose lower bounds, but only released locks are subtracted from
    # registration batch accounting in the final tie-break stages.
    bounds = dict(locked_counts or {})
    for key, count in (reserved_counts or {}).items():
        if type(count) is not int or count < 0:
            raise ValueError(f'Invalid reserved count: {key}')
        bounds[key] = bounds.get(key, 0) + count
    model, schools, x, deviations = build_model(conf, scope, schools=schools, locked_counts=bounds)
    from .special_requests import add_constraints, hard_errors, soft_penalty
    special_requests = tuple(special_requests)
    penalties = add_constraints(model, conf, schools, x, special_requests)
    n, m = len(schools), len(conf.committees)
    ordered = priority_order(conf, schools)

    last_value = None
    fixed_soft = None

    def run(objective, minimize=False, hint=None):
        nonlocal last_value
        remaining = deadline - monotonic()
        if remaining <= 0:
            return 'UNKNOWN', None
        if minimize:
            model.minimize(objective)
        else:
            model.maximize(objective)
        # Try starting from the last solution rather than searching for a completely different
        # one each time. A hint is not a constraint.
        model.clear_hints()
        if hint is not None:
            for key, var in x.items():
                model.add_hint(var, hint[key])
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = remaining
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = 42
        status = solver.solve(model)
        name = solver.status_name(status)
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return name, None
        last_value = int(solver.value(objective))
        allocation = {key: int(solver.value(var)) for key, var in x.items()}
        violations = check_solution(conf, schools, allocation)
        violations += [f'Locked count violated: {key}' for key, count in bounds.items()
                       if allocation.get(key, 0) < count]
        violations += hard_errors(conf, allocation, special_requests)
        if fixed_soft is not None and soft_penalty(conf, allocation, special_requests) != fixed_soft:
            violations.append("Soft request minimum changed")
        if violations:
            raise RuntimeError('Independent constraint checks failed: ' + '; '.join(violations))
        return name, allocation

    # Direct linear seat-score objective, without thousands of presence flags,
    # normalized school scores, occupancy variables or a worst-school bottleneck.
    raw = {r.school: sum(x[r.school, c.name]*c.delegates_per_position*preference_points(r, c)
                         for c in conf.committees) for r in schools}
    objective = sum(raw.values())
    # When no soft requests intervene, combine the first two priorities exactly:
    # even one unit of category deviation outweighs the entire possible range
    # of preference scores. This improves the first incumbent as well.
    # The +1 matters. The most preference points we can possibly gain is 100 times the number of
    # seats. So no improvement in rankings can justify even one extra unit of category
    # deviation.
    category_weight = 100*sum(r.total for r in schools) + 1
    first_objective = sum(deviations) if penalties else category_weight*sum(deviations) - objective
    status, best = run(first_objective, minimize=True)
    first_optimal = status == 'OPTIMAL' 
    if best is None:
        if status == 'INFEASIBLE':
            from .diagnostics import safe_diagnose, Diagnosis, Finding
            if any(r.strength == 'Hard' for r in special_requests):
                hard = [r for r in special_requests if r.strength == 'Hard']
                return QualityResult(status, {}, diagnostics=Diagnosis(findings=[Finding(
                    'HARD_REQUESTS', 'No allocation satisfies the structural rules and all approved hard requests: ' + ', '.join(r.id for r in hard),
                    'Review these approvals and existing structural constraints; no request is automatically relaxed.',
                    schools=sorted({r.school for r in hard}))], notes=[
                    'These are all active hard requests, not a proven minimal conflict set. Structural-only shortfall diagnostics were not run because they would omit the requests.']))
            return QualityResult(status, {}, diagnostics=safe_diagnose(
                conf, schools, locked_counts=locked_counts, reserved_counts=reserved_counts))
        return QualityResult(status, {})
    # A feasible assignment is enough to keep as a draft. It is not necessarily the best
    # assignment.
    moved = category_moves(conf, schools, best)
    # Zero has a trivial lower bound, even if CP-SAT reports FEASIBLE.
    category_proven = status == 'OPTIMAL' or moved == 0
    result = QualityResult('FEASIBLE', best, moved, category_proven,
                           total_ties=n if priority_batches is None else len(priority_batches))
    result.soft_deviation = soft_penalty(conf, best, special_requests)
    result.soft_proven = not penalties or result.soft_deviation == 0
    if not category_proven:
        return result
    model.add(sum(deviations) == 2*moved)
    if penalties and result.soft_deviation:
        status, candidate = run(sum(penalties), minimize=True, hint=best)
        if status in ('MODEL_INVALID', 'INFEASIBLE'):
            raise RuntimeError(f'Soft request stage unexpectedly returned {status}')
        if candidate is not None:
            gap = soft_penalty(conf, candidate, special_requests)
            if gap <= result.soft_deviation:
                best = candidate
                result.allocations = best
                result.soft_deviation = gap
            elif status == 'OPTIMAL':
                raise RuntimeError('Soft request optimum contradicts incumbent')
        result.soft_proven = status == 'OPTIMAL' or result.soft_deviation == 0
        if not result.soft_proven:
            return result
    if penalties:
        model.add(sum(penalties) == result.soft_deviation)
        fixed_soft = result.soft_deviation

    before = sum(metrics(conf, schools, best)['raw_preferences'].values())
    if not penalties and first_optimal:
        after = before
    else:
        status, candidate = run(objective, hint=best)
        if candidate is None:
            if status in ('MODEL_INVALID', 'INFEASIBLE'):
                raise RuntimeError(f'Preference stage unexpectedly returned {status}')
            return result
        after = metrics(conf, schools, candidate)['objective']
        if category_moves(conf, schools, candidate) != moved:
            raise RuntimeError('Preference stage changed category minimum')
        if after >= before:
            best = candidate
            result.allocations = best
        elif status == 'OPTIMAL':
            raise RuntimeError('Preference optimum contradicts feasible incumbent')
        if status != 'OPTIMAL':
            return result
    result.quality_proven = True
    model.add(objective == after)

    if priority_batches is not None:
        # Attribute only newly assigned PEOPLE to registration/amendment batches.
        # This is score accounting, not splitting the ownership of a position.
        # All batches of a school inherit its rankings and eligible categories.
        by_school = {r.school: r for r in schools}
        batch_vars = {}
        def batch_key(item):
            school, stamp, size = item
            phase = next(p for p in conf.phases if p.start <= stamp.date() <= p.end)
            return phase.priority, stamp, school.casefold()
        batches = sorted(priority_batches, key=batch_key)
        for i, (name, stamp, size) in enumerate(batches):
            if name not in by_school or type(size) is not int or size <= 0:
                raise ValueError('Invalid registration priority batch')
            for j, c in enumerate(conf.committees):
                batch_vars[i, c.name] = model.new_int_var(0, size, f'batch_{i}_{j}')
            model.add(sum(batch_vars[i, c.name] for c in conf.committees) == size)
        for r in schools:
            for c in conf.committees:
                model.add(sum(batch_vars[i, c.name] for i, batch in enumerate(batches)
                              if batch[0] == r.school) == c.delegates_per_position *
                          (x[r.school, c.name] - (locked_counts or {}).get((r.school, c.name), 0)))
        for i, (name, stamp, size) in enumerate(batches):
            score = sum(batch_vars[i, c.name]*preference_points(by_school[name], c)
                        for c in conf.committees)
            status, candidate = run(score, hint=best)
            if status in ('MODEL_INVALID', 'INFEASIBLE'):
                raise RuntimeError(f'Batch tie-break unexpectedly returned {status}')
            if candidate is not None:
                if metrics(conf, schools, candidate)['objective'] != after:
                    raise RuntimeError('Batch tie-break changed the proven quality score')
                best = candidate
                result.allocations = best
            if status != 'OPTIMAL':
                break
            model.add(score == last_value)
            result.ties_completed += 1
        if result.ties_completed == len(batches):
            result.status = 'OPTIMAL'
        return result

    # Lexicographic priority: earlier school's preference score first. Only
    # after the full quality optimum is proven. Do not degrade it to break ties.
    for school in ordered:
        status, candidate = run(raw[school.school], hint=best)
        if status in ('MODEL_INVALID', 'INFEASIBLE'):
            raise RuntimeError(f'Tie-break stage unexpectedly returned {status}')
        if candidate is not None:
            if metrics(conf, schools, candidate)['objective'] != after:
                raise RuntimeError('Tie-break changed the proven quality score')
            incumbent_score = metrics(conf, schools, best)['raw_preferences'][school.school]
            new_score = metrics(conf, schools, candidate)['raw_preferences'][school.school]
            if status == 'OPTIMAL' and new_score < incumbent_score:
                raise RuntimeError('Tie-break optimum contradicts incumbent')
            if new_score >= incumbent_score:
                best = candidate
                result.allocations = best
        if status != 'OPTIMAL':
            break
        score = metrics(conf, schools, best)['raw_preferences'][school.school]
        model.add(raw[school.school] == score)
        result.ties_completed += 1
    if result.ties_completed == n:
        result.status = 'OPTIMAL'
    return result


def main():
    parser = argparse.ArgumentParser(description='Compare baseline and quality-optimized draft allocations')
    parser.add_argument('workbook', type=Path)
    parser.add_argument('--scope', choices=('initial', 'all'), default='initial')
    parser.add_argument('--time-limit', type=float, default=60.0, help='Total quality solver seconds')
    parser.add_argument('--compare', action='store_true', help='Also run separate feasibility baseline')
    args = parser.parse_args()
    try:
        conf, errors, warnings = validate(load_conference(args.workbook))
        if errors:
            for error in errors:
                print('ERROR:', error)
            return 1
        for warning in warnings:
            print('WARNING:', warning)
        print('DRAFT ONLY — rankings applied; comments, changes and release locks NOT applied.')
        print('Scope:', args.scope, '(all = simultaneous experiment, not late-round allocation)')
        schools = select_registrations(conf, args.scope)
        result = solve_quality(conf, args.scope, args.time_limit)
        print('Overall solver status:', result.status)
        if not result.allocations:
            print('Proven infeasible.' if result.status == 'INFEASIBLE' else 'No valid solution established; not proof of infeasibility.')
            from .diagnostics import print_diagnostics
            print_diagnostics(result.diagnostics)
            return 2 if result.status == 'INFEASIBLE' else 3
        print('Schools:', len(schools), '| Requested delegates:', sum(r.total for r in schools))
        print('Category reallocations:', result.moved, '| Minimum proven:', result.category_proven)
        print('Preference optimum proven:', result.quality_proven)
        print(f'Registration priority stages proven: {result.ties_completed}/{result.total_ties}')
        print('Independent constraint checks: PASS')
        q = metrics(conf, schools, result.allocations)
        base = None
        if args.compare:
            b = solve(conf, args.scope, args.time_limit)
            if b.allocations:
                base = metrics(conf, schools, b.allocations)
                print('Separate baseline category reallocations:', base['category_moves'])
        print(f'\n{"Metric":27} {"Baseline":>12} {"Quality draft":>15}')
        for key in ('preference', 'worst_school', 'diversity', 'occupancy_balance', 'quality', 'ranked_seat_percent', 'top_three_seat_percent'):
            old = f'{base[key]:.2f}' if base else '--'
            print(f'{key:27} {old:>12} {q[key]:15.2f}')
        print('\nCommittee occupancy:')
        for c in conf.committees:
            print(f'{c.name:24} {q["people"][c.name]:3}/{c.capacity:<3} people')
        print('No assignments released or workbook changes made.')
        return 0
    except (OSError, ValueError, KeyError, StopIteration, RuntimeError) as exc:
        print('ERROR:', exc)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
