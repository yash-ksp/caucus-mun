"""Validate workbook inputs before optimization; never edit the source workbook."""
import argparse
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pydantic import ValidationError
from .ingestion import load_conference
from .models import (Conference, Committee, Registration, RegistrationPhase,
                     AllocationRound, Change, CATEGORIES)


# Use this only to compare identities. For example an extra space in a school name should not
# create another school, but the original spelling is still needed in saved assignments.
def identity_key(value):
    # Compare names conservatively; never rewrite stored identifiers or fingerprints.
    value = unicodedata.normalize("NFKC", value)
    value = "".join(c for c in value if unicodedata.category(c) != "Cf")
    return " ".join(value.split()).casefold()


# Reading a workbook and checking that it makes sense are two different jobs. This function
# handles the second part, including checks that depend on more than one row.
def validate(raw):
    errors, warnings = [], []
    parsed = {}
    for key, model in [('committees', Committee), ('registrations', Registration),
                       ('phases', RegistrationPhase), ('rounds', AllocationRound), ('changes', Change)]:
        parsed[key] = []
        for i, row in enumerate(raw[key], 1):
            # The registration form and the preference form may arrive weeks apart.
            # Missing counts are not the same thing as a request for zero seats.
            if key == 'registrations':
                fields = ('Crisis requested', 'GA requested', 'Spec/JCC requested')
                missing = [name for name in fields if row.get(name) is None or
                           (isinstance(row.get(name), str) and not row[name].strip())]
                if missing:
                    school = row.get('School name') or f'registration record {i}'
                    errors.append(f'{school}: Missing category counts ({", ".join(missing)}). '
                                  'Complete the preference form in columns E:G. Enter 0 only for an '
                                  'explicit category exclusion. Do not upload incomplete rows.')
                    continue
            try:
                parsed[key].append(model.model_validate(row))
            except ValidationError as exc:
                for issue in exc.errors():
                    field = '.'.join(map(str, issue['loc'])) or 'record'
                    errors.append(f'{key} record {i}: {field}: {issue["msg"]}')
    rules = {}
    for row in raw['rules']:
        name, value = row.get('Rule'), row.get('Current choice')
        if not name or not value:
            errors.append('Allocation rule has a missing name or choice')
        elif name in rules:
            errors.append(f'Duplicate rule: {name}')
        else:
            rules[name] = str(value)
    try:
        conf = Conference(name=raw['details'].get('Conference name'),
                          timezone=raw['details'].get('Registration timezone'),
                          rules=rules, **parsed)
        ZoneInfo(conf.timezone)
    except (ValidationError, ZoneInfoNotFoundError, ValueError) as exc:
        errors.append(f'Conference setup: {exc}')
        return None, errors, warnings

    def unique(values, label):
        for value, count in Counter(values).items():
            if count > 1:
                errors.append(f'Duplicate {label}: {value}')

    for key in ('committees', 'registrations', 'phases', 'rounds'):
        if not parsed[key]:
            errors.append(f'No {key} provided')
    unique((identity_key(c.name) for c in conf.committees), 'committee')
    unique((identity_key(r.school) for r in conf.registrations), 'school')
    unique((identity_key(p.name) for p in conf.phases), 'registration phase')
    unique((identity_key(r.name) for r in conf.rounds), 'allocation round')
    unique((r.order for r in conf.rounds), 'round order')
    if sum(c.capacity for c in conf.committees) > 100_000:
        errors.append('Conference capacity exceeds the local safety limit of 100,000 delegates')
    if sum(r.total for r in conf.registrations) > 100_000:
        errors.append('Registered demand exceeds the local safety limit of 100,000 delegates')
    if len(conf.registrations) * len(conf.committees) > 100_000:
        errors.append('Conference exceeds the local safety limit of 100,000 school/committee combinations')
    rounds = {r.name: r for r in conf.rounds}
    phases = sorted(conf.phases, key=lambda p: p.start)
    for i, p in enumerate(phases):
        if p.round_name not in rounds:
            errors.append(f'{p.name}: unknown allocation round {p.round_name}')
        elif rounds[p.round_name].planned_date < p.end:
            errors.append(f'{p.name}: allocation date is before phase ends')
        if i and p.start <= phases[i-1].end:
            errors.append(f'Overlapping registration phases: {phases[i-1].name}, {p.name}')

    groups = defaultdict(list)
    eligible = {cat: set() for cat in CATEGORIES}
    for c in conf.committees:
        if c.jcc_group:
            groups[c.jcc_group].append(c)
            if c.category != 'Spec/JCC':
                errors.append(f'{c.name}: JCC must be in Spec/JCC')
            eligible[c.category].add(c.jcc_group.casefold())
        else:
            eligible[c.category].add(c.name.casefold())
    for name, sides in groups.items():
        if len(sides) != 2:
            errors.append(f'JCC {name}: expected two sides, found {len(sides)}')
    unique((identity_key(c.name) for c in conf.committees if not c.jcc_group), 'ranking target')
    unique((identity_key(name) for name in groups), 'JCC group')
    for name in groups:
        if any(identity_key(c.name) == identity_key(name) and not c.jcc_group for c in conf.committees):
            errors.append(f'JCC name collides with committee name: {name}')

    schools = {r.school.casefold(): r for r in conf.registrations}
    for r in conf.registrations:
        if not any(p.start <= r.timestamp.date() <= p.end for p in phases):
            errors.append(f'{r.school}: registration timestamp outside all phases')
        for cat, names in r.rankings.items():
            folded = [n.casefold() for n in names]
            if len(set(folded)) != len(folded):
                errors.append(f'{r.school}: duplicate ranking in {cat}')
            for name in names:
                if name.casefold() not in eligible[cat]:
                    errors.append(f'{r.school}: unknown {cat} ranking {name!r}')
            if r.quotas[cat] == 0 and names:
                warnings.append(f'{r.school}: rankings in excluded category {cat}; not eligible')
    for change in conf.changes:
        school = schools.get(change.school.casefold())
        if school is None:
            errors.append(f'Change references unknown school: {change.school}')
        elif change.timestamp < school.timestamp:
            errors.append(f'{change.school}: change predates registration')
        if change.kind == 'Add delegates' and not any(p.start <= change.timestamp.date() <= p.end for p in phases):
            errors.append(f'{change.school}: addition timestamp outside registration phases')

    active = [r for r in conf.registrations if r.status == 'Confirmed']
    capacity = sum(c.capacity for c in conf.committees)
    demand = sum(r.total for r in active)
    if demand > capacity:
        warnings.append(f'Baseline demand exceeds total capacity by {demand-capacity} people')
    for cat in CATEGORIES:
        wanted = sum(r.quotas[cat] for r in active)
        available = sum(c.capacity for c in conf.committees if c.category == cat)
        if wanted > available:
            warnings.append(f'{cat}: baseline demand exceeds capacity by {wanted-available}; reallocation may be necessary')
    if any(r.comments for r in active):
        warnings.append('Registration comments need administrator review; no constraints extracted yet')
    if any(c.status == 'Confirmed' for c in conf.changes):
        warnings.append('Confirmed changes exist; baseline validation does not apply them')
    return (None if errors else conf), errors, warnings


def main():
    parser = argparse.ArgumentParser(description='Validate conference input workbook')
    parser.add_argument('workbook', type=Path)
    args = parser.parse_args()
    try:
        conf, errors, warnings = validate(load_conference(args.workbook))
    except (OSError, KeyError, StopIteration, ValueError) as exc:
        print(f'ERROR: Could not read workbook: {exc}')
        return 1
    print('CONFERENCE INPUT VALIDATION')
    for msg in errors:
        print(f'ERROR: {msg}')
    for msg in warnings:
        print(f'WARNING: {msg}')
    print(f'\n{len(errors)} error(s), {len(warnings)} warning(s)')
    if conf is not None:
        print(f'PASS: {len(conf.committees)} committees, {len(conf.registrations)} registrations, '
              f'{len(conf.phases)} phases, {len(conf.rounds)} rounds, {len(conf.changes)} changes')
        print('Input checks only; allocation feasibility has not been tested.')
    return int(bool(errors))


if __name__ == '__main__':
    raise SystemExit(main())
