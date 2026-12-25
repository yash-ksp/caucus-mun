"""Revision-chain validation with small deterministic fixtures and real solver smoke test."""
import json
from pathlib import Path
import pytest
from openpyxl import load_workbook

from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.models import Change
from allocator.lifecycle import make_snapshot, write_new, snapshot_path, lock_draft
from allocator.quality import QualityResult
from allocator import revisions as rev


@pytest.fixture
def base():
    conf, errors, _ = validate(load_conference(Path(__file__).resolve().parents[1] / 'data/sample/Conference_Allocator_Input.xlsm'))
    assert not errors
    a = conf.registrations[0].model_copy(update={'total':1,'crisis':1,'ga':0,'spec':0,'crisis_rankings':'Roman Senate','ga_rankings':None,'spec_rankings':None})
    b = conf.registrations[-1].model_copy(update={'total':1,'crisis':1,'ga':0,'spec':0,'crisis_rankings':'Roman Senate','ga_rankings':None,'spec_rankings':None})
    c = conf.committees[0].model_copy(update={'capacity':4,'max_positions_per_school':3,'position_names':None})
    return conf.model_copy(update={'registrations':[a,b],'committees':[c],'changes':[]})


def setup(base, tmp_path):
    legacy = tmp_path/'legacy'; directory=tmp_path/'revisions'
    first=base.registrations[0]
    data=make_snapshot(base,1,QualityResult('FEASIBLE',{(first.school,base.committees[0].name):1},0,True,False,0,1),{})
    write_new(snapshot_path(legacy,1,'draft'),data)
    lock_draft(base,legacy,1)
    rev.initial_state(base,legacy,1,directory)
    return directory


def event(base, kind, school=0, date='2027-02-02 12:00:00', qty=0, ids=None, status='Confirmed'):
    return Change.model_validate({'School name':base.registrations[school].school,'Request timestamp':date,
         'Change type':kind,'Crisis people':qty,'Positions surrendered (after release)':ids,'Status':status})


def updated(base,*events):
    return base.model_copy(update={'changes':list(events)})


def fake_solver(conf, *, schools, locked_counts, priority_batches, time_limit):
    assert len(conf.committees)==1
    c=conf.committees[0]
    return QualityResult('OPTIMAL',{(r.school,c.name):r.total for r in schools},0,True,True,len(priority_batches),len(priority_batches))


def first_revision(base,tmp_path,monkeypatch):
    directory=setup(base,tmp_path)
    monkeypatch.setattr(rev,'solve_quality',fake_solver)
    addition=event(base,'Add delegates',qty=1)
    result,path=rev.create_draft(base,updated(base,addition),directory,2)
    assert path and result.status=='OPTIMAL'
    rev.lock_revision(base,directory)
    return directory,addition


def test_revisions_preserve_previous_and_do_not_reapply(base,tmp_path,monkeypatch):
    directory,addition=first_revision(base,tmp_path,monkeypatch)
    first=rev.load_chain(base,directory)[-1]
    a,b=base.registrations
    assert sum(r.total for r in rev.parse_regs(first))==3
    pid=next(p for p,s in first['owners'].items() if s==a.school)
    withdrawal=event(base,'Remove delegates',qty=1,ids=pid,date='2027-02-10 12:00:00')
    _,path=rev.create_draft(base,updated(base,addition,withdrawal),directory,2)
    draft=rev.read_json(path)
    assert sum(r.total for r in rev.parse_regs(draft))==2
    assert len(draft['events'])==2 and len(draft['audit'])==1
    assert pid not in draft['owners']
    for p,s in first['owners'].items():
        if p!=pid: assert draft['owners'][p]==s
    rev.lock_revision(base,directory)
    assert len(rev.load_chain(base,directory))==3
    with pytest.raises(ValueError,match='No new confirmed'):
        rev.create_draft(base,updated(base,addition,withdrawal),directory,2)


def test_refuse_edited_or_missing_history(base,tmp_path,monkeypatch):
    directory,addition=first_revision(base,tmp_path,monkeypatch)
    for u in (updated(base),updated(base,addition.model_copy(update={'crisis':2}))):
        with pytest.raises(ValueError,match='edited, removed or unconfirmed'):
            rev.create_draft(base,u,directory,2)


def test_backdated_events_and_invalid_round(base,tmp_path,monkeypatch):
    directory,addition=first_revision(base,tmp_path,monkeypatch)
    earlier=event(base,'Add delegates',qty=1,date='2027-02-01 09:00:00')
    with pytest.raises(ValueError,match='backdated'):
        rev.create_draft(base,updated(base,addition,earlier),directory,2)
    with pytest.raises(ValueError,match='advance one'):
        rev.create_draft(base,updated(base,addition),directory,1)


def test_tampered_draft_refuses_lock(base,tmp_path,monkeypatch):
    directory=setup(base,tmp_path)
    monkeypatch.setattr(rev,'solve_quality',fake_solver)
    _,path=rev.create_draft(base,base,directory,2)
    data=rev.read_json(path)
    a,b=list(data['owners'])
    data['owners'][a],data['owners'][b]=data['owners'][b],data['owners'][a]
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError,match='lock violated'):
        rev.lock_revision(base,directory)
    assert not rev.path_for(directory,1,'locked').exists()


def test_history_report_and_full_cancellation(base,tmp_path,monkeypatch):
    directory,addition=first_revision(base,tmp_path,monkeypatch)
    e1=event(base,'Withdraw school',date='2027-02-10 12:00:00')
    e2=event(base,'Withdraw school',school=1,date='2027-02-10 13:00:00')
    _,path=rev.create_draft(base,updated(base,addition,e1,e2),directory,2)
    data=rev.read_json(path)
    assert data['owners']=={} and data['registrations']==[]
    rev.lock_revision(base,directory)
    report=rev.export_revision(base,directory,2,tmp_path/'report.xlsx')
    w=load_workbook(report,data_only=True)
    try:
        assert w['Change History'].max_row==4
        assert dict(w['Draft Overview'].iter_rows(min_row=2,values_only=True))['Assigned people']==0
    finally: w.close()


def test_no_write_on_infeasible(base,tmp_path,monkeypatch):
    directory=setup(base,tmp_path)
    monkeypatch.setattr(rev,'solve_quality',lambda *a,**kw:QualityResult('INFEASIBLE',{}))
    result,path=rev.create_draft(base,base,directory,2)
    assert result.status=='INFEASIBLE' and path is None
    assert len(rev.load_chain(base,directory))==1
    assert not rev.path_for(directory,1,'draft').exists()


def test_report_and_committed_history_tamper(base,tmp_path,monkeypatch):
    directory,addition=first_revision(base,tmp_path,monkeypatch)
    report=rev.export_revision(base,directory,1,tmp_path/'first.xlsx')
    w=load_workbook(report,data_only=True)
    try:
        assert w['Change History'].max_row==2
        assert all(r[8]=='Simulated lock' for r in w['By Committee'].iter_rows(min_row=2,values_only=True) if r[5])
    finally: w.close()
    path=rev.path_for(directory,1,'locked'); data=rev.read_json(path)
    data['audit']=[]; path.write_text(json.dumps(data))
    with pytest.raises(ValueError,match='differs'):
        rev.load_chain(base,directory)


def test_real_solver_revision(base,tmp_path):
    directory=setup(base,tmp_path)
    addition=event(base,'Add delegates',qty=1)
    result,path=rev.create_draft(base,updated(base,addition),directory,2,time_limit=10)
    assert path and result.status in ('OPTIMAL','FEASIBLE')
    rev.lock_revision(base,directory)
    first=rev.load_chain(base,directory)[-1]
    assert sum(r.total for r in rev.parse_regs(first))==3
