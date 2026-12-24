"""Tests for frozen-workbook round simulation and exact position locks."""
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.quality import QualityResult
from allocator.lifecycle import (schools_through, inventory, counts_from_owners,
    fill_positions, save_draft, lock_draft, prior_owners, report_draft,
    make_snapshot, check_snapshot, write_new, snapshot_path, check_supported)


@pytest.fixture
def conf():
    path = Path(__file__).resolve().parents[1] / 'data/sample/Conference_Allocator_Input.xlsm'
    conference, errors, _ = validate(load_conference(path))
    assert not errors, errors
    return conference


@pytest.fixture
def tiny(conf):
    a = conf.registrations[0].model_copy(update={'total': 1, 'crisis': 1, 'ga': 0, 'spec': 0})
    b = conf.registrations[-1].model_copy(update={'total': 1, 'crisis': 1, 'ga': 0, 'spec': 0})
    c = conf.committees[0].model_copy(update={'capacity': 2, 'max_positions_per_school': 2,
                                            'position_names': 'Caesar; Cicero'})
    return conf.model_copy(update={'registrations': [a, b], 'committees': [c], 'changes': []})


def draft_fixture(tiny, state, order, previous=None):
    schools = schools_through(tiny, order)
    result = QualityResult('FEASIBLE', {(r.school, tiny.committees[0].name): 1 for r in schools},
                           0, True, False, 0, len(schools))
    data = make_snapshot(tiny, order, result, previous or {})
    write_new(snapshot_path(state, order, 'draft'), data)
    return data


def test_round_scope(conf):
    first, second = schools_through(conf, 1), schools_through(conf, 2)
    assert (len(first), sum(r.total for r in first)) == (24, 440)
    assert (len(second), sum(r.total for r in second)) == (30, 552)


def test_exact_positions_preserved_even_when_nonfirst(tiny):
    schools = schools_through(tiny, 2)
    ids = [p.id for p in inventory(tiny)]
    a, b = [r.school for r in schools]
    allocation = {(r.school, tiny.committees[0].name): 1 for r in schools}
    owners = fill_positions(tiny, schools, allocation, {ids[1]: a})
    assert owners == {ids[1]: a, ids[0]: b}
    assert counts_from_owners(tiny, owners) == allocation


def test_lock_requires_draft_and_no_overwrite(tiny, tmp_path):
    with pytest.raises(ValueError, match='Missing draft'):
        lock_draft(tiny, tmp_path, 1)
    data = draft_fixture(tiny, tmp_path, 1)
    path = lock_draft(tiny, tmp_path, 1)
    assert json.loads(path.read_text())['owners'] == data['owners']
    assert prior_owners(tiny, tmp_path, 2) == data['owners']
    with pytest.raises(FileExistsError):
        lock_draft(tiny, tmp_path, 1)


def test_cannot_skip_round_or_edit_frozen_inputs(tiny, tmp_path):
    with pytest.raises(ValueError, match='Missing locked'):
        prior_owners(tiny, tmp_path, 2)
    draft_fixture(tiny, tmp_path, 1)
    lock_draft(tiny, tmp_path, 1)
    changed = tiny.model_copy(update={'name': 'Different conference'})
    with pytest.raises(ValueError, match='inputs changed'):
        prior_owners(changed, tmp_path, 2)


def test_reject_changed_owner(tiny, tmp_path):
    first = draft_fixture(tiny, tmp_path, 1)
    lock_draft(tiny, tmp_path, 1)
    second = draft_fixture(tiny, tmp_path, 2, first['owners'])
    a, b = list(second['owners'])
    second['owners'][a], second['owners'][b] = second['owners'][b], second['owners'][a]
    with pytest.raises(ValueError, match='lock violated'):
        check_snapshot(tiny, second, 2, 'draft', first['owners'])


def test_report_uses_saved_positions(tiny, tmp_path):
    first = draft_fixture(tiny, tmp_path, 1)
    lock_draft(tiny, tmp_path, 1)
    second = draft_fixture(tiny, tmp_path, 2, first['owners'])
    path = report_draft(tiny, tmp_path, 2, tmp_path/'late.xlsx')
    wb = load_workbook(path, data_only=True)
    try:
        rows = list(wb['By Committee'].iter_rows(min_row=2, values_only=True))
        assert {r[3]: r[5] for r in rows} == second['owners']
        assert {r[3] for r in rows if r[8] == 'Simulated lock'} == set(first['owners'])
        assert 'SIMULATION ONLY' in dict(wb['Draft Overview'].iter_rows(min_row=2, values_only=True))['Limitations']
    finally:
        wb.close()


def test_block_confirmed_changes(conf):
    changed = conf.changes[0].model_copy(update={'status': 'Confirmed'})
    with pytest.raises(ValueError, match='Confirmed changes'):
        check_supported(conf.model_copy(update={'changes': [changed]}))


def test_two_round_solver(tiny, tmp_path):
    first, path = save_draft(tiny, tmp_path, 1, time_limit=5)
    assert path and first.status in ('FEASIBLE', 'OPTIMAL')
    owners = json.loads(path.read_text())['owners']
    lock_draft(tiny, tmp_path, 1)
    second, path = save_draft(tiny, tmp_path, 2, time_limit=5)
    assert path and second.status in ('FEASIBLE', 'OPTIMAL')
    new = json.loads(path.read_text())['owners']
    assert len(new) == 2 and all(new[k] == v for k, v in owners.items())


def test_infeasible_next_round_does_not_write(tiny, tmp_path):
    c = tiny.committees[0].model_copy(update={'capacity': 1, 'max_positions_per_school': 1,
                                            'position_names': 'Caesar'})
    tiny = tiny.model_copy(update={'committees': [c]})
    draft_fixture(tiny, tmp_path, 1)
    lock_draft(tiny, tmp_path, 1)
    result, path = save_draft(tiny, tmp_path, 2, time_limit=5)
    assert result.status == 'INFEASIBLE' and path is None
    assert not snapshot_path(tmp_path, 2, 'draft').exists()


def test_solver_respects_locked_committee(tiny):
    from allocator.quality import solve_quality
    first, second = tiny.registrations
    c = tiny.committees[0].model_copy(update={'capacity': 1, 'max_positions_per_school': 1,
                                             'position_names': 'Caesar'})
    d = c.model_copy(update={'name': 'India 1935', 'position_names': 'Character 1'})
    schools = [r.model_copy(update={'crisis_rankings': 'Roman Senate, India 1935'})
               for r in (first, second)]
    case = tiny.model_copy(update={'committees': [c, d], 'registrations': schools})
    result = solve_quality(case, time_limit=5, schools=schools,
                           locked_counts={(first.school, d.name): 1})
    assert result.status in ('FEASIBLE', 'OPTIMAL')
    assert result.allocations[first.school, d.name] == 1
    assert result.allocations[second.school, c.name] == 1
