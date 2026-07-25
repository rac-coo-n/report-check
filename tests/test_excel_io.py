import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook, load_workbook

from report_qc.config import load_config
from report_qc.excel_io import ExcelInputError, export_results, read_reports
from report_qc.models import AIStatus, Report, ReportResult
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
        assert exported["问题明细"].max_row == len(result.issues) + 1
    finally:
        exported.close()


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

    import pytest
    with pytest.raises(ExcelInputError, match="为空"):
        read_reports(source, config, ["空白1"])


def test_duplicate_semantic_columns_fail_with_clear_message(tmp_path):
    source = tmp_path / "duplicate_headers.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.append(["检查所见", "超声所见", "诊断印象"])
    sheet.append(["肝未见异常", "肝未见异常", "肝未见异常声像"])
    book.save(source)

    import pytest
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
