from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from report_qc.config import load_config


CONFIG = Path(__file__).parents[1] / "config" / "rules.yaml"


def config_data():
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def write_config(tmp_path, data):
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


@pytest.mark.parametrize("unit", ["m", "CM", None])
def test_threshold_unit_must_be_supported(tmp_path, unit):
    data = config_data()
    data["thresholds"][0]["unit"] = unit
    with pytest.raises(ValueError, match="不支持的单位"):
        load_config(write_config(tmp_path, data))


def test_config_schema_version_must_be_supported(tmp_path):
    data = config_data()
    data["version"] = "2.0"
    with pytest.raises(ValueError, match="配置版本 1.0"):
        load_config(write_config(tmp_path, data))


@pytest.mark.parametrize("level", ["INFO", "warning", 1, None])
def test_threshold_level_must_be_valid(tmp_path, level):
    data = config_data()
    data["thresholds"][0]["level"] = level
    with pytest.raises(ValueError, match="level 无效"):
        load_config(write_config(tmp_path, data))


def test_threshold_field_must_be_unique(tmp_path):
    data = config_data()
    data["thresholds"].append(deepcopy(data["thresholds"][0]))
    with pytest.raises(ValueError, match="field 重复"):
        load_config(write_config(tmp_path, data))


@pytest.mark.parametrize("bound", [True, "4.5", float("inf")])
def test_threshold_bounds_must_be_finite_numbers(tmp_path, bound):
    data = config_data()
    data["thresholds"][0]["max"] = bound
    with pytest.raises(ValueError, match="max 必须是有限数值"):
        load_config(write_config(tmp_path, data))


def test_threshold_requires_at_least_one_bound(tmp_path):
    data = config_data()
    data["thresholds"][0].pop("max")
    with pytest.raises(ValueError, match="至少配置 min 或 max"):
        load_config(write_config(tmp_path, data))


@pytest.mark.parametrize("accepted_units", [[], ["m"], "cm", ["cm", None]])
def test_threshold_accepted_units_must_be_supported_list(tmp_path, accepted_units):
    data = config_data()
    data["thresholds"][0]["accepted_units"] = accepted_units
    with pytest.raises(ValueError, match="accepted_units"):
        load_config(write_config(tmp_path, data))


def test_all_column_aliases_must_be_non_empty_string_lists(tmp_path):
    data = config_data()
    data["columns"]["gender"] = "性别"
    with pytest.raises(ValueError, match="columns.gender"):
        load_config(write_config(tmp_path, data))


def test_column_alias_cannot_map_to_two_semantic_fields(tmp_path):
    data = config_data()
    data["columns"]["diagnosis"].append(data["columns"]["findings"][0])
    with pytest.raises(ValueError, match="同时用于"):
        load_config(write_config(tmp_path, data))


def test_missing_rule_or_unknown_rule_field_fails_fast(tmp_path):
    missing = config_data()
    missing["rules"].pop("F002")
    with pytest.raises(ValueError, match="缺少规则配置"):
        load_config(write_config(tmp_path, missing))

    unknown = config_data()
    unknown["rules"]["F002"]["typo"] = True
    with pytest.raises(ValueError, match="未知字段"):
        load_config(write_config(tmp_path, unknown))


def test_removed_f007_rule_is_rejected(tmp_path):
    data = config_data()
    data["rules"]["F007"] = {"enabled": True, "level": "ERROR"}
    with pytest.raises(ValueError, match="未知规则.*F007"):
        load_config(write_config(tmp_path, data))


def test_organs_must_be_unique_non_empty_strings(tmp_path):
    data = config_data()
    data["organs"].append(data["organs"][0])
    with pytest.raises(ValueError, match="重复器官"):
        load_config(write_config(tmp_path, data))


@pytest.mark.parametrize("value", ["出门", [""], [None]])
def test_f005_suspicious_words_must_be_a_string_list(tmp_path, value):
    data = config_data()
    data["rules"]["F005"]["suspicious_words"] = value
    with pytest.raises(ValueError, match="F005.*suspicious_words"):
        load_config(write_config(tmp_path, data))


@pytest.mark.parametrize("rule_id", ["S001", "S007"])
@pytest.mark.parametrize("value", [0, -1, True, "12", float("inf")])
def test_special_rule_max_cm_must_be_positive_finite_number(tmp_path, rule_id, value):
    data = config_data()
    data["rules"][rule_id]["max_cm"] = value
    with pytest.raises(ValueError, match=rf"{rule_id}.*max_cm"):
        load_config(write_config(tmp_path, data))


@pytest.mark.parametrize("rule_id", ["S001", "S007", "S008"])
def test_special_rule_diagnosis_terms_must_be_non_empty(tmp_path, rule_id):
    data = config_data()
    data["rules"][rule_id]["diagnosis_terms"] = []
    with pytest.raises(ValueError, match=rf"{rule_id}.*diagnosis_terms"):
        load_config(write_config(tmp_path, data))


@pytest.mark.parametrize("value", [[], "乳腺", [""], [None]])
def test_s012_organ_terms_must_be_a_non_empty_string_list(tmp_path, value):
    data = config_data()
    data["rules"]["S012"]["organ_terms"] = value
    with pytest.raises(ValueError, match=r"S012.*organ_terms"):
        load_config(write_config(tmp_path, data))


@pytest.mark.parametrize("value", ["建议", [""], [None]])
def test_s012_exemption_prefixes_must_be_a_string_list(tmp_path, value):
    data = config_data()
    data["rules"]["S012"]["exemption_prefixes"] = value
    with pytest.raises(ValueError, match=r"S012.*exemption_prefixes"):
        load_config(write_config(tmp_path, data))


@pytest.mark.parametrize("value", [[], "肝", [""], [None]])
def test_s020_required_organs_must_be_a_non_empty_string_list(tmp_path, value):
    data = config_data()
    data["rules"]["S020"]["required_organs"] = value
    with pytest.raises(ValueError, match=r"S020.*required_organs"):
        load_config(write_config(tmp_path, data))


def test_s020_required_organs_rejects_unknown_organ(tmp_path):
    data = config_data()
    data["rules"]["S020"]["required_organs"].append("心脏")
    with pytest.raises(ValueError, match=r"S020.*不支持的器官.*心脏"):
        load_config(write_config(tmp_path, data))


def test_s020_rejects_invalid_department_normal_level(tmp_path):
    data = config_data()
    data["rules"]["S020"]["department_normal_level"] = "PASS"
    with pytest.raises(ValueError, match=r"S020.*department_normal_level"):
        load_config(write_config(tmp_path, data))


def test_s020_rejects_non_boolean_department_policy(tmp_path):
    data = config_data()
    data["rules"]["S020"]["department_require_all_organs"] = "false"
    with pytest.raises(ValueError, match=r"S020.*department_require_all_organs"):
        load_config(write_config(tmp_path, data))
