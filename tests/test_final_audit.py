"""Regression tests for local concurrency and practical category-first allocation."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
import subprocess
import sys
import pytest
from allocator import local_workspace as ws, local_revisions as rw, lifecycle as lc, revisions as rev
from allocator.project_guard import project_guard, LOCK_NAME
from allocator.quality import QualityResult, metrics, solve_quality, OBJECTIVE_VERSION, LEGACY_OBJECTIVE
from allocator.optimizer import check_solution
from test_lifecycle import conf, tiny, draft_fixture
from test_local_workspace import fake
from test_local_revisions import project
from test_revisions import base, fake_solver
from test_quality import small_case


def test_busy_project_rejects_other_thread_and_releases_on_error(tmp_path):
    ready, finish = Event(), Event()
    def owner():
        with project_guard(tmp_path):
            with project_guard(tmp_path):
                ready.set()
                assert finish.wait(5)
            raise RuntimeError('simulated error')
    with ThreadPoolExecutor(max_workers=1) as pool:
        f=pool.submit(owner)
        try:
            assert ready.wait(5)
            with pytest.raises(ValueError, match='busy'):
                with project_guard(tmp_path): pass
        finally:
            finish.set()
        with pytest.raises(RuntimeError, match='simulated error'): f.result()
    with project_guard(tmp_path): pass


def test_process_crash_releases_guard(tmp_path):
    code='from allocator.project_guard import project_guard; import os,sys\nwith project_guard(sys.argv[1]): os._exit(17)'
    p=subprocess.run([sys.executable,'-c',code,str(tmp_path)],cwd=Path(__file__).resolve().parents[1],timeout=10)
    assert p.returncode==17 and (tmp_path/LOCK_NAME).exists()
    with project_guard(tmp_path): pass


def test_concurrent_initial_lock_only_one_succeeds(tiny,tmp_path,monkeypatch):
    monkeypatch.setattr(lc,'solve_quality',fake)
    _,a=ws.generate(tmp_path,tiny,[]); _,b=ws.generate(tmp_path,tiny,[])
    ready,finish=Event(),Event(); original=lc.lock_draft
    def pause(*args):
        ready.set(); assert finish.wait(5)
        return original(*args)
    monkeypatch.setattr(lc,'lock_draft',pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        f=pool.submit(ws.approve,tmp_path,tiny,a)
        try:
            assert ready.wait(5)
            with pytest.raises(ValueError,match='busy'): ws.approve(tmp_path,tiny,b)
        finally: finish.set()
        f.result()
    assert ws.locked_attempt(tmp_path,tiny)==a
    with pytest.raises(ValueError,match='already locked'): ws.approve(tmp_path,tiny,b)


def test_stale_revision_actions_cannot_modify_current_draft(base,project,monkeypatch):
    monkeypatch.setattr(rev,'solve_quality',fake_solver)
    rw.generate(project,base,base,2)
    folder,chain,old=rw.state(project,base)
    rw.archive(project,base,expected=old)
    rw.generate(project,base,base,2)
    _,_,new=rw.state(project,base)
    assert old!=new
    for action in (rw.approve,rw.archive):
        with pytest.raises(ValueError,match='changed'): action(project,base,expected=old)
    with pytest.raises(ValueError,match='changed'): rw.report_bytes(project,base,new['revision'],expected=old)
    assert rw.state(project,base)[2]==new
    rw.approve(project,base,expected=new)
    with pytest.raises(ValueError,match='history changed'): rw.generate(project,base,base,2,expected_parent=chain[-1])


def test_legacy_snapshot_remains_readable(tiny,tmp_path):
    data=draft_fixture(tiny,tmp_path,1)
    data['solver'].pop('objective_version')
    _,_,r=lc.check_snapshot(tiny,data,1,'draft',{})
    assert r.objective_version==LEGACY_OBJECTIVE
    assert QualityResult('FEASIBLE',{}).objective_version==OBJECTIVE_VERSION


def test_unproven_category_mismatch_cannot_be_locked(conf,tmp_path):
    r=conf.registrations[0].model_copy(update={'total':2,'crisis':1,'ga':1,'spec':0})
    ga=next(c for c in conf.committees if c.name=='WHO')
    crisis=conf.committees[0]
    c=conf.model_copy(update={'registrations':[r],'committees':[crisis,ga],'changes':[]})
    result=QualityResult('FEASIBLE',{(r.school,crisis.name):2},1,False,False,0,1)
    data=lc.make_snapshot(c,1,result,{})
    lc.write_new(lc.snapshot_path(tmp_path,1,'draft'),data)
    with pytest.raises(ValueError,match='Category quantities differ'):lc.lock_draft(c,tmp_path,1)
    assert not lc.snapshot_path(tmp_path,1,'locked').exists()


def test_category_first_over_preference(conf):
    pytest.importorskip('ortools')
    r=conf.registrations[0].model_copy(update={'total':2,'crisis':1,'ga':1,'spec':0,'crisis_rankings':'Roman Senate','ga_rankings':''})
    crisis=conf.committees[0]; ga=next(c for c in conf.committees if c.name=='DISEC')
    c=conf.model_copy(update={'registrations':[r],'committees':[crisis,ga],'changes':[]})
    result=solve_quality(c,'initial',5)
    assert result.moved==0 and result.category_proven
    assert result.allocations[r.school,crisis.name]==result.allocations[r.school,ga.name]==1
    assert not check_solution(c,[r],result.allocations)


def test_rankings_are_seat_weighted_and_diversity_not_objective(conf):
    c=small_case(conf)
    a,b=c.registrations
    q=metrics(c,[a,b],{(a.school,'Roman Senate'):1,(b.school,'India 1935'):1})
    assert q['objective']==180 and q['quality']==90 and q['legacy_quality']==91.5
    assert q['ranked_seat_percent']==100 and q['first_choice_seat_percent']==50
