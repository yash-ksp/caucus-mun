"""Offline import of Google Forms CSV responses into a NEW conference workbook.

No Google authentication. Existing school registrations are never edited.
"""
import csv
import io
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook
from openpyxl.formula.translate import Translator
from .ingestion import load_conference
from .models import Registration
from .validation import validate, identity_key

QUESTIONS = (
    'School name', 'Total delegates', 'Crisis requested', 'GA requested',
    'Spec/JCC requested', 'Crisis rankings (best first)', 'GA rankings (best first)',
    'Spec/JCC rankings (best first)', 'Comments / concerns',
)
REQUIRED = ('Timestamp', *QUESTIONS[:5])
HEADERS = ('Timestamp', *QUESTIONS)
REG_HEADERS = tuple(f.alias for f in Registration.model_fields.values())


def parse_timestamp(text, date_format='US'):
    text = text.strip()
    # Forms normally exports local wall time without an offset. Do not guess
    # ambiguous day/month order or silently drop an explicit timezone offset.
    try:
        value = datetime.fromisoformat(text)
        if 'T' not in text and ' ' not in text:
            raise ValueError()
    except ValueError:
        date = '%m/%d/%Y' if date_format == 'US' else '%d/%m/%Y'
        for clock in ('%H:%M:%S', '%H:%M', '%I:%M:%S %p', '%I:%M %p'):
            try:
                value = datetime.strptime(text, date+' '+clock)
                break
            except ValueError:
                continue
        else:
            raise ValueError(f'Invalid timestamp {text!r}; check response spreadsheet locale and date format.') from None
    if value.tzinfo is not None:
        raise ValueError('Timestamp must be local conference time, without a timezone offset.')
    return value


# This reads a downloaded response file; it never needs access to the Google account. The
# selected date format is used rather than guessing between US and day-first dates.
def parse_responses(content, *, status='Pending', date_format='US'):
    if status not in ('Pending', 'Confirmed') or date_format not in ('US', 'Day first'):
        raise ValueError('Invalid import settings.')
    try:
        reader = csv.DictReader(io.StringIO(content.decode('utf-8-sig'), newline=''), strict=True)
        headers = reader.fieldnames or []
        if len(set(headers)) != len(headers):
            raise ValueError('Duplicate CSV column names.')
        missing = [h for h in REQUIRED if h not in headers]
        if missing:
            raise ValueError('Missing response columns: '+', '.join(missing))
        records = []
        seen = set()
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f'CSV row {reader.line_num}: wrong number of columns.')
            if not any(v.strip() for v in row.values()):
                continue
            try:
                record = Registration.model_validate({
                    **{h: row.get(h, '').strip() or None for h in QUESTIONS},
                    'Registration timestamp': parse_timestamp(row['Timestamp'], date_format),
                    'Status': status,
                })
                key = identity_key(record.school)
                if key in seen:
                    raise ValueError(f'Duplicate submission for {record.school}; keep one response before importing.')
                seen.add(key)
                records.append(record)
            except ValueError as exc:
                raise ValueError(f'CSV row {reader.line_num}: {exc}') from exc
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError(f'Cannot read response CSV: {exc}') from exc
    if not records:
        raise ValueError('No registration responses found.')
    return records


# Ignore administrative status and notes for duplicate detection; those can have changed since
# the original submission.
def same_submission(a, b):
    return a.model_dump(exclude={'status','admin_notes'}) == b.model_dump(exclude={'status','admin_notes'})


def convert(filename, workbook, responses, *, status='Pending', date_format='US'):
    """Return (new workbook bytes, added records, skipped names, warnings).

    Validate the entire combined workbook and check the saved result again.
    Original input bytes are not altered; output is macro-free .xlsx.
    """
    suffix = Path(filename).suffix.lower()
    if suffix not in ('.xlsx', '.xlsm') or not workbook:
        raise ValueError('Select a conference Excel workbook.')
    incoming = parse_responses(responses, status=status, date_format=date_format)
    with TemporaryDirectory() as tmp:
        src = Path(tmp)/('source'+suffix)
        src.write_bytes(workbook)
        raw = load_conference(src)
        existing = [Registration.model_validate(r) for r in raw['registrations']]
        known = {identity_key(r.school): r for r in existing}
        if len(known) != len(existing):
            raise ValueError('Duplicate schools in the existing workbook.')
        added, skipped = [], []
        for r in incoming:
            old = known.get(identity_key(r.school))
            if old is not None:
                if not same_submission(old, r):
                    raise ValueError(f'{r.school}: response differs from existing registration. Use Changes for an existing school; do not overwrite its registration.')
                if old.status != 'Confirmed' and status == 'Confirmed':
                    raise ValueError(f'{r.school}: existing registration is {old.status}, not Confirmed. Import will not silently change its status. Check the original registration before proceeding.')
                skipped.append(r.school)
            else:
                added.append(r)
        raw['registrations'] += [r.model_dump(by_alias=True) for r in added]
        expected, errors, warnings = validate(raw)
        if errors:
            raise ValueError('\n'.join(errors))
        book = load_workbook(src, keep_vba=False)
        try:
            sheet = book['Registrations']
            columns = {c.value: c.column for c in sheet[1] if c.value is not None}
            if not set(REG_HEADERS).issubset(columns):
                raise ValueError('Registration workbook headers do not match the template.')
            last = max((i for i in range(2, sheet.max_row+1)
                        if any(sheet.cell(i,columns[h]).value not in (None,'') for h in REG_HEADERS)), default=1)
            # The official template provides validation and check formulas to row 1000.
            if last + len(added) > 1000:
                raise ValueError('Registration template supports up to 999 registration rows.')
            for i,r in enumerate(added,last+1):
                for h,v in r.model_dump(by_alias=True).items():
                    c = sheet.cell(i,columns[h])
                    c.value = v
                    if isinstance(v,str):
                        c.data_type = 's'  # never execute user-supplied formulas
                    elif isinstance(v,datetime):
                        c.number_format = 'yyyy-mm-dd hh:mm:ss'
                if 'Check' in columns:
                    check = sheet.cell(i,columns['Check'])
                    template = sheet.cell(2,columns['Check'])
                    if check.value is None and template.data_type == 'f':
                        check.value = Translator(template.value, origin=template.coordinate).translate_formula(check.coordinate)
            out = Path(tmp)/'imported.xlsx'
            book.save(out)
        finally:
            book.close()
        actual, errors, _ = validate(load_conference(out))
        if errors or actual != expected:
            raise ValueError('Saved workbook did not preserve validated conference data. Check that input cells contain literal values rather than formulas.')
        # Optional questions may intentionally be absent, but flag missing or
        # renamed headers so organizers can catch accidental loss of preferences.
        headers = csv.DictReader(io.StringIO(responses.decode('utf-8-sig'), newline='')).fieldnames or []
        missing_optional = [h for h in QUESTIONS[5:] if h not in headers]
        if missing_optional:
            warnings.append('Optional response columns missing; imported values left blank: '+', '.join(missing_optional))
        return out.read_bytes(), added, skipped, warnings


def csv_template():
    buffer = io.StringIO(newline='')
    csv.writer(buffer).writerow(HEADERS)
    return buffer.getvalue().encode('utf-8')
