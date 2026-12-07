from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .models import Level
from .resources import resolve_resource


KNOWN_RULES = {
    *(f"M{i:03d}" for i in range(1, 7)),
    *(f"F{i:03d}" for i in range(1, 11) if i != 7),
    "L001", "L002", "L003", "L004", "L005",
    "T001", "T002", "T003", "T004",
    *(f"S{i:03d}" for i in range(1, 25)),
}
SUPPORTED_UNITS = {"cm", "mm"}
THRESHOLD_FIELDS = {
    "field", "aliases", "enabled", "min", "max", "unit", "accepted_units", "level",
}
RULE_EXTRA_FIELDS = {
    "F001": {"exemptions", "department_exemptions"},
    "F003": {"department_optional_fields"},
    "F005": {"abbreviations", "suspicious_words"},
    "F006": {"required_word", "exemptions"},
    "F008": {"keywords"},
    "S001": {"max_cm", "aliases", "diagnosis_terms"},
    "S007": {"max_cm", "aliases", "diagnosis_terms"},
    "S008": {"diagnosis_terms"},
    "S012": {"organ_terms", "exemption_prefixes"},
    "S020": {"required_organs", "department_normal_level", "department_require_all_organs"},
}


@dataclass(slots=True)
class AppConfig:
    path: Path
    data: dict[str, Any]

    @property
    def columns(self) -> dict[str, list[str]]:
        return self.data["columns"]

    @property
    def thresholds(self) -> list[dict[str, Any]]:
        return self.data.get("thresholds", [])

    def rule(self, rule_id: str) -> dict[str, Any]:
        return self.data["rules"].get(rule_id, {"enabled": False, "level": "REVIEW"})

    def enabled(self, rule_id: str) -> bool:
        return bool(self.rule(rule_id).get("enabled", False))

    def level(self, rule_id: str) -> Level:
        return Level(self.rule(rule_id).get("level", "REVIEW"))


def default_config_path() -> Path:
    return resolve_resource("config", "rules.yaml")


def load_config(path: str | Path | None = None) -> AppConfig:
    config_path = Path(path) if path else default_config_path()
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"找不到配置文件：{config_path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"配置文件 YAML 格式错误：{exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("配置文件顶层必须是映射")
    _validate(raw)
    return AppConfig(config_path, raw)


def _validate(data: dict[str, Any]) -> None:
    allowed_top = {"version", "columns", "rules", "gender_organs", "thresholds", "organs"}
    unknown_top = set(data) - allowed_top
    if unknown_top:
        raise ValueError(f"配置包含未知顶层字段：{', '.join(sorted(unknown_top))}")
    if data.get("version") != "1.0":
        raise ValueError("仅支持 rules.yaml 配置版本 1.0")
    if not isinstance(data.get("columns"), dict):
        raise ValueError("columns 必须是映射")
    for key, aliases in data["columns"].items():
        if (
            not isinstance(key, str)
            or not isinstance(aliases, list)
            or not aliases
            or any(not isinstance(alias, str) or not alias.strip() for alias in aliases)
        ):
            raise ValueError(f"columns.{key} 必须是非空字符串列表")
    for required in ("findings", "diagnosis"):
        if required not in data["columns"]:
            raise ValueError(f"columns.{required} 必须是非空字符串列表")
    alias_owners: dict[str, str] = {}
    for key, aliases in data["columns"].items():
        for alias in aliases:
            owner = alias_owners.setdefault(alias, key)
            if owner != key:
                raise ValueError(f"列名别名“{alias}”同时用于 columns.{owner} 和 columns.{key}")
    rules = data.get("rules")
    if not isinstance(rules, dict):
        raise ValueError("rules 必须是映射")
    unknown_rules = set(rules) - KNOWN_RULES
    if unknown_rules:
        raise ValueError(f"存在未知规则：{', '.join(sorted(unknown_rules))}")
    missing_rules = KNOWN_RULES - set(rules)
    if missing_rules:
        raise ValueError(f"缺少规则配置：{', '.join(sorted(missing_rules))}")
    for rule_id, rule in rules.items():
        if not isinstance(rule, dict):
            raise ValueError(f"规则 {rule_id} 配置必须是映射")
        if not isinstance(rule.get("enabled"), bool):
            raise ValueError(f"规则 {rule_id} 的 enabled 必须是布尔值")
        try:
            Level(rule.get("level"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"规则 {rule_id} 的 level 无效") from exc
        allowed_fields = {"enabled", "level"} | RULE_EXTRA_FIELDS.get(rule_id, set())
        unknown_fields = set(rule) - allowed_fields
        if unknown_fields:
            raise ValueError(f"规则 {rule_id} 包含未知字段：{', '.join(sorted(unknown_fields))}")
    _validate_string_list(data["rules"]["F001"].get("exemptions", []), "规则 F001 的 exemptions")
    _validate_string_list(rules["F001"].get("department_exemptions", []), "规则 F001 的 department_exemptions")
    _validate_string_list(rules["F003"].get("department_optional_fields", []), "规则 F003 的 department_optional_fields")
    _validate_string_list(data["rules"]["F005"].get("abbreviations", []), "规则 F005 的 abbreviations")
    _validate_string_list(data["rules"]["F005"].get("suspicious_words", []), "规则 F005 的 suspicious_words")
    f006 = data["rules"]["F006"]
    if not isinstance(f006.get("required_word"), str) or not f006["required_word"].strip():
        raise ValueError("规则 F006 的 required_word 必须是非空字符串")
    _validate_string_list(f006.get("exemptions", []), "规则 F006 的 exemptions")
    _validate_string_list(data["rules"]["F008"].get("keywords", []), "规则 F008 的 keywords")
    for rule_id in ("S001", "S007"):
        rule = data["rules"][rule_id]
        _validate_positive_number(rule.get("max_cm"), f"规则 {rule_id} 的 max_cm")
        _validate_string_list(rule.get("aliases"), f"规则 {rule_id} 的 aliases", allow_empty=False)
        _validate_string_list(
            rule.get("diagnosis_terms"),
            f"规则 {rule_id} 的 diagnosis_terms",
            allow_empty=False,
        )
    _validate_string_list(
        data["rules"]["S008"].get("diagnosis_terms"),
        "规则 S008 的 diagnosis_terms",
        allow_empty=False,
    )
    _validate_string_list(
        data["rules"]["S012"].get("organ_terms"),
        "规则 S012 的 organ_terms",
        allow_empty=False,
    )
    _validate_string_list(
        data["rules"]["S012"].get("exemption_prefixes", []),
        "规则 S012 的 exemption_prefixes",
    )
    s020 = rules["S020"]
    if not isinstance(s020.get("department_require_all_organs", True), bool):
        raise ValueError("规则 S020 的 department_require_all_organs 必须是布尔值")
    if "department_normal_level" in s020:
        try:
            Level(s020["department_normal_level"])
        except (TypeError, ValueError) as exc:
            raise ValueError("规则 S020 的 department_normal_level 无效") from exc
    required_organs = s020.get("required_organs")
    _validate_string_list(
        required_organs,
        "规则 S020 的 required_organs",
        allow_empty=False,
    )
    allowed_required_organs = {
        "肝", "胆囊", "脾", "胰", "肾", "膀胱",
        "前列腺", "子宫", "卵巢", "乳腺", "甲状腺",
    }
    unknown_required_organs = set(required_organs) - allowed_required_organs
    if unknown_required_organs:
        raise ValueError(
            "规则 S020 的 required_organs 包含不支持的器官："
            + "、".join(sorted(unknown_required_organs))
        )

    organs = data.get("organs")
    _validate_string_list(organs, "organs", allow_empty=False)
    if len(organs) != len(set(organs)):
        raise ValueError("organs 不能包含重复器官")
    gender_organs = data.get("gender_organs")
    if not isinstance(gender_organs, dict):
        raise ValueError("gender_organs 必须是映射")
    allowed_gender_fields = {"male_forbidden", "female_forbidden", "exemptions"}
    unknown_gender_fields = set(gender_organs) - allowed_gender_fields
    if unknown_gender_fields:
        raise ValueError(f"gender_organs 包含未知字段：{', '.join(sorted(unknown_gender_fields))}")
    for key in ("male_forbidden", "female_forbidden", "exemptions"):
        _validate_string_list(gender_organs.get(key, []), f"gender_organs.{key}")

    thresholds = data.get("thresholds", [])
    if not isinstance(thresholds, list):
        raise ValueError("thresholds 必须是列表")
    seen_fields: set[str] = set()
    for item in thresholds:
        if not isinstance(item, dict) or not isinstance(item.get("field"), str) or not item["field"].strip():
            raise ValueError("每条 thresholds 配置必须包含 field")
        field = item["field"]
        unknown_fields = set(item) - THRESHOLD_FIELDS
        if unknown_fields:
            raise ValueError(f"阈值 {field} 包含未知字段：{', '.join(sorted(unknown_fields))}")
        if field in seen_fields:
            raise ValueError(f"阈值 field 重复：{field}")
        seen_fields.add(field)
        if not isinstance(item.get("enabled", True), bool):
            raise ValueError(f"阈值 {field} 的 enabled 必须是布尔值")
        if item.get("unit") not in SUPPORTED_UNITS:
            raise ValueError(f"阈值 {field} 使用了不支持的单位")
        accepted_units = item.get("accepted_units", sorted(SUPPORTED_UNITS))
        if (
            not isinstance(accepted_units, list)
            or not accepted_units
            or any(not isinstance(unit, str) or unit not in SUPPORTED_UNITS for unit in accepted_units)
        ):
            raise ValueError(f"阈值 {field} 的 accepted_units 必须是 cm/mm 的非空列表")
        aliases = item.get("aliases", [field])
        if (
            not isinstance(aliases, list)
            or not aliases
            or any(not isinstance(alias, str) or not alias.strip() for alias in aliases)
        ):
            raise ValueError(f"阈值 {field} 的 aliases 必须是非空字符串列表")
        if "min" not in item and "max" not in item:
            raise ValueError(f"阈值 {field} 必须至少配置 min 或 max")
        for bound in ("min", "max"):
            if bound not in item:
                continue
            value = item[bound]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"阈值 {field} 的 {bound} 必须是有限数值")
        if "min" in item and "max" in item and item["min"] > item["max"]:
            raise ValueError(f"阈值 {field} 的 min 不能大于 max")
        if "level" in item:
            try:
                Level(item["level"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"阈值 {field} 的 level 无效") from exc


def _validate_string_list(value: Any, label: str, *, allow_empty: bool = True) -> None:
    if (
        not isinstance(value, list)
        or (not allow_empty and not value)
        or any(not isinstance(item, str) or not item.strip() for item in value)
    ):
        requirement = "字符串列表" if allow_empty else "非空字符串列表"
        raise ValueError(f"{label} 必须是{requirement}")


def _validate_positive_number(value: Any, label: str) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{label} 必须是大于 0 的有限数值")
