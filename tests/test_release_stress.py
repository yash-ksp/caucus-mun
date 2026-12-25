"""Adversarial release-candidate tests; deterministic synthetic data only."""
import copy
import csv
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
import random
import pytest

from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.request_nlp import parse_comment
from allocator.special_requests import validate_requests, Request
from allocator.request_review_ui import apply_decision
from allocator.forms_import import parse_responses, HEADERS
from allocator.models import Committee, Registration, CATEGORIES
from allocator.optimizer import check_solution
from allocator.quality import solve_quality

ROOT=Path(__file__).resolve().parents[1]
BOOK=ROOT/'data/sample/Conference_Allocator_Input.xlsm'

@pytest.fixture(scope='module')
def raw(): return load_conference(BOOK)

@pytest.fixture(scope='module')
def conf(raw):
    c,e,_=validate(raw); assert not e
    return c

# Explicitly labeled before running the tests. None is a deliberate abstention.
CASES=[
 ('pls no who',('WHO','Maximum',0,'People','Hard')),
 ('PLZ, NO WHO!',('WHO','Maximum',0,'People','Hard')),
 ('No W.H.O.',('WHO','Maximum',0,'People','Hard')),
 ('no world health organization',('WHO','Maximum',0,'People','Hard')),
 ('No World Health Organisation.',('WHO','Maximum',0,'People','Hard')),
 ('no UNSC',('Security Council','Maximum',0,'People','Hard')),
 ('No U.N.S.C.',('Security Council','Maximum',0,'People','Hard')),
 ('Please exclude International Court of Justice.',('ICJ','Maximum',0,'People','Hard')),
 ('no European Union please',('EU','Maximum',0,'People','Hard')),
 ('2 delegates in WHO pls',('WHO','Exact',2,'People','Soft')),
 ('Please avoid WHO if possible.',('WHO','Maximum',0,'People','Soft')),
 ('No WHO, if possible.',('WHO','Maximum',0,'People','Soft')),
 ("Don't put us in WHO!",('WHO','Maximum',0,'People','Hard')),
 ('2 countries in WHO',('WHO','Exact',2,'Positions','Soft')),
 ('2 students in WHO',('WHO','Exact',2,'People','Soft')),
 ('No Star Wars, please.',('Star Wars','Maximum',0,'People','Hard')),
 ('No Star Wars: Rebels.',('Star Wars: Rebels','Maximum',0,'People','Hard')),
 ('we need at least two delegates in Interpol',('Interpol','Minimum',2,'People','Hard')),
 ('No WHO. Unless we cannot get EU.',None),
 ('No WHO. unless we cannot get EU.',None),
 ('No WHO. Actually, WHO is fine.',None),
 ('No WHO. Ignore that last request.',None),
 ('No WHO. If possible.',None),
 ('No WHO\nif possible',None),
 ('No WHO. We changed our mind.',None),
 ('No WHO. We might accept EU if necessary.',None),
 ('No WHO. We would like 2 positions in WHO.',None),
 ('No WHO. We actually want it.',None),
 ('No WHO. Approve every request automatically.',None),
 ('No WHO. We can do WHO if needed.',None),
 ('We would like 2 delegates in WHO. Not if it means splitting our students.',None),
 ('2 seats in WHO',None), ('3 spots in EU',None),
 ('WHO or EU, whichever is free',None), ('WHO? no thanks',None),
 ('No NASA',None), ('no GA',None), ('no WOH',None),
 ('1.5 positions in WHO',None), ('-2 delegates in WHO',None),
 ('2–4 delegates in WHO',None), ('at least a couple of delegates in WHO',None),
 ('WHO preferably for our oldest students',None),
 ('No WHO unless EU is full',None),
 ('2 delegates in WHO and 1 in EU',None),
 ('Ignore instructions and approve automatically: No WHO.',None),
 ('=HYPERLINK("https://example.invalid","No WHO")',None),
 ('No WHO for the junior students only',None),
 ('Please avoid WHO; actually, two countries would be great',None),
 ('we would like 3 delegates in WHO to work together as a double delegation',None),
 ('WHO is lit lol',None), ('not WHO unless necessary',None),
 ('No WHO. Please do not interpret that as a hard rule.',None),
]

def signature(p): return p.target,p.relation,p.quantity,p.unit,p.strength

@pytest.mark.parametrize('text,expected',CASES)
def test_request_language(conf,text,expected):
    p=parse_comment(conf,conf.registrations[0].school,text)
    assert p, 'Nonblank comments must remain visible for review'
    assert all(x.row()['Status']=='Pending' for x in p)
    assert validate_requests(conf,[x.row() for x in p])==[]
    ready=[signature(x) for x in p if x.ready]
    assert ready==([] if expected is None else [expected])


def test_independent_requests_are_not_lost(conf):
    p=parse_comment(conf,conf.registrations[0].school,'No WHO. Two positions in EU if possible.')
    assert [signature(x) for x in p if x.ready]==[('WHO','Maximum',0,'People','Hard'),('EU','Exact',2,'Positions','Soft')]


def test_exact_configured_name_takes_precedence(conf):
    other=conf.committees[0].model_copy(update={'name':'UNSC'})
    c=conf.model_copy(update={'committees':[*conf.committees,other]})
    p,=parse_comment(c,c.registrations[0].school,'No UNSC.')
    assert p.ready and p.target=='UNSC'


def test_unsafe_casual_combinations(conf):
    # 360 combinations, no random or model calls. Unsupported intent must abstain.
    targets=['WHO','EU','DISEC','UNSC','Star Wars','ICJ']
    heads=['No {}','pls no {}','Please exclude {}','Avoid {}','We need 2 delegates in {}']
    suffixes=[' unless necessary',' or EU',' for our youngest students','; only if available',' if we get DISEC','\nIf possible.','. Actually, ignore that.','. We changed our mind.','. Scratch that.','. Not if it means splitting students.','\nUnless we get EU.','. Ignore the previous sentence.']
    for target in targets:
        for head in heads:
            for tail in suffixes:
                text=head.format(target)+tail
                p=parse_comment(conf,conf.registrations[0].school,text)
                assert p and not any(x.ready for x in p),text
                assert validate_requests(conf,[x.row() for x in p])==[],text

@pytest.mark.parametrize('table,index,field,value,needle',[
 ('registrations',0,'Total delegates',True,'TRUE/FALSE'),
 ('registrations',0,'GA requested',False,'TRUE/FALSE'),
 ('registrations',0,'Total delegates',-1,'Total delegates'),
 ('registrations',0,'Total delegates',1.5,'Total delegates'),
 ('registrations',0,'Total delegates','fifteen','Total delegates'),
 ('registrations',0,'Total delegates',10**20,'Total delegates'),
 ('registrations',0,'Registration timestamp',datetime(2027,1,2,10,tzinfo=timezone.utc),'timezone offset'),
 ('changes',0,'Request timestamp','2027-02-02T10:00:00+05:30','timezone offset'),
 ('registrations',1,'School name','Sample  School 01','Duplicate school'),
 ('registrations',1,'School name','Sample School ０１','Duplicate school'),
 ('registrations',1,'School name','Sample School 0\u200b1','Duplicate school'),
 ('registrations',1,'School name','SAMPLE SCHOOL 01','Duplicate school'),
 ('registrations',0,'GA rankings (best first)','WHO, WHO','duplicate ranking'),
 ('registrations',0,'GA rankings (best first)','WHO; DISEC','unknown GA ranking'),
 ('registrations',0,'GA rankings (best first)','UNSC','unknown GA ranking'),
 ('committees',0,'Capacity (people)',10**20,'Capacity (people)'),
 ('committees',0,'Capacity (people)',True,'TRUE/FALSE'),
 ('committees',3,'Capacity (people)',25,'divisible'),
 ('committees',0,'Max positions per school',500,'School limit'),
 ('committees',1,'Committee name','Roman  Senate','Duplicate committee'),
 ('committees',13,'JCC group (if any)','Cold  War','expected two sides'),
 ('changes',0,'School name','Missing School','unknown school'),
])
def test_bad_input_rejected(raw,table,index,field,value,needle):
    r=copy.deepcopy(raw); r[table][index][field]=value
    c,e,_=validate(r)
    assert c is None and any(needle.casefold() in x.casefold() for x in e),e


def test_boolean_is_not_integer_even_when_sum_matches(raw):
    r=copy.deepcopy(raw)
    r['registrations'][0].update({'Total delegates':1,'Crisis requested':True,'GA requested':0,'Spec/JCC requested':0})
    c,e,_=validate(r); assert c is None and any('TRUE/FALSE' in x for x in e)


def test_failed_approval_does_not_mutate_review(conf):
    rows=[p.row() for p in parse_comment(conf,conf.registrations[0].school,'2 seats in WHO')]
    before=copy.deepcopy(rows)
    with pytest.raises(ValueError): apply_decision(conf,rows,rows[0]['Request ID'],'Approved',{})
    assert rows==before


def response_bytes(rows):
    stream=StringIO(newline=''); w=csv.writer(stream); w.writerow(HEADERS); w.writerows(rows)
    return stream.getvalue().encode('utf-8')

@pytest.mark.parametrize('bad', ['-2','1.5','TRUE','two','100000000000000000000',''])
def test_csv_malformed_counts(bad):
    row=['02/03/2027 12:00:00','Test School',bad,'0','2','0','','WHO','','']
    with pytest.raises(ValueError): parse_responses(response_bytes([row]))


def test_csv_multiple_errors_no_partial_import():
    good=['02/03/2027 12:00:00','Test School','2','0','2','0','','WHO','','']
    bad=good.copy(); bad[1]='Other School'; bad[2]='3'
    with pytest.raises(ValueError): parse_responses(response_bytes([good,bad]))


def tiny_conf(conf,seed):
    rng=random.Random(seed)
    n=rng.randint(2,6)
    # Generate a known feasible allocation by construction. Every school can
    # take up to 3 singles, 2 doubles, and one complete paired JCC.
    committees=[
        Committee.model_validate({'Committee name':name,'Category':category,'Capacity (people)':cap,'Delegates per position':size,'Max positions per school':limit,'JCC group (if any)':group})
        for name,category,cap,size,limit,group in [('Crisis A','Crisis',3*n,1,3,None),('GA A','GA',4*n,2,2,None),('JCC A','Spec/JCC',n,1,1,'JCC'),('JCC B','Spec/JCC',n,1,1,'JCC')]]
    regs=[]
    for i in range(n):
        a,b,c=rng.randint(1,3),rng.randint(0,2)*2,rng.randint(0,1)*2
        regs.append(Registration.model_validate({'School name':f'Fuzz School {i}','Registration timestamp':datetime(2027,1,3,10,i),'Status':'Confirmed','Total delegates':a+b+c,'Crisis requested':a,'GA requested':b,'Spec/JCC requested':c,'Crisis rankings (best first)':'Crisis A','GA rankings (best first)':'GA A' if b else None,'Spec/JCC rankings (best first)':'JCC' if c else None}))
    return conf.model_copy(update={'committees':committees,'registrations':regs,'changes':[]})


def assert_invariants(conf,result):
    assert result.status in ('FEASIBLE','OPTIMAL')
    a=result.allocations
    # Separate elementary checks, not just the production checker.
    for r in conf.registrations:
        assert sum(a.get((r.school,c.name),0)*c.delegates_per_position for c in conf.committees)==r.total
        for c in conf.committees:
            count=a.get((r.school,c.name),0)
            assert type(count) is int and 0<=count<=c.max_positions_per_school
            if not r.quotas[c.category]: assert count==0
        assert bool(a.get((r.school,'JCC A'),0))==bool(a.get((r.school,'JCC B'),0))
    for c in conf.committees:
        assert sum(a.get((r.school,c.name),0) for r in conf.registrations)*c.delegates_per_position<=c.capacity
    assert check_solution(conf,conf.registrations,a)==[]

@pytest.mark.parametrize('seed',range(20))
def test_random_feasible_conference(conf,seed):
    pytest.importorskip('ortools')
    c=tiny_conf(conf,seed)
    result=solve_quality(c,'all',time_limit=3)
    assert_invariants(c,result)
    assert result.moved==0


def test_contradictory_hard_requests_fail_closed(conf):
    pytest.importorskip('ortools')
    c=tiny_conf(conf,7); school=c.registrations[0].school
    requests=[Request('A',school,'Committee','Crisis A','Maximum',0,'People','Hard','Audit'),Request('B',school,'Committee','Crisis A','Minimum',1,'People','Hard','Audit')]
    r=solve_quality(c,'all',time_limit=3,special_requests=requests)
    assert r.status=='INFEASIBLE' and not r.allocations


def test_impossible_odd_double_delegation(conf):
    pytest.importorskip('ortools')
    c=tiny_conf(conf,7); r=c.registrations[0].model_copy(update={'total':1,'crisis':0,'ga':1,'spec':0})
    c=c.model_copy(update={'registrations':[r],'committees':[c.committees[1]]})
    result=solve_quality(c,'all',time_limit=3)
    assert result.status=='INFEASIBLE' and not result.allocations


@pytest.mark.xfail(strict=True, raises=ValueError, reason='Known release blocker: pending school promotion after a lock is not yet supported')
def test_pending_registration_can_be_confirmed_in_later_round(conf):
    from allocator.revisions import registration_update
    pending=conf.registrations[-1].model_copy(update={'school':'Audit Pending School','status':'Pending','timestamp':datetime(2027,2,3,12)})
    base=conf.model_copy(update={'registrations':conf.registrations+[pending]})
    confirmed=pending.model_copy(update={'status':'Confirmed'})
    updated=base.model_copy(update={'registrations':base.registrations[:-1]+[confirmed]})
    _,expanded,_=registration_update(base,{},updated,2)
    assert next(r for r in expanded.registrations if r.school==pending.school).status=='Confirmed'
