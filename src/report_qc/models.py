from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Level(StrEnum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    REVIEW = "REVIEW"


class Status(StrEnum):
    PASS = "PASS"
    REVIEW = "REVIEW"
    FAIL = "FAIL"


class AIStatus(StrEnum):
    NOT_USED = "NOT_USED"
    SKIPPED = "SKIPPED"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"


@dataclass(slots=True)
class Report:
    sheet_name: str
    excel_row: int
    report_id: str
    patient_id: str = ""
    patient_name: str = ""
    gender: str = ""
    findings: str = ""
    diagnosis: str = ""
    writer_name: str = ""
    doctor_name: str = ""
    supervisor_name: str = ""
    task_id: str = ""
    exam_item: str = ""
    department_summary: bool = False
    source_row_number: str = ""


@dataclass(slots=True)
class Issue:
    rule_id: str
    rule_name: str
    category: str
    level: Level
    message: str
    source: str = "LOCAL"
    section: str = "BOTH"
    finding_evidence: str = ""
    diagnosis_evidence: str = ""
    clause_id: str = ""
    organ: str = ""
    side: str = ""
    confidence: float | None = None

    def dedupe_key(self, report_id: str) -> tuple[object, ...]:
        return (
            report_id,
            self.rule_id,
            self.section,
            self.clause_id,
            self.organ,
            self.side,
            self.finding_evidence,
            self.diagnosis_evidence,
        )


@dataclass(slots=True)
class ReportResult:
    report: Report
    issues: list[Issue] = field(default_factory=list)
    ai_status: AIStatus = AIStatus.NOT_USED
    system_message: str = ""
    ai_raw_json: str = ""
    ai_input_tokens: int = 0
    ai_output_tokens: int = 0

    @property
    def status(self) -> Status:
        levels = {issue.level for issue in self.issues}
        if Level.ERROR in levels:
            return Status.FAIL
        if levels:
            return Status.REVIEW
        return Status.PASS

    def count(self, level: Level) -> int:
        return sum(issue.level == level for issue in self.issues)


@dataclass(slots=True, frozen=True)
class Clause:
    id: str
    text: str
    section: str


@dataclass(slots=True, frozen=True)
class Measurement:
    text: str
    values: tuple[float, ...]
    unit: str
    start: int
    end: int
    approximate: bool = False
    is_range: bool = False

    def values_in(self, unit: str) -> tuple[float, ...]:
        if self.unit == unit:
            return self.values
        if self.unit == "cm" and unit == "mm":
            return tuple(value * 10 for value in self.values)
        if self.unit == "mm" and unit == "cm":
            return tuple(value / 10 for value in self.values)
        raise ValueError(f"不支持的单位换算：{self.unit} -> {unit}")
