from pathlib import Path
import pytest
from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.optimizer import solve, select_registrations, check_solution, category_moves


@pytest.fixture
def conf():
    path = Path(__file__).resolve().parents[1] / 'data/sample/Conference_Allocator_Input.xlsm'
    conference, errors, _ = validate(load_conference(path))
    assert not errors, errors
    return conference


def test_scope(conf):
    assert len(select_registrations(conf, 'initial')) == 24
    assert len(select_registrations(conf, 'all')) == 30


@pytest.mark.parametrize('scope', ['initial', 'all'])
def test_feasibility(conf, scope):
    result = solve(conf, scope)
    assert result.status in ('OPTIMAL', 'FEASIBLE'), result.status
    schools = select_registrations(conf, scope)
    assert not check_solution(conf, schools, result.allocations)
    assert result.moved == category_moves(conf, schools, result.allocations)


def test_independent_checker_rejects_missing_assignments(conf):
    assert check_solution(conf, select_registrations(conf, 'initial'), {})


def test_impossible_capacity(conf):
    # One school wants more people than its permitted crisis positions.
    raw = conf.registrations[0].model_dump(by_alias=True)
    raw.update({'Total delegates': 100, 'Crisis requested': 100,
                'GA requested': 0, 'Spec/JCC requested': 0})
    school = type(conf.registrations[0]).model_validate(raw)
    small = conf.model_copy(update={'registrations': [school]})
    result = solve(small)
    assert result.status == 'INFEASIBLE'
    assert not result.allocations


def test_confirmed_changes_block_baseline(conf):
    change = conf.changes[0].model_copy(update={'status': 'Confirmed'})
    changed = conf.model_copy(update={'changes': [change]})
    with pytest.raises(ValueError, match='Confirmed changes'):
        solve(changed)


def test_unsupported_rules_block_baseline(conf):
    changed = conf.model_copy(update={'rules': {**conf.rules, 'Pair JCC sides': 'No'}})
    with pytest.raises(ValueError, match='Unsupported rule'):
        solve(changed)
