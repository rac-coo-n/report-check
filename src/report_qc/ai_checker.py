from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .ai_client import AIClientResponse
from .config import AppConfig
from .models import AIStatus, Clause, Issue, Level, Measurement, Report
from .resources import resolve_resource
from .rule_engine import MALFORMED_NUMBER_RE, RULE_NAMES
from .text_processor import extract_measurements, normalize_gender, split_clauses


PROMPT_VERSION = "semantic-qc-v3"
SCHEMA_VERSION = "2.0"
ALLOWED_RULE_IDS = {"L002", "L003", "L004", "L005", "T004"}
POSITIVE_TERMS = (
    "囊肿", "结节", "团块", "占位", "息肉", "斑块", "钙化", "结石", "结晶",
    "扩张", "增宽", "狭窄", "分离", "壁增厚", "积液", "强回声", "低回声",
    "混合回声", "回声不均", "回声增强", "脂肪肝",
)
NORMAL_RE = re.compile(r"未见(?:明显)?异常(?:声像|回声|改变)?|正常")
UNCERTAIN_RE = re.compile(r"(?:不除外|不能排除|可能|疑似|待排|考虑)[^，,。；;]{0,8}$")
MULTIPLE_RE = re.compile(r"多发|多个|数个|多枚|多处")
SINGLE_RE = re.compile(r"单发|一个|一枚|一处")
SIDE_VALUES = {"", "LEFT", "RIGHT", "BILATERAL"}


class JSONClient(Protocol):
    def complete_json(self, system_prompt: str, payload: dict) -> AIClientResponse: ...


@dataclass(slots=True)
class SemanticCheckResult:
    status: AIStatus
    issues: list[Issue] = field(default_factory=list)
    raw_json: str = ""
    system_message: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


class SemanticChecker:
    def __init__(self, config: AppConfig, client: JSONClient, prompt_path: str | Path | None = None):
        self.config = config
        self.client = client
        path = Path(prompt_path) if prompt_path else resolve_resource("prompts", "semantic_qc.txt")
        self.system_prompt = path.read_text(encoding="utf-8")

    def check(self, report: Report, local_issues: list[Issue] | None = None) -> SemanticCheckResult:
        findings = split_clauses(report.findings, "FINDINGS")
        diagnosis = split_clauses(report.diagnosis, "DIAGNOSIS")
        candidate_rules = self._candidate_rules(findings, diagnosis)
        candidate_rules &= {rule_id for rule_id in ALLOWED_RULE_IDS if self.config.enabled(rule_id)}
        if not candidate_rules:
            return SemanticCheckResult(AIStatus.SKIPPED)
        sent_texts = {clause.id: clause.text for clause in findings + diagnosis}
        payload = {
            "prompt_version": PROMPT_VERSION,
            "schema_version": SCHEMA_VERSION,
            "gender": normalize_gender(report.gender),
            "findings_clauses": [{"id": c.id, "text": sent_texts[c.id]} for c in findings],
            "diagnosis_clauses": [{"id": c.id, "text": sent_texts[c.id]} for c in diagnosis],
            "allowed_rule_ids": sorted(candidate_rules),
        }
        try:
            response = self.client.complete_json(self.system_prompt, payload)
            issues = self._validate_response(response.data, findings, diagnosis, candidate_rules, sent_texts)
            issues = _suppress_local_duplicates(issues, local_issues or [])
            return SemanticCheckResult(
                AIStatus.SUCCESS,
                issues=issues,
                raw_json=response.raw_json,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
            )
        except Exception as exc:
            return SemanticCheckResult(AIStatus.FAILED, system_message=str(exc))

    def _candidate_rules(self, findings: list[Clause], diagnosis: list[Clause]) -> set[str]:
        rules: set[str] = set()
        organs = tuple(str(organ) for organ in self.config.data.get("organs", []))
        all_clauses = findings + diagnosis
        for finding in findings:
            for diag in diagnosis:
                for organ in _common_organs(finding.text, diag.text, organs):
                    f_side = _side_for_organ(finding.text, organ, organs)
                    d_side = _side_for_organ(diag.text, organ, organs)
                    if {f_side, d_side} == {"LEFT", "RIGHT"}:
                        rules.add("L002")
                    if (
                        _has_positive_for_organ(finding.text, organ, organs)
                        and _has_normal_conclusion(diag.text, organ, organs)
                        and _sides_compatible(f_side, d_side)
                    ):
                        rules.add("L003")
                    if (
                        _quantity_conflict_for_organ(finding.text, diag.text, organ, organs)
                        and _sides_compatible(f_side, d_side)
                    ):
                        rules.add("L005")
        for index, first in enumerate(all_clauses):
            for second in all_clauses[index + 1:]:
                if first.section != second.section:
                    continue
                for organ in _common_organs(first.text, second.text, organs):
                    first_side = _side_for_organ(first.text, organ, organs)
                    second_side = _side_for_organ(second.text, organ, organs)
                    if not _sides_compatible(first_side, second_side):
                        continue
                    if (
                        _has_positive_for_organ(first.text, organ, organs)
                        and _has_normal_conclusion(second.text, organ, organs)
                    ) or (
                        _has_positive_for_organ(second.text, organ, organs)
                        and _has_normal_conclusion(first.text, organ, organs)
                    ):
                        rules.add("L004")
        for clause in all_clauses:
            for organ in organs:
                if any(_has_extreme_measurement(text) for text in _scoped_segments(clause.text, organ, organs)):
                    rules.add("T004")
                    break
        return rules

    def _validate_response(
        self,
        data: dict,
        findings: list[Clause],
        diagnosis: list[Clause],
        candidate_rules: set[str],
        sent_texts: dict[str, str],
    ) -> list[Issue]:
        if not isinstance(data, dict):
            raise ValueError("AI 响应不是 JSON 对象")
        if data.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"AI 响应 schema_version 必须为 {SCHEMA_VERSION}")
        unexpected_top_keys = set(data) - {"schema_version", "results"}
        if unexpected_top_keys:
            keys = "、".join(sorted(unexpected_top_keys))
            raise ValueError(f"AI 响应包含未允许的顶层字段：{keys}")
        results = data.get("results")
        if not isinstance(results, list):
            raise ValueError("AI 响应 results 必须为数组")
        clauses = {clause.id: clause for clause in findings + diagnosis}
        organs = tuple(str(organ) for organ in self.config.data.get("organs", []))
        accepted: list[Issue] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            if any(
                str(item.get(field) or "").upper() not in SIDE_VALUES
                for field in ("finding_side", "diagnosis_side")
                if field in item
            ):
                continue
            rule_id = item.get("rule_id")
            if rule_id not in candidate_rules or rule_id not in ALLOWED_RULE_IDS:
                continue
            confidence = item.get("confidence")
            if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not 0 <= confidence <= 1:
                continue
            evidence = _collect_evidence(item, clauses, sent_texts)
            if not evidence:
                continue
            organ = str(item.get("organ") or "").strip()
            if not organ or organ not in organs or not all(_organ_supported(organ, text, organs) for _, text in evidence):
                continue
            if not self._minimum_condition(rule_id, item, evidence, organ, organs):
                continue
            findings_evidence = [text for clause, text in evidence if clause.section == "FINDINGS"]
            diagnosis_evidence = [text for clause, text in evidence if clause.section == "DIAGNOSIS"]
            accepted.append(Issue(
                rule_id=rule_id,
                rule_name=RULE_NAMES.get(rule_id, rule_id),
                category=rule_id[0],
                level=Level.REVIEW,
                message=_local_message(rule_id, organ),
                source="AI",
                section=_section(evidence),
                finding_evidence="；".join(dict.fromkeys(findings_evidence)),
                diagnosis_evidence="；".join(dict.fromkeys(diagnosis_evidence)),
                clause_id="+".join(entry[0].id for entry in evidence),
                organ=organ,
                side=str(item.get("finding_side") or item.get("side") or ""),
                confidence=float(confidence),
            ))
        return _dedupe_ai(accepted)

    @staticmethod
    def _minimum_condition(
        rule_id: str,
        item: dict,
        evidence: list[tuple[Clause, str]],
        organ: str,
        organs: tuple[str, ...],
    ) -> bool:
        findings = [text for clause, text in evidence if clause.section == "FINDINGS"]
        diagnosis = [text for clause, text in evidence if clause.section == "DIAGNOSIS"]
        if rule_id == "L002":
            if not (findings and diagnosis):
                return False
            lesion = str(item.get("lesion") or "").strip()
            finding_side = _declared_side(item.get("finding_side"))
            diagnosis_side = _declared_side(item.get("diagnosis_side"))
            if not lesion or {finding_side, diagnosis_side} != {"LEFT", "RIGHT"}:
                return False
            return any(
                _lesion_for_organ(lesion, finding, organ, organs)
                and _lesion_for_organ(lesion, diag, organ, organs)
                and _side_for_organ(finding, organ, organs) == finding_side
                and _side_for_organ(diag, organ, organs) == diagnosis_side
                for finding in findings
                for diag in diagnosis
            )
        if rule_id == "L003":
            lesion = str(item.get("lesion") or "").strip()
            return any(
                _has_positive_for_organ(finding, organ, organs)
                and (not lesion or _lesion_for_organ(lesion, finding, organ, organs))
                and _has_normal_conclusion(diag, organ, organs)
                and _sides_compatible(
                    _side_for_organ(finding, organ, organs),
                    _side_for_organ(diag, organ, organs),
                )
                for finding in findings
                for diag in diagnosis
            )
        if rule_id == "L004":
            for section in ("FINDINGS", "DIAGNOSIS"):
                entries = [(clause, text) for clause, text in evidence if clause.section == section]
                for first_clause, first in entries:
                    for second_clause, second in entries:
                        if first_clause.id == second_clause.id:
                            continue
                        if not _sides_compatible(
                            _side_for_organ(first, organ, organs),
                            _side_for_organ(second, organ, organs),
                        ):
                            continue
                        positive_text = ""
                        if (
                            _has_positive_for_organ(first, organ, organs)
                            and _has_normal_conclusion(second, organ, organs)
                        ):
                            positive_text = first
                        elif (
                            _has_positive_for_organ(second, organ, organs)
                            and _has_normal_conclusion(first, organ, organs)
                        ):
                            positive_text = second
                        if positive_text:
                            lesion = str(item.get("lesion") or "").strip()
                            if not lesion or _lesion_for_organ(lesion, positive_text, organ, organs):
                                return True
            return False
        if rule_id == "L005":
            lesion = str(item.get("lesion") or "").strip()
            finding_quantity = str(item.get("finding_quantity") or "")
            diagnosis_quantity = str(item.get("diagnosis_quantity") or "")
            declared_quantities = {finding_quantity, diagnosis_quantity}
            if declared_quantities not in ({"SINGLE", "MULTIPLE"}, {""}):
                return False
            return any(
                _quantity_conflict_for_organ(finding, diag, organ, organs)
                and _sides_compatible(
                    _side_for_organ(finding, organ, organs),
                    _side_for_organ(diag, organ, organs),
                )
                and (not lesion or (
                    _lesion_for_organ(lesion, finding, organ, organs)
                    and _lesion_for_organ(lesion, diag, organ, organs)
                ))
                and (
                    not finding_quantity
                    or (
                        _quantity_value(finding, organ, organs) == finding_quantity
                        and _quantity_value(diag, organ, organs) == diagnosis_quantity
                    )
                )
                for finding in findings
                for diag in diagnosis
            )
        if rule_id == "T004":
            measurement_text = str(item.get("measurement_text") or "").strip()
            return bool(measurement_text) and any(
                measurement_text in text
                and any(
                    measurement.text == measurement_text
                    and any(value == 0 or value >= 100 for value in measurement.values_in("cm"))
                    for measurement in _valid_measurements(scoped)
                )
                for _, text in evidence
                for scoped in _scoped_segments(text, organ, organs)
            )
        return False


def _real_evidence(
    item: dict,
    prefix: str,
    clauses: dict[str, Clause],
    sent_texts: dict[str, str],
) -> tuple[Clause, str] | None:
    clause_id = item.get(f"{prefix}_clause_id")
    evidence = item.get(f"{prefix}_evidence")
    if not clause_id and not evidence:
        return None
    clause = clauses.get(clause_id)
    if not clause or not isinstance(evidence, str) or not evidence or evidence not in sent_texts.get(clause.id, ""):
        return None
    expected = "FINDINGS" if prefix == "finding" else "DIAGNOSIS"
    if clause.section != expected:
        return None
    return clause, evidence


def _collect_evidence(
    item: dict,
    clauses: dict[str, Clause],
    sent_texts: dict[str, str],
) -> list[tuple[Clause, str]]:
    evidence: list[tuple[Clause, str]] = []
    for prefix in ("finding", "diagnosis"):
        entry = _real_evidence(item, prefix, clauses, sent_texts)
        if entry:
            evidence.append(entry)
    extra = item.get("evidence_items", [])
    if isinstance(extra, list):
        for entry in extra:
            if not isinstance(entry, dict):
                continue
            clause = clauses.get(entry.get("clause_id"))
            text = entry.get("evidence")
            if clause and isinstance(text, str) and text and text in sent_texts.get(clause.id, ""):
                evidence.append((clause, text))
    unique: list[tuple[Clause, str]] = []
    seen: set[tuple[str, str]] = set()
    for clause, text in evidence:
        key = (clause.id, text)
        if key not in seen:
            seen.add(key)
            unique.append((clause, text))
    return unique


def _has_positive(text: str) -> bool:
    for term in POSITIVE_TERMS:
        for match in re.finditer(re.escape(term), text):
            if _term_is_affirmed(text, match.start()):
                return True
    return False


def _term_is_affirmed(text: str, start: int) -> bool:
    prefix = text[max(0, start - 14):start]
    if re.search(r"(?:未见(?:明显)?|未发现|无|不见)[^，,。；;]{0,4}$", prefix):
        return False
    return not UNCERTAIN_RE.search(prefix)


def _lesion_supported(lesion: str, text: str) -> bool:
    for match in re.finditer(re.escape(lesion), text):
        if _term_is_affirmed(text, match.start()):
            return True
    equivalents = {
        "结石": ("强回声",),
        "结晶": ("强回声",),
        "囊肿": ("无回声", "液性暗区"),
        "结节": ("低回声", "混合回声"),
        "脂肪肝": ("回声增强",),
        "肾积水": ("肾盂分离",),
    }
    return any(
        _term_is_affirmed(text, match.start())
        for term in equivalents.get(lesion, ())
        for match in re.finditer(re.escape(term), text)
    )


def _organ_supported(organ: str, text: str, organs: tuple[str, ...]) -> bool:
    """Return true only when an organ occurrence is not embedded in a longer organ name."""
    longer_names = tuple(
        name for name in (*organs, "肾上腺")
        if name != organ and len(name) > len(organ) and organ in name
    )
    for match in re.finditer(re.escape(organ), text):
        embedded = False
        for longer in longer_names:
            for longer_match in re.finditer(re.escape(longer), text):
                if longer_match.start() <= match.start() and match.end() <= longer_match.end():
                    embedded = True
                    break
            if embedded:
                break
        if not embedded:
            return True
    return False


def _scoped_segments(text: str, organ: str, organs: tuple[str, ...]) -> tuple[str, ...]:
    segments = tuple(segment.strip() for segment in re.split(r"[，,：:]", text) if segment.strip())
    return tuple(segment for segment in segments if _organ_supported(organ, segment, organs))


def _common_organs(first: str, second: str, organs: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        organ for organ in organs
        if _organ_supported(organ, first, organs) and _organ_supported(organ, second, organs)
    )


def _side_from_text(text: str) -> str:
    if re.search(r"双侧|两侧|双", text):
        return "BILATERAL"
    has_left = bool(re.search(r"左侧|左", text))
    has_right = bool(re.search(r"右侧|右", text))
    if has_left and has_right:
        return "BILATERAL"
    if has_left:
        return "LEFT"
    if has_right:
        return "RIGHT"
    return ""


def _side_for_organ(text: str, organ: str, organs: tuple[str, ...]) -> str:
    sides = {_side_from_text(segment) for segment in _scoped_segments(text, organ, organs)} - {""}
    if not sides:
        return ""
    if "BILATERAL" in sides or sides == {"LEFT", "RIGHT"}:
        return "BILATERAL"
    return next(iter(sides))


def _declared_side(value: object) -> str:
    text = str(value or "").strip().upper()
    return text if text in SIDE_VALUES else ""


def _sides_compatible(first: str, second: str) -> bool:
    if not first or not second:
        return True
    if first == second or "BILATERAL" in {first, second}:
        return True
    return False


def _has_positive_for_organ(text: str, organ: str, organs: tuple[str, ...]) -> bool:
    return any(_has_positive(segment) for segment in _scoped_segments(text, organ, organs))


def _has_normal_conclusion(text: str, organ: str, organs: tuple[str, ...]) -> bool:
    for segment in _scoped_segments(text, organ, organs):
        for match in NORMAL_RE.finditer(segment):
            prefix = segment[max(0, match.start() - 12):match.start()]
            if re.search(r"(?:大小|形态|轮廓|位置|血流|内径|厚度|长径|回声)\s*$", prefix):
                continue
            return True
    return False


def _lesion_for_organ(lesion: str, text: str, organ: str, organs: tuple[str, ...]) -> bool:
    return any(_lesion_supported(lesion, segment) for segment in _scoped_segments(text, organ, organs))


def _quantity_value(text: str, organ: str, organs: tuple[str, ...]) -> str:
    scoped = "；".join(_scoped_segments(text, organ, organs))
    has_multiple = bool(MULTIPLE_RE.search(scoped))
    has_single = bool(SINGLE_RE.search(scoped))
    if has_multiple == has_single:
        return ""
    return "MULTIPLE" if has_multiple else "SINGLE"


def _quantity_conflict_for_organ(
    first: str,
    second: str,
    organ: str,
    organs: tuple[str, ...],
) -> bool:
    first_value = _quantity_value(first, organ, organs)
    second_value = _quantity_value(second, organ, organs)
    return {first_value, second_value} == {"SINGLE", "MULTIPLE"}


def _has_extreme_measurement(text: str) -> bool:
    return any(
        value == 0 or value >= 100
        for measurement in _valid_measurements(text)
        for value in measurement.values_in("cm")
    )


def _valid_measurements(text: str) -> list[Measurement]:
    malformed_regions: list[tuple[int, int]] = []
    allowed = set("0123456789.×xX ")
    for match in MALFORMED_NUMBER_RE.finditer(text):
        start, end = match.start(), match.end()
        while start > 0 and text[start - 1] in allowed:
            start -= 1
        while end < len(text) and text[end] in allowed:
            end += 1
        malformed_regions.append((start, end))
    return [
        measurement
        for measurement in extract_measurements(text)
        if not any(
            measurement.start < end and measurement.end > start
            for start, end in malformed_regions
        )
    ]


def _local_message(rule_id: str, organ: str) -> str:
    messages = {
        "L002": f"{organ}在所见与诊断中的左右侧别疑似相反，请复核",
        "L003": f"{organ}存在阳性所见，但诊断疑似写为正常，请复核",
        "L004": f"报告内关于{organ}的结论疑似自相矛盾，请复核",
        "L005": f"{organ}病变数量在所见与诊断中疑似不一致，请复核",
        "T004": f"{organ}测量值疑似录入错误，请复核原始数值和单位",
    }
    return messages[rule_id]


def _section(evidence: list[tuple[Clause, str]]) -> str:
    sections = {clause.section for clause, _ in evidence}
    if len(sections) > 1:
        return "BOTH"
    return next(iter(sections))


def _suppress_local_duplicates(ai_issues: list[Issue], local_issues: list[Issue]) -> list[Issue]:
    result: list[Issue] = []
    for issue in ai_issues:
        duplicate = any(
            local.organ == issue.organ
            and (
                local.rule_id == issue.rule_id
                or (issue.rule_id == "L003" and local.rule_id == "S002")
                or (
                    issue.rule_id == "L003"
                    and local.rule_id == "S022"
                    and _clause_ids_overlap(issue, local)
                )
                or (issue.rule_id == "L004" and local.rule_id == "S005")
                or (
                    issue.rule_id == "L004"
                    and local.rule_id == "S016"
                    and _clause_ids_overlap(issue, local)
                )
                or (
                    issue.rule_id in {"L002", "L005"}
                    and local.rule_id == "S017"
                    and _clause_ids_overlap(issue, local)
                )
            )
            for local in local_issues
        )
        if not duplicate:
            result.append(issue)
    return result


def _clause_ids_overlap(left: Issue, right: Issue) -> bool:
    left_ids = {item for item in left.clause_id.split("+") if item}
    right_ids = {item for item in right.clause_id.split("+") if item}
    return bool(left_ids & right_ids)


def _dedupe_ai(issues: list[Issue]) -> list[Issue]:
    seen: set[tuple] = set()
    result: list[Issue] = []
    for issue in issues:
        key = (issue.rule_id, issue.section, issue.clause_id, issue.organ, issue.finding_evidence, issue.diagnosis_evidence)
        if key not in seen:
            seen.add(key)
            result.append(issue)
    return result
