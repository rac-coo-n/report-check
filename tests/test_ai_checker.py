from pathlib import Path

from report_qc.ai_checker import SemanticChecker
from report_qc.ai_client import AIClientResponse
from report_qc.batch_runner import BatchRunner
from report_qc.config import load_config
from report_qc.models import AIStatus, Report
from report_qc.rule_engine import RuleEngine


CONFIG = Path(__file__).parents[1] / "config" / "rules.yaml"


class FakeClient:
    def __init__(self, data=None, error=None):
        self.data = data if data is not None else {"schema_version": "2.0", "results": []}
        self.error = error
        self.calls = 0
        self.last_payload = None

    def complete_json(self, system_prompt, payload):
        self.calls += 1
        self.last_payload = payload
        if self.error:
            raise self.error
        return AIClientResponse(self.data, raw_json="fake-json", input_tokens=100, output_tokens=20)


def report(**overrides):
    values = dict(
        sheet_name="体检", excel_row=2, report_id="体检!2", patient_id="SECRET-ID",
        patient_name="秘密姓名", gender="男", findings="左肾见结石",
        diagnosis="右肾结石声像", supervisor_name="医生",
    )
    values.update(overrides)
    return Report(**values)


def checker(client):
    return SemanticChecker(load_config(CONFIG), client)


def test_valid_laterality_result_is_accepted_and_request_is_deidentified():
    client = FakeClient({"schema_version": "2.0", "results": [{
        "rule_id": "L002", "organ": "肾", "lesion": "结石",
        "finding_side": "LEFT", "diagnosis_side": "RIGHT",
        "evidence_items": [
            {"clause_id": "F1", "evidence": "左肾见结石"},
            {"clause_id": "D1", "evidence": "右肾结石声像"},
        ],
        "confidence": 0.96,
    }]})
    result = checker(client).check(report())
    assert result.status == AIStatus.SUCCESS
    assert [issue.rule_id for issue in result.issues] == ["L002"]
    assert result.issues[0].source == "AI"
    serialized = str(client.last_payload)
    assert "秘密姓名" not in serialized
    assert "SECRET-ID" not in serialized
    assert client.last_payload["prompt_version"] == "semantic-qc-v3"
    assert client.last_payload["schema_version"] == "2.0"
    assert client.last_payload["allowed_rule_ids"] == ["L002"]


def test_semantic_prompt_v3_is_compact_and_keeps_high_risk_boundaries():
    prompt = (CONFIG.parents[1] / "prompts" / "semantic_qc.txt").read_text(encoding="utf-8")

    assert len(prompt.encode("utf-8")) < 6_000
    for required_text in (
        "semantic-qc-v3",
        "L002",
        "L003",
        "L004",
        "L005",
        "T004",
        "肝外胆管不等于肝",
        "未见占位",
        "显示不清",
        "诊断不强制包含“声像”",
    ):
        assert required_text in prompt


def test_semantic_laterality_does_not_require_shengxiang_in_diagnosis():
    client = FakeClient({"schema_version": "2.0", "results": [{
        "rule_id": "L002", "organ": "肾", "lesion": "结石",
        "finding_side": "LEFT", "diagnosis_side": "RIGHT",
        "evidence_items": [
            {"clause_id": "F1", "evidence": "左肾见结石"},
            {"clause_id": "D1", "evidence": "右肾结石"},
        ],
        "confidence": 0.96,
    }]})

    result = checker(client).check(report(diagnosis="右肾结石"))

    assert result.status == AIStatus.SUCCESS
    assert [issue.rule_id for issue in result.issues] == ["L002"]


def test_forged_evidence_is_rejected():
    client = FakeClient({"schema_version": "2.0", "results": [{
        "rule_id": "L002", "organ": "肾", "lesion": "结石",
        "evidence_items": [
            {"clause_id": "F1", "evidence": "左肾伪造证据"},
            {"clause_id": "D1", "evidence": "右肾结石声像"},
        ],
        "confidence": 0.99,
    }]})
    result = checker(client).check(report())
    assert result.status == AIStatus.SUCCESS
    assert result.issues == []


def test_no_candidate_skips_api_call_and_negated_lesion_is_not_positive():
    client = FakeClient()
    result = checker(client).check(report(findings="左肾未见明显结石", diagnosis="左肾未见异常声像"))
    assert result.status == AIStatus.SKIPPED
    assert client.calls == 0


def test_ai_failure_does_not_discard_local_issues():
    client = FakeClient(error=TimeoutError("timeout"))
    semantic = checker(client)
    local_engine = RuleEngine(load_config(CONFIG))
    results, runtime_errors, stopped = BatchRunner(local_engine, semantic, ai_workers=2).run(
        [report(supervisor_name="")]
    )
    assert not stopped
    assert runtime_errors == []
    assert results[0].ai_status == AIStatus.FAILED
    assert "M001" in [issue.rule_id for issue in results[0].issues]


def test_internal_contradiction_requires_two_real_clauses_in_same_section():
    client = FakeClient({"schema_version": "2.0", "results": [{
        "rule_id": "L004", "organ": "肝",
        "evidence_items": [
            {"clause_id": "D1", "evidence": "脂肪肝声像"},
            {"clause_id": "D2", "evidence": "肝未见异常声像"},
        ],
        "confidence": 0.91,
    }]})
    item = report(findings="肝回声增强", diagnosis="脂肪肝声像；肝未见异常声像")
    result = checker(client).check(item)
    assert [issue.rule_id for issue in result.issues] == ["L004"]


def test_laterality_rejects_different_lesions_even_when_sides_are_opposite():
    client = FakeClient({"schema_version": "2.0", "results": [{
        "rule_id": "L002", "organ": "肾", "lesion": "结石",
        "evidence_items": [
            {"clause_id": "F1", "evidence": "左肾见囊肿"},
            {"clause_id": "D1", "evidence": "右肾结石声像"},
        ],
        "confidence": 0.98,
    }]})
    result = checker(client).check(report(findings="左肾见囊肿"))
    assert result.status == AIStatus.SUCCESS
    assert result.issues == []


def test_positive_normal_and_quantity_results_are_locally_validated():
    positive_client = FakeClient({"schema_version": "2.0", "results": [{
        "rule_id": "L003", "organ": "甲状腺",
        "evidence_items": [
            {"clause_id": "F1", "evidence": "甲状腺见结节"},
            {"clause_id": "D1", "evidence": "甲状腺未见异常声像"},
        ],
        "confidence": 0.9,
    }]})
    positive_report = report(findings="甲状腺见结节", diagnosis="甲状腺未见异常声像")
    assert [i.rule_id for i in checker(positive_client).check(positive_report).issues] == ["L003"]

    quantity_client = FakeClient({"schema_version": "2.0", "results": [{
        "rule_id": "L005", "organ": "肾",
        "evidence_items": [
            {"clause_id": "F1", "evidence": "左肾见多个结石"},
            {"clause_id": "D1", "evidence": "左肾单发结石声像"},
        ],
        "confidence": 0.88,
    }]})
    quantity_report = report(findings="左肾见多个结石", diagnosis="左肾单发结石声像")
    assert [i.rule_id for i in checker(quantity_client).check(quantity_report).issues] == ["L005"]


def test_schema_version_2_is_required_for_a_model_response():
    client = FakeClient({"results": []})
    result = checker(client).check(report())
    assert result.status == AIStatus.FAILED
    assert "schema_version" in result.system_message


def test_l003_rejects_opposite_sides_and_attribute_only_normality_before_api_call():
    side_client = FakeClient()
    side_result = checker(side_client).check(report(
        findings="左肾见囊肿",
        diagnosis="右肾未见异常声像",
    ))
    assert side_result.status == AIStatus.SUCCESS
    assert side_result.issues == []
    assert side_client.last_payload["allowed_rule_ids"] == ["L002"]

    attribute_client = FakeClient()
    attribute_result = checker(attribute_client).check(report(
        findings="左肾见囊肿",
        diagnosis="左肾大小正常",
    ))
    assert attribute_result.status == AIStatus.SKIPPED
    assert attribute_client.calls == 0

    attribute_not_abnormal_client = FakeClient()
    attribute_not_abnormal_result = checker(attribute_not_abnormal_client).check(report(
        findings="左肾见囊肿",
        diagnosis="左肾大小未见明显异常",
    ))
    assert attribute_not_abnormal_result.status == AIStatus.SKIPPED
    assert attribute_not_abnormal_client.calls == 0


def test_subject_binding_does_not_move_a_lesion_from_another_organ():
    client = FakeClient()
    result = checker(client).check(report(
        findings="肝见结石，右肾未见异常",
        diagnosis="右肾未见异常声像",
    ))
    assert result.status == AIStatus.SKIPPED
    assert client.calls == 0


def test_t004_requires_the_exact_extreme_measurement_text():
    valid_client = FakeClient({"schema_version": "2.0", "results": [{
        "rule_id": "T004", "organ": "脾", "lesion": "",
        "measurement_text": "约150cm", "reason": "疑似数量级录入错误",
        "evidence_items": [{"clause_id": "F1", "evidence": "脾厚约150cm"}],
        "confidence": 0.97,
    }]})
    extreme_report = report(findings="脾厚约150cm", diagnosis="")
    result = checker(valid_client).check(extreme_report)
    assert result.status == AIStatus.SUCCESS
    assert [issue.rule_id for issue in result.issues] == ["T004"]

    altered_client = FakeClient({"schema_version": "2.0", "results": [{
        "rule_id": "T004", "organ": "脾", "lesion": "",
        "measurement_text": "150cm", "reason": "疑似数量级录入错误",
        "evidence_items": [{"clause_id": "F1", "evidence": "脾厚约150cm"}],
        "confidence": 0.97,
    }]})
    altered = checker(altered_client).check(extreme_report)
    assert altered.status == AIStatus.SUCCESS
    assert altered.issues == []


def test_t004_does_not_reuse_a_malformed_number_fragment():
    client = FakeClient()
    result = checker(client).check(report(findings="脾厚0..150cm", diagnosis=""))
    assert result.status == AIStatus.SKIPPED
    assert client.calls == 0


def test_local_kidney_diagnosis_conflict_suppresses_overlapping_ai_l004():
    item = report(
        findings="右肾形态正常",
        diagnosis="右肾囊肿声像；胆、胰、脾、右肾、膀胱未见异常声像",
    )
    local_issues = RuleEngine(load_config(CONFIG)).check(item)
    assert "S016" in [issue.rule_id for issue in local_issues]
    client = FakeClient({"schema_version": "2.0", "results": [{
        "rule_id": "L004",
        "organ": "肾",
        "lesion": "囊肿",
        "evidence_items": [
            {"clause_id": "D1", "evidence": "右肾囊肿声像"},
            {"clause_id": "D2", "evidence": "胆、胰、脾、右肾、膀胱未见异常声像"},
        ],
        "confidence": 0.96,
    }]})

    result = checker(client).check(item, local_issues=local_issues)

    assert result.status == AIStatus.SUCCESS
    assert result.issues == []

def test_local_thyroid_quantity_conflict_suppresses_overlapping_ai_side_result():
    item = report(
        findings=(
            "甲状腺右侧叶探及一无回声。"
            "甲状腺左侧叶探及多个无回声。"
        ),
        diagnosis=(
            "甲状腺左侧叶胶质囊肿声像；"
            "甲状腺右侧叶多发囊肿声像"
        ),
    )
    local_issues = RuleEngine(load_config(CONFIG)).check(item)
    assert "S017" in [issue.rule_id for issue in local_issues]
    client = FakeClient({"schema_version": "2.0", "results": [{
        "rule_id": "L002",
        "organ": "甲状腺",
        "lesion": "囊肿",
        "finding_side": "LEFT",
        "diagnosis_side": "RIGHT",
        "evidence_items": [
            {"clause_id": "F2", "evidence": "甲状腺左侧叶探及多个无回声"},
            {"clause_id": "D2", "evidence": "甲状腺右侧叶多发囊肿声像"},
        ],
        "confidence": 0.95,
    }]})

    result = checker(client).check(item, local_issues=local_issues)

    assert result.status == AIStatus.SUCCESS
    assert result.issues == []
