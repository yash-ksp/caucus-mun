from pathlib import Path
import pytest
from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.special_requests import (Request, HEADERS, read_requests, validate_requests,
    value, violation, hard_errors, soft_penalty, add_report)
from allocator.quality import solve_quality, QualityResult
from allocator.reporting import build_report

ROOT = Path(__file__).resolve().parents[1]

@pytest.fixture
def conf():
    c, errors, _ = validate(load_conference(ROOT/'data/sample/Conference_Allocator_Input.xlsm'))
    assert not errors
    return c


def row(**updates):
    return dict(zip(HEADERS,['r1','Sample School 01','Committee','Roman Senate','Minimum','1','People','Hard','Approved','Reviewed by admin'])) | updates


def req(school, target, relation, quantity, strength='Hard', unit='People', rid='r1', target_type='Committee'):
    return Request(rid, school, target_type, target, relation, quantity, unit, strength, 'Reviewed')


def tiny(conf):
    r = conf.registrations[0].model_copy(update={'total':2,'crisis':2,'ga':0,'spec':0,'crisis_rankings':'Roman Senate, India 1935'})
    cs = [c.model_copy(update={'capacity':2,'max_positions_per_school':2}) for c in conf.committees[:2]]
    return conf.model_copy(update={'registrations':[r], 'committees':cs, 'changes':[]})


def test_example_approval_gate(conf):
    rows = read_requests(ROOT/'templates/special_requests_example.csv')
    approved = validate_requests(conf, rows)
    assert len(rows)==6 and len(approved)==4
    assert all(r.id not in ('SR-005','SR-006') for r in approved)


def test_pending_ambiguous_rejected_never_applied(conf):
    assert validate_requests(conf,[row(Status='Pending', Unit='', Target=''),row(**{'Request ID':'r2','Status':'Rejected','School':'Unknown'})])==[]
    with pytest.raises(ValueError, match='unit'):
        validate_requests(conf,[row(Unit='')])


def test_bad_approved_values_and_duplicates(conf):
    for updates in ({'School':'Missing'}, {'Target':'Unknown'}, {'Quantity':'1.5'}, {'Strength':'Maybe'}, {'Status':'yes'}, {'Reason':''}):
        with pytest.raises(ValueError): validate_requests(conf,[row(**updates)])
    with pytest.raises(ValueError,match='duplicate request ID'):
        validate_requests(conf,[row(),row()])
    with pytest.raises(ValueError,match='duplicate approved constraint'):
        validate_requests(conf,[row(),row(**{'Request ID':'r2'})])


def test_people_positions_and_group_targets(conf):
    s=conf.registrations[0].school
    allocation={(s,'WHO'):2,(s,'Cold War: USA'):2,(s,'Cold War: USSR'):1}
    assert value(conf,allocation,req(s,'WHO','Exact',4))==4
    assert value(conf,allocation,req(s,'WHO','Exact',2,unit='Positions'))==2
    assert value(conf,allocation,req(s,'Cold War','Minimum',3,target_type='JCC group'))==3
    assert value(conf,allocation,req(s,'GA','Minimum',4,target_type='Category'))==4


def test_independent_hard_and_soft_checks(conf):
    s=conf.registrations[0].school
    a={(s,'Roman Senate'):2}
    hard=req(s,'Roman Senate','Maximum',0)
    soft=req(s,'Roman Senate','Exact',3,'Soft',rid='s1')
    assert hard_errors(conf,a,[hard,soft]) and soft_penalty(conf,a,[hard,soft])==1
    assert violation(3,req(s,'Roman Senate','Minimum',1))==0
    assert violation(1,req(s,'Roman Senate','Maximum',3))==0


def test_audit_report(conf):
    c=tiny(conf); s=c.registrations[0].school
    allocations={(s,'Roman Senate'):2,(s,'India 1935'):0}
    rows=[row(), row(**{'Request ID':'r2','Status':'Pending','Unit':''})]
    approved=validate_requests(c,rows)
    result=QualityResult('OPTIMAL',allocations,0,True,True,1,1,soft_deviation=0,soft_proven=True)
    wb=build_report(c,c.registrations,result,'initial')
    add_report(wb,c,c.registrations,result,rows,approved)
    ws=wb['Special Requests']
    assert ws['K2'].value==2 and ws['M2'].value=='Met'
    assert ws['K3'].value is None and ws['M3'].value=='Not applied'
    wb.close()


def test_hard_exclusion_and_soft_priority(conf):
    c=tiny(conf); s=c.registrations[0].school
    hard=req(s,'Roman Senate','Maximum',0)
    result=solve_quality(c,time_limit=5,special_requests=[hard])
    assert result.status=='OPTIMAL' and result.allocations[s,'India 1935']==2
    soft=req(s,'India 1935','Exact',2,'Soft',rid='s1')
    result=solve_quality(c,time_limit=5,special_requests=[soft])
    assert result.status=='OPTIMAL' and result.soft_proven and result.soft_deviation==0
    assert result.allocations[s,'India 1935']==2


def test_hard_request_infeasible_without_relaxing_cap(conf):
    c=tiny(conf); s=c.registrations[0].school
    result=solve_quality(c,time_limit=5,special_requests=[req(s,'Roman Senate','Minimum',3)])
    assert result.status=='INFEASIBLE' and not result.allocations
    assert result.diagnostics.findings[0].code=='HARD_REQUESTS'
    assert result.diagnostics.minimum_unassigned is None


def test_soft_conflict_minimum_and_category_priority(conf):
    c=tiny(conf); s=c.registrations[0].school
    soft=[req(s,'Roman Senate','Exact',2,'Soft'),req(s,'India 1935','Exact',2,'Soft',rid='s2')]
    result=solve_quality(c,time_limit=5,special_requests=soft)
    assert result.status=='OPTIMAL' and result.soft_proven and result.soft_deviation==2
    ga=next(k for k in conf.committees if k.name=='DISEC')
    r=c.registrations[0].model_copy(update={'crisis':1,'ga':1,'ga_rankings':'DISEC'})
    c=c.model_copy(update={'registrations':[r],'committees':c.committees+[ga]})
    result=solve_quality(c,time_limit=5,special_requests=[req(s,'DISEC','Exact',2,'Soft')])
    assert result.status=='OPTIMAL' and result.moved==0 and result.soft_deviation==1
