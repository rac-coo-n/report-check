from pathlib import Path

import pytest

from report_qc.config import load_config
from report_qc.models import Level, Report
from report_qc.rule_engine import RuleEngine


CONFIG = Path(__file__).parents[1] / "config" / "rules.yaml"


def make_report(**overrides):
    values = dict(
        sheet_name="Sheet1",
        excel_row=2,
        report_id="Sheet1!2",
        patient_name="测试",
        gender="女",
        findings="肝脏形态大小正常，实质回声均匀",
        diagnosis="肝未见异常声像",
        doctor_name="医生",
        supervisor_name="指导医生",
    )
    values.update(overrides)
    return Report(**values)


def issues(report):
    return RuleEngine(load_config(CONFIG)).check(report)


def rule_ids(report):
    return [issue.rule_id for issue in issues(report)]


@pytest.mark.parametrize(
    ("text", "suggestion"),
    [
        ("甲状腺左侧叶及峡部已切除术", "切除术后"),
        ("乳腺导管可未扩张", "未见扩张"),
    ],
)
def test_f010_detects_incompatible_medical_template_grammar(text, suggestion):
    issue = next(
        issue
        for issue in issues(make_report(findings=text))
        if issue.rule_id == "F010"
    )
    assert suggestion in issue.message


@pytest.mark.parametrize(
    "text",
    [
        "甲状腺左侧叶及峡部已切除",
        "甲状腺左侧叶及峡部切除术后",
        "既往已行甲状腺左侧叶及峡部切除术",
        "乳腺导管未见扩张",
        "乳腺导管可见扩张",
    ],
)
def test_f010_accepts_valid_medical_template_grammar(text):
    assert "F010" not in rule_ids(make_report(findings=text))


def test_f005_detects_contextually_impossible_word_in_male_organ_clause():
    wrong = make_report(
        gender="男",
        findings=(
            "前列腺大小3.9×3.4×3.1cm，内部回声欠均匀，"
            "内外腺比例正常，其内月经强回声光斑"
        ),
        diagnosis="前列腺钙化灶声像",
    )
    issue = next(issue for issue in issues(wrong) if issue.rule_id == "F005")
    assert "月经" in issue.message

    correct = make_report(
        gender="女",
        findings="月经后第5天，子宫大小形态正常，内膜线居中",
        diagnosis="子宫未见异常声像",
    )
    assert "F005" not in rule_ids(correct)


def test_s023_requires_explicit_multiple_attribute_to_reach_diagnosis():
    findings = (
        "双侧乳腺探及多个囊性回声，左侧较大约0.5×0.4cm，"
        "右侧较大约0.4×0.4cm，边界清，形态规则"
    )
    missing = make_report(
        findings=findings,
        diagnosis="双侧乳腺囊性回声结节声像（BI-RADS II类）",
    )
    assert "S023" in rule_ids(missing)

    covered = make_report(
        findings=findings,
        diagnosis="双侧乳腺多发囊性回声结节声像（BI-RADS II类）",
    )
    assert "S023" not in rule_ids(covered)


@pytest.mark.parametrize(
    "diagnosis",
    [
        "左肾结石声像；前列腺钙化灶声像；胆囊、胰、脾、双肾、膀胱未见异常声像",
        "肝内稍高回声声像（考虑肝血管瘤，建议定期复查）；肝、胆囊、胰、脾、双肾、膀胱、前列腺未见异常声像",
    ],
)
def test_s016_detects_generic_positive_and_whole_organ_normal_conflict(diagnosis):
    assert "S016" in rule_ids(make_report(gender="男", diagnosis=diagnosis))


@pytest.mark.parametrize(
    "diagnosis",
    [
        "左肾结石声像；右肾未见异常声像",
        "双侧乳腺导管扩张声像（BI-RADS II类）；双侧乳腺未见明显占位声像（BI-RADS II类）",
        "考虑肝血管瘤；肝未见异常声像",
        "肝外胆管代偿性扩张声像；肝未见异常声像",
    ],
)
def test_s016_respects_side_lesion_scope_and_uncertainty(diagnosis):
    assert "S016" not in rule_ids(make_report(diagnosis=diagnosis))


def test_s022_detects_positive_finding_missing_from_diagnosis_by_fact_family():
    missing = make_report(
        findings="双侧乳腺导管可见扩张",
        diagnosis=(
            "双侧乳腺未见明显占位声像（BI-RADS I类）；"
            "双侧腋窝未见明显异常淋巴结声像"
        ),
    )
    assert "S022" in rule_ids(missing)

    covered = make_report(
        findings="双侧乳腺导管可见扩张",
        diagnosis="双侧乳腺导管扩张声像（BI-RADS II类）",
    )
    assert "S022" not in rule_ids(covered)

    negative = make_report(
        findings="双侧乳腺导管未见扩张",
        diagnosis="双侧乳腺未见异常声像（BI-RADS I类）",
    )
    assert "S022" not in rule_ids(negative)


@pytest.mark.parametrize(
    ("gender", "findings", "diagnosis", "organ"),
    [
        ("男", "前列腺大小形态正常，内部回声均匀", "膀胱未见异常声像", "前列腺"),
        ("女", "子宫大小形态正常，肌壁回声均匀", "双侧卵巢未见异常声像", "子宫"),
        ("女", "双侧卵巢大小形态正常，内部结构未见异常", "子宫未见异常声像", "卵巢"),
        ("女", "双侧乳腺腺体回声均匀", "甲状腺未见异常声像", "乳腺"),
        ("女", "甲状腺双侧叶大小正常，回声均匀", "乳腺未见异常声像（BI-RADS I类）", "甲状腺"),
    ],
)
def test_s020_requires_a_conclusion_for_each_examined_required_organ(
    gender, findings, diagnosis, organ
):
    issue = next(
        issue
        for issue in issues(make_report(
            gender=gender,
            findings=findings,
            diagnosis=diagnosis,
        ))
        if issue.rule_id == "S020" and issue.organ == organ
    )
    assert "缺少" in issue.message


def test_s020_handles_grouped_normal_conclusions_and_gender_specific_organs():
    complete_female = make_report(
        gender="女",
        findings=(
            "肝、胆囊、胰、脾、双肾形态大小正常，实质回声均匀。"
            "膀胱充盈良好。子宫及双侧卵巢大小形态正常。"
            "甲状腺及双侧乳腺回声均匀"
        ),
        diagnosis=(
            "肝、胆囊、胰、脾、双肾、膀胱、子宫、双侧卵巢、"
            "甲状腺、双侧乳腺未见异常声像（BI-RADS I类）"
        ),
    )
    assert "S020" not in rule_ids(complete_female)

    female_with_incidental_prostate_word = make_report(
        gender="女",
        findings="子宫大小形态正常",
        diagnosis="子宫未见异常声像",
    )
    s020_organs = {
        issue.organ
        for issue in issues(female_with_incidental_prostate_word)
        if issue.rule_id == "S020"
    }
    assert "前列腺" not in s020_organs


def test_s020_does_not_treat_anatomical_neighbors_as_primary_organ_exams():
    report = make_report(
        findings="脾静脉走行正常；结肠脾曲显示不清",
        diagnosis="肝未见异常声像",
    )
    assert not [
        issue for issue in issues(report)
        if issue.rule_id == "S020" and issue.organ == "脾"
    ]


def test_s020_understands_obstetric_context_and_uterine_conclusion_aliases():
    obstetric = make_report(
        findings=(
            "宫内探及妊娠囊。胎儿腹部内脏肝、双肾、膀胱可见，"
            "胎盘附着于子宫后壁"
        ),
        diagnosis="宫内妊娠，单活胎",
    )
    assert "S020" not in rule_ids(obstetric)

    cervix_conclusion = make_report(
        findings="子宫大小形态正常，宫颈探及多个无回声",
        diagnosis="宫颈多发纳氏囊肿声像",
    )
    assert "S020" not in rule_ids(cervix_conclusion)

    uterine_cavity_conclusion = make_report(
        findings="子宫大小形态正常，肌壁回声均匀",
        diagnosis="宫腔积液声像",
    )
    assert "S020" not in rule_ids(uterine_cavity_conclusion)

    endometrium_conclusion = make_report(
        findings="子宫大小形态正常，肌壁回声均匀",
        diagnosis="内膜增厚声像",
    )
    assert "S020" not in rule_ids(endometrium_conclusion)


@pytest.mark.parametrize(
    ("gender", "findings", "diagnosis", "missing"),
    [
        ("女", "肝实质回声增强。脾大小正常", "（1）肝:轻度脂肪肝", {"脾"}),
        ("女", "肝实质回声增强。脾大小正常", "轻度脂肪肝；脾脏增大", set()),
        ("女", "肝大小正常。胆囊壁毛糙", "胆囊内隆起性病变：息肉？", {"肝"}),
        ("女", "肝大小正常。双肾形态大小正常", "右肾体积稍小", {"肝"}),
        ("女", "子宫大小形态正常。双侧卵巢结构清晰", "绝经期子宫", {"卵巢"}),
        ("女", "子宫形态正常，宫内节育器可见", "节育器位置正常", set()),
        ("女", "子宫大小形态正常，内膜回声均匀", "宫颈管积液，建议动态观察", set()),
        ("女", "子宫大小形态正常，内膜回声均匀", "子宫内膜稍增厚", set()),
        ("男", "前列腺大小正常，膀胱充盈良好", "前列腺稍大", {"膀胱"}),
        ("女", "甲状腺大小正常，实质回声不均", "甲状腺实质弥漫性病变（请结合实验室检查）", set()),
        ("女", "肝实质回声增强", "(1)建议复查肝脏以排除脂肪肝", {"肝"}),
        ("女", "肝实质回声增强", "肝脏彩超", {"肝"}),
        ("女", "肝实质回声增强", "肝外胆管增宽", {"肝"}),
    ],
)
def test_s020_recognizes_short_conclusions_in_department_report(gender, findings, diagnosis, missing):
    report = make_report(gender=gender, findings=findings, diagnosis=diagnosis)
    assert {issue.organ for issue in issues(report) if issue.rule_id == "S020"} == missing


@pytest.mark.parametrize(
    ("department_summary", "extra_finding", "expected"),
    [
        (True, "", Level.REVIEW),
        (False, "", Level.ERROR),
        (True, "。脾内见低回声结节", Level.ERROR),
    ],
)
def test_s020_only_downgrades_complete_normal_template_in_department_summary(
    department_summary, extra_finding, expected
):
    report = make_report(
        findings=f"(1)肝:肝实质回声增强。\n(2)脾:脾不厚，其内未见异常回声{extra_finding}",
        diagnosis="脂肪肝",
        department_summary=department_summary,
    )
    config = load_config(CONFIG)
    config.rule("S020")["department_require_all_organs"] = True
    issue = next(issue for issue in RuleEngine(config).check(report) if issue.rule_id == "S020" and issue.organ == "脾")
    assert issue.level == expected


def test_s020_checks_both_kidney_blocks_before_downgrading_department_summary():
    report = make_report(
        findings=(
            "(1)肝:肝实质回声增强。\n"
            "(2)左肾:左肾切面形态轮廓清晰，大小正常，实质光点分布均匀，"
            "集合系光点群未见分离，内未见明显异常回声。\n"
            "(3)右肾:右肾内见强回声光团。"
        ),
        diagnosis="轻度脂肪肝",
        department_summary=True,
    )
    config = load_config(CONFIG)
    config.rule("S020")["department_require_all_organs"] = True
    issue = next(issue for issue in RuleEngine(config).check(report) if issue.rule_id == "S020" and issue.organ == "肾")
    assert issue.level == Level.ERROR


def test_s020_requires_organ_coverage_for_legacy_reports_only_by_default():
    report = make_report(findings="肝实质回声增强。脾不厚，其内未见异常回声", diagnosis="脂肪肝")
    assert "S020" in rule_ids(report)
    report.department_summary = True
    assert "S020" not in rule_ids(report)


@pytest.mark.parametrize(
    ("gender", "findings", "diagnosis", "organ"),
    [
        ("女", "肝脏显示不清", "胰未见异常声像", "肝"),
        ("女", "胆囊探查不清", "肝未见异常声像", "胆囊"),
        ("女", "胆囊未探及", "肝未见异常声像", "胆囊"),
        ("女", "脾脏观察受限", "肝未见异常声像", "脾"),
        ("女", "胰腺显示不清", "肝未见异常声像", "胰"),
        ("女", "双肾未显示", "肝未见异常声像", "肾"),
        ("男", "膀胱充盈欠佳，壁显示不清", "肝未见异常声像", "膀胱"),
        ("男", "膀胱尿少", "肝未见异常声像", "膀胱"),
        ("女", "膀胱无尿", "肝未见异常声像", "膀胱"),
        ("男", "前列腺显示不清", "膀胱未见异常声像", "前列腺"),
        ("女", "子宫观察受限", "膀胱未见异常声像", "子宫"),
        ("女", "双侧卵巢显示不清", "子宫未见异常声像", "卵巢"),
        ("女", "孕妇双侧卵巢显示可探及", "宫内妊娠", "卵巢"),
        ("女", "双侧乳腺探查不清", "甲状腺未见异常声像", "乳腺"),
        ("女", "甲状腺显示不清", "乳腺未见异常声像（BI-RADS I类）", "甲状腺"),
        ("女", "胆囊已切除", "肝未见异常声像", "胆囊"),
        ("女", "子宫及双侧附件切除术后", "肝未见异常声像", "卵巢"),
        ("女", "子宫、双侧卵巢已切除", "肝未见异常声像", "子宫"),
        ("女", "盆腔可见膀胱及肠管回声", "肝未见异常声像", "膀胱"),
    ],
)
def test_s020_does_not_require_conclusion_for_only_limited_or_absent_organ(
    gender, findings, diagnosis, organ
):
    assert not [
        issue
        for issue in issues(make_report(
            gender=gender,
            findings=findings,
            diagnosis=diagnosis,
        ))
        if issue.rule_id == "S020" and issue.organ == organ
    ]


def test_s020_still_requires_conclusion_when_partial_limit_has_evaluable_result():
    report = make_report(
        findings=(
            "肠气干扰，部分肝切面显示不清，"
            "可显示肝切面形态大小正常，肝实质回声均匀"
        ),
        diagnosis="胰未见异常声像",
    )
    assert any(
        issue.rule_id == "S020" and issue.organ == "肝"
        for issue in issues(report)
    )


@pytest.mark.parametrize(
    ("findings", "diagnosis", "organ", "side"),
    [
        ("胆囊已切除", "胆囊未见异常声像", "胆囊", ""),
        ("胆囊切除术后", "肝、胆囊、胰未见异常声像", "胆囊", ""),
        ("左肾摘除术后", "双肾未见异常声像", "肾", "LEFT"),
        ("双侧卵巢已切除", "双侧卵巢未见异常声像", "卵巢", "LEFT"),
    ],
)
def test_s024_detects_resected_organ_against_normal_diagnosis(
    findings, diagnosis, organ, side
):
    issue = next(
        issue
        for issue in issues(make_report(findings=findings, diagnosis=diagnosis))
        if issue.rule_id == "S024"
    )
    assert issue.organ == organ
    assert issue.side == side


@pytest.mark.parametrize(
    ("findings", "diagnosis"),
    [
        ("胆囊已切除", "胆囊切除术后声像"),
        ("胆囊已切除", "胆囊区未见异常声像"),
        ("左肾摘除术后", "右肾未见异常声像"),
        ("胆囊部分切除术后", "胆囊未见异常声像"),
    ],
)
def test_s024_respects_postoperative_side_and_partial_resection_boundaries(
    findings, diagnosis
):
    assert "S024" not in rule_ids(make_report(findings=findings, diagnosis=diagnosis))
