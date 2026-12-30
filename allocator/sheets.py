"""Google Sheets bridge: read validated inputs, publish pending review and initial drafts.

No release, real-time triggers, registration amendments or saved-lock management here.
Only the named spreadsheet is accessed. All writes add new tabs atomically.
"""
import argparse
from datetime import date, datetime, timedelta
import math
from pathlib import Path
import re
from urllib.parse import urlparse

from .ingestion import read_section
from .models import Committee, Registration, Change, RegistrationPhase, AllocationRound
from .validation import validate
from .lifecycle import fingerprint, check_supported
from .request_nlp import extract
from .special_requests import HEADERS, validate_requests, hard_errors, add_report
from .optimizer import select_registrations
from .quality import solve_quality
from .reporting import build_report

SCOPE = 'https://www.googleapis.com/auth/spreadsheets'
DEFAULT_KEY = Path.home() / '.config/conference-allocator/service_account.json'
INPUTS = [('Conference Setup', 'A:F'), ('Committees', 'A:G'),
          ('Registrations', 'A:L'), ('Changes', 'A:I')]
REVIEW_TITLE = 'Request Review'
EPOCH = datetime(1899, 12, 30)


def spreadsheet_id(value):
    if '://' in value:
        u = urlparse(value)
        if u.scheme != 'https' or u.netloc != 'docs.google.com':
            raise ValueError('Provide a Google Sheets URL or spreadsheet ID')
        m = re.match(r'^/spreadsheets/d/([A-Za-z0-9_-]+)(?:/|$)', u.path)
        if not m:
            raise ValueError('Invalid spreadsheet URL')
        value = m.group(1)
    if not re.fullmatch(r'[A-Za-z0-9_-]+', value):
        raise ValueError('Invalid spreadsheet ID')
    return value


def a1(title, columns):
    return "'" + title.replace("'", "''") + "'!" + columns


def pad(row, width):
    return tuple(None if v == '' else v for v in (list(row) + [None]*width)[:width])


def aliases(model):
    return [field.alias for field in model.model_fields.values()]


def sheet_date(value, *, day_only=False):
    # Sheets' serial numbers are local wall times in spreadsheet timezone.
    # Explicit ISO strings are also accepted; never guess a locale-specific date.
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise ValueError('Invalid date serial')
        value = EPOCH + timedelta(milliseconds=round(value * 86400000))
    elif isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError('Use a date cell or an ISO date/timestamp') from exc
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, datetime.min.time())
    if not isinstance(value, datetime) or value.tzinfo is not None:
        raise ValueError('Use a local date/timestamp, without a UTC offset')
    if day_only:
        if value.time() != datetime.min.time():
            raise ValueError('Expected a date without a time component')
        return value.date()
    return value


def table(rows, headers, label):
    if not rows or list(pad(rows[0], len(headers))) != list(headers):
        raise ValueError(f'{label}: input headers do not match the conference template')
    records = []
    for row in rows[1:]:
        values = pad(row, len(headers))
        if any(v is not None for v in values):
            records.append(dict(zip(headers, values)))
    return records


def section(rows, headers):
    matches = [r for r in rows if r[0] == headers[0]]
    if len(matches) != 1 or list(matches[0][:len(headers)]) != list(headers):
        raise ValueError(f'Conference Setup: invalid or missing {headers[0]} section')
    return read_section(rows, headers[0], len(headers))


def parse_inputs(values):
    if len(values) != 4:
        raise ValueError('Expected four input ranges')
    setup = [pad(r, 6) for r in values[0]]
    detail_keys = ('Conference name', 'Registration timezone')
    details = {}
    for key in detail_keys:
        found = [r[1] for r in setup if r[0] == key]
        if len(found) != 1:
            raise ValueError(f'Conference Setup: expected exactly one {key}')
        details[key] = found[0]
    raw = dict(details=details, phases=section(setup, aliases(RegistrationPhase)),
               rounds=section(setup, aliases(AllocationRound)),
               rules=section(setup, ['Rule', 'Current choice', 'What this means']),
               committees=table(values[1], aliases(Committee), 'Committees'),
               registrations=table(values[2], aliases(Registration), 'Registrations'),
               changes=table(values[3], aliases(Change), 'Changes'))
    for key, fields, day_only in [('phases', ('Starts (inclusive)', 'Ends (inclusive)'), True),
                                  ('rounds', ('Planned allocation date',), True),
                                  ('registrations', ('Registration timestamp',), False),
                                  ('changes', ('Request timestamp',), False)]:
        for i, row in enumerate(raw[key], 1):
            for field in fields:
                try:
                    row[field] = sheet_date(row[field], day_only=day_only)
                except (ValueError, OverflowError, TypeError) as exc:
                    raise ValueError(f'{key} record {i}: {field}: {exc}') from exc
    conf, errors, warnings = validate(raw)
    if errors:
        raise ValueError('; '.join(errors))
    return conf, warnings


def metadata(book):
    return book.fetch_sheet_metadata(params={'fields': 'properties(timeZone),sheets(properties(sheetId,title))'})


# Optional live Sheets connection. The normal local application can run without Google
# credentials.
def read_live(book, *, review_title=None):
    meta = metadata(book)
    names = {s['properties']['title'] for s in meta['sheets']}
    inputs = INPUTS + ([(review_title, 'A:J')] if review_title else [])
    missing = [title for title, _ in inputs if title not in names]
    if missing:
        raise ValueError('Missing spreadsheet tabs: ' + ', '.join(missing))
    result = book.values_batch_get([a1(title, cols) for title, cols in inputs], params={
        'majorDimension':'ROWS', 'valueRenderOption':'UNFORMATTED_VALUE',
        'dateTimeRenderOption':'SERIAL_NUMBER'})
    values = [v.get('values', []) for v in result['valueRanges']]
    if len(values) != len(inputs):
        raise ValueError('Incomplete Google Sheets response')
    conf, warnings = parse_inputs(values[:4])
    if meta['properties'].get('timeZone') != conf.timezone:
        raise ValueError(f'Spreadsheet time zone must match Conference Setup: {conf.timezone}. Set File > Settings > Time zone.')
    review = parse_review(conf, values[4]) if review_title else None
    return conf, warnings, review


def proposals(conf):
    return [p.row() for p in extract(conf)]


def parse_review(conf, values):
    records = table(values, HEADERS, 'Request Review')
    rows = [{k: '' if v is None else str(int(v)) if type(v) is float and v.is_integer() else str(v).strip()
             for k, v in row.items()} for row in records]
    approved = validate_requests(conf, rows)
    # Catch removed proposals, changed source comments, and changed school identities.
    # In this first bridge, new manually-authored requests are not supported.
    expected = {r['Request ID']: r['School'] for r in proposals(conf)}
    actual = {r['Request ID']: r['School'] for r in rows}
    if expected != actual:
        raise ValueError('Request review is stale or IDs/schools were edited. Create a fresh review tab with --review-sheet; transfer decisions deliberately.')
    return rows


def cell(value):
    # Explicit stringValue prevents arbitrary comments from becoming formulas.
    if value is None:
        return {}
    if type(value) is bool:
        return {'userEnteredValue': {'boolValue': value}}
    if type(value) in (int, float) and math.isfinite(value):
        return {'userEnteredValue': {'numberValue': value}}
    return {'userEnteredValue': {'stringValue': str(value)}}


def safe_title(title):
    if not title or len(title) > 100 or re.search(r'[\[\]:*?/\\\x00-\x1f]', title):
        raise ValueError(f'Invalid tab name: {title!r}')
    return title


def new_tabs(book, tables, *, review_title=None):
    """One atomic Sheets batch: no clears, edits or deletes of existing tabs."""
    meta = metadata(book)
    existing = {s['properties']['title'] for s in meta['sheets']}
    used_ids = {s['properties']['sheetId'] for s in meta['sheets']}
    titles = [safe_title(title) for title, _ in tables]
    if len(set(t.casefold() for t in titles)) != len(titles) or set(t.casefold() for t in titles) & {t.casefold() for t in existing}:
        raise ValueError('Output tab already exists; choose a fresh --prefix or --review-sheet')
    requests = []
    for title, rows in tables:
        if not rows or not rows[0]:
            raise ValueError('Output table requires headers')
        width = len(rows[0])
        height = max(2, len(rows))
        if any(len(row) != width for row in rows):
            raise ValueError('Nonrectangular output table')
        sid = next(n for n in range(1, len(used_ids)+2) if n not in used_ids)
        used_ids.add(sid)
        grid = {'sheetId': sid, 'startRowIndex':0, 'endRowIndex':height,
                'startColumnIndex':0, 'endColumnIndex':width}
        requests.extend([
            {'addSheet': {'properties': {'sheetId':sid, 'title':title, 'gridProperties':{
                'rowCount':height, 'columnCount':width, 'frozenRowCount':1, 'hideGridlines':True}}}},
            {'updateCells': {'start': {'sheetId':sid, 'rowIndex':0, 'columnIndex':0},
                'rows':[{'values':[cell(v) for v in row]} for row in rows], 'fields':'userEnteredValue'}},
            {'repeatCell': {'range':grid, 'cell':{'userEnteredFormat':{'wrapStrategy':'WRAP','verticalAlignment':'TOP'}}, 'fields':'userEnteredFormat(wrapStrategy,verticalAlignment)'}},
            {'repeatCell': {'range':dict(grid,endRowIndex=1), 'cell':{'userEnteredFormat':{
                'backgroundColor':{'red':0.094,'green':0.243,'blue':0.314},
                'textFormat':{'bold':True,'foregroundColor':{'red':1,'green':1,'blue':1}}}},
                'fields':'userEnteredFormat(backgroundColor,textFormat)'}},
            {'setBasicFilter': {'filter': {'range':grid}}},
        ])
        for i, header in enumerate(rows[0]):
            w = 450 if header in ('Reason','Original comment','Value') else 220 if header in ('School','Committee','Character / country','Target','Metric') else 145
            requests.append({'updateDimensionProperties': {'range':{'sheetId':sid,'dimension':'COLUMNS','startIndex':i,'endIndex':i+1},'properties':{'pixelSize':w},'fields':'pixelSize'}})
        if title == review_title:
            for header, options in {'Status':['Pending','Approved','Rejected'],
                    'Relation':['Minimum','Maximum','Exact'], 'Unit':['People','Positions'],
                    'Strength':['Hard','Soft'], 'Target type':['Committee','JCC group','Category']}.items():
                i = rows[0].index(header)
                requests.append({'setDataValidation':{'range':dict(grid,startRowIndex=1,startColumnIndex=i,endColumnIndex=i+1),
                    'rule':{'condition':{'type':'ONE_OF_LIST','values':[{'userEnteredValue':v} for v in options]},'strict':True,'showCustomUi':True}}})
    book.batch_update({'requests':requests})
    return titles


def review_table(conf):
    rows = proposals(conf)
    validate_requests(conf, rows)
    return [HEADERS, *[[r[k] for k in HEADERS] for r in rows]]


def publish_review(book, title):
    if title.casefold() in {s['properties']['title'].casefold() for s in metadata(book)['sheets']}:
        raise ValueError('Review tab already exists; choose a fresh --review-sheet')
    conf, _, _ = read_live(book)
    rows = review_table(conf)
    current, _, _ = read_live(book)
    if fingerprint(current) != fingerprint(conf):
        raise ValueError('Input changed while preparing review; retry')
    new_tabs(book, [(title,rows)], review_title=title)
    return len(rows)-1


def draft_tables(conf, schools, result, rows, prefix):
    approved = validate_requests(conf, rows)
    active = [r for r in approved if r.school in {s.school for s in schools}]
    errors = hard_errors(conf, result.allocations, active)
    if errors:
        raise ValueError('; '.join(errors))
    # Reuse the tested report logic; no intermediate file is created.
    wb = build_report(conf, schools, result, 'initial')
    add_report(wb, conf, schools, result, rows, approved)
    overview = wb['Draft Overview']
    overview.append(['Input fingerprint', fingerprint(conf)])
    overview.append(['Review instructions','This is an initial-round preview. Editing these output tabs does not change allocations. No release or locks saved.'])
    output = []
    for source, suffix in [('Draft Overview','Overview'),('By Committee','Assignments'),('School Summary','Schools'),('Special Requests','Requests')]:
        output.append((safe_title(f'{prefix} - {suffix}'), [list(row) for row in wb[source].iter_rows(values_only=True)]))
    return output


# Read the input again before publishing because someone might have edited the shared
# spreadsheet while the solver was running.
def publish_draft(book, review_title, prefix, time_limit=60):
    names = {s['properties']['title'].casefold() for s in metadata(book)['sheets']}
    for suffix in ('Overview','Assignments','Schools','Requests'):
        if safe_title(f'{prefix} - {suffix}').casefold() in names:
            raise ValueError('Output tab already exists; choose a fresh --prefix')
    conf, _, rows = read_live(book, review_title=review_title)
    check_supported(conf)  # no confirmed changes or unsupported release policies
    schools = select_registrations(conf, 'initial')
    if not schools:
        raise ValueError('No confirmed registrations in the initial round')
    active = [r for r in validate_requests(conf, rows) if r.school in {s.school for s in schools}]
    result = solve_quality(conf, schools=schools, time_limit=time_limit, special_requests=active)
    if result.status not in ('OPTIMAL','FEASIBLE') or not result.allocations:
        return result, [], 0
    tables = draft_tables(conf, schools, result, rows, prefix)
    # Best-effort optimistic check; this is not a concurrent-edit transaction.
    current, _, current_rows = read_live(book, review_title=review_title)
    if fingerprint(current) != fingerprint(conf) or current_rows != rows:
        raise ValueError('Input or review changed during optimization; no tabs written. Retry.')
    titles = new_tabs(book, tables)
    return result, titles, sum(s.total for s in schools)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('spreadsheet',help='Google Sheets URL or ID')
    p.add_argument('action',choices=('validate','review','draft'))
    p.add_argument('--credentials',type=Path,default=DEFAULT_KEY)
    p.add_argument('--review-sheet',default=REVIEW_TITLE)
    p.add_argument('--prefix',default='Draft 01')
    p.add_argument('--time-limit',type=float,default=60)
    a = p.parse_args()
    try:
        import gspread
    except ImportError:
        print('ERROR: Install requirements-sheets.txt first.')
        return 1
    try:
        if not a.credentials.expanduser().is_file():
            raise ValueError('Service account JSON not found. Use --credentials or the documented default path.')
        gc = gspread.service_account(filename=str(a.credentials.expanduser()),scopes=[SCOPE])
        book = gc.open_by_key(spreadsheet_id(a.spreadsheet))
        if a.action == 'validate':
            conf, warnings, _ = read_live(book)
            confirmed = [r for r in conf.registrations if r.status=='Confirmed']
            print(f'Connected: {conf.name} | {conf.timezone}')
            print(f'Committees: {len(conf.committees)} | Confirmed schools: {len(confirmed)} | Registered delegates: {sum(r.total for r in confirmed)} | Capacity: {sum(c.capacity for c in conf.committees)}')
            for warning in warnings: print('WARNING:', warning)
            print('Input validation: PASS (no allocation or changes made)')
        elif a.action == 'review':
            count = publish_review(book, a.review_sheet)
            print(f'Created {a.review_sheet}: {count} pending proposals; zero approvals.')
        else:
            print('Initial round preview only; no release or state changes.')
            result, titles, people = publish_draft(book,a.review_sheet,a.prefix,a.time_limit)
            print('Solver status:',result.status)
            if not titles:
                from .diagnostics import print_diagnostics
                print_diagnostics(result.diagnostics)
                print('No draft tabs written.')
                return 2 if result.status=='INFEASIBLE' else 3
            print(f'Assigned delegates: {people} | Category reallocations: {result.moved}')
            print('Independent structure, inventory and hard-request checks: PASS')
            print('Created tabs:', ', '.join(titles))
        return 0
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
        print('ERROR:', exc)
        return 1
    except gspread.exceptions.GSpreadException as exc:
        print(f'Google Sheets access/write failed ({type(exc).__name__}). Check the spreadsheet ID, API enablement, sharing and output tab names.')
        return 1
    except Exception as exc:
        # Credential/network errors are not dumped (keys and tokens must stay private).
        print(f'Google Sheets operation failed ({type(exc).__name__}). Check your connection and credentials.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
