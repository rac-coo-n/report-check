from report_qc.models import Issue, Level


def test_dedupe_key_keeps_both_evidence_sections():
    base = dict(
        rule_id="L003",
        rule_name="阳性所见与正常诊断矛盾",
        category="L",
        level=Level.REVIEW,
        message="肾存在阳性所见但诊断写为正常",
        section="BOTH",
        finding_evidence="左肾见结石",
        organ="肾",
    )
    first = Issue(**base, diagnosis_evidence="左肾未见异常声像")
    second = Issue(**base, diagnosis_evidence="双肾未见异常声像")

    assert first.dedupe_key("体检!2") != second.dedupe_key("体检!2")
