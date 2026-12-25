import pytest
from allocator import local_workspace as ws
from allocator.request_review_ui import apply_decision, readiness
from allocator.special_requests import validate_requests
from test_lifecycle import conf


def test_ambiguous_approval_does_not_poison_register(conf):
    rows = ws.proposals(conf)
    row = next(r for r in rows if r['Request ID']=='NLP-f35f9b925501db28a731418f')
    assert readiness(conf,row)=='Needs clarification'
    with pytest.raises(ValueError,match='Sample School 02: fill in'):
        apply_decision(conf,rows,row['Request ID'],'Approved',{})
    assert row['Status']=='Pending' and not validate_requests(conf,rows)


def test_approve_one_reject_incomplete_keep_other_pending(conf):
    rows = ws.proposals(conf)
    ready = next(r for r in rows if r['Target']=='DISEC' and r['School']=='Sample School 01')
    ambiguous = next(r for r in rows if r['Request ID']=='NLP-f35f9b925501db28a731418f')
    after = apply_decision(conf,rows,ready['Request ID'],'Approved',{})
    assert len(validate_requests(conf,after))==1
    rejected = apply_decision(conf,after,ambiguous['Request ID'],'Rejected',{})
    assert len(validate_requests(conf,rejected))==1
    pending = apply_decision(conf,rejected,ready['Request ID'],'Pending',{})
    assert not validate_requests(conf,pending)
    assert all(r['Status']=='Pending' for r in rows)


def test_manual_interpretation(conf):
    rows=ws.proposals(conf)
    rid='NLP-f35f9b925501db28a731418f'
    fields={'Target type':'Committee','Target':'WHO','Relation':'Exact','Quantity':'2','Unit':'Positions','Strength':'Soft'}
    updated=apply_decision(conf,rows,rid,'Approved',fields)
    req,=validate_requests(conf,updated)
    assert req.target=='WHO' and req.quantity==2 and req.unit=='Positions'
    with pytest.raises(ValueError,match='Sample School 02: quantity'):
        apply_decision(conf,rows,rid,'Approved',dict(fields,Quantity='two'))
