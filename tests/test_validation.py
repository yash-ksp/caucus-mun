from copy import deepcopy
from pathlib import Path
import pytest
from allocator.ingestion import load_conference
from allocator.validation import validate


@pytest.fixture
def raw():
    return load_conference(Path(__file__).resolve().parents[1] / 'data/sample/Conference_Allocator_Input.xlsm')


def test_sample_workbook(raw):
    conf, errors, warnings = validate(raw)
    assert not errors, errors
    assert conf is not None
    assert sum(c.capacity for c in conf.committees) == 589
    assert sum(c.positions for c in conf.committees) == 497
    assert sum(r.total for r in conf.registrations if r.status == 'Confirmed') == 552
    assert len(conf.changes) == 6


@pytest.mark.parametrize('section,index,field,value,expected', [
    ('committees', 3, 'Capacity (people)', 25, 'divisible'),
    ('registrations', 0, 'Total delegates', 999, 'sum to total'),
    ('registrations', 0, 'GA rankings (best first)', 'Unknown Committee', 'unknown GA ranking'),
    ('committees', 1, 'Committee name', 'Roman Senate', 'Duplicate committee'),
    ('committees', 13, 'JCC group (if any)', None, 'expected two sides'),
    ('phases', 1, 'Starts (inclusive)', '2027-01-07', 'Overlapping registration phases'),
    ('changes', 0, 'School name', 'Unknown School', 'unknown school'),
])
def test_reject_invalid_input(raw, section, index, field, value, expected):
    bad = deepcopy(raw)
    bad[section][index][field] = value
    conf, errors, _ = validate(bad)
    assert conf is None
    assert any(expected in e for e in errors), errors
