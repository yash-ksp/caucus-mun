from datetime import datetime
from pathlib import Path
import json
import pytest
from openpyxl import load_workbook
from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.models import Change
from allocator.changes import prepare_changes, run_changes
from allocator.lifecycle import inventory, fill_positions, make_snapshot, write_new, snapshot_path, lock_draft
from allocator.quality import QualityResult

@pytest.fixture
def base():
    conf, errors, _ = validate(load_conference(Path(__file__).resolve().parents[1] / 'data/sample/Conference_Allocator_Input.xlsm'))
    assert not errors
    return conf

@pytest.fixture
def tiny(base):
    a = base.registrations[0].model_copy(update={'total': 5, 'crisis': 1, 'ga': 2, 'spec': 2})
    b = base.registrations[-1].model_copy(update={'total': 1, 'crisis': 1, 'ga': 0, 'spec': 0})
    committees = [base.committees[i] for i in (0, 6, 13, 14)]
    return base.model_copy(update={'registrations':[a,b], 'committees':committees,'changes':[]})

def prior(tiny):
    a=tiny.registrations[0]
    return {next(p.id for p in inventory(tiny) if p.committee==c.name):a.school for c in tiny.committees}

def event(tiny, kind, q=(0,0,0), ids=None, name=None, date='2027-02-02 11:30:00', status='Confirmed'):
    return Change.model_validate({'Request timestamp':date,'School name':name or tiny.registrations[0].school,
        'Change type':kind, 'Crisis people':q[0], 'GA people':q[1], 'Spec/JCC people':q[2],
        'Positions surrendered (after release)':ids,'Status':status})

def update(tiny,*events):
    return tiny.model_copy(update={'changes':list(events)})

def test_addition_uses_amendment_priority(tiny):
    e=event(tiny,'Add delegates',(1,0,0))
    _, schools, locks, audit, batches=prepare_changes(tiny,update(tiny,e),2,prior(tiny))
    assert schools[0].total==6 and schools[0].rankings==tiny.registrations[0].rankings
    assert locks==prior(tiny) and audit[0]['after']==6
    assert (schools[0].school,e.timestamp,1) in batches
    assert (schools[0].school,schools[0].timestamp,5) not in batches

def test_new_category_eligible(tiny):
    b=tiny.registrations[1]
    e=event(tiny,'Add delegates',(0,2,0),name=b.school,date='2027-02-07 11:30:00')
    # Feb 7 outside late phase; do not silently apply.
    with pytest.raises(ValueError, match='selected round'):
        prepare_changes(tiny,update(tiny,e),2,prior(tiny))
    e=event(tiny,'Add delegates',(0,2,0),name=b.school,date='2027-02-06 18:30:00')
    _, schools, _, _, batches=prepare_changes(tiny,update(tiny,e),2,prior(tiny))
    assert schools[1].ga==2 and len(batches)==2

def test_full_withdrawal_releases_all(tiny):
    _, schools, locks, audit, _=prepare_changes(tiny,update(tiny,event(tiny,'Withdraw school')),2,prior(tiny))
    assert len(schools)==1 and locks=={} and set(audit[0]['released'])==set(prior(tiny))

def test_double_surrender_must_match_people(tiny):
    pid=next(p.id for p in inventory(tiny) if p.seats==2)
    with pytest.raises(ValueError,match='double positions'):
        prepare_changes(tiny,update(tiny,event(tiny,'Remove delegates',(0,1,0),pid)),2,prior(tiny))
    _, schools, locks, audit, _=prepare_changes(tiny,update(tiny,event(tiny,'Remove delegates',(0,2,0),pid)),2,prior(tiny))
    assert schools[0].total==3 and pid not in locks and audit[0]['released']==[pid]

def test_jcc_surrender_requires_both_sides(tiny):
    ids=[p.id for p in inventory(tiny) if p.jcc_group and p.id in prior(tiny)]
    with pytest.raises(ValueError,match='surrender remaining positions'):
        prepare_changes(tiny,update(tiny,event(tiny,'Remove delegates',(0,0,1),ids[0])),2,prior(tiny))
    _, schools, locks, _, _=prepare_changes(tiny,update(tiny,event(tiny,'Remove delegates',(0,0,2),';'.join(ids))),2,prior(tiny))
    assert schools[0].total==3 and not set(ids)&set(locks)

def test_missing_or_foreign_position(tiny):
    for ids in (None,'C01-P999'):
        with pytest.raises(ValueError,match='position'):
            prepare_changes(tiny,update(tiny,event(tiny,'Remove delegates',(1,0,0),ids)),2,prior(tiny))

def test_pending_ignored_and_frozen_config(tiny):
    _, schools, locks, audit, _=prepare_changes(tiny,update(tiny,event(tiny,'Withdraw school',status='Pending')),2,prior(tiny))
    assert len(schools)==2 and locks==prior(tiny) and not audit
    with pytest.raises(ValueError,match='Only the Changes tab'):
        prepare_changes(tiny,tiny.model_copy(update={'name':'different'}),2,prior(tiny))

def test_before_release_remove(tiny):
    e=event(tiny,'Remove delegates',(0,2,0),date='2027-01-04 12:00:00')
    _, schools, locks, _, batches=prepare_changes(tiny,update(tiny,e),1,{})
    assert schools[0].total==3 and not locks and batches[0][2]==3

def test_end_to_end_changes(tiny,tmp_path):
    a=tiny.registrations[0]
    result=QualityResult('FEASIBLE',{(a.school,c.name):1 for c in tiny.committees},0,True,False,0,1)
    state=tmp_path/'baseline'
    data=make_snapshot(tiny,1,result,{})
    write_new(snapshot_path(state,1,'draft'),data)
    lock_draft(tiny,state,1)
    e=event(tiny,'Add delegates',(1,0,0))
    result,path=run_changes(tiny,update(tiny,e),state,2,tmp_path/'amended',time_limit=10)
    assert path and result.status in ('FEASIBLE','OPTIMAL')
    saved=json.loads((path/'state.json').read_text())
    assert all(saved['owners'][pid]==owner for pid,owner in data['owners'].items())
    assert saved['effective_registrations'][0]['total']==6
    wb=load_workbook(path/'allocation.xlsx',data_only=True)
    assert 'Changes Applied' in wb.sheetnames
    wb.close()
    assert not snapshot_path(state,2,'draft').exists()
