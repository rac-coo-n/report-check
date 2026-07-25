from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable


# These are keyboard walks rather than ordinary medical abbreviations.  Keep the
# list deliberately short: this detector is a high-precision pre-check, not a
# general Chinese-language classifier.
KEYBOARD_WALKS = ("qwer", "asdf", "zxcv", "hjkl", "poiuy", "lkjh", "mnbv")
LATIN_TOKEN_RE = re.compile(r"[A-Za-z]{4,}")


@dataclass(slots=True, frozen=True)
class TextAnomaly:
    fragment: str
    reason: str
    start: int
    end: int


def find_text_anomalies(
    text: str,
    *,
    suspicious_words: Iterable[str] = (),
    allowed_abbreviations: Iterable[str] = (),
) -> list[TextAnomaly]:
    """Find only locally provable, high-precision abnormal text fragments.

    Semantic nonsense cannot be recognized reliably with a general regex.  This
    function therefore limits local detection to configurable phrases that are
    clearly invalid for the deployment and common keyboard-walk garbage.  It
    never calls an external model.
    """
    anomalies: list[TextAnomaly] = []
    seen_spans: set[tuple[int, int]] = set()

    words = sorted(
        {word.strip() for word in suspicious_words if isinstance(word, str) and word.strip()},
        key=len,
        reverse=True,
    )
    for word in words:
        for match in re.finditer(re.escape(word), text, re.IGNORECASE):
            span = match.span()
            if _overlaps(span, seen_spans):
                continue
            seen_spans.add(span)
            anomalies.append(TextAnomaly(match.group(0), "配置的非医学异常词", *span))

    allowed = {item.strip().upper() for item in allowed_abbreviations if isinstance(item, str)}
    for match in LATIN_TOKEN_RE.finditer(text):
        token = match.group(0)
        lowered = token.lower()
        if token.upper() in allowed or not any(walk in lowered for walk in KEYBOARD_WALKS):
            continue
        span = match.span()
        if _overlaps(span, seen_spans):
            continue
        seen_spans.add(span)
        anomalies.append(TextAnomaly(token, "疑似键盘连续误输入", *span))

    return sorted(anomalies, key=lambda item: (item.start, item.end))


def _overlaps(span: tuple[int, int], occupied: set[tuple[int, int]]) -> bool:
    return any(span[0] < end and span[1] > start for start, end in occupied)
