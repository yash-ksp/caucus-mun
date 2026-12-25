"""Release audit 2: mistakes an organizer could realistically make.

Tests operate only on temporary synthetic workbooks/projects. No personal data,
Google connections, actual sending, or changes to existing conference files.
"""
from collections import Counter
from datetime import datetime
from io import BytesIO
from itertools import product
from pathlib import Path
from zipfile import ZipFile
import copy
import pytest
from openpyxl import load_workbook
from allocator import lifecycle as lc, local_workspace as ws, local_revisions as rw, revisions as rev
from allocator import project_backup as pb
from allocator.changes import prepare_changes
from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.models import Change, Committee, Registration, CATEGORIES
from allocator.optimizer import check_solution, category_moves
from allocator.quality import QualityResult, solve_quality
from allocator.audit_scale import synthetic, workbook, package
from allocator.forms_import import convert, parse_responses, HEADERS
from allocator.request_nlp import parse_comment
from allocator.special_requests import validate_requests
from test_lifecycle import conf, tiny, draft_fixture
from test_revisions import base, event, updated
from test_request_state import fake, row
from test_forms_import import responses, ROW

SAMPLE=Path(__file__).resolve().parents[1]/'data/sample/Conference_Allocator_Input.xlsm'


def edited_bytes(edit):
    w=load_workbook(SAMPLE)
    edit(w)
    f=BytesIO();w.save(f);w.close()
    return f.getvalue()


@pytest.mark.parametrize('sheet,cell,value,needle',[
    ('Registrations','K1',None,'headers'),
    ('Registrations','K1','Admin notes','headers'),
    ('Registrations','I1','GA preferences','headers'),
    ('Registrations','K2','="No WHO"','literal input'),
    ('Registrations','D2','=SUM(E2:G2)','literal input'),
    ('Registrations','D2','#REF!','spreadsheet error'),
    ('Committees','G1',None,'headers'),
    ('Committees','C2','=50/2','literal input'),
    ('Changes','I1','Paid?','headers'),
    ('Conference Setup','B6','="Another conference"','literal input'),
    ('Conference Setup','A16',None,'missing name'),
    ('Conference Setup','D16','=1+1','literal input'),
])
def test_bad_workbook_cells_no_project(tmp_path,sheet,cell,value,needle):
    data=edited_bytes(lambda w:setattr(w[sheet][cell],'value',value))
    with pytest.raises(ValueError,match=needle):ws.import_workbook(tmp_path,'bad.xlsx',data)
    assert not list(tmp_path.iterdir())


def test_missing_tab_and_bad_file(tmp_path):
    data=edited_bytes(lambda w:w.remove(w['Changes']))
    with pytest.raises(ValueError,match='Missing workbook tabs'):ws.import_workbook(tmp_path,'missing.xlsx',data)
    with pytest.raises(ValueError,match='intact'):ws.import_workbook(tmp_path,'corrupt.xlsx',b'not an Excel workbook')
    assert not list(tmp_path.iterdir())


def test_duplicate_setup_detail(tmp_path):
    def edit(w):w['Conference Setup']['A10']='Conference name';w['Conference Setup']['B10']='Different name'
    with pytest.raises(ValueError,match='exactly one Conference name'):ws.import_workbook(tmp_path,'bad.xlsx',edited_bytes(edit))


def test_blank_phase_row_does_not_drop_later_phase(tmp_path):
    def edit(w):
        for cell in w['Conference Setup'][16][:5]:cell.value=None
    with pytest.raises(ValueError,match='after a blank row'):ws.import_workbook(tmp_path,'bad.xlsx',edited_bytes(edit))


def test_unchanged_resave_reopens_project(tmp_path):
    p,c,_=ws.import_workbook(tmp_path,SAMPLE.name,SAMPLE.read_bytes())
    data=edited_bytes(lambda w:setattr(w['Registrations']['A2'],'number_format','@'))
    assert data!=SAMPLE.read_bytes()
    q,new,_=ws.import_workbook(tmp_path,'resaved.xlsx',data)
    assert p==q and c==new and len(list(tmp_path.iterdir()))==1


def test_accidental_upload_of_updated_locked_workbook(tmp_path,conf):
    root=tmp_path/'projects'
    model,witness=synthetic(conf,20)
    p=workbook(SAMPLE,model,tmp_path/'synthetic.xlsx')
    project,c,_=ws.import_workbook(root,p.name,p.read_bytes())
    result=QualityResult('FEASIBLE',witness,0,True,False,0,len(c.registrations))
    directory=project/'drafts'/'one'
    lc.write_new(lc.snapshot_path(directory,1,'draft'),lc.make_snapshot(c,1,result,{}))
    ws.approve(project,c,directory)
    w=load_workbook(p);w['Registrations']['K2']='Different comment';f=BytesIO();w.save(f);w.close()
    with pytest.raises(ValueError,match='already has locked assignments'):ws.import_workbook(root,'edited.xlsx',f.getvalue())
    assert len(list(root.iterdir()))==1 and ws.locked_attempt(project,c)==directory


def test_snapshot_write_interruption_is_atomic(tmp_path,monkeypatch):
    path=tmp_path/'saved.json';lc.write_new(path,{'original':True});before=path.read_bytes()
    def fail(*args):raise OSError('simulated disk failure')
    monkeypatch.setattr(lc.os,'link',fail)
    with pytest.raises(OSError,match='disk failure'):lc.write_new(tmp_path/'new.json',{'new':True})
    assert path.read_bytes()==before and not (tmp_path/'new.json').exists()
    assert list(tmp_path.iterdir())==[path]


def test_orphaned_lock_never_allows_new_initial_draft(tiny,tmp_path):
    p=tmp_path/'drafts'/'one';draft_fixture(tiny,p,1);ws.approve(tmp_path,tiny,p)
    lc.snapshot_path(p,1,'draft').unlink()
    with pytest.raises(ValueError,match='missing its original draft'):ws.locked_attempt(tmp_path,tiny)
    with pytest.raises(ValueError,match='missing its original draft'):ws.generate(tmp_path,tiny,[])
    assert lc.snapshot_path(p,1,'locked').exists()


def test_lost_initial_lock_with_revision_history_fails_closed(tiny,tmp_path):
    p=tmp_path/'drafts'/'one';draft_fixture(tiny,p,1);ws.approve(tmp_path,tiny,p)
    rw.history_directory(tmp_path,tiny);lc.snapshot_path(p,1,'locked').unlink()
    with pytest.raises(ValueError,match='initial approval is missing'):ws.generate(tmp_path,tiny,[])


@pytest.mark.parametrize('other',['AUDIT SCHOOL 1','Audit  School 1','Audit School １','Audit School 1\u200b'])
def test_duplicate_forms_identity(other):
    a=ROW.copy();a[1]='Audit School 1';b=a.copy();b[1]=other
    with pytest.raises(ValueError,match='Duplicate submission'):parse_responses(responses(a,b),status='Confirmed')


def test_missing_optional_form_columns_are_visible():
    data,added,_,warnings=convert(SAMPLE.name,SAMPLE.read_bytes(),responses(ROW[:6],headers=HEADERS[:6]),status='Confirmed')
    assert len(added)==1 and any('Optional response columns missing' in x for x in warnings)


def test_pending_confirmation_is_not_silently_skipped():
    data,added,_,_=convert(SAMPLE.name,SAMPLE.read_bytes(),responses(ROW),status='Pending')
    assert added[0].status=='Pending'
    with pytest.raises(ValueError,match='Pending, not Confirmed'):convert('saved.xlsx',data,responses(ROW),status='Confirmed')


def test_returned_actual_double_can_exceed_original_category_quota(conf):
    a=conf.registrations[0].model_copy(update={'total':3,'crisis':2,'ga':1,'spec':0,'crisis_rankings':'Roman Senate','ga_rankings':'WHO','spec_rankings':None})
    c=[conf.committees[0].model_copy(update={'capacity':1,'max_positions_per_school':1}),conf.committees[6].model_copy(update={'capacity':2,'max_positions_per_school':1})]
    t=conf.model_copy(update={'registrations':[a],'committees':c,'changes':[]})
    prior={p.id:a.school for p in lc.inventory(t)}
    assert check_solution(t,[a],lc.counts_from_owners(t,prior))==[]
    pid=next(p.id for p in lc.inventory(t) if p.seats==2)
    e=Change.model_validate({'Request timestamp':'2027-02-04 10:00:00','School name':a.school,'Change type':'Remove delegates','Crisis people':0,'GA people':2,'Spec/JCC people':0,'Positions surrendered (after release)':pid,'Status':'Confirmed'})
    _,schools,locks,audit,_=prepare_changes(t,t.model_copy(update={'changes':[e]}),2,prior)
    assert schools[0].quotas=={'Crisis':1,'GA':0,'Spec/JCC':0}
    assert pid not in locks and len(locks)==1 and audit[0]['quota_reconciliation']
    assert not check_solution(t,schools,lc.counts_from_owners(t,locks))


def test_cancel_unreleased_addition_without_surrendering_old_position(base):
    prior={lc.inventory(base)[0].id:base.registrations[0].school}
    a=event(base,'Add delegates',qty=1);b=event(base,'Remove delegates',qty=1,date='2027-02-03 12:00:00')
    _,schools,locks,audit,batches=prepare_changes(base,updated(base,a,b),2,prior)
    assert locks==prior and schools[0].total==1 and not audit[1]['released']
    assert all(name!=schools[0].school for name,_,_ in batches)
    with pytest.raises(ValueError,match='school-selected'):prepare_changes(base,updated(base,b),2,prior)


def test_complete_repeated_lifecycle_and_export_backup(conf,tmp_path,monkeypatch):
    # Known feasible 20-person starting allocation with spare capacity, then
    # exercise real saved state, exact owners, whole withdrawals, and backup.
    c,witness=synthetic(conf,20); file=workbook(SAMPLE,c,tmp_path/'small.xlsx')
    p,c,_=ws.import_workbook(tmp_path/'source',file.name,file.read_bytes())
    directory=p/'drafts'/'first'
    result=QualityResult('FEASIBLE',witness,0,True,False,0,len(c.registrations))
    lc.write_new(lc.snapshot_path(directory,1,'draft'),lc.make_snapshot(c,1,result,{}))
    ws.approve(p,c,directory)
    _,chain,_=rw.state(p,c); first=chain[-1]['owners'].copy(); events=[]
    # Withdraw one whole school, then the other. A deterministic fixture solver
    # returns counts from surviving locks; production validation checks them.
    def locked_solver(model,*,schools,locked_counts,priority_batches,time_limit,**kw):
        a=dict(locked_counts); assert not check_solution(model,schools,a)
        return QualityResult('OPTIMAL',a,category_moves(model,schools,a),True,True,len(priority_batches),len(priority_batches),soft_deviation=0,soft_proven=True)
    monkeypatch.setattr(rev,'solve_quality',locked_solver)
    for i,school in enumerate(c.registrations):
        events.append(Change.model_validate({'Request timestamp':f'2027-02-0{i+2}T12:00:00','School name':school.school,'Change type':'Withdraw school','Status':'Confirmed'}))
        u=c.model_copy(update={'changes':list(events)})
        _,path=rw.generate(p,c,u,2);assert path
        _,_,draft=rw.state(p,c)
        expected={pid:s for pid,s in first.items() if s not in {e.school for e in events}}
        assert draft['owners']==expected
        rw.approve(p,c)
    _,chain,draft=rw.state(p,c); assert not chain[-1]['owners'] and len(chain)==3 and draft is None
    restored=pb.restore(tmp_path/'restored',pb.backup(p))
    assert rw.state(restored,c)[1]==chain
    with pytest.raises(ValueError,match='already exists'):pb.restore(tmp_path/'restored',pb.backup(p))


@pytest.mark.parametrize('n',[500,1000,2000])
def test_scale_workbook_exact_inventory_and_recipient_exports(conf,tmp_path,n):
    model,witness=synthetic(conf,n)
    file=workbook(SAMPLE,model,tmp_path/'stress.xlsx'); assert ws.read_input(file)[0]==model
    owners,bundle=package(model,witness)
    positions={p.id:p for p in lc.inventory(model)}
    assert sum(positions[pid].seats for pid in owners)==n
    # Independently reopen EVERY recipient workbook and reconcile all position
    # IDs, seats, school ownership, and recipient-visible sheets.
    with ZipFile(BytesIO(bundle)) as z:
        assert z.testzip() is None
        school_files=[f for f in z.namelist() if f.startswith('School Assignments/')]
        committee_files=[f for f in z.namelist() if f.startswith('Committee Rosters/')]
        assert len(school_files)==n//10 and len(committee_files)==16
        found={}; seen=set()
        for name in school_files:
            book=load_workbook(BytesIO(z.read(name)),read_only=True,data_only=True)
            try:
                assert book.sheetnames==['Summary','Assignments']
                school=dict(list(book['Summary'].values)[1:])['Recipient']
                for r in list(book['Assignments'].values)[1:]:
                    pid=r[3];assert pid not in found and r[5]==positions[pid].seats
                    found[pid]=school
            finally:book.close()
        assert found==owners
        for name in committee_files:
            book=load_workbook(BytesIO(z.read(name)),read_only=True,data_only=True)
            try:
                assert book.sheetnames==['Summary','Roster']
                committee=dict(list(book['Summary'].values)[1:])['Recipient']
                for r in list(book['Roster'].values)[1:]:
                    pid=r[0]; assert pid not in seen and positions[pid].committee==committee
                    assert (r[2] or None)==owners.get(pid)
                    assert r[4]==(positions[pid].seats if pid in owners else 0)
                    seen.add(pid)
            finally:book.close()
        assert seen==set(positions)


# Differential testing: enumerate every possible owner assignment for five
# positions, with an independent, elementary feasibility oracle.
QUOTA_CASES=[((1,2,0),(1,0,2)),((0,1,0),(1,0,0)),((2,1,0),(0,0,2)),
             ((0,0,1),(2,0,0)),((1,0,1),(0,2,0)),((1,0,0),(1,0,0)),
             ((3,0,0),(0,2,0)),((1,2,1),(1,0,1))]


def miniature(conf, quotas):
    defs=[('Crisis','Crisis',2,1,2,None),('GA','GA',2,2,1,None),
          ('Joint A','Spec/JCC',1,1,1,'Joint'),('Joint B','Spec/JCC',1,1,1,'Joint')]
    committees=[Committee.model_validate({'Committee name':name,'Category':cat,'Capacity (people)':capacity,'Delegates per position':seats,'Max positions per school':cap,'JCC group (if any)':group}) for name,cat,capacity,seats,cap,group in defs]
    regs=[Registration.model_validate({'School name':f'Audit School {i}','Registration timestamp':datetime(2027,1,3,10,i),'Status':'Confirmed','Total delegates':sum(q),'Crisis requested':q[0],'GA requested':q[1],'Spec/JCC requested':q[2]}) for i,q in enumerate(quotas)]
    return conf.model_copy(update={'committees':committees,'registrations':regs,'changes':[]})


def exhaustive(model, check_checker=False):
    # This oracle operates on a fixed literal position list, not optimizer
    # variables, or the production position inventory constructor.
    positions=[('Crisis',0,1),('Crisis',0,1),('GA',1,2),('Joint A',2,1),('Joint B',2,1)]
    schools=model.registrations; feasible=[]
    for owners in product([-1,0,1],repeat=5):
        actual=[[0,0,0],[0,0,0]]; counts=Counter()
        for owner,(committee,cat,seats) in zip(owners,positions):
            if owner!=-1:
                actual[owner][cat]+=seats
                counts[schools[owner].school,committee]+=1
        q=[list(r.quotas.values()) for r in schools]
        valid=all(sum(actual[i])==sum(q[i]) and all(x==0 or y>0 for x,y in zip(actual[i],q[i])) and ((owners[3]==i)==(owners[4]==i)) for i in (0,1))
        if check_checker:
            assert (not check_solution(model,schools,counts))==valid, (q,owners)
        if valid:
            cost=sum(abs(x-y) for a,b in zip(actual,q) for x,y in zip(a,b))//2
            feasible.append(cost)
    return min(feasible) if feasible else None


@pytest.mark.parametrize('quotas',QUOTA_CASES)
def test_exhaustive_checker_agrees_with_independent_position_oracle(conf,quotas):
    exhaustive(miniature(conf,quotas),check_checker=True)


@pytest.mark.parametrize('quotas',QUOTA_CASES)
def test_real_solver_agrees_with_exhaustive_position_oracle(conf,quotas):
    pytest.importorskip('ortools')
    model=miniature(conf,quotas); optimum=exhaustive(model)
    result=solve_quality(model,'all',time_limit=5)
    if optimum is None:
        assert result.status=='INFEASIBLE' and not result.allocations
    else:
        assert result.status in ('FEASIBLE','OPTIMAL')
        assert not check_solution(model,model.registrations,result.allocations)
        assert category_moves(model,model.registrations,result.allocations)==optimum
