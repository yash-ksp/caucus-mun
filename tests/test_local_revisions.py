from io import BytesIO
from pathlib import Path
import pytest
from openpyxl import load_workbook
from allocator import local_workspace as ws, local_revisions as rw, lifecycle as lc, revisions as rev
from test_revisions import base, fake_solver, event, updated
from test_lifecycle import conf, draft_fixture


@pytest.fixture
def project(base,tmp_path):
    p=tmp_path/'project'; directory=p/'drafts'/'first'
    draft_fixture(base,directory,1)
    ws.approve(p,base,directory)
    return p


def test_requires_initial_lock(base,tmp_path):
    with pytest.raises(ValueError,match='Lock initial'):
        rw.state(tmp_path,base)


def test_late_round_preserves_initial_and_exports(base,project,monkeypatch):
    monkeypatch.setattr(rev,'solve_quality',fake_solver)
    directory,chain,draft=rw.state(project,base)
    assert draft is None and len(chain)==1
    old=chain[0]['owners'].copy()
    schools,surviving,audit=rw.preview(base,chain[0],base,2)
    assert len(schools)==2 and surviving==old and not audit
    _,path=rw.generate(project,base,base,2)
    assert path.exists()
    _,chain,draft=rw.state(project,base)
    assert all(draft['owners'][p]==s for p,s in old.items())
    assert 'By Committee' in load_workbook(BytesIO(rw.report_bytes(project,base,1))).sheetnames
    rw.approve(project,base)
    _,chain,draft=rw.state(project,base)
    assert len(chain)==2 and draft is None
    assert rw.report_bytes(project,base,0)[:2]==b'PK'


def test_archive_keeps_locks_and_allows_retry(base,project,monkeypatch):
    monkeypatch.setattr(rev,'solve_quality',fake_solver)
    _,p=rw.generate(project,base,base,2)
    _,chain,_=rw.state(project,base)
    with pytest.raises(ValueError,match='unapproved revision'):
        rw.generate(project,base,base,2)
    archived=rw.archive(project,base)
    assert archived.exists() and not p.exists()
    _,again,draft=rw.state(project,base)
    assert chain==again and draft is None
    rw.generate(project,base,base,2)
    rw.approve(project,base)
    with pytest.raises(ValueError,match='No unapproved'):
        rw.archive(project,base)


def test_confirmed_changes_and_no_duplicate_application(base,project,monkeypatch):
    monkeypatch.setattr(rev,'solve_quality',fake_solver)
    addition=event(base,'Add delegates',qty=1)
    rw.generate(project,base,updated(base,addition),2)
    rw.approve(project,base)
    _,chain,_=rw.state(project,base)
    assert sum(r.total for r in rev.parse_regs(chain[-1]))==3
    with pytest.raises(ValueError,match='No new confirmed'):
        rw.generate(project,base,updated(base,addition),2)
    withdrawal=event(base,'Withdraw school',school=1,date='2027-02-10 12:00:00')
    rw.generate(project,base,updated(base,addition,withdrawal),2)
    _,_,draft=rw.state(project,base)
    assert sum(r.total for r in rev.parse_regs(draft))==2
    assert len(draft['events'])==2
    assert all(s!=base.registrations[1].school for s in draft['owners'].values())


def test_upload_changes_only(conf):
    sample=Path(__file__).resolve().parents[1]/'data/sample/Conference_Allocator_Input.xlsm'
    wb=load_workbook(sample)
    wb['Changes']['I2']='Confirmed'
    buf=BytesIO(); wb.save(buf)
    result=rw.read_updates(conf,'update.xlsx',buf.getvalue())
    assert result.changes[0].status=='Confirmed'
    wb['Registrations']['D2']=16
    wb['Registrations']['E2']=wb['Registrations']['E2'].value+1
    buf=BytesIO(); wb.save(buf)
    with pytest.raises(ValueError,match='Only the Changes tab'):
        rw.read_updates(conf,'update.xlsx',buf.getvalue())


def test_real_solver(base,project):
    pytest.importorskip('ortools')
    _,p=rw.generate(project,base,base,2)
    assert p.exists()
    rw.approve(project,base)
