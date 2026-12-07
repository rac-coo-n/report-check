from report_qc.text_processor import clean_cell, extract_measurements, normalize_gender, split_clauses


def test_empty_values_do_not_become_nan():
    assert clean_cell(None) == ""
    assert clean_cell(float("nan")) == ""
    assert clean_cell("  \n ") == ""


def test_clause_splitting_uses_semicolon_period_and_newline():
    clauses = split_clauses("肝正常；胆囊正常。脾正常\n胰正常", "FINDINGS")
    assert [clause.text for clause in clauses] == ["肝正常", "胆囊正常", "脾正常", "胰正常"]
    assert [clause.id for clause in clauses] == ["F1", "F2", "F3", "F4"]


def test_measurement_parsing_and_bidirectional_unit_conversion():
    items = extract_measurements("约5.3×1.8×1.8cm，内径7mm，范围2～3cm")
    assert items[0].values == (5.3, 1.8, 1.8)
    assert items[0].values_in("mm") == (53.0, 18.0, 18.0)
    assert items[1].values_in("cm") == (0.7,)
    assert items[2].is_range


def test_measurement_parsing_accepts_units_on_each_dimension():
    items = extract_measurements("0.83cm×7.6mm×0.57cm")
    assert len(items) == 1
    assert items[0].values == (0.83, 0.76, 0.57)
    assert items[0].unit == "cm"


def test_gender_normalization():
    assert normalize_gender("Male") == "男"
    assert normalize_gender("F") == "女"
    assert normalize_gender("其他") == "未知"

