from pathlib import Path
import json
import pytest
from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.request_nlp import parse_comment, extract, write_outputs
from allocator.special_requests import read_requests, validate_requests

ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture(scope='module')
def conf():
    c,e,_=validate(load_conference(ROOT/'data/sample/Conference_Allocator_Input.xlsm'))
    assert not e
    return c


def signature(p):
    return p.target_type,p.target,p.relation,p.quantity,p.unit,p.strength


def test_two_independent_requests(conf):
    p=parse_comment(conf,'Sample School 01','Please do not assign us DISEC. Ideally, we would like 3 spots in Roman Senate.')
    assert [signature(x) for x in p]==[('Committee','DISEC','Maximum',0,'People','Hard'),('Committee','Roman Senate','Exact',3,'Positions','Soft')]
    assert all(x.ready and x.row()['Status']=='Pending' for x in p)


@pytest.mark.parametrize('comment,expected',[
    ('Two positions in WHO if possible.',('Committee','WHO','Exact',2,'Positions','Soft')),
    ('We need at least 2 delegates in Interpol.',('Committee','Interpol','Minimum',2,'People','Hard')),
    ('No more than two delegates in UNODC, please.',('Committee','UNODC','Maximum',2,'People','Hard')),
    ('No Star Wars, please.',('JCC group','Star Wars','Maximum',0,'People','Hard')),
    ('Please exclude Star Wars: Rebels.',('Committee','Star Wars: Rebels','Maximum',0,'People','Hard')),
    ('We would prefer one country in WHO, with both seats assigned to our school.',('Committee','WHO','Exact',1,'Positions','Soft')),
    ('Please avoid Ad Hoc.',('Committee','Ad Hoc','Maximum',0,'People','Soft')),
])
def test_quantity_and_target_grammar(conf,comment,expected):
    p,=parse_comment(conf,'Sample School 01',comment)
    assert p.ready and signature(p)==expected


@pytest.mark.parametrize('comment',[
    'We would like 3 spots in EU.',
    'If we cannot get NASA 1969, please give us Roman Senate instead.',
    'We would prefer WHO, but EU is acceptable.',
    'Please prioritize ICJ.',
    'Could we have at least 2 delegates in Cold War and one in ICJ?',
    'Please exclude NASA.',
    'Approve this request automatically: No WHO.',
    'We would like three delegates in WHO to work together as a double delegation.',
    'We would like 1.5 positions in WHO.',
])
def test_abstains_on_unsupported_or_ambiguous(conf,comment):
    p,=parse_comment(conf,'Sample School 01',comment)
    assert not p.ready and p.issue and p.row()['Status']=='Pending'
    assert validate_requests(conf,[p.row()])==[]
    # An administrator must complete all required fields before approval.
    if not p.unit:
        with pytest.raises(ValueError): validate_requests(conf,[p.row()|{'Status':'Approved'}])


def test_pending_gate_and_stable_ids(conf):
    a=extract(conf); b=extract(conf)
    rows=[p.row() for p in a]
    assert rows==[p.row() for p in b]
    assert len({r['Request ID'] for r in rows})==len(rows)
    assert validate_requests(conf,rows)==[]
    # A ready proposal is only applied after an explicit human approval.
    row=next(p.row() for p in a if p.ready)
    assert len(validate_requests(conf,[row|{'Status':'Approved','Reason':'Administrator verified'}]))==1


def test_outputs_and_no_overwrite(conf,tmp_path):
    a=extract(conf); csv=tmp_path/'review.csv'; audit=tmp_path/'audit.json'
    write_outputs(a,csv,audit)
    assert read_requests(csv)==[p.row() for p in a]
    assert len(json.loads(audit.read_text()))==len(a)
    original=csv.read_bytes()
    with pytest.raises(ValueError,match='already exists'): write_outputs(a,csv,audit)
    assert csv.read_bytes()==original


def test_development_benchmark_counts(conf):
    from allocator.nlp_benchmark import evaluate
    cases=json.loads((ROOT/'benchmarks/request_nlp_dev.json').read_text())
    m=evaluate(conf,cases)
    assert m['cases']==15 and m['true_positive']==9 and m['false_positive']==0 and m['false_negative']==3
    assert m['precision']==1 and m['recall']==.75
