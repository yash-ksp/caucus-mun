from dataclasses import replace
from pathlib import Path

import pytest
from openpyxl import load_workbook

from allocator.ingestion import load_conference
from allocator.validation import validate
from allocator.quality import QualityResult
from allocator.reporting import assign_positions, check_positions, export_report


@pytest.fixture
def case():
    path = Path(__file__).resolve().parents[1] / 'data/sample/Conference_Allocator_Input.xlsm'
    conf, errors, _ = validate(load_conference(path))
    assert not errors, errors
    r = conf.registrations[0].model_copy(update={'total': 3, 'crisis': 1, 'ga': 2, 'spec': 0})
    a = conf.committees[0].model_copy(update={'capacity': 2, 'max_positions_per_school': 2,
                                            'position_names': 'Caesar; Cicero'})
    b = next(c for c in conf.committees if c.name == 'WHO').model_copy(update={
        'capacity': 4, 'max_positions_per_school': 2, 'position_names': None})
    conf = conf.model_copy(update={'registrations': [r], 'committees': [a, b], 'changes': []})
    result = QualityResult('FEASIBLE', {(r.school, a.name): 1, (r.school, b.name): 1},
                           0, True, False, 0, 1)
    return conf, [r], result


def test_inventory_and_double_delegations(case):
    conf, schools, result = case
    positions = assign_positions(conf, schools, result.allocations)
    assert len(positions) == 4
    assert [p.name for p in positions] == ['Caesar', 'Cicero', 'Country 1', 'Country 2']
    assert sum(p.seats for p in positions if p.school) == 3
    assert len({p.id for p in positions}) == 4
    assert sum(p.school is None for p in positions) == 2
    assert positions == assign_positions(conf, schools, result.allocations)


def test_reject_invalid_committee_counts(case):
    conf, schools, result = case
    with pytest.raises(ValueError, match='Invalid allocation'):
        assign_positions(conf, schools, {})


def test_checker_detects_duplicate_and_missing_position(case):
    conf, schools, result = case
    rows = assign_positions(conf, schools, result.allocations)
    assert check_positions(conf, schools, result.allocations, rows[:-1])
    assert check_positions(conf, schools, result.allocations, rows + [rows[0]])
    assert check_positions(conf, schools, result.allocations, [replace(rows[0], seats=2), *rows[1:]])


def test_export_consistency(case, tmp_path):
    conf, schools, result = case
    path = export_report(conf, schools, result, 'initial', tmp_path / 'draft.xlsx')
    wb = load_workbook(path, data_only=True)
    try:
        assert wb.sheetnames == ['Draft Overview', 'School Summary', 'By School', 'By Committee',
                                 'Committee Summary', 'Requests to Review']
        overview = dict(wb['Draft Overview'].iter_rows(min_row=2, values_only=True))
        assert overview['Assigned people'] == 3
        assert overview['Total positions'] == 4
        assert overview['Quality optimum proven'] == 'False'
        assert overview['Status'].startswith('DRAFT')
        school = list(wb['By School'].iter_rows(min_row=2, values_only=True))
        committee = list(wb['By Committee'].iter_rows(min_row=2, values_only=True))
        assert len(school) == 2 and len(committee) == 4
        assert {r[4] for r in school} == {r[3] for r in committee if r[5]}
        assert sum(r[6] for r in school) == sum(r[7] for r in committee) == 3
    finally:
        wb.close()


def test_never_overwrite_or_export_infeasible(case, tmp_path):
    conf, schools, result = case
    path = tmp_path / 'existing.xlsx'
    path.write_bytes(b'preserve me')
    with pytest.raises(FileExistsError):
        export_report(conf, schools, result, 'initial', path)
    assert path.read_bytes() == b'preserve me'
    bad = replace(result, status='INFEASIBLE', allocations={})
    with pytest.raises(ValueError, match='valid feasible allocation'):
        export_report(conf, schools, bad, 'initial', tmp_path / 'bad.xlsx')
    assert not (tmp_path / 'bad.xlsx').exists()


def test_comments_are_literal_not_formulas(case, tmp_path):
    conf, schools, result = case
    schools = [schools[0].model_copy(update={'comments': '=1+1'})]
    path = export_report(conf, schools, result, 'initial', tmp_path / 'literal.xlsx')
    wb = load_workbook(path)
    try:
        cell = wb['Requests to Review']['B2']
        assert cell.value == '=1+1' and cell.data_type == 's'
    finally:
        wb.close()


def test_sample_solver_to_report(tmp_path):
    from allocator.optimizer import select_registrations
    from allocator.quality import solve_quality
    path = Path(__file__).resolve().parents[1] / 'data/sample/Conference_Allocator_Input.xlsm'
    conf, errors, _ = validate(load_conference(path))
    assert not errors, errors
    schools = select_registrations(conf, 'initial')
    result = solve_quality(conf, time_limit=12)
    assert result.status in ('FEASIBLE', 'OPTIMAL')
    output = export_report(conf, schools, result, 'initial', tmp_path / 'sample.xlsx')
    wb = load_workbook(output, data_only=True)
    try:
        overview = dict(wb['Draft Overview'].iter_rows(min_row=2, values_only=True))
        assert overview['Schools in scope'] == 24
        assert overview['Assigned people'] == 440
        assert overview['Total positions'] == 497
        assert wb['By Committee'].max_row == 498
    finally:
        wb.close()
