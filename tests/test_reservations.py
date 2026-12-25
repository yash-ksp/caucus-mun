"""Tests for explicit draft reservations and safe reoptimization branches."""
import json
from pathlib import Path
import pytest
from openpyxl import load_workbook

from allocator import lifecycle as lc, revisions as rev
from allocator.quality import QualityResult
from allocator.reservations import read_reservations, reservation_owners


@pytest.fixture
def tiny():
    base = rev.load_input(Path(__file__).resolve().parents[1] / 'data/sample/Conference_Allocator_Input.xlsm')
    a = base.registrations[0].model_copy(update={'total':1,'crisis':1,'ga':0,'spec':0})
    b = base.registrations[-1].model_copy(update={'total':1,'crisis':1,'ga':0,'spec':0})
    c = base.committees[0].model_copy(update={'capacity':4,'max_positions_per_school':2,'position_names':None})
    return base.model_copy(update={'registrations':[a,b],'committees':[c],'changes':[]})


def record(school, pid='C01-P004'):
    return {'School':school, 'Position ID':pid, 'Reason':'Approved organizer request'}


def init(tiny, tmp_path):
    legacy = tmp_path/'legacy'; directory = tmp_path/'rev'
    a = tiny.registrations[0]
    result = QualityResult('FEASIBLE',{(a.school,tiny.committees[0].name):1},0,True,False,0,1)
    data = lc.make_snapshot(tiny,1,result,{})
    lc.write_new(lc.snapshot_path(legacy,1,'draft'),data)
    lc.lock_draft(tiny,legacy,1)
    rev.initial_state(tiny,legacy,1,directory)
    return directory


def test_csv_and_invalid_rows(tiny,tmp_path):
    path = tmp_path/'r.csv'
    path.write_text('Position ID,School,Reason\nC01-P004,'+tiny.registrations[0].school+',Approved\n')
    assert read_reservations(path)[0]['Position ID']=='C01-P004'
    path.write_text('Position ID,School,Reason\nC01-P004,X\n')
    with pytest.raises(ValueError,match='Malformed'):
        read_reservations(path)


def test_reject_duplicate_unknown_and_locked(tiny):
    school=tiny.registrations[0].school
    row=record(school)
    for records, prior, error in [([row,row],{},'Duplicate'),([record(school,'bad')],{},'Unknown position'),
                                  ([record('Unknown')],{},'not active'),([row],{'C01-P004':school},'already locked')]:
        with pytest.raises(ValueError,match=error):
            reservation_owners(tiny,tiny.registrations,prior,records)


def test_reject_overallocation_and_excluded_category(tiny):
    school=tiny.registrations[0].school
    with pytest.raises(ValueError,match='exceed delegation'):
        reservation_owners(tiny,tiny.registrations,{},[record(school,'C01-P001'),record(school)])
    c=tiny.committees[0].model_copy(update={'category':'GA'})
    with pytest.raises(ValueError,match='excluded category'):
        reservation_owners(tiny.model_copy(update={'committees':[c]}),tiny.registrations,{},[record(school)])


def test_whole_double_and_representation_limit(tiny):
    school=tiny.registrations[0].school
    c=tiny.committees[0].model_copy(update={'delegates_per_position':2,'max_positions_per_school':1})
    conf=tiny.model_copy(update={'committees':[c]})
    with pytest.raises(ValueError,match='exceed delegation'):
        reservation_owners(conf,conf.registrations,{},[record(school,'C01-P001')])
    a=tiny.registrations[0].model_copy(update={'total':4,'crisis':4})
    with pytest.raises(ValueError,match='representation limit'):
        reservation_owners(conf,[a],{},[record(school,'C01-P001'),record(school,'C01-P002')])


def test_initial_reserved_position_and_report(tiny,tmp_path,monkeypatch):
    school=tiny.registrations[0].school; key=(school,tiny.committees[0].name)
    def fake(conf,**kwargs):
        assert kwargs['locked_counts']=={} and kwargs['reserved_counts']=={key:1}
        return QualityResult('OPTIMAL',{key:1},0,True,True,1,1)
    monkeypatch.setattr(lc,'solve_quality',fake)
    _,path=lc.save_draft(tiny,tmp_path,1,reservations=[record(school)])
    data=json.loads(path.read_text()); assert data['owners']=={'C01-P004':school}
    output=lc.report_draft(tiny,tmp_path,1,tmp_path/'out.xlsx')
    wb=load_workbook(output,data_only=True)
    try: assert wb['Manual Reservations']['A2'].value=='C01-P004'
    finally: wb.close()
    lc.lock_draft(tiny,tmp_path,1)
    assert lc.prior_owners(tiny,tmp_path,2)==data['owners']


def test_revision_fork_and_reservations(tiny,tmp_path,monkeypatch):
    directory=init(tiny,tmp_path)
    parent=rev.load_chain(tiny,directory)[-1]
    a,b=tiny.registrations; name=tiny.committees[0].name
    pid=next(p.id for p in lc.inventory(tiny) if p.id not in parent['owners'])
    def fake(conf, **kwargs):
        assert kwargs['locked_counts']=={(a.school,name):1}
        assert kwargs['priority_batches'][0][0]==b.school
        if kwargs.get('reserved_counts'):
            assert kwargs['reserved_counts']=={(b.school,name):1}
        return QualityResult('OPTIMAL',{(a.school,name):1,(b.school,name):1},0,True,True,1,1)
    monkeypatch.setattr(rev,'solve_quality',fake)
    _,old=rev.create_draft(tiny,tiny,directory,2)
    original=old.read_bytes()
    fork=rev.fork_revision(tiny,directory,tmp_path/'fork')
    _,path=rev.create_draft(tiny,tiny,fork,2,reservations=[record(b.school,pid)])
    data=rev.read_json(path)
    assert data['owners'][pid]==b.school
    assert all(data['owners'][k]==v for k,v in parent['owners'].items())
    assert old.read_bytes()==original
    rev.lock_revision(tiny,fork)
    assert rev.load_chain(tiny,fork)[-1]['reservations']==[record(b.school,pid)]
    report=rev.export_revision(tiny,fork,1,tmp_path/'report.xlsx')
    wb=load_workbook(report,data_only=True)
    try: assert wb['Manual Reservations']['B2'].value==b.school
    finally: wb.close()


def test_infeasible_reservation_no_write(tiny,tmp_path,monkeypatch):
    directory=init(tiny,tmp_path)
    parent=rev.load_chain(tiny,directory)[-1]
    pid=next(p.id for p in lc.inventory(tiny) if p.id not in parent['owners'])
    monkeypatch.setattr(rev,'solve_quality',lambda *a,**kw:QualityResult('INFEASIBLE',{}))
    result,path=rev.create_draft(tiny,tiny,directory,2,reservations=[record(tiny.registrations[-1].school,pid)])
    assert result.status=='INFEASIBLE' and path is None
    assert not rev.path_for(directory,1,'draft').exists()
    assert rev.load_chain(tiny,directory)[-1]==parent


def test_real_reservation_batch_solver(tiny,tmp_path):
    directory=init(tiny,tmp_path)
    parent=rev.load_chain(tiny,directory)[-1]
    pid=next(p.id for p in lc.inventory(tiny) if p.id not in parent['owners'])
    school=tiny.registrations[-1].school
    result,path=rev.create_draft(tiny,tiny,directory,2,time_limit=10,reservations=[record(school,pid)])
    assert path and result.status=='OPTIMAL' and result.ties_completed==1
    assert rev.read_json(path)['owners'][pid]==school
    rev.lock_revision(tiny,directory)
