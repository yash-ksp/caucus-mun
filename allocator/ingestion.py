"""Read literal workbook inputs; reject accidental structural edits before allocation."""
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from .models import Committee, Registration, Change, RegistrationPhase, AllocationRound

MAX_UNCOMPRESSED = 100 * 1024 * 1024
MAX_ROWS = 20_000


def aliases(model):
    return tuple(f.alias for f in model.model_fields.values())


def literal(cell, sheet):
    if cell.data_type in ('f', 'e'):
        raise ValueError(f'{sheet}!{cell.coordinate}: use a literal input value, not a formula or spreadsheet error. Paste values only.')
    return cell.value


def read_table(sheet, headers):
    width = len(headers)
    rows = sheet.iter_rows(max_col=width)
    first = next(rows, ())
    actual = tuple(c.value for c in first)
    # Someone deleting or moving a column in Excel is a fairly easy mistake to make. It is safer
    # to stop here than to read the wrong values as rankings or comments.
    if actual != tuple(headers):
        raise ValueError(f'{sheet.title}: input column headers must match the template in order. Expected: {", ".join(headers)}. Restore the missing, renamed or moved columns.')
    # Ignore entirely empty rows, not rows where just the school name is missing. Those should
    # go through validation and produce an error.
    records = []
    for number, row in enumerate(rows, 2):
        if number > MAX_ROWS:
            raise ValueError(f'{sheet.title}: too many rows; remove excess formatting/blank rows or split the conference.')
        values = [literal(c, sheet.title) for c in row]
        if any(v not in (None, '') for v in values):
            records.append(dict(zip(headers, values)))
    return records


def read_section(rows, header, width):
    # Kept for the optional Sheets adapter as well.
    matches = [i for i,row in enumerate(rows) if row and row[0] == header]
    if len(matches) != 1:
        raise ValueError(f'Conference Setup: expected exactly one {header} section')
    start = matches[0]
    headers = rows[start][:width]
    records = []
    for row in rows[start+1:]:
        if not row or row[0] in (None, ''):
            if any(v not in (None, '') for v in row[1:width]):
                raise ValueError(f'Conference Setup: missing name in {header} section')
            break
        records.append(dict(zip(headers, row[:width])))
    return records


def setup_section(cells, headers):
    rows = [tuple(c.value for c in r) for r in cells]
    matches = [i for i,r in enumerate(rows) if r[0] == headers[0]]
    if len(matches) != 1 or rows[matches[0]][:len(headers)] != tuple(headers):
        raise ValueError(f'Conference Setup: invalid, missing or duplicate {headers[0]} section header')
    start = matches[0]
    records = read_section(rows, headers[0], len(headers))
    for row in cells[start+1:start+1+len(records)]:
        # The third rules column is explanatory text, not a setting.
        for c in row[:2 if headers[0] == 'Rule' else len(headers)]:
            literal(c, 'Conference Setup')
    # If a blank line interrupts the section, do not silently lose data below it.
    for row in rows[start+1+len(records):]:
        if row[0] in ('Registration type','Round name','Rule') or (isinstance(row[0], str) and (' / ' in row[0] or row[0].startswith('HOW TO EDIT'))):
            break
        if row[0] not in (None,'') and any(v not in (None,'') for v in row[1:len(headers)]):
            raise ValueError(f'Conference Setup: unexpected data after a blank row in {headers[0]}; keep section rows together')
    return records


def load_conference(path):
    # Excel workbooks are ZIP files underneath. Check the expanded size before asking openpyxl
    # to read them.
    try:
        with ZipFile(path) as archive:
            info = archive.infolist()
            if len(info) > 10_000 or sum(x.file_size for x in info) > MAX_UNCOMPRESSED:
                raise ValueError('Workbook exceeds the local safety limit (100 MiB expanded). Remove unused sheets and formatting.')
        # Formula cells in input ranges are rejected, not silently read as empty
        # or stale cached values. Formula columns outside those ranges are ignored.
        wb = load_workbook(path, read_only=True, data_only=False)
        try:
            required = ('Conference Setup','Committees','Registrations','Changes')
            missing = [s for s in required if s not in wb.sheetnames]
            if missing:
                raise ValueError('Missing workbook tabs: '+', '.join(missing))
            setup = []
            for i,row in enumerate(wb['Conference Setup'].iter_rows(max_col=6), 1):
                if i > MAX_ROWS:
                    raise ValueError('Conference Setup: too many rows')
                setup.append(row)
            details = {}
            for key in ('Conference name','Registration timezone'):
                found = [r[1] for r in setup if r[0].value == key]
                if len(found) != 1:
                    raise ValueError(f'Conference Setup: expected exactly one {key}')
                details[key] = literal(found[0], 'Conference Setup')
            return {'details':details,
                'phases':setup_section(setup, aliases(RegistrationPhase)),
                'rounds':setup_section(setup, aliases(AllocationRound)),
                'rules':setup_section(setup, ('Rule','Current choice','What this means')),
                'committees':read_table(wb['Committees'],aliases(Committee)),
                'registrations':read_table(wb['Registrations'],aliases(Registration)),
                'changes':read_table(wb['Changes'],aliases(Change))}
        finally:
            wb.close()
    except (BadZipFile, InvalidFileException, ParseError, KeyError, OSError, TypeError) as exc:
        raise ValueError(f'Cannot read Excel workbook. Select an intact .xlsx or .xlsm file: {exc}') from exc
