"""Persist explicit review decisions, never execute free-text proposals."""
from .special_requests import validate_requests, hard_errors, soft_penalty, add_report


def review_rows(base, previous, supplied):
    """A supplied file is a complete review register, not a delta.

    Omitted argument carries decisions forward; previously recorded IDs cannot
    disappear silently. Change status to Rejected to retire a request.
    """
    # No supplied review file means keep the previous decisions. It does not mean that every
    # school has withdrawn its special requests.
    rows = list(previous if supplied is None else supplied)
    validate_requests(base, rows)
    old = {r['Request ID']: r for r in previous}
    new = {r['Request ID']: r for r in rows}
    if old.keys() - new.keys():
        raise ValueError('Previous request IDs missing; retain rows and explicitly reject retired requests')
    for rid, row in old.items():
        if new[rid]['School'] != row['School']:
            raise ValueError(f'{rid}: request school cannot change')
        if new[rid] != row and new[rid]['Status'] != 'Pending' and not new[rid]['Reason'].strip():
            raise ValueError(f'{rid}: revised decision requires a reason')
    return rows


# A withdrawn school can still have old requests in the history. They just no longer affect this
# calculation.
def active_requests(base, schools, rows):
    names = {r.school for r in schools}
    return [r for r in validate_requests(base, rows) if r.school in names]


def saved_fields(rows, result):
    if not rows:
        return {}
    if type(result.soft_deviation) is not int or type(result.soft_proven) is not bool:
        raise ValueError('Missing special request solver metadata')
    return {'requests': rows, 'request_proof': {'soft_deviation': result.soft_deviation,
                                               'soft_proven': result.soft_proven}}


def verify_requests(base, conf, schools, data, result):
    rows = data.get('requests', [])
    if not isinstance(rows, list):
        raise ValueError('Invalid saved request register')
    active = active_requests(base, schools, rows)
    errors = hard_errors(conf, result.allocations, active)
    if errors:
        raise ValueError('; '.join(errors))
    if not rows:
        if 'request_proof' in data:
            raise ValueError('Unexpected request proof without register')
        return result
    proof = data.get('request_proof', {})
    gap = soft_penalty(conf, result.allocations, active)
    if (type(proof.get('soft_deviation')) is not int or proof['soft_deviation'] != gap
            or type(proof.get('soft_proven')) is not bool):
        raise ValueError('Saved special request deviation or proof disagrees with allocation')
    if (result.quality_proven or result.ties_completed or result.status == 'OPTIMAL') and not proof['soft_proven']:
        raise ValueError('Inconsistent special request optimization stages')
    if gap == 0 and not proof['soft_proven']:
        raise ValueError('Zero soft deviation must be proven')
    result.soft_deviation = gap
    result.soft_proven = proof['soft_proven']
    return result


def add_state_report(wb, base, conf, schools, result, rows, limitations):
    if rows:
        add_report(wb, conf, schools, result, rows, validate_requests(base, rows))
    for cells in wb['Draft Overview'].iter_rows(min_row=2):
        if cells[0].value == 'Limitations':
            cells[1].value = limitations
