from datetime import datetime, date
from pathlib import Path
from copy import deepcopy
from dataclasses import replace
import pytest
from openpyxl import load_workbook

from allocator import sheets
from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.quality import QualityResult
from allocator.lifecycle import fingerprint
from allocator.special_requests import HEADERS

SAMPLE = Path(__file__).resolve().parents[1] / 'data/sample/Conference_Allocator_Input.xlsm'


def serial(value):
    if isinstance(value, datetime):
        return (value - sheets.EPOCH).total_seconds()/86400
    return '' if value is None else value


@pytest.fixture
def input_values():
    wb = load_workbook(SAMPLE, read_only=True, data_only=True)
    try:
        return [[[serial(v) for v in row] for row in wb[name].iter_rows(max_col=width, values_only=True)]
                for (name,_),width in zip(sheets.INPUTS, (6,7,12,9))]
    finally:
        wb.close()


class FakeBook:
    def __init__(self, input_values):
        self.values = {name:deepcopy(rows) for (name,_),rows in zip(sheets.INPUTS,input_values)}
        self.ids = {name:i for i,name in enumerate(self.values,10)}
        self.zone = 'America/New_York'
        self.writes = []
        self.reads = []

    def fetch_sheet_metadata(self, params=None):
        return {'properties':{'timeZone':self.zone},'sheets':[
            {'properties':{'title':n,'sheetId':self.ids[n]}} for n in self.values]}

    def values_batch_get(self, ranges, params=None):
        self.reads.append((ranges,params))
        return {'valueRanges':[{'values':deepcopy(self.values[r.split("'!")[0][1:].replace("''", "'")])} for r in ranges]}

    def batch_update(self, body):
        self.writes.append(deepcopy(body))
        for req in body['requests']:
            if 'addSheet' in req:
                p=req['addSheet']['properties']; self.ids[p['title']]=p['sheetId']; self.values[p['title']]=[]
            if 'updateCells' in req:
                data=req['updateCells']; sid=data['start']['sheetId']; title=next(k for k,v in self.ids.items() if v==sid)
                self.values[title]=[[next(iter(c.get('userEnteredValue',{}).values()),'') for c in r['values']] for r in data['rows']]


def test_google_dates_and_id():
    assert sheets.sheet_date(46389.5) == sheets.EPOCH + __import__('datetime').timedelta(days=46389.5)
    assert sheets.sheet_date('2027-01-02',day_only=True)==date(2027,1,2)
    assert sheets.sheet_date('2027-02-10 12:00:00')==datetime(2027,2,10,12)
    with pytest.raises(ValueError): sheets.sheet_date('1/2/27')
    with pytest.raises(ValueError): sheets.sheet_date('2027-01-02T12:00:00-05:00')
    with pytest.raises(ValueError): sheets.sheet_date(46389.5,day_only=True)
    assert sheets.spreadsheet_id('https://docs.google.com/spreadsheets/d/test-123/edit#gid=0')=='test-123'
    with pytest.raises(ValueError): sheets.spreadsheet_id('https://evil.invalid/spreadsheets/d/test-123/edit')


def test_sheet_input_parity(input_values):
    conf,warnings=sheets.parse_inputs(input_values)
    original,errors,_=validate(load_conference(SAMPLE))
    assert not errors
    assert fingerprint(conf)==fingerprint(original)
    assert len(conf.committees)==17 and len(conf.registrations)==30
    assert sum(r.total for r in conf.registrations)==552


def test_reject_bad_headers_and_dates(input_values):
    values=deepcopy(input_values); values[1][0][0]='Changed name'
    with pytest.raises(ValueError,match='headers'): sheets.parse_inputs(values)
    values=deepcopy(input_values); values[2][1][1]='01/02/2027'
    with pytest.raises(ValueError,match='timestamp'): sheets.parse_inputs(values)


def test_read_is_read_only_and_checks_timezone(input_values):
    b=FakeBook(input_values)
    conf,_,_=sheets.read_live(b)
    assert conf.timezone==b.zone and not b.writes
    assert b.reads[0][1]['valueRenderOption']=='UNFORMATTED_VALUE'
    b.zone='America/Los_Angeles'
    with pytest.raises(ValueError,match='time zone'): sheets.read_live(b)


def test_review_creates_pending_and_never_overwrites(input_values):
    b=FakeBook(input_values); original=deepcopy(b.values)
    assert sheets.publish_review(b,'Request Review')==29
    conf,_,rows=sheets.read_live(b,review_title='Request Review')
    assert all(r['Status']=='Pending' for r in rows)
    assert all(b.values[k]==v for k,v in original.items())
    assert len(b.writes)==1
    assert any('setDataValidation' in r for r in b.writes[0]['requests'])
    with pytest.raises(ValueError,match='already exists'): sheets.publish_review(b,'Request Review')
    assert len(b.writes)==1


def test_review_approval_and_stale_ids(input_values):
    b=FakeBook(input_values); sheets.publish_review(b,'Request Review')
    conf,_,rows=sheets.read_live(b,review_title='Request Review')
    index=next(i for i,r in enumerate(rows,1) if r['Target']=='DISEC' and r['School']=='Sample School 01')
    b.values['Request Review'][index][8]='Approved'
    conf,_,rows=sheets.read_live(b,review_title='Request Review')
    assert len(sheets.validate_requests(conf,rows))==1
    b.values['Request Review'][index][0]='changed-ID'
    with pytest.raises(ValueError,match='stale'): sheets.read_live(b,review_title='Request Review')


def test_atomic_payload_and_literal_cells(input_values):
    b=FakeBook(input_values)
    titles=sheets.new_tabs(b,[('Test A',[['Name','Value'],['=SUM(1,2)',2]]),('Test B',[['Status'],['DRAFT']])])
    assert titles==['Test A','Test B'] and len(b.writes)==1
    reqs=b.writes[0]['requests']
    assert [r['addSheet']['properties']['title'] for r in reqs if 'addSheet' in r]==titles
    values=next(r['updateCells']['rows'] for r in reqs if 'updateCells' in r)
    assert values[1]['values'][0]=={'userEnteredValue':{'stringValue':'=SUM(1,2)'}}
    assert values[1]['values'][1]=={'userEnteredValue':{'numberValue':2}}
    with pytest.raises(ValueError,match='already exists'): sheets.new_tabs(b,[('Test A',[['Name']])])
    assert len(b.writes)==1


def test_draft_tables_consistent(input_values):
    conf,_=sheets.parse_inputs(input_values)
    r=conf.registrations[0].model_copy(update={'total':3,'crisis':1,'ga':2,'spec':0})
    a=conf.committees[0].model_copy(update={'capacity':2,'max_positions_per_school':2,'position_names':'Caesar; Cicero'})
    b=next(c for c in conf.committees if c.name=='WHO').model_copy(update={'capacity':4,'max_positions_per_school':2,'position_names':None})
    conf=conf.model_copy(update={'registrations':[r],'committees':[a,b],'changes':[]})
    result=QualityResult('FEASIBLE',{(r.school,a.name):1,(r.school,b.name):1},0,True,False,0,1)
    tables=dict(sheets.draft_tables(conf,[r],result,[],'Draft 01'))
    assert len(tables)==4
    overview=dict(tables['Draft 01 - Overview'][1:])
    assert overview['Assigned people']==3 and 'NOT RELEASED' in overview['Status']
    assert sum(row[7] for row in tables['Draft 01 - Assignments'][1:])==3
    assert overview['Input fingerprint']==fingerprint(conf)


def test_infeasible_does_not_write(input_values,monkeypatch):
    b=FakeBook(input_values); sheets.publish_review(b,'Request Review')
    monkeypatch.setattr(sheets,'solve_quality',lambda *a,**kw:QualityResult('INFEASIBLE',{},None,False,False,0,0))
    result,titles,_=sheets.publish_draft(b,'Request Review','Draft 01')
    assert result.status=='INFEASIBLE' and not titles and len(b.writes)==1


def test_confirmed_changes_fail_closed(input_values):
    b=FakeBook(input_values); sheets.publish_review(b,'Request Review')
    b.values['Changes'][1][8]='Confirmed'
    with pytest.raises(ValueError,match='Confirmed changes'): sheets.publish_draft(b,'Request Review','Draft 01')
    assert len(b.writes)==1


def test_real_initial_sheet_draft(input_values):
    pytest.importorskip('ortools')
    b=FakeBook(input_values); sheets.publish_review(b,'Request Review')
    result,titles,people=sheets.publish_draft(b,'Request Review','Draft 01',time_limit=12)
    assert result.status in ('FEASIBLE','OPTIMAL') and len(titles)==4 and people==440
    assert len(b.writes)==2
    assert sum(row[7] for row in b.values['Draft 01 - Assignments'][1:])==440


def test_changed_input_or_review_aborts_before_publication(input_values,monkeypatch):
    b=FakeBook(input_values); sheets.publish_review(b,'Request Review')
    # Exercise the publication guard without running an optimizer. A changed
    # decision during the solve must never result in a new draft tab.
    def changed(*args,**kwargs):
        b.values['Request Review'][1][8]='Rejected'
        return QualityResult('FEASIBLE',{('example','example'):1},0,True,False,0,1)
    monkeypatch.setattr(sheets,'solve_quality',changed)
    monkeypatch.setattr(sheets,'draft_tables',lambda *args,**kwargs:[('Draft 01 - Overview',[['Status'],['DRAFT']])])
    with pytest.raises(ValueError,match='changed during optimization'):
        sheets.publish_draft(b,'Request Review','Draft 01')
    assert len(b.writes)==1
