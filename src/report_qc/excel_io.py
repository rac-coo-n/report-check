from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .config import AppConfig
from .models import Level, Report, ReportResult
from .text_processor import clean_cell


class ExcelInputError(ValueError):
    pass


INPUT_EXTENSIONS = (".xlsx", ".xls")
AMOUNT_SUBHEADERS = {"单价", "统收", "自费", "实收"}


@contextmanager
def _open_workbook(path: str | Path):
    # 部分日报使用 .xls 扩展名，内容仍是新版 Excel 工作簿。
    with Path(path).open("rb") as file:
        try:
            workbook = load_workbook(file, read_only=True, data_only=True)
        except BadZipFile as exc:
            raise ExcelInputError("无法读取该 Excel 文件。旧版 .xls 请先另存为 .xlsx") from exc
        try:
            yield workbook
        finally:
            workbook.close()


def list_sheets(path: str | Path) -> list[str]:
    with _open_workbook(path) as workbook:
        return list(workbook.sheetnames)


def read_reports(path: str | Path, config: AppConfig, sheet_names: list[str] | None = None) -> list[Report]:
    reports: list[Report] = []
    with _open_workbook(path) as workbook:
        explicitly_selected = sheet_names is not None
        selected = sheet_names or list(workbook.sheetnames)
        missing_sheets = set(selected) - set(workbook.sheetnames)
        if missing_sheets:
            raise ExcelInputError(f"工作表不存在：{', '.join(sorted(missing_sheets))}")
        for sheet_name in selected:
            sheet = workbook[sheet_name]
            # 部分体检系统导出的 OOXML 会把实际数百行、数十列的范围错误标成 A1。
            # openpyxl 只读模式默认信任该元数据，因此必须按实际 XML 单元格重新读取范围。
            sheet.reset_dimensions()
            rows = enumerate(sheet.iter_rows(values_only=True), start=1)
            headers = _read_headers(rows, config)
            if not headers:
                if explicitly_selected:
                    raise ExcelInputError(f"工作表“{sheet_name}”为空")
                continue
            mapping = _column_mapping(headers, config, sheet_name)
            department_summary = (
                headers[mapping["findings"]] == "描述"
                and headers[mapping["diagnosis"]] == "科室小结"
            )
            skip_amount_subheaders = department_summary and "金额" in headers
            for excel_row, values in rows:
                cells = tuple(clean_cell(value) for value in values)
                populated = set(cells) - {""}
                if not populated:
                    continue
                if skip_amount_subheaders and populated <= AMOUNT_SUBHEADERS:
                    continue
                skip_amount_subheaders = False

                def value(key: str) -> str:
                    index = mapping.get(key)
                    return cells[index] if index is not None and index < len(cells) else ""

                reports.append(Report(
                    sheet_name=sheet_name,
                    excel_row=excel_row,
                    report_id=f"{sheet_name}!{excel_row}",
                    patient_id=value("patient_id"),
                    patient_name=value("patient_name"),
                    gender=value("gender"),
                    findings=value("findings"),
                    diagnosis=value("diagnosis"),
                    writer_name=value("writer"),
                    doctor_name=value("doctor"),
                    supervisor_name=value("supervisor"),
                    task_id=value("task_id"),
                    exam_item=value("exam_item"),
                    department_summary=department_summary,
                    source_row_number=value("source_row_number"),
                ))
    return reports


def _read_headers(rows: Iterator[tuple[int, tuple[object, ...]]], config: AppConfig) -> list[str]:
    required_aliases = set(config.columns["findings"]) | set(config.columns["diagnosis"])
    first_title: list[str] = []
    for _, values in rows:
        headers = [clean_cell(value) for value in values]
        labels = [header for header in headers if header]
        if not labels:
            continue
        if len(labels) > 1 or labels[0] in required_aliases:
            return headers
        # 合并的报表标题在只读模式下只有一个有值的单元格。
        if not first_title:
            first_title = headers
    return first_title


def _column_mapping(headers: list[str], config: AppConfig, sheet_name: str) -> dict[str, int]:
    mapping: dict[str, int] = {}
    display_names = {
        "findings": "检查所见", "diagnosis": "诊断印象", "patient_name": "姓名",
        "patient_id": "HIS患者ID", "gender": "性别", "writer": "录入员",
        "doctor": "检查医生", "supervisor": "指导医生",
    }
    for key, aliases in config.columns.items():
        matches = [index for index, header in enumerate(headers) if header in aliases]
        if key in {"findings", "diagnosis"} and len(matches) > 1:
            labels = "、".join(headers[index] for index in matches)
            label = display_names.get(key, key)
            raise ExcelInputError(f"工作表“{sheet_name}”的{label}列不唯一：{labels}")
        if matches:
            # 可选字段同时存在多个别名时，按 rules.yaml 中的别名优先级取第一列。
            mapping[key] = next(headers.index(alias) for alias in aliases if alias in headers)
    missing = [key for key in ("findings", "diagnosis") if key not in mapping]
    if missing:
        raise ExcelInputError(
            f"工作表“{sheet_name}”缺少必要列：{', '.join(display_names[key] for key in missing)}"
        )
    return mapping


def export_results(
    path: str | Path,
    results: list[ReportResult],
    runtime_errors: list[tuple[str, str]] | None = None,
) -> Path:
    output = Path(path)
    workbook = Workbook()
    ordered_results = _ordered_results(results)
    extra_columns = [
        (header, field)
        for header, field in (
            ("任务ID", "task_id"), ("项目", "exam_item"), ("表内行号", "source_row_number"),
        )
        if any(getattr(result.report, field) for result in ordered_results)
    ]
    extra_headers = [header for header, _ in extra_columns]
    detail = workbook.active
    detail.title = "问题明细"
    detail_headers = [
        "来源工作表", "原始行号", "HIS患者ID", "姓名", "规则编码", "规则名称", "问题等级",
        "问题说明", "所见证据", "诊断证据", "来源", "AI置信度", "原始所见", "原始诊断", *extra_headers,
    ]
    detail.append(detail_headers)
    for result in ordered_results:
        report = result.report
        extra_values = [getattr(report, field) for _, field in extra_columns]
        for issue in result.issues:
            detail.append([
                report.sheet_name, report.excel_row, report.patient_id, report.patient_name,
                issue.rule_id, issue.rule_name, issue.level.value, issue.message,
                issue.finding_evidence, issue.diagnosis_evidence, issue.source,
                issue.confidence, report.findings, report.diagnosis, *extra_values,
            ])

    summary = workbook.create_sheet("报告汇总")
    summary_headers = [
        "来源工作表", "原始行号", "HIS患者ID", "姓名", "状态", "ERROR数量",
        "WARNING数量", "REVIEW数量", "AI状态", "AI说明", "AI输入Token", "AI输出Token",
        "汇总错因", "原始所见", "原始诊断", *extra_headers,
    ]
    summary.append(summary_headers)
    for result in ordered_results:
        report = result.report
        extra_values = [getattr(report, field) for _, field in extra_columns]
        summary.append([
            report.sheet_name, report.excel_row, report.patient_id, report.patient_name,
            result.status.value, result.count(Level.ERROR), result.count(Level.WARNING),
            result.count(Level.REVIEW), result.ai_status.value, result.system_message,
            result.ai_input_tokens, result.ai_output_tokens,
            "；".join(f"[{issue.rule_id}] {issue.message}" for issue in result.issues),
            report.findings, report.diagnosis, *extra_values,
        ])
    if runtime_errors:
        errors = workbook.create_sheet("运行异常")
        errors.append(["报告ID/位置", "异常说明"])
        for report_id, message in runtime_errors:
            errors.append([report_id, message])
        _style_sheet(errors)
        errors.sheet_properties.tabColor = "D97706"
    _style_sheet(detail)
    _style_sheet(summary)
    detail.sheet_properties.tabColor = "DC2626"
    summary.sheet_properties.tabColor = "2563EB"
    _fill_values(detail, "问题等级", {
        "ERROR": "FECACA", "WARNING": "FEF3C7", "REVIEW": "DBEAFE",
    })
    _fill_values(summary, "状态", {
        "PASS": "DCFCE7", "REVIEW": "FEF3C7", "FAIL": "FECACA",
    })
    _fill_values(summary, "AI状态", {
        "SUCCESS": "DCFCE7", "FAILED": "FECACA", "SKIPPED": "E5E7EB", "NOT_USED": "E5E7EB",
    })
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)
    return output


def _style_sheet(sheet) -> None:
    fill = PatternFill("solid", fgColor="1F4E78")
    for cell in sheet[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[1].height = 28
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for column in range(1, sheet.max_column + 1):
        values = [clean_cell(sheet.cell(row, column).value) for row in range(1, min(sheet.max_row, 100) + 1)]
        width = min(max((len(value) for value in values), default=8) + 2, 45)
        sheet.column_dimensions[get_column_letter(column)].width = max(width, 10)
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)


def _ordered_results(results: list[ReportResult]) -> list[ReportResult]:
    """按输入中首次出现的工作表顺序及原始行号稳定排序。"""
    sheet_order: dict[str, int] = {}
    for result in results:
        sheet_order.setdefault(result.report.sheet_name, len(sheet_order))
    return sorted(
        results,
        key=lambda item: (sheet_order[item.report.sheet_name], item.report.excel_row),
    )


def _fill_values(sheet, header: str, colors: dict[str, str]) -> None:
    headers = [cell.value for cell in sheet[1]]
    if header not in headers:
        return
    column = headers.index(header) + 1
    for row in range(2, sheet.max_row + 1):
        cell = sheet.cell(row, column)
        color = colors.get(str(cell.value or ""))
        if color:
            cell.fill = PatternFill("solid", fgColor=color)
            cell.font = Font(bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="top")
