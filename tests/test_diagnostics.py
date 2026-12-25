from pathlib import Path
import pytest
from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.diagnostics import static_findings, diagnose, print_diagnostics, safe_diagnose
from allocator.optimizer import solve, select_registrations
from allocator.quality import solve_quality

@pytest.fixture
def base():
    conf, errors, _ = validate(load_conference(Path(__file__).resolve().parents[1]/'data/sample/Conference_Allocator_Input.xlsm'))
    assert not errors
    return conf


def school(r,n,cat='Crisis'):
    return r.model_copy(update={'total':n,'crisis':n if cat=='Crisis' else 0,'ga':n if cat=='GA' else 0,'spec':n if cat=='Spec/JCC' else 0})


def committee(c, name='Test', capacity=4, seats=1, limit=4, cat='Crisis', group=None):
    return c.model_copy(update={'name':name,'capacity':capacity,'delegates_per_position':seats,'max_positions_per_school':limit,'category':cat,'jcc_group':group,'position_names':None})


def config(base, schools, committees):
    return base.model_copy(update={'registrations':schools,'committees':committees,'changes':[]})


def codes(conf, **kwargs):
    return {f.code for f in static_findings(conf,conf.registrations,**kwargs)}


def test_sample_has_no_static_conflicts(base):
    assert not static_findings(base, select_registrations(base,'all'))


def test_total_and_category_capacity(base):
    regs=[school(r,3) for r in base.registrations[:2]]
    c=committee(base.committees[0]); g=committee(c,name='GA',capacity=10,limit=10,cat='GA')
    assert 'TOTAL_CAPACITY' in codes(config(base,regs,[c]))
    f=codes(config(base,regs,[c,g])); assert 'TOTAL_CAPACITY' not in f and 'CATEGORY_CAPACITY' in f


def test_local_representation_limit(base):
    r=school(base.registrations[0],3); c=committee(base.committees[0],limit=2)
    conf=config(base,[r],[c]); finding=next(f for f in static_findings(conf,[r]) if f.code=='SCHOOL_PACKING')
    assert 'at most 2' in finding.explanation


def test_double_and_jcc_packing(base):
    r=school(base.registrations[0],3); c=committee(base.committees[0],seats=2,limit=2)
    assert {'DOUBLE_PARITY','SCHOOL_PACKING'} <= codes(config(base,[r],[c]))
    r=school(r,1,'Spec/JCC'); a=committee(c,name='Side A',cat='Spec/JCC',group='JCC'); b=committee(c,name='Side B',cat='Spec/JCC',group='JCC')
    assert 'JCC_PACKING' in codes(config(base,[r],[a,b]))


def test_locked_capacity_not_double_counted(base):
    a,b=[school(r,2) for r in base.registrations[:2]]
    c=committee(base.committees[0]); conf=config(base,[a,b],[c]); locks={(a.school,c.name):2}
    assert not codes(conf,locked_counts=locks)
    conf=config(base,[a,school(b,3)],[c]); assert 'SCHOOL_PACKING' in codes(conf,locked_counts=locks)


def test_diagnostic_failure_does_not_hide_static_proof(base,monkeypatch):
    import allocator.diagnostics as d
    r=school(base.registrations[0],5); c=committee(base.committees[0]); conf=config(base,[r],[c])
    def fail(*a,**kw): raise RuntimeError('test failure')
    monkeypatch.setattr(d,'diagnose',fail)
    report=safe_diagnose(conf,[r]); assert report.status=='INFEASIBLE' and any(f.code=='TOTAL_CAPACITY' for f in report.findings)
    assert 'Original infeasibility proof' in report.notes[0]


def test_exact_shortfall_and_conflicting_schools(base,capsys):
    a,b=[school(r,3) for r in base.registrations[:2]]
    c=committee(base.committees[0]); conf=config(base,[a,b],[c]); before=conf.model_dump()
    result=solve(conf,'all'); assert result.status=='INFEASIBLE' and not result.allocations
    d=result.diagnostics; assert d.minimum_unassigned==2 and set(d.conflict_schools)=={a.school,b.school}
    assert sum(d.example_shortfalls.values())==2 and conf.model_dump()==before
    print_diagnostics(d); assert 'Proven minimum unplaced delegates' in capsys.readouterr().out


def test_reservation_counterfactual_preserves_locks(base):
    # A locked single for school A and one newly reserved single for B.
    # B needs two people; remaining singles exhausted by reservations/locks,
    # but a whole double works if B's draft reservation is removed.
    a,b=[school(r,n) for r,n in zip(base.registrations[:2],[1,2])]
    single=committee(base.committees[0],name='Single',capacity=2,limit=2)
    double=committee(single,name='Double',capacity=2,seats=2,limit=1)
    conf=config(base,[a,b],[single,double]); locked={(a.school,single.name):1}; reserved={(b.school,single.name):1}
    result=solve_quality(conf,'all',10,locked_counts=locked,reserved_counts=reserved)
    assert result.status=='INFEASIBLE' and not result.allocations
    d=result.diagnostics; assert d.reservation_test in ('FEASIBLE','OPTIMAL') and d.minimum_unassigned==1
    assert any(f.code=='RESERVATIONS_CONFLICT' for f in d.findings)
    assert locked=={(a.school,single.name):1} and reserved=={(b.school,single.name):1}


def test_fixed_jcc_conflict_has_no_partial_solution(base):
    r=school(base.registrations[0],1,'Spec/JCC'); c=committee(base.committees[0],name='Side A',cat='Spec/JCC',group='Pair'); b=committee(c,name='Side B',cat='Spec/JCC',group='Pair')
    conf=config(base,[r],[c,b]); locked={(r.school,c.name):1}
    d=diagnose(conf,[r],locked_counts=locked,time_limit=5)
    assert d.conflict_status=='INFEASIBLE' and not d.conflict_schools
    assert d.shortfall_status=='INFEASIBLE' and d.minimum_unassigned is None
