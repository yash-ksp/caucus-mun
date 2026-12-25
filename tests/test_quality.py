from pathlib import Path
import pytest
from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.optimizer import select_registrations, check_solution
from allocator.quality import preference_points, metrics, priority_order, solve_quality


@pytest.fixture
def conf():
    path = Path(__file__).resolve().parents[1] / 'data/sample/Conference_Allocator_Input.xlsm'
    conference, errors, _ = validate(load_conference(path))
    assert not errors, errors
    return conference


def test_preference_points(conf):
    r = conf.registrations[0]
    committees = {c.name: c for c in conf.committees}
    assert preference_points(r, committees['Roman Senate']) == 100
    assert preference_points(r, committees['Ad Hoc']) == 80
    assert preference_points(r, committees['DISEC']) == 5
    assert preference_points(r, committees['Cold War: USA']) == preference_points(r, committees['Cold War: USSR']) == 20


def small_case(conf):
    # Two equivalent schools, one first-choice seat, one second-choice seat.
    a, b = conf.registrations[:2]
    schools = [r.model_copy(update={'total': 1, 'crisis': 1, 'ga': 0, 'spec': 0,
                                   'crisis_rankings': 'Roman Senate, India 1935'}) for r in (a, b)]
    committees = [c.model_copy(update={'capacity': 1, 'max_positions_per_school': 1})
                  for c in conf.committees[:2]]
    return conf.model_copy(update={'registrations': schools, 'committees': committees, 'changes': []})


def test_metrics(conf):
    small = small_case(conf)
    a,b = small.registrations
    allocation = {(a.school,'Roman Senate'):1,(b.school,'India 1935'):1}
    q = metrics(small, small.registrations, allocation)
    assert q['preference'] == 90
    assert q['worst_school'] == 80
    assert q['diversity'] == 100
    assert q['occupancy_balance'] == 100
    assert q['quality'] == 90
    assert q['legacy_quality'] == 91.5
    assert q['ranked_seat_percent'] == q['top_three_seat_percent'] == 100
    assert q['first_choice_seat_percent'] == 50
    assert q['category_moves'] == 0


def test_priority_order(conf):
    assert priority_order(conf, list(reversed(conf.registrations))) == conf.registrations


def test_double_delegation_scoring(conf):
    r = conf.registrations[0].model_copy(update={'total':3,'crisis':1,'ga':2,'spec':0,
                                                'ga_rankings':'WHO'})
    c = {c.name:c for c in conf.committees}
    small = conf.model_copy(update={'registrations':[r], 'committees':[c['Roman Senate'],c['WHO']]})
    allocation = {(r.school,'Roman Senate'):1,(r.school,'WHO'):1}
    q = metrics(small,[r],allocation)
    assert q['raw_preferences'][r.school] == 300
    assert q['preference'] == 100


def test_quality_and_registration_tie(conf):
    small = small_case(conf)
    a,b = small.registrations
    result = solve_quality(small, time_limit=10)
    assert result.status == 'OPTIMAL'
    assert result.category_proven and result.quality_proven
    assert result.ties_completed == 2
    assert result.allocations[a.school, 'Roman Senate'] == 1
    assert result.allocations[b.school, 'India 1935'] == 1
    assert not check_solution(small, small.registrations, result.allocations)


def test_quality_sample(conf):
    result = solve_quality(conf, time_limit=12)
    assert result.status in ('OPTIMAL','FEASIBLE')
    assert result.category_proven
    assert result.moved == 0
    assert not check_solution(conf, select_registrations(conf,'initial'), result.allocations)


def test_unsupported_quality_rule(conf):
    changed = conf.model_copy(update={'rules': {**conf.rules, 'Earlier registration priority':'Strict'}})
    with pytest.raises(ValueError, match='Unsupported quality rule'):
        solve_quality(changed)
