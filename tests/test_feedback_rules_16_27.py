from pathlib import Path

from report_qc.config import load_config
from report_qc.models import Report
from report_qc.rule_engine import RuleEngine


CONFIG = Path(__file__).parents[1] / "config" / "rules.yaml"


def make_report(**overrides):
    values = dict(
        sheet_name="Sheet1",
        excel_row=2,
        report_id="Sheet1!2",
        patient_name="测试",
        gender="女",
        findings="肝脏未见异常",
        diagnosis="肝未见异常声像",
        doctor_name="医生",
        supervisor_name="指导医生",
    )
    values.update(overrides)
    return Report(**values)


def engine():
    return RuleEngine(load_config(CONFIG))


def rule_ids(report):
    return [issue.rule_id for issue in engine().check(report)]


def test_f009_detects_reversed_thyroid_side_word_order():
    findings = rule_ids(make_report(findings="甲状腺侧右叶探及无回声"))
    diagnosis = rule_ids(make_report(diagnosis="甲状腺侧左叶囊肿声像"))
    assert "F009" in findings
    assert "F009" in diagnosis

    for correct in ("甲状腺右侧叶探及无回声", "甲状腺右叶探及无回声", "肾脏右侧大小正常"):
        assert "F009" not in rule_ids(make_report(findings=correct))


def test_f004_detects_corrupted_comma_separated_dimension_without_unit():
    for findings in (
        "右侧卵巢探及一无回声，大小约2.6，1.9整",
        "右侧卵巢探及一无回声，大小2.6,1.9",
        "右侧卵巢探及一无回声，大小2.6、1.9、2.1",
    ):
        issues = engine().check(make_report(findings=findings))
        damaged = [issue for issue in issues if issue.rule_id == "F004"]
        assert len(damaged) == 1
        assert "乘号" in damaged[0].message
        assert "单位" in damaged[0].message

    for correct in (
        "右侧卵巢探及一无回声，大小约2.6×1.9cm",
        "右侧卵巢探及一无回声，大小约2.6cm，另一个约1.9cm",
        "右侧卵巢大小约2.6cm，形态正常",
    ):
        assert "F004" not in rule_ids(make_report(findings=correct))


def test_s013_requires_normal_contralateral_ovary_conclusion():
    findings = (
        "右侧卵巢探及无回声，大小约2.6×1.9cm。"
        "左侧卵巢大小、形态正常、内部结构未见异常。"
    )
    missing = engine().check(make_report(
        findings=findings,
        diagnosis="子宫多发肌瘤声像；右侧卵巢囊肿声像（O-RADS 1）；肝、胰、脾未见异常声像",
    ))
    issue = next(issue for issue in missing if issue.rule_id == "S013")
    assert issue.side == "LEFT"

    covered = (
        "右侧卵巢囊肿声像；左侧卵巢未见异常声像",
        "右侧卵巢囊肿声像；左侧附件区未见异常声像",
    )
    for diagnosis in covered:
        assert "S013" not in rule_ids(make_report(findings=findings, diagnosis=diagnosis))

    no_contralateral_diagnosis = make_report(
        findings=findings,
        diagnosis="子宫多发肌瘤声像；肝未见异常声像",
    )
    advice_only = make_report(
        findings=findings,
        diagnosis="右侧卵巢囊肿声像；建议复查左侧卵巢",
    )
    assert "S013" not in rule_ids(no_contralateral_diagnosis)
    assert "S013" in rule_ids(advice_only)


def test_s013_handles_the_mirrored_ovary_sides():
    issues = engine().check(make_report(
        findings=(
            "左侧卵巢探及低回声结节。"
            "右侧卵巢形态、大小正常，内部结构未见明显异常。"
        ),
        diagnosis="左侧卵巢结节声像",
    ))
    issue = next(issue for issue in issues if issue.rule_id == "S013")
    assert issue.side == "RIGHT"


def test_s014_flags_negated_multiple_liver_cysts_against_positive_diagnosis():
    conflict = make_report(
        findings="肝内未探及多个无回声，较大约1.3×0.9cm，包膜完整",
        diagnosis="肝多发囊肿声像",
    )
    assert "S014" in rule_ids(conflict)

    exclusions = (
        make_report(
            findings="肝内探及多个无回声，较大约1.3×0.9cm",
            diagnosis="肝多发囊肿声像",
        ),
        make_report(
            findings="肝内未探及多个无回声",
            diagnosis="未见肝多发囊肿声像",
        ),
        make_report(
            findings="肝内未探及多个无回声",
            diagnosis="肝单发囊肿声像",
        ),
    )
    for report in exclusions:
        assert "S014" not in rule_ids(report)


def test_s015_flags_prostate_calcification_against_explicitly_normal_findings():
    conflict = make_report(
        gender="男",
        findings=(
            "前列腺大小3.8×3.0×3.0cm，内部回声均匀，"
            "内外腺比例正常，其内未见异常回声"
        ),
        diagnosis="前列腺钙化斑声像",
    )
    assert "S015" in rule_ids(conflict)

    exclusions = (
        make_report(
            gender="男",
            findings=(
                "前列腺内部回声均匀，内外腺比例正常，其内未见异常回声。"
                "前列腺内另见强回声斑。"
            ),
            diagnosis="前列腺钙化斑声像",
        ),
        make_report(
            gender="男",
            findings="前列腺内部回声均匀，内外腺比例正常",
            diagnosis="前列腺钙化斑声像",
        ),
        make_report(
            gender="男",
            findings="前列腺内部回声均匀，内外腺比例正常，其内未见异常回声",
            diagnosis="疑似前列腺钙化斑",
        ),
    )
    for report in exclusions:
        assert "S015" not in rule_ids(report)


def test_f009_requires_largest_wording_for_plural_gallbladder_lesions():
    wrong = engine().check(make_report(
        findings=(
            "胆囊形态大小正常，囊内探及多个强回声光团，"
            "大小约0.9×0.6cm，后伴声影"
        ),
    ))
    issue = next(issue for issue in wrong if issue.rule_id == "F009")
    assert "较大约" in issue.message

    correct = (
        "胆囊内探及多个强回声光团，较大约0.9×0.6cm",
        "胆囊内探及一个强回声光团，大小约0.9×0.6cm",
        "胆囊内探及多个强回声光团，其中一个大小约0.9×0.6cm",
        "胆囊内探及多个强回声光团，最大者大小约0.9×0.6cm",
        "胆囊内未见多个强回声光团，大小约0.9×0.6cm",
    )
    for findings in correct:
        assert "F009" not in rule_ids(make_report(findings=findings))
    assert "F009" not in rule_ids(make_report(
        diagnosis="胆囊多发结石声像，大小约0.9×0.6cm",
    ))


def test_s016_flags_same_kidney_as_positive_and_normal_in_diagnosis():
    for diagnosis, side in (
        ("右肾囊肿声像；胆、胰、脾、右肾、膀胱未见异常声像", "RIGHT"),
        ("左肾囊肿声像；双肾未见异常声像", "LEFT"),
    ):
        issues = engine().check(make_report(diagnosis=diagnosis))
        issue = next(issue for issue in issues if issue.rule_id == "S016")
        assert issue.side == side

    exclusions = (
        "右肾囊肿声像；左肾未见异常声像",
        "右肾囊肿声像；右肾大小正常",
        "右肾囊肿声像；膀胱未见异常声像",
    )
    for diagnosis in exclusions:
        assert "S016" not in rule_ids(make_report(diagnosis=diagnosis))


def test_s017_flags_explicit_thyroid_cyst_quantity_conflict_by_side():
    conflict = make_report(
        findings=(
            "甲状腺右侧叶探及一无回声，大小约0.33×0.24cm。"
            "甲状腺左侧叶探及多个无回声，较大约0.57×0.34cm。"
        ),
        diagnosis=(
            "甲状腺左侧叶胶质囊肿声像（TI-RADS 2类）；"
            "甲状腺右侧叶多发囊肿声像（TI-RADS 2类）"
        ),
    )
    issue = next(issue for issue in engine().check(conflict) if issue.rule_id == "S017")
    assert issue.side == "RIGHT"

    exclusions = (
        "甲状腺右侧叶囊肿声像",
        "甲状腺右侧叶单发囊肿声像",
    )
    findings = "甲状腺右侧叶探及一无回声"
    for diagnosis in exclusions:
        assert "S017" not in rule_ids(make_report(findings=findings, diagnosis=diagnosis))


def test_s018_flags_thyroid_uneven_echo_with_whole_lobe_no_abnormal_echo():
    for findings in (
        "甲状腺双侧叶内部回声欠均匀，左侧叶未见明显异常回声",
        "甲状腺内部回声不均匀，右叶未见异常回声",
    ):
        assert "S018" in rule_ids(make_report(findings=findings))

    exclusions = (
        "甲状腺内部回声均匀，左侧叶未见明显异常回声",
        "甲状腺内部回声欠均匀，左侧叶未见异常回声区",
        "甲状腺结节内部回声欠均匀，左侧叶未见明显异常回声",
        "甲状腺疑似内部回声欠均匀，左侧叶未见明显异常回声",
    )
    for findings in exclusions:
        assert "S018" not in rule_ids(make_report(findings=findings))


def test_s019_flags_thyroid_uniform_findings_against_uneven_diagnosis():
    conflict = make_report(
        findings="甲状腺双侧叶体积偏小，内部回声细小均匀",
        diagnosis="甲状腺体积偏小、回声不均声像（请结合甲功）",
    )
    assert "S019" in rule_ids(conflict)

    exclusions = (
        make_report(
            findings=(
                "甲状腺双侧叶内部回声细小均匀。"
                "甲状腺峡部内部回声欠均匀。"
            ),
            diagnosis="甲状腺回声不均声像",
        ),
        make_report(
            findings="甲状腺双侧叶内部回声细小均匀",
            diagnosis="疑似甲状腺回声不均",
        ),
        make_report(
            findings="甲状腺结节内部回声均匀",
            diagnosis="甲状腺回声不均声像",
        ),
    )
    for report in exclusions:
        assert "S019" not in rule_ids(report)


def test_s020_requires_main_spleen_conclusion_separate_from_accessory_spleen():
    findings = "脾脏厚度3.3cm，长径10.1cm，形态正常，回声细小均匀"
    for diagnosis in ("副脾声像", "脾门副脾声像", "肝、胰、双肾未见异常声像；副脾声像"):
        assert "S020" in rule_ids(make_report(findings=findings, diagnosis=diagnosis))

    covered = (
        "脾未见异常声像；副脾声像",
        "肝、胰、脾、双肾未见异常声像；副脾声像",
        "脾大声像",
    )
    for diagnosis in covered:
        assert "S020" not in rule_ids(make_report(findings=findings, diagnosis=diagnosis))


def test_s020_exempts_limited_spleen_and_anatomical_neighbors():
    limited_cases = (
        "脾脏显示不清",
        "肠气干扰，脾脏观察受限",
    )
    for findings in limited_cases:
        assert "S020" not in rule_ids(make_report(findings=findings, diagnosis="肝未见异常声像"))

    non_parenchymal_cases = (
        "脾静脉走行正常",
        "结肠脾曲显示不清",
    )
    for findings in non_parenchymal_cases:
        assert "S020" not in rule_ids(make_report(findings=findings, diagnosis="肝未见异常声像"))


def test_s021_flags_grade_one_prostate_hyperplasia_against_normal_template():
    conflict = make_report(
        gender="男",
        findings=(
            "前列腺大小3.6×4.7×3.9cm，内部回声均匀，"
            "内外腺比例正常，其内未见异常回声"
        ),
        diagnosis="前列腺I°增生声像",
    )
    assert "S021" in rule_ids(conflict)

    exclusions = (
        make_report(
            gender="男",
            findings=(
                "前列腺体积增大，内部回声欠均匀，"
                "内外腺比例失常"
            ),
            diagnosis="前列腺Ⅰ度增生声像",
        ),
        make_report(
            gender="男",
            findings="前列腺内部回声均匀，内外腺比例正常",
            diagnosis="前列腺I°增生声像",
        ),
        make_report(
            gender="男",
            findings="前列腺内部回声均匀，内外腺比例正常，其内未见异常回声",
            diagnosis="疑似前列腺I°增生",
        ),
    )
    for report in exclusions:
        assert "S021" not in rule_ids(report)
