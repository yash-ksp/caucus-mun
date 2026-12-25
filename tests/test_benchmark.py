from allocator import benchmark, optimizer, quality
from test_lifecycle import conf, tiny


def test_compare_metrics(tiny,monkeypatch):
    school=tiny.registrations[0]; a={(school.school,tiny.committees[0].name):1}
    monkeypatch.setattr(optimizer,'solve',lambda *args:optimizer.Result('OPTIMAL',a,0))
    monkeypatch.setattr(quality,'solve_quality',lambda *args:quality.QualityResult('FEASIBLE',a,0,True,False))
    rows=benchmark.compare(tiny,'initial',1,2)
    assert len(rows)==4 and all(r['valid'] for r in rows)
    assert rows[0]['quality']==rows[1]['quality']
    assert not rows[1]['quality_proven']


def test_compare_does_not_score_invalid(tiny,monkeypatch):
    monkeypatch.setattr(optimizer,'solve',lambda *args:optimizer.Result('INFEASIBLE',{}))
    monkeypatch.setattr(quality,'solve_quality',lambda *args:quality.QualityResult('FEASIBLE',{('bad','bad'):1}))
    rows=benchmark.compare(tiny,'initial',1,1)
    assert all(not r['valid'] and r['quality']=='' for r in rows)
