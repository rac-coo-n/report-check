from pathlib import Path

import pytest
import yaml

from report_qc.config import load_config
from report_qc.models import Level, Report, Status
from report_qc.rule_engine import RuleEngine


CONFIG = Path(__file__).parents[1] / "config" / "rules.yaml"


def make_report(**overrides):
    values = dict(
        sheet_name="Sheet1", excel_row=2, report_id="Sheet1!2", patient_name="张某",
        gender="女", findings="肝脏未见异常", diagnosis="肝未见异常声像",
        doctor_name="医生", supervisor_name="指导医生",
    )
    values.update(overrides)
    return Report(**values)


def engine():
    return RuleEngine(load_config(CONFIG))


def ids(issues):
    return [issue.rule_id for issue in issues]


def test_missing_supervisor_does_not_stop_other_rules():
    issues = engine().check(make_report(supervisor_name="", findings="待补充"))
    assert "M001" in ids(issues)
    assert "F008" in ids(issues)


def test_composite_size_requires_unit_but_valid_size_does_not():
    bad = engine().check(make_report(findings="肿物大小4×5，边界清"))
    good = engine().check(make_report(findings="肿物大小4×5mm，边界清"))
    good_three_dimensional = engine().check(make_report(findings="前列腺大小3.7×3.0×3.4cm"))
    assert "F002" in ids(bad)
    assert "F002" not in ids(good)
    assert "F002" not in ids(good_three_dimensional)


def test_malformed_composite_is_reported_as_f004_without_f002_duplicate():
    issues = engine().check(make_report(findings="肿物大小4×5×.6cm，边界清"))
    assert "F004" in ids(issues)
    assert "F002" not in ids(issues)


def test_unit_without_number_is_detected_before_chinese_text():
    bad = engine().check(make_report(findings="结节大小cm边界清"))
    good = engine().check(make_report(findings="结节大小0.5cm边界清"))
    abbreviation = engine().check(make_report(findings="压力单位mmHg"))
    assert "F003" in ids(bad)
    assert "F003" not in ids(good)
    assert "F003" not in ids(abbreviation)


def test_f003_accepts_spaces_in_all_supported_measurement_forms():
    valid_findings = (
        "结节大小0.5 cm",
        "内径7 mm",
        "结节大小约 0.5 cm",
        "结节范围2 ～ 3 cm",
        "结节大小4 × 5 cm",
        "结节大小0.83cm×0.76cm×0.57cm",
    )
    for findings in valid_findings:
        assert "F003" not in ids(engine().check(make_report(findings=findings)))


@pytest.mark.parametrize("findings", ["大小0.83m×0.76cm×0.57cm", "大小约1.6xc1.2m", "右侧叶厚2.4m，峡部厚0.3cm"])
def test_f004_flags_malformed_department_size_notation(findings):
    assert "F004" in ids(engine().check(make_report(findings=findings)))


def test_f004_accepts_velocity_and_volume_units_with_m():
    findings = "血流速度0.83m/s，压力差4mmHg，估测容积2.4mL，记录时长2m"
    assert "F004" not in ids(engine().check(make_report(findings=findings)))


def test_f001_flags_duplicate_seen_character():
    findings = "肝内见见两个无回声，边界清晰"
    assert "F001" in ids(engine().check(make_report(findings=findings)))


def test_f004_does_not_suppress_f002_in_a_different_numeric_fragment():
    issues = engine().check(make_report(findings="肿物大小4×5，另一区见.6cm回声"))
    assert "F004" in ids(issues)
    assert "F002" in ids(issues)


def test_malformed_number_is_not_reused_by_threshold_or_s001():
    issues = engine().check(make_report(findings="肝外胆管内径0..80cm，脾脏厚度0..50cm"))
    assert "F004" in ids(issues)
    assert "S001" not in ids(issues)
    assert not any(issue.rule_id.startswith("T") for issue in issues)


def test_damaged_length_does_not_supply_measurement_to_threshold_rules():
    issues = engine().check(make_report(findings="肝外胆管内径0.9m×1.1cm"))
    assert "F004" in ids(issues)
    assert "S001" not in ids(issues)
    assert "T003" not in ids(issues)


def test_numbered_grouped_normal_diagnosis_keeps_each_kidney_side_distinct():
    report = make_report(diagnosis="(1)左肾:左肾结石\n(2)肝、胆、脾、左肾、左输尿管、右输尿管未见明显异常回声")
    issue = next(issue for issue in engine().check(report) if issue.rule_id == "S016")
    assert issue.side == "LEFT"

    report.diagnosis = report.diagnosis.replace("、左肾、左输尿管", "、右肾、左输尿管")
    assert "S016" not in ids(engine().check(report))


@pytest.mark.parametrize(
    ("diagnosis", "rule_id", "expected"),
    [
        ("颈部右侧 VI 区低回声光团：淋巴结", "L002", True),
        ("颈部右侧Ⅵ区低回声光团：淋巴结", "L002", True),
        ("颈部左侧Ⅵ区低回声光团：淋巴结", "L002", False),
        ("颈部右侧 III 区低回声光团：淋巴结", "L002", False),
        ("颈部双侧 VI 区低回声光团：淋巴结", "L002", False),
        ("颈部右侧 VI 区未见低回声光团", "L002", False),
        ("右侧腋窝类似乳腺组织区：考虑副乳", "S022", True),
        ("双侧腋窝类似乳腺组织区：考虑副乳", "S022", False),
        ("右侧腋窝考虑副乳；左侧腋窝考虑副乳", "S022", False),
    ],
)
def test_department_laterality_checks_are_bound_to_the_same_structure(diagnosis, rule_id, expected):
    findings = (
        "颈部左侧VI区见大小约0.7×0.5cm的低回声光团。"
        "双侧腋窝各见一类似乳腺组织区"
    )
    result_ids = ids(engine().check(make_report(findings=findings, diagnosis=diagnosis)))
    assert (rule_id in result_ids) == expected


@pytest.mark.parametrize(
    ("findings", "diagnosis", "mismatch"),
    [
        ("甲状腺左侧叶中极见囊实性混合回声结节", "甲状腺双侧叶囊实性结节", True),
        ("甲状腺左侧叶中极、右侧叶中极见囊实性混合回声结节", "甲状腺双侧叶囊实性结节", False),
        ("甲状腺右侧叶见囊实性混合回声结节，内以无回声为主。甲状腺左侧叶见无回声区",
         "甲状腺右侧叶囊实性结节；甲状腺左侧叶囊性结节", False),
        ("左侧腺体可见一低回声，边界清晰", "右侧乳腺实性结节（BI-RADS 3类）", True),
        ("右侧附件区探及一无回声区", "左侧附件区无回声区，考虑卵泡可能", True),
    ],
)
def test_department_laterality_checks_match_the_same_lesion_type(findings, diagnosis, mismatch):
    report = make_report(findings=findings, diagnosis=diagnosis, department_summary=True)
    assert ("L002" in ids(engine().check(report))) == mismatch


def test_department_bilateral_scope_mismatch_shows_both_findings():
    report = make_report(
        findings="甲状腺左侧叶见无回声区。甲状腺右侧叶见无回声区",
        diagnosis="甲状腺左侧叶囊性结节",
        department_summary=True,
    )
    issue = next(issue for issue in engine().check(report) if issue.rule_id == "L002")
    assert "甲状腺左侧叶见无回声区" in issue.finding_evidence
    assert "甲状腺右侧叶见无回声区" in issue.finding_evidence


@pytest.mark.parametrize(
    ("findings", "diagnosis", "present"),
    [
        ("宫壁光点分布不均，右后壁见一低回声光团", "宫颈囊肿", True),
        ("子宫右后壁见一低回声光团", "子宫肌瘤可能，建议复查", False),
        ("肝内见数个无回声区", "轻度脂肪肝", True),
        ("肝内未见无回声区", "轻度脂肪肝", False),
        ("室间隔稍增厚，左房增大", "左房增大", True),
    ],
)
def test_department_checks_an_explicit_abnormal_finding_omitted_from_summary(findings, diagnosis, present):
    report = make_report(findings=findings, diagnosis=diagnosis, department_summary=True)
    result_ids = ids(engine().check(report))
    assert ("S022" in result_ids) == present
    assert "S020" not in result_ids


def test_department_grouped_normal_conclusion_is_checked_in_its_scope():
    report = make_report(
        findings="胆囊不大，囊内见一个回声光斑附着",
        diagnosis="肝胆脾声像图未见明显异常回声",
        department_summary=True,
    )
    issue = next(issue for issue in engine().check(report) if issue.rule_id == "L003")
    assert issue.organ == "胆囊"
    report.diagnosis = "肝胆脾未见异常回声团"
    assert "L003" not in ids(engine().check(report))


@pytest.mark.parametrize("size", ["×cm", "x0.29cm"])
def test_department_flags_incomplete_composite_without_duplicate_unit_warning(size):
    report = make_report(findings=f"结节大小约{size}", department_summary=True)
    assert [rule for rule in ids(engine().check(report)) if rule in {"F003", "F004"}] == ["F004"]


def test_department_format_exemptions_are_limited_to_sample_conventions():
    report = make_report(
        findings="颈总动脉内膜厚约cm，结节大小约大小约0.8cm。峡部厚cm",
        diagnosis="双侧腋窝类似乳腺组织区：考虑副乳",
        department_summary=True,
    )
    issues = engine().check(report)
    assert [(issue.rule_id, issue.message) for issue in issues if issue.rule_id == "F001"] == [
        ("F001", "发现连续重复词语：大小约大小约"),
    ]
    assert "S012" not in ids(issues)
    assert [issue.finding_evidence for issue in issues if issue.rule_id == "F003"] == ["峡部厚cm"]

    report.department_summary = False
    issues = engine().check(report)
    assert "F001" in ids(issues)
    assert "S012" in ids(issues)
    assert ids(issues).count("F003") == 2


def test_bile_duct_boundary_and_unit_conversion():
    at_boundary = engine().check(make_report(findings="肝外胆管内径8mm"))
    above = engine().check(make_report(findings="肝外胆管内径8.1mm"))
    assert "S001" not in ids(at_boundary)
    assert "S001" in ids(above)
    assert "T003" not in ids(above)


def test_bile_duct_high_value_is_suppressed_when_diagnosis_covers_it():
    for diagnosis in ("肝外胆管增宽声像", "肝外胆管代偿性扩张声像", "胆总管稍增宽"):
        issues = engine().check(make_report(findings="肝外胆管内径0.9cm", diagnosis=diagnosis))
        assert "S001" not in ids(issues)
        assert "T003" not in ids(issues)

    unrelated = engine().check(make_report(findings="肝外胆管内径0.9cm", diagnosis="右肾盂扩张"))
    assert "S001" in ids(unrelated)


def test_threshold_normal_boundary():
    issues = engine().check(make_report(findings="脾脏厚度4.5cm，脾脏长径6.0cm"))
    assert not any(issue.rule_id.startswith("T") for issue in issues)


def test_threshold_ignores_two_and_three_dimensional_sizes():
    two_dimensional = engine().check(make_report(findings="脾脏厚度4.6×2.0cm"))
    three_dimensional = engine().check(make_report(findings="脾脏厚度4.6×2.0×1.0cm"))
    assert "T001" not in ids(two_dimensional)
    assert "T001" not in ids(three_dimensional)


def test_threshold_accepts_range_and_uses_item_level(tmp_path):
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    threshold = next(item for item in data["thresholds"] if item["field"] == "脾脏厚度")
    threshold["level"] = "WARNING"
    config_file = tmp_path / "rules.yaml"
    config_file.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    issues = RuleEngine(load_config(config_file)).check(make_report(findings="脾脏厚度4.6～4.8cm"))
    threshold_issue = next(issue for issue in issues if issue.rule_id == "T001")
    assert threshold_issue.level is Level.WARNING


def test_threshold_respects_accepted_units(tmp_path):
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    threshold = next(item for item in data["thresholds"] if item["field"] == "脾脏厚度")
    threshold["accepted_units"] = ["mm"]
    config_file = tmp_path / "rules.yaml"
    config_file.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    issues = RuleEngine(load_config(config_file)).check(make_report(findings="脾脏厚度4.6cm"))
    assert "T001" not in ids(issues)


def test_threshold_and_s001_do_not_borrow_a_later_organs_measurement():
    issues = engine().check(make_report(findings="肝外胆管内径显示不清，门静脉内径1.5cm"))
    assert "S001" not in ids(issues)
    assert "T001" not in ids(issues)
    assert "T003" in ids(issues)

    local_description = engine().check(make_report(findings="门静脉内径于肝门处约1.5cm"))
    assert "T003" in ids(local_description)


def test_gender_organ_conflict_and_unknown_skip():
    conflict = engine().check(make_report(gender="男", findings="子宫形态正常"))
    unknown = engine().check(make_report(gender="", findings="子宫形态正常"))
    assert "L001" in ids(conflict)
    assert "L001" not in ids(unknown)
    assert "M004" in ids(unknown)


def test_disabled_rule_produces_no_result(tmp_path):
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    data["rules"]["F008"]["enabled"] = False
    config_file = tmp_path / "rules.yaml"
    config_file.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    issues = RuleEngine(load_config(config_file)).check(make_report(findings="待补充"))
    assert "F008" not in ids(issues)


def test_multiple_issues_are_preserved():
    issues = engine().check(make_report(supervisor_name="", gender="", findings="待补充"))
    assert {"M001", "M004", "F008"} <= set(ids(issues))


def test_diagnosis_does_not_require_the_word_shengxiang_by_default():
    issues = engine().check(make_report(diagnosis="脂肪肝"))
    assert "F006" not in ids(issues)


def test_f006_can_still_be_enabled_as_an_optional_style_rule(tmp_path):
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    data["rules"]["F006"]["enabled"] = True
    config_file = tmp_path / "rules.yaml"
    config_file.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    issues = RuleEngine(load_config(config_file)).check(make_report(diagnosis="脂肪肝"))
    assert "F006" in ids(issues)


def test_uterus_size_description_is_not_checked():
    for findings in ("子宫形态正常", "子宫前位", "子宫内膜线居中"):
        assert "F007" not in ids(engine().check(make_report(findings=findings)))


def test_s005_binds_implicit_subject_with_extended_normal_phrase():
    issues = engine().check(make_report(findings="肝显示不清，未见明显异常"))
    conflict = next(issue for issue in issues if issue.rule_id == "S005")
    assert conflict.organ == "肝"


def test_s005_does_not_mix_different_organ_subjects():
    issues = engine().check(make_report(findings="肝显示不清，胆囊未见明显异常"))
    assert "S005" not in ids(issues)


def test_s005_allows_partial_visibility_and_attribute_normality():
    findings = (
        "肠气干扰，部分肝切面显示不清，可显示肝切面形态大小正常，"
        "肝实质回声稍细密增强，管道结构显示欠清晰，肝内胆管无扩张，"
        "肝内未见明显占位回声"
    )
    assert "S005" not in ids(engine().check(make_report(findings=findings)))
    assert "S005" not in ids(engine().check(make_report(findings="肝显示不清，肝形态大小正常")))
    assert "S005" not in ids(engine().check(make_report(findings="部分肝切面显示不清，肝未见异常")))
    assert "S005" in ids(engine().check(make_report(findings="肝显示不清，肝未见异常")))


def test_f005_reports_configured_abnormal_text_in_addition_to_missing_unit():
    without_unit = engine().check(make_report(findings="左乳内可见低回声：0.5x0.6出门"))
    assert "F002" in ids(without_unit)
    anomaly = next(issue for issue in without_unit if issue.rule_id == "F005")
    assert anomaly.level is Level.REVIEW
    assert "出门" in anomaly.message

    with_unit = engine().check(make_report(findings="左乳内可见低回声：0.5x0.6cm出门"))
    assert "F002" not in ids(with_unit)
    assert "F005" in ids(with_unit)


def test_f005_does_not_flag_normal_measurement_suffixes():
    issues = engine().check(make_report(
        findings="左乳结节0.5×0.6cm，边界清，距皮约0.3cm，大小约0.5cm",
    ))
    assert "F005" not in ids(issues)


def test_f005_detects_repeated_punctuation_before_clause_splitting():
    for findings in ("肝脏形态正常，，回声均匀", "肝脏形态正常。。回声均匀", "肝脏正常；；脾脏正常"):
        assert "F005" in ids(engine().check(make_report(findings=findings)))

    for findings in ("肝脏形态正常，回声均匀。", "考虑……随访", "考虑...随访", "结节约0.5cm", "数值0..5cm"):
        assert "F005" not in ids(engine().check(make_report(findings=findings)))


def test_s007_requires_spleen_enlargement_in_diagnosis_above_12cm():
    missing = engine().check(make_report(
        findings="脾脏厚度：3.3cm，长径：14.1cm，形态正常，回声细小均匀",
        diagnosis="肝未见异常声像",
    ))
    assert "S007" in ids(missing)

    for diagnosis in ("脾大", "脾脏增大", "脾肿大"):
        covered = engine().check(make_report(
            findings="脾脏厚度3.3cm，长径14.1cm",
            diagnosis=diagnosis,
        ))
        assert "S007" not in ids(covered)

    assert "S007" not in ids(engine().check(make_report(findings="脾脏长径12.0cm")))
    assert "S007" in ids(engine().check(make_report(findings="脾脏长径121mm")))
    assert "S007" in ids(engine().check(make_report(findings="脾脏长径14.1cm", diagnosis="肝大")))
    assert "S007" not in ids(engine().check(make_report(findings="脾脏长径14.1×5.0cm")))
    assert "S007" not in ids(engine().check(make_report(findings="脾脏长径0..141cm")))


def test_s007_does_not_borrow_another_organs_long_axis():
    issues = engine().check(make_report(findings="脾脏厚度3.3cm，左肾长径14.1cm"))
    assert "S007" not in ids(issues)
    missing_value = engine().check(make_report(findings="脾脏长径显示不清，厚度14.1cm"))
    assert "S007" not in ids(missing_value)


def test_s008_requires_imaging_support_for_fatty_liver_diagnosis():
    unsupported = engine().check(make_report(
        findings=(
            "肝切面形态大小正常，肝实质回声均匀，管道结构显示清晰，"
            "肝内胆管无扩张，肝内未见明显异常回声"
        ),
        diagnosis="脂肪肝声像",
    ))
    assert "S008" in ids(unsupported)

    supported_findings = (
        "肝实质回声稍细密增强",
        "肝实质回声增强，远场回声衰减",
        "肝实质回声增高",
        "肝肾回声对比明显增强",
        "肝切面呈明亮肝表现",
        "肝内血管纹理显示欠清",
        "肝实质回声均匀，但远场回声衰减",
    )
    for findings in supported_findings:
        assert "S008" not in ids(engine().check(make_report(
            findings=findings,
            diagnosis="轻度脂肪肝声像",
        )))

    uncertain_diagnoses = (
        "疑似脂肪肝", "脂肪肝倾向", "脂肪肝待排", "脂肪肝？",
        "排除脂肪肝", "除外脂肪肝", "脂肪肝病史", "未见脂肪肝",
    )
    for diagnosis in uncertain_diagnoses:
        assert "S008" not in ids(engine().check(make_report(
            findings="肝实质回声均匀，肝内未见明显异常回声",
            diagnosis=diagnosis,
        )))

    limited = engine().check(make_report(
        findings="检查受限，部分肝切面显示不清，可显示肝实质回声均匀",
        diagnosis="脂肪肝声像",
    ))
    attribute_only = engine().check(make_report(
        findings="肝脏大小、形态正常，肝内未见明显占位回声",
        diagnosis="脂肪肝声像",
    ))
    assert "S008" not in ids(limited)
    assert "S008" not in ids(attribute_only)


def test_s009_flags_bilateral_normal_template_after_unilateral_ovary_finding():
    issues = engine().check(make_report(findings=(
        "左侧卵巢探及无回声，大小约3.6×1.9cm，包膜完整。"
        "双侧卵巢大小、形态正常，右侧卵巢内部结构未见异常。"
    )))
    issue = next(issue for issue in issues if issue.rule_id == "S009")
    assert "右侧卵巢" in issue.message

    correct = engine().check(make_report(findings=(
        "左侧卵巢探及无回声，大小约3.6×1.9cm，包膜完整。"
        "右侧卵巢大小、形态正常，内部结构未见异常。"
    )))
    negated = engine().check(make_report(
        findings="左侧卵巢未见囊肿。双侧卵巢大小、形态正常。",
    ))
    assert "S009" not in ids(correct)
    assert "S009" not in ids(negated)


def test_s009_requires_the_complete_wrong_ovary_template_and_excludes_physiology():
    mirror = engine().check(make_report(findings=(
        "右侧卵巢探及低回声结节。"
        "双侧卵巢形态、大小正常，左侧卵巢内部结构未见明显异常。"
    )))
    assert "S009" in ids(mirror)

    cases = (
        "左侧卵巢探及无回声。双侧卵巢大小、形态正常。",
        "左侧卵巢探及优势卵泡。双侧卵巢大小、形态正常，右侧卵巢内部结构未见异常。",
        "左侧卵巢探及黄体囊肿。双侧卵巢大小、形态正常，右侧卵巢内部结构未见异常。",
        "左侧卵巢探及无回声，右侧卵巢探及低回声。双侧卵巢大小、形态正常，右侧卵巢内部结构未见异常。",
        "双侧卵巢大小、形态正常，右侧卵巢内部结构未见异常。左侧卵巢探及无回声。",
    )
    for findings in cases:
        assert "S009" not in ids(engine().check(make_report(findings=findings)))


def test_f009_detects_clock_order_and_missing_bladder_wall_word():
    wrong = engine().check(make_report(
        findings="右侧乳腺点钟10方向见低回声。膀胱毛糙、增厚。",
    ))
    corrections = [issue.message for issue in wrong if issue.rule_id == "F009"]
    assert len(corrections) == 2
    assert any("10点钟方向" in message for message in corrections)
    assert any("膀胱壁毛糙、增厚" in message for message in corrections)

    correct = engine().check(make_report(
        findings="右侧乳腺10点钟方向见低回声。膀胱壁毛糙、增厚。",
    ))
    assert "F009" not in ids(correct)


def test_f009_does_not_enforce_prostate_calcification_wording():
    diagnoses = (
        "前列腺钙化声像",
        "前列腺增生、钙化声像",
        "前列腺钙化灶声像",
        "前列腺钙化斑声像",
        "甲状腺钙化声像",
        "前列腺未见异常，甲状腺钙化声像",
        "前列腺未见异常，精囊钙化声像",
    )
    for diagnosis in diagnoses:
        assert "F009" not in ids(engine().check(make_report(gender="男", diagnosis=diagnosis)))


def test_f009_binds_side_lobe_error_to_kidney_subject_in_both_sections():
    findings_issue = engine().check(make_report(
        findings="双肾探及无回声，右侧叶大小约3.1×2.9cm，左侧叶内回声均匀",
    ))
    kidney_issues = [issue for issue in findings_issue if issue.rule_id == "F009"]
    assert len(kidney_issues) == 2
    assert {issue.side for issue in kidney_issues} == {"LEFT", "RIGHT"}

    diagnosis_issue = engine().check(make_report(diagnosis="右肾右侧叶占位声像"))
    assert "F009" in ids(diagnosis_issue)

    correct_cases = (
        "甲状腺右侧叶见结节",
        "肝右侧叶未见异常",
        "右肾上腺右侧叶形态正常",
        "右肾右侧叶间动脉血流信号正常",
        "双肾呈胎儿分叶状",
        "右肾上极探及无回声",
        "双肾形态正常，左侧大小约3.1×2.9cm",
        "双肾形态正常。甲状腺右侧叶见结节",
        "双肾形态正常，甲状腺右侧叶见结节",
    )
    for findings in correct_cases:
        assert "F009" not in ids(engine().check(make_report(findings=findings)))


def test_s010_flags_prostate_uniformity_with_asserted_strong_echo():
    cases = (
        "前列腺大小3.8×3.2×3.6cm，包膜完整光滑，内部回声均匀，其内探及强回声斑",
        "前列腺内部回声均匀，其内探及斑状强回声",
        "前列腺其内探及强回声斑，内部回声均匀",
    )
    for findings in cases:
        assert "S010" in ids(engine().check(make_report(gender="男", findings=findings)))

    without_diagnosis = engine().check(make_report(
        gender="男",
        findings="前列腺内部回声均匀，其内探及强回声斑",
        diagnosis="",
    ))
    assert "S010" in ids(without_diagnosis)


def test_s010_excludes_negation_uncertainty_other_subject_and_local_exception():
    cases = (
        "前列腺内部回声均匀，其内未探及强回声斑",
        "前列腺内部回声均匀，其内疑似探及强回声斑",
        "前列腺内部回声均匀，膀胱其内探及强回声斑",
        "前列腺其内探及强回声斑，除该强回声斑外内部回声均匀",
        "前列腺内见结节内部回声均匀，其内探及强回声斑",
        "前列腺内部回声欠均匀，其内探及强回声斑",
    )
    for findings in cases:
        assert "S010" not in ids(engine().check(make_report(gender="男", findings=findings)))


def test_s011_flags_only_whole_prostate_no_abnormal_echo_conflict():
    for findings in (
        "前列腺内部回声欠均匀，其内未见异常回声",
        "前列腺其内未见明显异常回声，内部回声不均匀",
    ):
        assert "S011" in ids(engine().check(make_report(gender="男", findings=findings)))

    exclusions = (
        "前列腺内部回声欠均匀，其内未见异常回声区",
        "前列腺内部回声欠均匀，其内未见异常回声灶",
        "前列腺内部回声欠均匀，其内未见异常回声占位",
        "前列腺内部回声均匀，其内未见异常回声",
        "前列腺疑似内部回声欠均匀，其内未见异常回声",
        "前列腺内部回声欠均匀，膀胱其内未见异常回声",
    )
    for findings in exclusions:
        assert "S011" not in ids(engine().check(make_report(gender="男", findings=findings)))

    without_diagnosis = engine().check(make_report(
        gender="男",
        findings="前列腺内部回声欠均匀，其内未见异常回声",
        diagnosis="",
    ))
    assert "S011" in ids(without_diagnosis)


def test_s006_flags_cervix_lesion_against_whole_uterus_normal_diagnosis():
    findings = (
        "子宫大小、形态正常，肌壁回声均匀，内膜线居中，厚度0.9cm。"
        "宫颈探及无回声，大小约1.4×1.3cm，包膜完整。"
    )
    for diagnosis in (
        "子宫未见异常声像",
        "子宫、右侧卵巢未见明显异常声像",
        "宫颈囊肿声像；子宫正常声像",
    ):
        assert "S006" in ids(engine().check(make_report(findings=findings, diagnosis=diagnosis)))


def test_s006_does_not_borrow_other_pelvic_subject_or_attribute_normality():
    cross_subject = engine().check(make_report(
        findings="宫颈大小正常，左侧卵巢可见无回声",
        diagnosis="子宫未见异常声像",
    ))
    assert "S006" not in ids(cross_subject)

    findings = "宫颈探及无回声，大小约1.4×1.3cm"
    scoped_normal = (
        "子宫体未见异常声像",
        "子宫内膜未见异常声像",
        "子宫肌层未见异常声像",
        "子宫内未见异常声像",
        "子宫血流未见异常声像",
        "子宫大小、形态正常",
        "子宫正常位置",
        "子宫正常的大小",
        "子宫未见异常血流信号",
        "子宫未见异常的血流信号",
        "余子宫未见异常声像",
        "子宫其余部分未见异常声像",
        "子宫未见异常声像（宫颈除外）",
        "子宫未见异常声像（宫颈囊肿除外）",
        "除宫颈囊肿外，子宫未见异常声像",
    )
    for diagnosis in scoped_normal:
        assert "S006" not in ids(engine().check(make_report(findings=findings, diagnosis=diagnosis)))

    for diagnosis in (
        "子宫未见异常声像，宫颈肿瘤待除外",
        "子宫未见异常声像（宫颈肿瘤待除外）",
        "子宫未见异常声像（宫颈癌不能除外）",
        "子宫未见异常声像（宫颈病变需除外）",
    ):
        assert "S006" in ids(engine().check(make_report(findings=findings, diagnosis=diagnosis)))


def test_s012_requires_birads_for_every_breast_diagnosis_clause():
    for diagnosis in (
        "双侧乳腺导管扩张声像",
        "左乳结节声像",
        "右乳未见异常声像",
        "双乳检查受限",
    ):
        assert "S012" in ids(engine().check(make_report(diagnosis=diagnosis)))

    mixed = engine().check(make_report(
        diagnosis="双侧乳腺导管扩张声像（BI-RADS II类）；左乳结节声像",
    ))
    assert ids(mixed).count("S012") == 1

    same_clause = engine().check(make_report(
        diagnosis="双乳结节声像，左乳导管扩张声像（BI-RADS II类）",
    ))
    uncommon_disease = engine().check(make_report(
        diagnosis="左乳纤维腺瘤，右乳囊肿声像（BI-RADS II类）",
    ))
    joint_subject = engine().check(make_report(
        diagnosis="左乳、右乳未见异常声像（BI-RADS I类）",
    ))
    long_joint_subject = engine().check(make_report(
        diagnosis="左侧乳腺、右侧乳腺未见异常声像（BI-RADS I类）",
    ))
    compact_joint_subject = engine().check(make_report(
        diagnosis="左乳腺、右乳腺未见异常声像（BI-RADS I类）",
    ))
    long_independent = engine().check(make_report(
        diagnosis="左侧乳腺结节，右侧乳腺囊肿声像（BI-RADS II类）",
    ))
    assert ids(same_clause).count("S012") == 1
    assert ids(uncommon_disease).count("S012") == 1
    assert "S012" not in ids(joint_subject)
    assert "S012" not in ids(long_joint_subject)
    assert "S012" not in ids(compact_joint_subject)
    assert ids(long_independent).count("S012") == 1

    without_findings = engine().check(make_report(
        findings="",
        diagnosis="双乳导管扩张声像",
    ))
    assert "S012" in ids(without_findings)


def test_s012_accepts_common_birads_formats_but_not_a_bare_or_invalid_label():
    valid = (
        "左乳结节声像（BI-RADS II类）",
        "左乳结节声像（BI-RADS 2级）",
        "左乳结节声像（BIRADS：4A类）",
        "左乳结节声像（BI–RADS IVb类）",
        "左乳结节声像（ＢＩ－ＲＡＤＳ ４Ｃ类）",
        "左乳结节声像（BI-RADS Ⅳa类）",
    )
    for diagnosis in valid:
        assert "S012" not in ids(engine().check(make_report(diagnosis=diagnosis)))

    for diagnosis in (
        "左乳结节声像（BI-RADS）",
        "左乳结节声像（BI-RADS VII类）",
        "左乳结节声像（BI-RADS 2A类）",
        "左乳结节声像（BI-RADS 2.5类）",
        "左乳结节声像（BI-RADS 2结节）",
    ):
        assert "S012" in ids(engine().check(make_report(diagnosis=diagnosis)))


def test_s012_exempts_only_pure_advice_not_advice_plus_diagnosis():
    for diagnosis in (
        "建议复查双乳",
        "随访乳腺",
        "乳腺建议复查",
        "双乳定期随访",
        "乳房必要时复查",
        "双乳每年复查",
        "乳腺择期复查",
        "建议乳腺彩超复查",
        "双乳三个月后复查",
    ):
        assert "S012" not in ids(engine().check(make_report(diagnosis=diagnosis)))

    for diagnosis in ("建议随访，双乳导管扩张声像", "双乳结节，建议复查"):
        assert "S012" in ids(engine().check(make_report(diagnosis=diagnosis)))

    for diagnosis in ("左乳纤维腺瘤，建议复查", "左乳乳头状瘤，建议随访", "乳腺脓肿，建议复查"):
        assert "S012" in ids(engine().check(make_report(diagnosis=diagnosis)))
