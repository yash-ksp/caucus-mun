"""Approval history must travel with exact position locks."""
import json
import pytest
from openpyxl import load_workbook
from allocator import lifecycle as lc, revisions as rev
from allocator.quality import QualityResult
from allocator.request_state import review_rows
from test_revisions import base, setup, event, updated


def row(base, index=0, *, status='Approved', relation='Minimum', quantity='1', strength='Hard'):
    return {'Request ID': f'R{index}', 'School': base.registrations[index].school,
            'Target type':'Committee','Target':base.committees[0].name,'Relation':relation,
            'Quantity':quantity,'Unit':'People','Strength':strength,'Status':status,'Reason':'Test decision'}


def fake(conf, *, schools, locked_counts, time_limit, priority_batches=None, special_requests=(), **kwargs):
    from allocator.special_requests import soft_penalty
    a = {(r.school,conf.committees[0].name):r.total for r in schools}
    n=len(schools) if priority_batches is None else len(priority_batches)
    return QualityResult('OPTIMAL',a,0,True,True,n,n,soft_deviation=soft_penalty(conf,a,special_requests),soft_proven=True)


def test_review_register(base):
    first=row(base)
    assert review_rows(base,[first],None)==[first]
    with pytest.raises(ValueError,match='missing'):
        review_rows(base,[first],[])
    assert review_rows(base,[first],[dict(first,Status='Rejected')])[0]['Status']=='Rejected'


def test_initial_and_late_carry_forward(base,tmp_path,monkeypatch):
    rows=[row(base),row(base,1,status='Pending',quantity='')]
    monkeypatch.setattr(lc,'solve_quality',fake)
    _,p=lc.save_draft(base,tmp_path,1,requests=rows)
    assert json.loads(p.read_text())['requests']==rows
    lc.lock_draft(base,tmp_path,1)
    _,p2=lc.save_draft(base,tmp_path,2)
    assert json.loads(p2.read_text())['requests']==rows
    report=lc.report_draft(base,tmp_path,2,tmp_path/'report.xlsx')
    with_report=load_workbook(report,data_only=True)
    try:
        assert with_report['Special Requests']['M2'].value=='Met'
        assert with_report['Special Requests']['M3'].value=='Not applied'
    finally: with_report.close()


def test_root_import_and_revision(base,tmp_path,monkeypatch):
    rows=[row(base),row(base,1,strength='Soft',quantity='2')]
    monkeypatch.setattr(lc,'solve_quality',fake)
    legacy=tmp_path/'legacy'; directory=tmp_path/'rev'
    lc.save_draft(base,legacy,1,requests=rows); lc.lock_draft(base,legacy,1)
    rev.initial_state(base,legacy,1,directory)
    parent=rev.load_chain(base,directory)[-1]
    assert parent['requests']==rows
    monkeypatch.setattr(rev,'solve_quality',fake)
    _,p=rev.create_draft(base,base,directory,2)
    d=rev.read_json(p)
    assert d['requests']==rows and d['request_proof']['soft_deviation']==1
    rev.lock_revision(base,directory)
    assert all(d['owners'][k]==v for k,v in parent['owners'].items())
    report=rev.export_revision(base,directory,1,tmp_path/'rev.xlsx')
    w=load_workbook(report,data_only=True)
    try: assert w['Special Requests']['M3'].value=='Not met'
    finally: w.close()


def test_withdrawn_request_inactive(base,tmp_path,monkeypatch):
    directory=setup(base,tmp_path); monkeypatch.setattr(rev,'solve_quality',fake)
    rows=[row(base)]
    e=event(base,'Withdraw school')
    _,p=rev.create_draft(base,updated(base,e),directory,2,requests=rows)
    assert rev.read_json(p)['requests']==rows
    rev.lock_revision(base,directory)
    assert len(rev.load_chain(base,directory))==2


def test_hard_violation_blocks_saved_draft(base,tmp_path,monkeypatch):
    monkeypatch.setattr(lc,'solve_quality',fake)
    with pytest.raises(ValueError,match='hard request violated'):
        lc.save_draft(base,tmp_path,1,requests=[row(base,relation='Maximum',quantity='0')])
    assert not lc.snapshot_path(tmp_path,1,'draft').exists()


def test_tampered_request_proof_rejected(base,tmp_path,monkeypatch):
    directory=setup(base,tmp_path); monkeypatch.setattr(rev,'solve_quality',fake)
    _,p=rev.create_draft(base,base,directory,2,requests=[row(base,strength='Soft',quantity='2')])
    d=rev.read_json(p); d['request_proof']['soft_deviation']=0; p.write_text(json.dumps(d))
    with pytest.raises(ValueError,match='deviation'):
        rev.lock_revision(base,directory)
    assert not rev.path_for(directory,1,'locked').exists()


def test_same_round_review_change_preserves_locks(base,tmp_path,monkeypatch):
    directory=setup(base,tmp_path); monkeypatch.setattr(rev,'solve_quality',fake)
    prior=rev.load_chain(base,directory)[-1]
    _,p=rev.create_draft(base,base,directory,1,requests=[row(base)])
    assert rev.read_json(p)['owners']==prior['owners']
    rev.lock_revision(base,directory)
    with pytest.raises(ValueError,match='No new confirmed'):
        rev.create_draft(base,base,directory,1)


def test_real_solver_conflict_and_inheritance(base,tmp_path):
    directory=setup(base,tmp_path)
    bad=row(base,relation='Maximum',quantity='0')
    result,p=rev.create_draft(base,base,directory,2,time_limit=10,requests=[bad])
    assert result.status=='INFEASIBLE' and p is None
    good=row(base,1)
    result,p=rev.create_draft(base,base,directory,2,time_limit=10,requests=[good])
    assert p and result.status=='OPTIMAL'
    rev.lock_revision(base,directory)
    assert rev.load_chain(base,directory)[-1]['requests']==[good]
