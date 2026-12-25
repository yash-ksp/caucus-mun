from pathlib import Path
import pytest
from openpyxl import load_workbook
from io import BytesIO
from allocator import local_workspace as ws, lifecycle as lc
from allocator.quality import QualityResult
from test_lifecycle import conf, tiny


def test_import_and_reopen(tmp_path):
    sample=Path(__file__).resolve().parents[1]/'data/sample/Conference_Allocator_Input.xlsm'
    p,c,_=ws.import_workbook(tmp_path,sample.name,sample.read_bytes())
    assert len(c.committees)==17
    assert ws.import_workbook(tmp_path,'renamed.xlsm',sample.read_bytes())[0]==p
    assert sum(r.total for r in lc.schools_through(c,ws.initial_order(c)))==440
    (p/'input.xlsm').write_bytes(b'changed')
    with pytest.raises(ValueError,match='changed'):
        ws.load_project(p)


def test_invalid_file_no_project(tmp_path):
    with pytest.raises(ValueError): ws.import_workbook(tmp_path,'bad.csv',b'hello')
    assert not list(tmp_path.iterdir())


def fake(conf, *, schools, locked_counts, time_limit, special_requests=(), reserved_counts=None):
    from allocator.special_requests import soft_penalty
    a={(r.school,conf.committees[0].name):r.total for r in schools}
    return QualityResult('OPTIMAL',a,0,True,True,len(schools),len(schools),soft_deviation=soft_penalty(conf,a,special_requests),soft_proven=True)


def test_versions_and_export(tiny,tmp_path,monkeypatch):
    monkeypatch.setattr(lc,'solve_quality',fake)
    rows=ws.proposals(tiny)
    result,first=ws.generate(tmp_path,tiny,rows)
    _,second=ws.generate(tmp_path,tiny,rows)
    assert first!=second and len(ws.attempts(tmp_path,tiny))==2
    wb=load_workbook(BytesIO(ws.report_bytes(tiny,second)),data_only=True)
    assert 'By Committee' in wb.sheetnames
    wb.close()
    ws.approve(tmp_path,tiny,second)
    assert ws.locked_attempt(tmp_path,tiny)==second
    with pytest.raises(ValueError,match='already locked'):
        ws.generate(tmp_path,tiny,rows)
    with pytest.raises(ValueError,match='already locked'):
        ws.approve(tmp_path,tiny,first)


def test_edit_pins_and_unpin(tiny,tmp_path,monkeypatch):
    monkeypatch.setattr(lc,'solve_quality',fake)
    _,p=ws.generate(tmp_path,tiny,[])
    data=ws.read_draft(tiny,p); rows=ws.position_rows(tiny,data)
    occupied=next(r for r in rows if r['Assigned school']); vacant=next(r for r in rows if not r['Assigned school'])
    vacant['Assigned school']=occupied['Assigned school']
    rec=ws.make_reservations(tiny,data,rows)
    assert rec[0]['Position ID']==vacant['Position ID']
    _,new=ws.generate(tmp_path,tiny,[],reservations=rec)
    d=ws.read_draft(tiny,new)
    assert d['owners'][vacant['Position ID']]==vacant['Assigned school']
    edits=ws.position_rows(tiny,d)
    for r in edits: r['Pin']=False
    assert ws.make_reservations(tiny,d,edits)==[]
    next(r for r in edits if r['Assigned school'])['Assigned school']=''
    with pytest.raises(ValueError,match='empty'):
        ws.make_reservations(tiny,d,edits)


def test_failed_generation_keeps_existing(tiny,tmp_path,monkeypatch):
    monkeypatch.setattr(lc,'solve_quality',fake)
    _,p=ws.generate(tmp_path,tiny,[])
    monkeypatch.setattr(lc,'solve_quality',lambda *a,**kw:QualityResult('INFEASIBLE',{}))
    result,new=ws.generate(tmp_path,tiny,[])
    assert new is None and result.status=='INFEASIBLE' and ws.attempts(tmp_path,tiny)==[p]


def test_approval_gate(conf):
    from allocator.special_requests import validate_requests
    rows=ws.proposals(conf)
    assert len(rows)==29 and not validate_requests(conf,rows)
    assert all(r['Status']=='Pending' for r in rows)


def test_real_solver_local_workspace(tiny,tmp_path):
    pytest.importorskip('ortools')
    result,path=ws.generate(tmp_path,tiny,[])
    assert path and result.status in ('OPTIMAL','FEASIBLE')
    assert ws.report_bytes(tiny,path)[:2]==b'PK'
