from io import BytesIO
from zipfile import ZipFile
import pytest
from openpyxl import load_workbook
from allocator import distribution as dist, local_workspace as ws, local_revisions as rw, lifecycle as lc, revisions as rev
from test_lifecycle import conf, tiny, draft_fixture
from test_local_revisions import project
from test_revisions import base, event, updated
from test_request_state import fake


def read(z, path, sheet):
    w=load_workbook(BytesIO(z.read(path)),data_only=False)
    try: return list(w[sheet].values)
    finally: w.close()


def test_initial_bundle(tiny,tmp_path):
    p=tmp_path/'drafts'/'first'; data=draft_fixture(tiny,p,1)
    school=tiny.registrations[0].school; committee=tiny.committees[0].name
    with ZipFile(BytesIO(dist.initial_bundle(tmp_path,tiny,p))) as z:
        assert z.testzip() is None and len(z.namelist())==4
        assert 'Administrator/Master Assignments.xlsx' in z.namelist()
        detail=read(z,f'School Assignments/{school}.xlsx','Assignments')
        assert {r[3] for r in detail[1:]}==set(data['owners'])
        assert sum(r[5] for r in detail[1:])==1
        roster=read(z,f'Committee Rosters/{committee}.xlsx','Roster')
        assert {r[0]:r[2] for r in roster[1:] if r[2]}==data['owners']
        assert len(roster)==3 and sum(r[4] for r in roster[1:])==1
        assert dict(read(z,f'School Assignments/{school}.xlsx','Summary')[1:])['Status'].startswith('DRAFT')
        w=load_workbook(BytesIO(z.read(f'School Assignments/{school}.xlsx')))
        assert w.sheetnames==['Summary','Assignments']; w.close()
    ws.approve(tmp_path,tiny,p)
    with ZipFile(BytesIO(dist.initial_bundle(tmp_path,tiny,p))) as z:
        assert dict(read(z,f'School Assignments/{school}.xlsx','Summary')[1:])['Status'].startswith('LOCKED')


def test_revision_bundle(base,project,monkeypatch):
    monkeypatch.setattr(rev,'solve_quality',fake)
    rw.generate(project,base,base,2)
    _,_,draft=rw.state(project,base)
    with ZipFile(BytesIO(dist.revision_bundle(project,base,1))) as z:
        files=[n for n in z.namelist() if n.startswith('School Assignments/')]
        assert len(files)==2
        found={}
        for name in files:
            summary=dict(read(z,name,'Summary')[1:]); school=summary['Recipient']
            for r in read(z,name,'Assignments')[1:]: found[r[3]]=school
        assert found==draft['owners']
    rw.approve(project,base)
    with ZipFile(BytesIO(dist.revision_bundle(project,base,1))) as z:
        assert 'Locked local simulation' in z.read('READ ME.txt').decode()
    with ZipFile(BytesIO(dist.revision_bundle(project,base,0))) as z:
        assert len([n for n in z.namelist() if n.startswith('School Assignments/')])==1


def test_all_withdrawn(base,project,monkeypatch):
    monkeypatch.setattr(rev,'solve_quality',fake)
    rw.generate(project,base,base,2); rw.approve(project,base)
    e1=event(base,'Withdraw school',date='2027-02-10 12:00:00')
    e2=event(base,'Withdraw school',school=1,date='2027-02-10 13:00:00')
    rw.generate(project,base,updated(base,e1,e2),2)
    with ZipFile(BytesIO(dist.revision_bundle(project,base,2))) as z:
        assert not any(n.startswith('School Assignments/') for n in z.namelist())
        roster=read(z,f'Committee Rosters/{base.committees[0].name}.xlsx','Roster')
        assert all(r[5]=='Available' for r in roster[1:])


def test_master_mismatch(tiny,tmp_path):
    p=tmp_path/'drafts'/'first'; data=draft_fixture(tiny,p,1)
    with pytest.raises(ValueError,match='does not match saved assignments'):
        dist.build_bundle(tiny,{},ws.report_bytes(tiny,p),scope='Test',locked=False)


def test_filename_safety():
    used=set()
    names=[dist._filename(n,used) for n in ['../School','A/B','A\\B','a_b','CON','..','School: 1','School? 1']]
    assert len({n.casefold() for n in names})==8
    assert all('/' not in n and '\\' not in n and not n.startswith('.') for n in names)
    assert '_CON.xlsx' in names


def test_double_and_literal_strings(tiny,tmp_path):
    from allocator.quality import QualityResult
    a=tiny.registrations[0].model_copy(update={'school':'=1+1','total':2,'crisis':2})
    c=tiny.committees[0].model_copy(update={'capacity':4,'delegates_per_position':2,'position_names':'=2+2; Other'})
    t=tiny.model_copy(update={'registrations':[a],'committees':[c]})
    p=tmp_path/'drafts'/'first'
    result=QualityResult('FEASIBLE',{(a.school,c.name):1},0,True,False,0,1)
    data=lc.make_snapshot(t,1,result,{})
    lc.write_new(lc.snapshot_path(p,1,'draft'),data)
    with ZipFile(BytesIO(dist.initial_bundle(tmp_path,t,p))) as z:
        path=next(n for n in z.namelist() if n.startswith('School Assignments/'))
        assert sum(r[5] for r in read(z,path,'Assignments')[1:])==2
        path=next(n for n in z.namelist() if n.startswith('Committee Rosters/'))
        w=load_workbook(BytesIO(z.read(path)))
        assert all(cell.data_type!='f' for row in w['Roster'] for cell in row)
        assert sum(r[4] for r in list(w['Roster'].values)[1:])==2
        w.close()
