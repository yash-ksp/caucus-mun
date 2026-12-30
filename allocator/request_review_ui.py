"""Small review helpers for the local interface; all enforcement remains in the engine."""
from .special_requests import validate_requests
from .request_state import review_rows

FIELDS = ('Target type', 'Target', 'Relation', 'Quantity', 'Unit', 'Strength')


def readable_error(error, rows):
    message = str(error)
    for i, row in enumerate(rows, 1):
        prefix = row['Request ID'] + ':'
        if message.startswith(prefix):
            return f"Request {i} — {row['School']}: {message[len(prefix):].strip()}"
    return message


def apply_decision(conf, rows, request_id, decision, fields):
    """Apply a single decision atomically; invalid approvals leave rows untouched."""
    if decision not in ('Pending', 'Approved', 'Rejected'):
        raise ValueError('Choose a valid decision.')
    if request_id not in {r['Request ID'] for r in rows}:
        raise ValueError('Select a request first.')
    # Make a copy first. If the organizer tries approving a request without a quantity or
    # target, their last valid decisions should stay as they were.
    candidate = [dict(r) for r in rows]
    row = next(r for r in candidate if r['Request ID'] == request_id)
    row.update({k: str(fields.get(k, row[k])).strip() for k in FIELDS})
    row['Status'] = decision
    if decision == 'Approved':
        missing = [k for k in FIELDS if not row[k]]
        if missing:
            raise ValueError(f"{row['School']}: fill in {', '.join(missing)} before approving, or leave the request pending.")
    try:
        return review_rows(conf, rows, candidate)
    except ValueError as exc:
        raise ValueError(readable_error(exc, candidate)) from exc


def readiness(conf, row):
    """Describe whether the current fields can be approved, not whether intent is correct."""
    try:
        validate_requests(conf, [dict(row, Status='Approved')])
    except ValueError:
        return 'Needs clarification'
    return 'Ready to review'
