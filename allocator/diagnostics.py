"""Read-only infeasibility explanations for the actual structural solver.

Static proofs and optional CP-SAT counterfactuals. Never returns an allocation,
changes input data, releases a lock, or writes conference state. Diagnostic
partial assignment is a hypothetical calculation, NOT a release candidate.
"""
from collections import Counter
from dataclasses import dataclass, field, asdict
from itertools import combinations
from math import ceil, isfinite
from time import monotonic
import argparse
import json
from pathlib import Path

from .models import CATEGORIES
from .optimizer import build_model, jcc_groups, select_registrations


@dataclass
class Finding:
    code: str
    explanation: str
    suggestion: str
    schools: list[str] = field(default_factory=list)
    committees: list[str] = field(default_factory=list)


@dataclass
class Diagnosis:
    status: str = 'INFEASIBLE'
    findings: list[Finding] = field(default_factory=list)
    conflict_status: str = 'NOT_RUN'
    conflict_schools: list[str] = field(default_factory=list)
    shortfall_status: str = 'NOT_RUN'
    minimum_unassigned: int | None = None
    unassigned_lower_bound: int | None = None
    unassigned_upper_bound: int | None = None
    example_shortfalls: dict[str, int] = field(default_factory=dict)
    reservation_test: str = 'NOT_APPLICABLE'
    notes: list[str] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def combined_counts(locked, reserved):
    out = Counter(locked or {})
    out.update(reserved or {})
    return dict(out)


# Start with simple arithmetic checks. If there are more seats requested than exist, the
# organizer does not need a long optimization run to find that out.
def static_findings(conf, schools, *, locked_counts=None, reserved_counts=None):
    """Necessary conditions only. Per-school packing is exact in isolation.

    All capacity occupied by other schools' fixed counts is unavailable.
    No assumption that positive category targets are hard quotas.
    """
    bounds = combined_counts(locked_counts, reserved_counts)
    schools_by_name = {r.school: r for r in schools}
    committees = {c.name: c for c in conf.committees}
    fixed = Counter()
    for (school, committee), n in bounds.items():
        if school not in schools_by_name or committee not in committees or type(n) is not int or n < 0:
            raise ValueError(f'Invalid fixed count: {(school, committee)}')
        fixed[committee] += n
    findings = []
    for c in conf.committees:
        if fixed[c.name] > c.positions:
            findings.append(Finding('FIXED_CAPACITY', f'{c.name}: {fixed[c.name]} fixed positions exceed {c.positions} available.',
                'Review conflicting draft reservations or the inventory. Do not displace released positions.', committees=[c.name]))
    demand = sum(r.total for r in schools)
    capacity = sum(c.capacity for c in conf.committees)
    if demand > capacity:
        findings.append(Finding('TOTAL_CAPACITY', f'{demand} delegates require at least {demand-capacity} more people-capacity than the {capacity} available.',
            f'Consider adding at least {demand-capacity} delegate places in eligible committees, or obtain confirmed reductions in demand. Whole positions and other rules may require more.'))
    # Check all nonempty sets of categories. Schools eligible ONLY within a
    # set must fit in its capacity after fixed seats from outside that set.
    for size in range(1, len(CATEGORIES)+1):
        for cats in combinations(CATEGORIES, size):
            subset = set(cats)
            confined = [r for r in schools if {cat for cat in CATEGORIES if r.quotas[cat]} <= subset]
            if not confined or size == len(CATEGORIES):
                continue
            names = {r.school for r in confined}
            eligible = [c for c in conf.committees if c.category in subset]
            available = sum(c.capacity for c in eligible) - sum(
                n*committees[c].delegates_per_position for (school,c),n in bounds.items()
                if school not in names and committees[c].category in subset)
            needed = sum(r.total for r in confined)
            if needed > available:
                label = ' / '.join(cats)
                findings.append(Finding('CATEGORY_CAPACITY', f'{label}: {needed} delegates from schools eligible only in these categories have at most {available} places after other fixed seats (shortfall {needed-available}).',
                    'Consider extra eligible positions, school-approved category changes or confirmed reductions. Released seats stay fixed.',
                    [r.school for r in confined], [c.name for c in eligible]))
    groups = list(jcc_groups(conf).values())
    grouped = {c.name for sides in groups for c in sides}
    groups += [[c] for c in conf.committees if c.name not in grouped]
    for r in schools:
        options = []
        independent_options = []
        fixed_people = 0
        fixed_errors = []
        for sides in groups:
            ranges = []
            for c in sides:
                lower = bounds.get((r.school,c.name),0)
                fixed_people += lower*c.delegates_per_position
                upper = min(c.positions-fixed[c.name]+lower, c.max_positions_per_school,
                            r.total//c.delegates_per_position) if r.quotas[c.category] else 0
                if lower > upper:
                    fixed_errors.append(c.name)
                ranges.append((lower, upper, c.delegates_per_position))
                independent_options.append({n*c.delegates_per_position for n in range(lower,upper+1)})
            if len(sides) == 1:
                lo, hi, seats = ranges[0]
                possible = {n*seats for n in range(lo,hi+1)}
            elif len(sides) == 2:
                (l1,u1,s1),(l2,u2,s2) = ranges
                # Two positive sides or neither, never split the pair.
                possible = {0} if l1 == l2 == 0 and u1 >= 0 and u2 >= 0 else set()
                possible.update(a*s1+b*s2 for a in range(max(1,l1),u1+1)
                                for b in range(max(1,l2),u2+1) if a*s1+b*s2 <= r.total)
                if not possible:
                    findings.append(Finding('JCC_PAIRING', f'{r.school}: fixed positions in {sides[0].jcc_group} cannot be completed as a paired JCC within the available positions and school limits.',
                        'Review draft reservations or add an eligible counterpart position; keep all surviving released positions unchanged.', [r.school], [c.name for c in sides]))
            else:
                raise ValueError('Invalid JCC group')
            options.append(possible)
        if fixed_errors or fixed_people > r.total:
            findings.append(Finding('FIXED_SCHOOL_LIMIT', f'{r.school}: fixed assignments exceed an eligibility, representation, capacity or delegation-size limit.',
                'Review draft reservations and confirmed registration changes. Never remove a released position without formal surrender.', [r.school], fixed_errors))
        def pack(choices):
            reachable = {0}
            for possible in choices:
                reachable = {a+b for a in reachable for b in possible if a+b <= r.total}
            return reachable
        reachable = pack(options)
        if r.total not in reachable:
            independent = pack(independent_options)
            if r.total in independent:
                findings.append(Finding('JCC_PACKING', f'{r.school}: its exact total fits individual committee positions in isolation but cannot fit when JCC sides must be paired.',
                    'Consider an eligible non-JCC position, additional paired capacity, or an approved change in demand. Do not waive JCC pairing.', [r.school]))
            elif r.total % 2 and all(c.delegates_per_position==2 for c in conf.committees if r.quotas[c.category]):
                findings.append(Finding('DOUBLE_PARITY', f'{r.school}: an odd delegation of {r.total} cannot fit exclusively in double-delegation positions.',
                    'Consider an eligible single-delegate position or a school-confirmed change to an even delegation size.', [r.school]))
            if reachable:
                best = max(reachable)
                message = f'{r.school}: requests {r.total} people; at most {best} can be placed without exceeding its total even in isolation, given eligible committees, fixed seats, school caps, whole positions and JCC pairing.'
            else:
                message = f'{r.school}: no delegation size at or below {r.total} fits its fixed positions and structural rules, even in isolation.'
            findings.append(Finding('SCHOOL_PACKING', message,
                'Review eligible capacity, per-school position limits and whole-position sizes; consider approved changes only. This check does not account for competition for remaining seats.', [r.school], [c.name for c in conf.committees if r.quotas[c.category]]))
    return findings


# These extra calculations are for explaining infeasibility, not for producing a partially valid
# allocation to send to schools.
def diagnose(conf, schools, *, locked_counts=None, reserved_counts=None, time_limit=10.0):
    """Call only after structural infeasibility is proven; bounded extra work.

    Assumption core identifies a sufficient conflicting set of full school
    demands while all other rules/fixed seats remain enforced. Not necessarily
    smallest or unique. Partial model minimizes missing delegates, not edits.
    """
    from ortools.sat.python import cp_model
    if not isfinite(time_limit) or time_limit <= 0:
        raise ValueError('Diagnostic time limit must be positive and finite')
    deadline = monotonic()+time_limit
    schools = list(schools)
    bounds = combined_counts(locked_counts, reserved_counts)
    report = Diagnosis(findings=static_findings(conf,schools,locked_counts=locked_counts,reserved_counts=reserved_counts))
    def run(model, budget):
        remaining = min(budget, deadline-monotonic())
        if remaining <= 0:
            return 'NOT_RUN', None
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = remaining
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = 42
        status = solver.solve(model)
        return solver.status_name(status), solver
    # A separate counterfactual removes ONLY draft reservations, not locks.
    if reserved_counts:
        model, _, _, _ = build_model(conf, schools=schools, locked_counts=locked_counts)
        report.reservation_test, _ = run(model, time_limit/4)
        if report.reservation_test in ('OPTIMAL','FEASIBLE'):
            report.findings.append(Finding('RESERVATIONS_CONFLICT', 'A complete allocation exists when all draft reservations are removed and surviving release locks are retained.',
                'Review draft reservations. Removing all of them is one verified remedy; a smaller subset may suffice.'))
        elif report.reservation_test == 'INFEASIBLE':
            report.notes.append('Removing all draft reservations alone is insufficient; other structural conflicts remain.')
    assumptions = {}
    model, _, _, _ = build_model(conf, schools=schools, locked_counts=bounds, demand_assumptions=assumptions)
    report.conflict_status, solver = run(model, time_limit/3)
    if report.conflict_status == 'INFEASIBLE':
        core = solver.sufficient_assumptions_for_infeasibility()
        report.conflict_schools = [assumptions[i] for i in core]
        if report.conflict_schools:
            report.notes.append('Conflict schools are a sufficient set of full-delegation demands that cannot coexist under current structural rules and fixed seats; not necessarily a smallest or unique set. These schools are not necessarily at fault.')
        else:
            report.notes.append('Fixed seats and structural rules conflict even without requiring full school demand.')
    # Counterfactual: keep all hard rules except full demand, which is now <=.
    model, _, x, _ = build_model(conf, schools=schools, locked_counts=bounds, partial=True)
    missing = sum(r.total for r in schools) - sum(c.delegates_per_position*x[r.school,c.name] for r in schools for c in conf.committees)
    model.minimize(missing)
    report.shortfall_status, solver = run(model, time_limit)
    if report.shortfall_status in ('OPTIMAL','FEASIBLE'):
        value = int(solver.value(missing))
        report.unassigned_upper_bound = value
        report.unassigned_lower_bound = max(1, min(value, ceil(solver.best_objective_bound - 1e-6)))
        report.example_shortfalls = {r.school: n for r in schools if (n := r.total-sum(c.delegates_per_position*solver.value(x[r.school,c.name]) for c in conf.committees)) > 0}
        if report.shortfall_status == 'OPTIMAL':
            report.minimum_unassigned = value
        report.notes.append('Shortfall is a hypothetical minimum (or bounded estimate) of unplaced people with current capacity, eligibility, pairing, caps and fixed seats. It is not a released partial assignment, a recommendation to cut particular schools, or a proof of the minimum number of configuration edits.')
    elif report.shortfall_status == 'INFEASIBLE':
        report.notes.append('Even allowing unplaced delegates cannot satisfy fixed-seat and structural constraints.')
    if report.conflict_status in ('UNKNOWN','NOT_RUN') or report.shortfall_status in ('UNKNOWN','NOT_RUN'):
        report.notes.append('Some diagnostic searches did not finish within their extra time budget; no additional proof is claimed.')
    return report


def safe_diagnose(conf, schools, **kwargs):
    """Do not mask a proven solver failure if auxiliary diagnosis itself fails."""
    try:
        return diagnose(conf, schools, **kwargs)
    except Exception as exc:
        try:
            findings = static_findings(conf, schools, locked_counts=kwargs.get('locked_counts'), reserved_counts=kwargs.get('reserved_counts'))
        except Exception:
            findings = []
        return Diagnosis(findings=findings, notes=[f'Additional diagnosis unavailable ({type(exc).__name__}: {exc}). Original infeasibility proof is unchanged.'])


def print_diagnostics(report):
    if report is None:
        return
    print('\nINFEASIBILITY DIAGNOSTICS — no assignments or changes authorized')
    for finding in report.findings:
        print(f'[{finding.code}] {finding.explanation}')
        print('  Consider:', finding.suggestion)
        if finding.schools and len(finding.schools)>1:
            print('  Schools:', ', '.join(finding.schools))
    print('Conflict search:', report.conflict_status)
    if report.conflict_schools:
        print('Sufficient conflicting school demands:', ', '.join(report.conflict_schools))
    print('Shortfall search:', report.shortfall_status)
    if report.minimum_unassigned is not None:
        print('Proven minimum unplaced delegates under current structural rules:', report.minimum_unassigned)
    elif report.unassigned_upper_bound is not None:
        print('Unplaced delegates bound:', report.unassigned_lower_bound, 'to', report.unassigned_upper_bound)
    if report.reservation_test != 'NOT_APPLICABLE':
        print('Feasibility without draft reservations:', report.reservation_test)
    for note in report.notes:
        print('NOTE:', note)
    print('Review and approve changes separately; no rules or release locks were relaxed in the actual allocation.')


def main():
    from .ingestion import load_conference
    from .validation import validate
    from .optimizer import solve
    p = argparse.ArgumentParser(description='Read-only diagnostic sandbox for initial or simultaneous allocations')
    p.add_argument('workbook',type=Path)
    p.add_argument('--scope',choices=('initial','all'),default='initial')
    p.add_argument('--demo-overcapacity',action='store_true',help='Artificially increase first school demand in memory only')
    p.add_argument('--time-limit',type=float,default=30)
    p.add_argument('--json',action='store_true',help='Print machine-readable result')
    a=p.parse_args()
    try:
        conf,errors,warnings=validate(load_conference(a.workbook))
        if errors:
            raise ValueError('; '.join(errors))
        if a.demo_overcapacity:
            r=select_registrations(conf,a.scope)[0]
            extra=max(1, sum(c.capacity for c in conf.committees)-sum(s.total for s in select_registrations(conf,a.scope))+1)
            changed=r.model_copy(update={'total':r.total+extra,'crisis':r.crisis+extra})
            conf=conf.model_copy(update={'registrations':[changed if s.school==r.school else s for s in conf.registrations]})
        result=solve(conf,a.scope,a.time_limit)
        if a.json:
            print(json.dumps({'status':result.status,'demo':a.demo_overcapacity,'diagnostics':result.diagnostics.to_dict() if result.diagnostics else None},indent=2))
        else:
            if a.demo_overcapacity:
                print('DEMO: artificial overcapacity; source workbook unchanged.')
            print('Solver status:',result.status)
            print_diagnostics(result.diagnostics)
            if result.status not in ('OPTIMAL','FEASIBLE','INFEASIBLE'):
                print('No solution established; not proof of infeasibility.')
        return 0 if result.status in ('OPTIMAL','FEASIBLE') else 2 if result.status=='INFEASIBLE' else 3
    except (ValueError,OSError,KeyError,StopIteration) as exc:
        print('ERROR:',exc)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
