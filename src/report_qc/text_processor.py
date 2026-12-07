from __future__ import annotations

import math
import re
from typing import Any

from .models import Clause, Measurement


CLAUSE_SPLIT_RE = re.compile(r"[。；;\r\n]+")
VALID_NUMBER = r"(?:\d+(?:\.\d+)?)"
UNIT = r"(?:cm|mm)"
COMPOSITE_RE = re.compile(
    rf"(?:约\s*)?((?:{VALID_NUMBER}\s*(?:{UNIT})?\s*[×xX]\s*){{1,2}}{VALID_NUMBER})\s*({UNIT})",
    re.IGNORECASE,
)
DIMENSION_VALUE_RE = re.compile(rf"({VALID_NUMBER})\s*({UNIT})?", re.IGNORECASE)
RANGE_RE = re.compile(
    rf"(?:约\s*)?({VALID_NUMBER})\s*[～~\-—至]\s*({VALID_NUMBER})\s*({UNIT})",
    re.IGNORECASE,
)
SINGLE_RE = re.compile(rf"(?:约\s*)?([<>＜＞]?)\s*({VALID_NUMBER})\s*({UNIT})", re.IGNORECASE)


def clean_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    text = str(value).strip()
    return "" if text.lower() == "nan" else text


def normalize_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text.strip())
    text = re.sub(r"(?i)\bcm\b", "cm", text)
    text = re.sub(r"(?i)\bmm\b", "mm", text)
    return text


def split_clauses(text: str, section: str) -> list[Clause]:
    prefix = "F" if section == "FINDINGS" else "D"
    parts = [part.strip(" ，,") for part in CLAUSE_SPLIT_RE.split(text) if part.strip(" ，,")]
    return [Clause(f"{prefix}{index}", part, section) for index, part in enumerate(parts, 1)]


def normalize_gender(value: str) -> str:
    key = clean_cell(value).lower()
    if key in {"男", "男性", "m", "male"}:
        return "男"
    if key in {"女", "女性", "f", "female"}:
        return "女"
    return "未知"


def normalize_side(text: str) -> str:
    if re.search(r"双侧|两侧|双", text):
        return "BILATERAL"
    if re.search(r"左侧|左", text):
        return "LEFT"
    if re.search(r"右侧|右", text):
        return "RIGHT"
    return ""


def extract_measurements(text: str) -> list[Measurement]:
    found: list[Measurement] = []
    occupied: list[tuple[int, int]] = []

    def add(match: re.Match[str], values: tuple[float, ...], unit: str, *, is_range: bool = False) -> None:
        found.append(Measurement(
            text=match.group(0), values=values, unit=unit.lower(),
            start=match.start(), end=match.end(), approximate="约" in match.group(0),
            is_range=is_range,
        ))
        occupied.append((match.start(), match.end()))

    for match in COMPOSITE_RE.finditer(text):
        unit = match.group(2).lower()
        values = []
        for number, component_unit in DIMENSION_VALUE_RE.findall(match.group(1)):
            value = float(number)
            if component_unit and component_unit.lower() != unit:
                value = value * 10 if unit == "mm" else value / 10
            values.append(value)
        add(match, tuple(values), unit)
    for match in RANGE_RE.finditer(text):
        if not _overlaps(match.span(), occupied):
            add(match, (float(match.group(1)), float(match.group(2))), match.group(3), is_range=True)
    for match in SINGLE_RE.finditer(text):
        if not _overlaps(match.span(), occupied):
            add(match, (float(match.group(2)),), match.group(3))
    return sorted(found, key=lambda item: item.start)


def _overlaps(span: tuple[int, int], occupied: list[tuple[int, int]]) -> bool:
    return any(span[0] < end and span[1] > start for start, end in occupied)
