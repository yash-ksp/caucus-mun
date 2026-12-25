"""New-school ingestion preserves committed registration and position history."""
from io import BytesIO
from datetime import datetime
from pathlib import Path
import json
import pytest
from openpyxl import load_workbook
from allocator import revisions as rev, local_revisions as rw
from allocator.models import Registration
from allocator.quality import QualityResult
from test_revisions import base, setup, fake_solver, event
from test_local_revisions import project
from test_lifecycle import conf
from test_request_state import fake, row


def new_school(base, name='New School', **kw):
    return base.registrations[-1].model_copy(update={'school':name,'timestamp':datetime(2027,2,3,12),**kw})


def append(base,*rows):
    return base.model_copy(update={'registrations':base.registrations+list(rows)})


def test_new_school_round_two_and_report(base,tmp_path,monkeypatch):
    d=setup(base,tmp_path)
    monkeypatch.setattr(rev,'solve_quality',fake_solver)
    parent=rev.load_chain(base,d)[-1]
    school=new_school(base)
    _,path=rev.create_draft(base,append(base,school),d,2)
    draft=rev.read_json(path)
    assert {r.school for r in rev.parse_regs(draft)}=={r.school for r in base.registrations}|{school.school}
    assert draft['added_registrations']==rev.dump_models([school])
    assert all(draft['owners'][k]==v for k,v in parent['owners'].items())
    rev.lock_revision(base,d)
    assert rev.load_chain(base,d)[-1]['owners']==draft['owners']
    report=rev.export_revision(base,d,1,tmp_path/'report.xlsx')
    with_report=load_workbook(report,data_only=True)
    try: assert with_report['Late Registrations']['A2'].value==school.school
    finally: with_report.close()


def test_append_in_same_late_round_and_reopen(base,project,monkeypatch):
    monkeypatch.setattr(rev,'solve_quality',fake_solver)
    rw.generate(project,base,base,2); rw.approve(project,base)
    _,chain,_=rw.state(project,base)
    school=new_school(base)
    rw.generate(project,base,append(base,school),2); rw.approve(project,base)
    _,chain,draft=rw.state(project,base)
    assert draft is None and len(chain)==3
    assert all(chain[-1]['owners'][k]==v for k,v in chain[-2]['owners'].items())
    with pytest.raises(ValueError,match='No new confirmed'):
        rw.generate(project,base,append(base,school),2)
    with pytest.raises(ValueError,match='changed or removed'):
        rw.generate(project,base,base,2)


@pytest.mark.parametrize('changes',[
    {'status':'Pending'}, {'timestamp':datetime(2027,1,4,12)},
    {'timestamp':datetime(2027,2,10,12)}, {'crisis_rankings':'Unknown'},
    {'total':3},
])
def test_reject_invalid_new_registration(base,tmp_path,changes):
    d=setup(base,tmp_path); parent=rev.load_chain(base,d)[-1]
    with pytest.raises(ValueError): rev.prepare_revision(base,parent,append(base,new_school(base,**changes)),2)


def test_reject_duplicate_and_edit(base,tmp_path):
    d=setup(base,tmp_path); parent=rev.load_chain(base,d)[-1]
    with pytest.raises(ValueError,match='Duplicate'):
        rev.prepare_revision(base,parent,append(base,new_school(base,base.registrations[0].school.upper())),2)
    changed=base.model_copy(update={'registrations':[base.registrations[0].model_copy(update={'admin_notes':'edited'})]+base.registrations[1:]})
    with pytest.raises(ValueError,match='changed or removed'):
        rev.prepare_revision(base,parent,changed,2)
    with pytest.raises(ValueError,match='selected later round'):
        rev.prepare_revision(base,parent,append(base,new_school(base)),1)


def test_withdrawn_new_school_is_not_reintroduced(base,tmp_path,monkeypatch):
    d=setup(base,tmp_path); monkeypatch.setattr(rev,'solve_quality',fake_solver)
    extended=append(base,new_school(base)); rev.create_draft(base,extended,d,2); rev.lock_revision(base,d)
    withdrawal=event(extended,'Withdraw school',school=2,date='2027-02-04 12:00:00')
    extended=extended.model_copy(update={'changes':[withdrawal]})
    rev.create_draft(base,extended,d,2); rev.lock_revision(base,d)
    extended=append(extended,new_school(base,'Another New School'))
    _,p=rev.create_draft(base,extended,d,2)
    data=rev.read_json(p)
    assert 'New School' not in data['owners'].values()
    assert 'Another New School' in data['owners'].values()
    assert len(data['added_registrations'])==2


def test_new_school_request_and_tamper(base,tmp_path,monkeypatch):
    d=setup(base,tmp_path); monkeypatch.setattr(rev,'solve_quality',fake)
    extended=append(base,new_school(base)); _,p=rev.create_draft(base,extended,d,2,requests=[row(extended,2)])
    rev.lock_revision(base,d)
    assert rev.load_chain(base,d)[-1]['requests']==[row(extended,2)]
    data=rev.read_json(p); data['added_registrations'][0]['School name']='Changed'
    p.write_text(json.dumps(data))
    with pytest.raises(ValueError): rev.load_chain(base,d)


def test_infeasible_no_draft(base,tmp_path,monkeypatch):
    d=setup(base,tmp_path); monkeypatch.setattr(rev,'solve_quality',lambda *a,**k:QualityResult('INFEASIBLE',{}))
    result,p=rev.create_draft(base,append(base,new_school(base)),d,2)
    assert p is None and result.status=='INFEASIBLE'
    assert len(rev.load_chain(base,d))==1


def test_upload_new_school(conf):
    path=Path(__file__).resolve().parents[1]/'data/sample/Conference_Allocator_Input.xlsm'
    wb=load_workbook(path)
    ws=wb['Registrations']; ws.append(['Sample School 31',datetime(2027,2,3,12),'Confirmed',2,0,2,0,None,'DISEC',None,None,None]); buf=BytesIO();wb.save(buf);wb.close()
    updated=rw.read_updates(conf,'updated.xlsx',buf.getvalue())
    assert len(updated.registrations)==31 and updated.registrations[-1].school=='Sample School 31'


def test_real_solver(base,tmp_path):
    pytest.importorskip('ortools')
    d=setup(base,tmp_path); _,p=rev.create_draft(base,append(base,new_school(base)),d,2,time_limit=10)
    assert p; rev.lock_revision(base,d)
