import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook, load_workbook

from report_qc.batch_runner import BatchRunner
from report_qc.config import load_config
from report_qc.excel_io import ExcelInputError, export_results, list_sheets, read_reports
from report_qc.models import AIStatus, Report, ReportResult, Status
from report_qc.rule_engine import RuleEngine


CONFIG = Path(__file__).parents[1] / "config" / "rules.yaml"


def test_read_reports_ignores_incorrect_worksheet_dimension(tmp_path):
    source = tmp_path / "source.xlsx"
    broken = tmp_path / "broken_dimension.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Sheet0"
    sheet.append(["姓名", "检查所见", "诊断印象", "指导医生"])
    sheet.append(["张某", "肝未见异常", "肝未见异常", "医生"])
    book.save(source)

    with ZipFile(source, "r") as original, ZipFile(broken, "w", ZIP_DEFLATED) as rewritten:
        for item in original.infolist():
            content = original.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                content = re.sub(
                    br'<dimension ref="[^"]+"\s*/>',
                    b'<dimension ref="A1"/>',
                    content,
                    count=1,
                )
            rewritten.writestr(item, content)

    reports = read_reports(broken, load_config(CONFIG))

    assert len(reports) == 1
    assert reports[0].sheet_name == "Sheet0"
    assert reports[0].excel_row == 2
    assert reports[0].findings == "肝未见异常"
    assert reports[0].diagnosis == "肝未见异常"


def test_excel_round_trip_keeps_patient_id_and_multiple_issues(tmp_path):
    source = tmp_path / "input.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "体检"
    sheet.append(["HIS患者ID", "姓名", "性别", "检查所见", "诊断印象", "指导医生"])
    sheet.append(["00123", "张某", "", "子宫形态正常，待补充", "脂肪肝", ""])
    book.save(source)

    config = load_config(CONFIG)
    reports = read_reports(source, config)
    assert reports[0].patient_id == "00123"
    result = ReportResult(reports[0], RuleEngine(config).check(reports[0]))
    assert len(result.issues) >= 3

    output = tmp_path / "output.xlsx"
    export_results(output, [result])
    exported = load_workbook(output, read_only=True)
    try:
        assert exported.sheetnames == ["问题明细", "报告汇总"]
        assert exported["报告汇总"]["B2"].value == 2
        assert exported["报告汇总"]["C2"].value == "00123"
        assert exported["报告汇总"]["O1"].value == "原始诊断"
        assert exported["报告汇总"].max_column == 15
        assert exported["问题明细"].max_row == len(result.issues) + 1
    finally:
        exported.close()


def test_department_report_with_merged_headers_runs_locally_and_preserves_source_fields(tmp_path):
    source = tmp_path / "department_report.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "检查记录"
    sheet.append(["科室工作日报"])
    sheet.merge_cells("A1:I1")
    sheet.append(["行号", "性别", "项目", "任务ID", "录入员", "检查医师", "审核医师", "科室小结", "描述"])
    for column in range(1, 10):
        sheet.merge_cells(start_row=2, start_column=column, end_row=3, end_column=column)
    sheet.append([])
    sheet.append([
        "00057", "女", "乳腺彩超", "00123", "录入甲", "检查甲", "审核甲",
        "双侧乳腺未见异常（BI-RADS I类）", "双侧乳腺形态正常",
    ])
    sheet.append([
        "00240", "女", "甲状腺彩超", "00123", "录入乙", "检查乙", None,
        "甲状腺未见异常", "甲状腺形态正常",
    ])
    book.save(source)

    config = load_config(CONFIG)
    reports = read_reports(source, config, ["检查记录"])
    assert [report.report_id for report in reports] == ["检查记录!4", "检查记录!5"]
    assert reports[0] == Report(
        sheet_name="检查记录", excel_row=4, report_id="检查记录!4", gender="女",
        findings="双侧乳腺形态正常", diagnosis="双侧乳腺未见异常（BI-RADS I类）",
        writer_name="录入甲", doctor_name="检查甲", supervisor_name="审核甲",
        task_id="00123", exam_item="乳腺彩超", department_summary=True, source_row_number="00057",
    )

    results, errors, stopped = BatchRunner(RuleEngine(config)).run(reports)
    assert not stopped and not errors
    assert [result.status for result in results] == [Status.PASS, Status.FAIL]
    assert [issue.rule_id for issue in results[1].issues] == ["M001"]

    output = export_results(tmp_path / "department_qc.xlsx", results)
    exported = load_workbook(output, read_only=True)
    try:
        summary_headers, first, second = exported["报告汇总"].values
        detail_headers, issue = exported["问题明细"].values
        assert summary_headers[-3:] == detail_headers[-3:] == ("任务ID", "项目", "表内行号")
        assert first[-3:] == ("00123", "乳腺彩超", "00057")
        assert second[-3:] == issue[-3:] == ("00123", "甲状腺彩超", "00240")
        assert first[:4] == ("检查记录", 4, None, None)
        assert issue[:4] == ("检查记录", 5, None, None)
        assert {first[8], second[8]} == {"NOT_USED"}
    finally:
        exported.close()


def test_department_xls_content_reads_his_and_skips_only_amount_subheaders(tmp_path):
    original = tmp_path / "department.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "日报"
    sheet.append(["科室工作日报"])
    sheet.append(["行号", "描述", "科室小结", "任务ID", "HIS号", "金额"])
    sheet.merge_cells("F2:I2")
    sheet.append([None, None, None, None, None, "单价", "统收", "自费", "实收"])
    sheet.append([35, "甲状腺形态正常", "甲状腺未见异常", "RUN-001", "01001", 0])
    sheet.append([58, None, None, "RUN-002", "01002", 0])
    book.save(original)
    source = original.rename(tmp_path / "department.xls")

    assert list_sheets(source) == ["日报"]
    reports = read_reports(source, load_config(CONFIG))
    assert [(r.excel_row, r.patient_id, r.department_summary) for r in reports] == [
        (4, "01001", True), (5, "01002", True),
    ]
    assert [report.source_row_number for report in reports] == ["35", "58"]
    assert reports[1].findings == ""
    assert reports[1].diagnosis == ""


def test_all_sheets_skips_blank_sheets_but_explicit_blank_selection_fails(tmp_path):
    source = tmp_path / "with_blank_sheets.xlsx"
    book = Workbook()
    data = book.active
    data.title = "数据"
    data.append(["检查所见", "诊断印象", "指导医生"])
    data.append(["肝未见异常", "肝未见异常声像", "医生"])
    book.create_sheet("空白1")
    book.create_sheet("空白2")
    book.save(source)

    config = load_config(CONFIG)
    reports = read_reports(source, config)
    assert len(reports) == 1
    assert reports[0].sheet_name == "数据"

    with pytest.raises(ExcelInputError, match="为空"):
        read_reports(source, config, ["空白1"])


@pytest.mark.parametrize(
    ("title", "headers"),
    [
        (None, ["检查所见", "超声所见", "诊断印象"]),
        ("科室工作日报", ["描述", "检查所见", "科室小结"]),
    ],
)
def test_duplicate_semantic_columns_fail_with_clear_message(tmp_path, title, headers):
    source = tmp_path / "duplicate_headers.xlsx"
    book = Workbook()
    sheet = book.active
    if title:
        sheet.append([title])
        sheet.merge_cells("A1:C1")
    sheet.append(headers)
    sheet.append(["肝未见异常", "肝未见异常", "肝未见异常声像"])
    book.save(source)

    with pytest.raises(ExcelInputError, match="检查所见列不唯一"):
        read_reports(source, load_config(CONFIG))


def test_optional_aliases_use_configured_priority_when_both_exist(tmp_path):
    source = tmp_path / "optional_aliases.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.append(["检查所见", "诊断印象", "指导医生", "审核医生"])
    sheet.append(["肝未见异常", "肝未见异常声像", "优先医生", "备用医生"])
    book.save(source)

    reports = read_reports(source, load_config(CONFIG))
    assert reports[0].supervisor_name == "优先医生"


def test_export_preserves_sheet_input_order_and_writes_ai_diagnostics(tmp_path):
    reports = [
        Report("第二表", 5, "第二表!5", findings="肝未见异常", diagnosis="肝未见异常声像"),
        Report("第一表", 8, "第一表!8", findings="肾未见异常", diagnosis="肾未见异常声像"),
        Report("第二表", 2, "第二表!2", findings="脾未见异常", diagnosis="脾未见异常声像"),
    ]
    results = [ReportResult(report) for report in reports]
    results[0].ai_status = AIStatus.SUCCESS
    results[0].ai_input_tokens = 88
    results[0].ai_output_tokens = 12

    output = tmp_path / "ordered.xlsx"
    export_results(output, results)
    book = load_workbook(output)
    try:
        summary = book["报告汇总"]
        assert [(summary[f"A{row}"].value, summary[f"B{row}"].value) for row in range(2, 5)] == [
            ("第二表", 2), ("第二表", 5), ("第一表", 8),
        ]
        headers = [cell.value for cell in summary[1]]
        assert summary.cell(3, headers.index("AI输入Token") + 1).value == 88
        assert summary.cell(3, headers.index("AI输出Token") + 1).value == 12
        assert summary.sheet_view.showGridLines is False
    finally:
        book.close()
