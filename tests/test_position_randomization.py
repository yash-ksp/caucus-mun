from pathlib import Path
from collections import Counter

import pytest

from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.reporting import assign_positions, check_positions
from allocator.lifecycle import inventory, fill_positions, counts_from_owners
from allocator.position_randomization import shuffled_position_ids


@pytest.fixture
def example():
    path = Path(__file__).resolve().parents[1] / 'data/sample/Conference_Allocator_Input.xlsm'
    conf, errors, _ = validate(load_conference(path))
    assert not errors
    c = conf.committees[0].model_copy(update={'capacity':25, 'max_positions_per_school':5,
                                              'position_names':'; '.join(f'Role {i}' for i in range(1,26))})
    schools = [r.model_copy(update={'total':3,'crisis':3,'ga':0,'spec':0})
               for r in conf.registrations[:3]]
    conf = conf.model_copy(update={'committees':[c], 'registrations':schools, 'changes':[]})
    allocation = {(r.school,c.name):3 for r in schools}
    return conf, schools, allocation


def test_randomizes_positions_and_vacancies(example):
    conf, schools, allocation = example
    rows = assign_positions(conf, schools, allocation)
    assert not check_positions(conf, schools, allocation, rows)
    assert [p.name for p in rows] == [f'Role {i}' for i in range(1,26)]
    assert [p.id for p in rows] == [f'C01-P{i:03d}' for i in range(1,26)]
    assert any(p.school is None for p in rows[:9])
    assert any(p.school is not None for p in rows[9:])
    assert Counter(p.school for p in rows if p.school) == {r.school:3 for r in schools}


def test_seed_reproducible_and_alternative(example):
    conf, schools, allocation = example
    first = assign_positions(conf, schools, allocation, seed=17)
    assert first == assign_positions(conf, schools, allocation, seed=17)
    second = assign_positions(conf, schools, allocation, seed=18)
    assert first != second
    assert not check_positions(conf, schools, allocation, second)


def test_fresh_workflows_agree(example):
    conf, schools, allocation = example
    rows = assign_positions(conf, schools, allocation)
    assert fill_positions(conf, schools, allocation, {}) == {p.id:p.school for p in rows if p.school}


def test_locked_positions_preserved_and_free_positions_shuffled(example):
    conf, schools, allocation = example
    previous = {'C01-P025':schools[0].school, 'C01-P001':schools[1].school}
    owners = fill_positions(conf, schools, allocation, previous, seed=18)
    assert all(owners[pid] == owner for pid, owner in previous.items())
    assert counts_from_owners(conf, owners) == allocation
    assert owners == fill_positions(conf, schools, allocation, previous, seed=18)
    free = [p.id for p in inventory(conf) if p.id not in previous]
    expected = set(shuffled_position_ids(free, conf.committees[0].name, seed=18)[:7])
    assert set(owners) - set(previous) == expected
    assert all(p.school is None for p in inventory(conf))
