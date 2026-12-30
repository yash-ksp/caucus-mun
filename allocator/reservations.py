"""Explicit administrator-approved draft position reservations (CSV).

A reservation fixes a whole position for a school, not extra delegate demand.
Existing released positions are immutable. Only newly available positions can
be reserved. No interpretation of free-text comments occurs here.
"""
import csv
from collections import Counter

HEADERS = ['Position ID', 'School', 'Reason']


def read_reservations(path):
    with open(path, newline='', encoding='utf-8-sig') as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != HEADERS:
            raise ValueError('Reservations CSV must have headers: ' + ', '.join(HEADERS))
        records = []
        for line, row in enumerate(reader, 2):
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f'Malformed reservation CSV row {line}')
            if not any(v.strip() for v in row.values()):
                continue
            records.append({k: row[k].strip() for k in HEADERS})
        return records


# These are manual pins for individual positions, not new released assignments. They still have
# to fit all of the conference rules when we recalculate.
def reservation_owners(conf, schools, prior, records):
    """Check explicit reservations against scope, released positions and local bounds."""
    from .lifecycle import inventory, counts_from_owners
    if not isinstance(records, list):
        raise ValueError('Reservations must be a list')
    if records and conf.rules.get('Manual draft changes') != 'Allowed':
        raise ValueError('Manual draft changes are not allowed')
    positions = {p.id: p for p in inventory(conf)}
    regs = {r.school: r for r in schools}
    committees = {c.name: c for c in conf.committees}
    new = {}
    for row in records:
        if not isinstance(row, dict) or set(row) != set(HEADERS) or any(
                not isinstance(v, str) or not v.strip() or v != v.strip() for v in row.values()):
            raise ValueError('Each reservation requires a position ID, school and reason')
        pid, school = row['Position ID'], row['School']
        if pid not in positions:
            raise ValueError(f'Unknown position ID: {pid}')
        if pid in prior:
            raise ValueError(f'Position already locked: {pid} ({prior[pid]})')
        if pid in new:
            raise ValueError(f'Duplicate reservation: {pid}')
        if school not in regs:
            raise ValueError(f'School not active in this draft: {school}')
        if not regs[school].quotas[positions[pid].category]:
            raise ValueError(f'{school}: reservation in excluded category {positions[pid].category}')
        new[pid] = school
    if not new:
        return new
    combined = dict(prior, **new)
    counts = counts_from_owners(conf, combined)
    for (school, committee), count in counts.items():
        if count > committees[committee].max_positions_per_school:
            raise ValueError(f'{school}: reservation exceeds representation limit in {committee}')
    people = Counter()
    for pid, school in combined.items():
        people[school] += positions[pid].seats
    for school, total in people.items():
        if total > regs[school].total:
            raise ValueError(f'{school}: reserved/locked seats exceed delegation total')
    # The full optimizer enforces JCC pairing and all other coupled constraints.
    return new


def add_reservation_report(wb, records):
    from .reporting import _table
    if not records:
        return
    _table(wb, 'Manual Reservations', HEADERS,
           [[r[k] for k in HEADERS] for r in records], [20, 32, 85])
    for row in wb['Draft Overview'].iter_rows(min_row=2):
        if row[0].value == 'Limitations':
            row[1].value = str(row[1].value).replace(' and manual reservations NOT applied', ' NOT applied') + ' Explicit manual reservations applied and listed separately.'
