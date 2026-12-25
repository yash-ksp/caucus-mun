import csv
import io
from pathlib import Path
import pytest
from openpyxl import load_workbook
from allocator.forms_import import HEADERS, parse_responses, convert, csv_template
from allocator.ingestion import load_conference
from allocator.validation import validate

SAMPLE = Path(__file__).resolve().parents[1]/'data/sample/Conference_Allocator_Input.xlsm'
ROW = ['2/4/2027 10:30:00','Sample School 32',2,0,2,0,'','DISEC, UNODC','','Please avoid WHO.']

def responses(*rows, headers=HEADERS):
    f=io.StringIO(newline=''); w=csv.writer(f); w.writerow(headers); w.writerows(rows)
    return f.getvalue().encode()

def run(*rows, **kwargs):
    return convert(SAMPLE.name,SAMPLE.read_bytes(),responses(*rows),**kwargs)

def test_pending_default_and_confirmed():
    assert parse_responses(responses(ROW))[0].status=='Pending'
    assert parse_responses(responses(ROW),status='Confirmed')[0].status=='Confirmed'
    assert csv_template().decode().strip().split(',')==list(HEADERS)

def test_bad_total_and_duplicate():
    bad=ROW.copy(); bad[2]=4
    with pytest.raises(ValueError,match='sum to total'): parse_responses(responses(bad))
    with pytest.raises(ValueError,match='Duplicate submission'): parse_responses(responses(ROW,ROW))

def test_missing_header():
    with pytest.raises(ValueError,match='Missing response columns'): parse_responses(responses(headers=['Timestamp']))

def test_date_format():
    assert parse_responses(responses(ROW))[0].timestamp.month==2
    assert parse_responses(responses(ROW),date_format='Day first')[0].timestamp.month==4
    bad=ROW.copy(); bad[0]='2027-02-04T10:30:00+00:00'
    with pytest.raises(ValueError,match='timezone offset'): parse_responses(responses(bad))

def test_preserve_and_append(tmp_path):
    data,added,skipped,_=run(ROW,status='Confirmed'); p=tmp_path/'out.xlsx'; p.write_bytes(data)
    before,errors,_=validate(load_conference(SAMPLE)); assert not errors
    after,errors,_=validate(load_conference(p)); assert not errors
    assert len(added)==1 and not skipped
    assert after.registrations[:-1]==before.registrations and after.registrations[-1]==added[0]
    assert after.model_copy(update={'registrations':before.registrations})==before
    _,added,skipped,_=convert(p.name,data,responses(ROW))
    assert not added and skipped==['Sample School 32']

def test_changed_existing_rejected():
    bad=ROW.copy(); bad[1]='Sample School 01'
    with pytest.raises(ValueError,match='differs from existing'): run(bad)

def test_unknown_ranking_and_outside_phase():
    bad=ROW.copy(); bad[7]='Made up committee'
    with pytest.raises(ValueError,match='unknown GA ranking'): run(bad)
    bad=ROW.copy(); bad[0]='3/4/2027 10:30:00'
    with pytest.raises(ValueError,match='outside all phases'): run(bad)

def test_comment_is_literal(tmp_path):
    row=ROW.copy(); row[-1]='=1+2'
    data,_,_,_=run(row); p=tmp_path/'out.xlsx'; p.write_bytes(data)
    w=load_workbook(p); s=w['Registrations']; cells=[r[10] for r in s.iter_rows() if r[0].value==row[1]]
    assert len(cells)==1 and cells[0].value=='=1+2' and cells[0].data_type=='s'; w.close()
