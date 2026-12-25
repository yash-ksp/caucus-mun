"""Later-round edits never replace a good draft with an invalid calculation."""
import pytest
from allocator import local_revisions as rw, revisions as rev
from allocator.quality import QualityResult
from allocator.request_review_ui import apply_decision
from test_revisions import base, fake_solver, event, updated
from test_local_revisions import project
from test_late_registrations import append, new_school
from test_request_state import fake, row


def start(base, project, monkeypatch):
    monkeypatch.setattr(rev, 'solve_quality', fake)
    rw.generate(project, base, base, 2)
    return rw.state(project, base)


def test_new_requests_merge_without_resetting(base):
    extended=append(base,new_school(base,comments='One position in Roman Senate if possible.'))
    rows=rw.review_register(extended,[])
    new=next(r for r in rows if r['School']=='New School')
    assert new['Status']=='Pending'
    approved=apply_decision(extended,rows,new['Request ID'],'Approved',new)
    assert rw.review_register(extended,approved)==approved
    assert new['Status']=='Pending'


def test_editor_never_contains_locks(base,project,monkeypatch):
    _,_,draft=start(base,project,monkeypatch)
    rows=rw.editable_positions(base,draft)
    assert not set(draft['surviving']) & {r['Position ID'] for r in rows}
    assert rw.make_reservations(base,draft,rows)==[]
    locked=next(iter(draft['surviving']))
    with pytest.raises(ValueError,match='locked'):
        rw.make_reservations(base,draft,rows+[dict(rows[0],**{'Position ID':locked})])
    with pytest.raises(ValueError,match='all flexible'):
        rw.make_reservations(base,draft,rows[:-1])


def test_pin_and_request_recalculation(base,project,monkeypatch):
    _,chain,draft=start(base,project,monkeypatch)
    school=base.registrations[-1].school
    edited=rw.editable_positions(base,draft)
    target=next(r for r in edited if not r['Assigned school'])
    target['Assigned school']=school
    records=rw.make_reservations(base,draft,edited)
    assert records[0]['Position ID']==target['Position ID']
    requests=[row(base,1)]
    _,path=rw.recalculate(project,base,draft,requests,records)
    assert path.exists()
    _,after,current=rw.state(project,base)
    assert after==chain
    assert current['owners'][target['Position ID']]==school
    assert current['requests']==requests
    assert all(current['owners'][p]==s for p,s in draft['surviving'].items())
    archives=list((project/'archived_revisions').glob('*.json'))
    assert len(archives)==1 and rev.read_json(archives[0])==draft
    rw.approve(project,base)
    assert rw.state(project,base)[1][-1]['requests']==requests


def test_failed_recalc_preserves_exact_bytes(base,project,monkeypatch):
    directory,chain,draft=start(base,project,monkeypatch)
    path=rev.path_for(directory,1,'draft'); old=path.read_bytes()
    monkeypatch.setattr(rev,'solve_quality',lambda *a,**kw:QualityResult('INFEASIBLE',{}))
    result,p=rw.recalculate(project,base,draft,[],[])
    assert p is None and result.status=='INFEASIBLE'
    assert path.read_bytes()==old and rw.state(project,base)[1]==chain
    assert not (project/'archived_revisions').exists()


def test_stale_draft_rejected(base,project,monkeypatch):
    _,_,draft=start(base,project,monkeypatch)
    stale=dict(draft,created_at='stale')
    with pytest.raises(ValueError,match='changed'):
        rw.recalculate(project,base,stale,[],[])


def test_request_only_revision(base,project,monkeypatch):
    monkeypatch.setattr(rev,'solve_quality',fake)
    rw.generate(project,base,base,2); rw.approve(project,base)
    _,chain,_=rw.state(project,base)
    requests=[row(base,1)]
    schools,locks,audit=rw.preview(base,chain[-1],base,2,requests=requests)
    assert locks==chain[-1]['owners'] and not audit
    rw.generate(project,base,base,2,requests=requests)
    _,_,draft=rw.state(project,base)
    assert draft['owners']==locks and draft['requests']==requests


def test_recalculation_replays_new_registrations_and_changes(base,project,monkeypatch):
    monkeypatch.setattr(rev,'solve_quality',fake)
    addition=event(base,'Add delegates',qty=1)
    extended=append(updated(base,addition),new_school(base))
    rw.generate(project,base,extended,2)
    _,_,draft=rw.state(project,base)
    rw.recalculate(project,base,draft,[row(extended,2)],[])
    _,_,new=rw.state(project,base)
    assert new['events']==draft['events'] and new['added_registrations']==draft['added_registrations']
    assert new['registrations']==draft['registrations']


def test_real_solver(base,project):
    pytest.importorskip('ortools')
    rw.generate(project,base,base,2,time_limit=5)
    _,_,draft=rw.state(project,base)
    rows=rw.editable_positions(base,draft)
    school=base.registrations[-1].school
    target=next(r for r in rows if not r['Assigned school'])
    target['Assigned school']=school
    _,p=rw.recalculate(project,base,draft,[row(base,1)],rw.make_reservations(base,draft,rows),5)
    assert p and rev.read_json(p)['owners'][target['Position ID']]==school
