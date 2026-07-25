from __future__ import annotations

import threading
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from collections.abc import Callable

from .ai_checker import SemanticChecker
from .models import Report, ReportResult
from .rule_engine import RuleEngine


ProgressCallback = Callable[[int, int, ReportResult | None], None]
LogCallback = Callable[[str], None]


class BatchRunner:
    def __init__(self, engine: RuleEngine, semantic_checker: SemanticChecker | None = None, ai_workers: int = 1):
        self.engine = engine
        self.semantic_checker = semantic_checker
        self.ai_workers = max(1, min(int(ai_workers), 8))
        self._stop_event = threading.Event()
        self._submission_lock = threading.Lock()

    def stop(self) -> None:
        # 与并行任务提交互斥：stop() 返回后不会再提交新的 AI 请求。
        with self._submission_lock:
            self._stop_event.set()

    def reset_stop(self) -> None:
        """在调用方启动一个新任务前显式清除上一次的停止状态。"""
        with self._submission_lock:
            self._stop_event.clear()

    @property
    def stop_requested(self) -> bool:
        return self._stop_event.is_set()

    def run(
        self,
        reports: list[Report],
        on_progress: ProgressCallback | None = None,
        on_log: LogCallback | None = None,
    ) -> tuple[list[ReportResult], list[tuple[str, str]], bool]:
        # 不在工作线程里清除停止标志。GUI 可能在线程真正进入 run() 前调用
        # stop()；此处若 clear 会丢失该停止请求并继续整个批次。
        if self._stop_event.is_set():
            return [], [], True
        total = len(reports)
        if self.semantic_checker:
            return self._run_parallel(reports, on_progress, on_log)
        results: list[ReportResult] = []
        errors: list[tuple[str, str]] = []
        for index, report in enumerate(reports, 1):
            if self._stop_event.is_set():
                break
            try:
                result = self._check_report(report)
                results.append(result)
                if on_log:
                    rule_ids = ",".join(issue.rule_id for issue in result.issues) or "无"
                    on_log(f"{report.report_id} {result.status.value} 规则={rule_ids}")
                if on_progress:
                    on_progress(index, total, result)
            except Exception as exc:  # 单行异常不得终止批次
                errors.append((report.report_id, str(exc)))
                if on_log:
                    on_log(f"{report.report_id} 运行异常：{exc}")
                if on_progress:
                    on_progress(index, total, None)
        return results, errors, self._stop_event.is_set()

    def _run_parallel(
        self,
        reports: list[Report],
        on_progress: ProgressCallback | None,
        on_log: LogCallback | None,
    ) -> tuple[list[ReportResult], list[tuple[str, str]], bool]:
        results: list[ReportResult] = []
        errors: list[tuple[str, str]] = []
        total = len(reports)
        report_order = {report.report_id: index for index, report in enumerate(reports)}
        report_iter = iter(reports)
        executor = ThreadPoolExecutor(max_workers=self.ai_workers, thread_name_prefix="report-qc-ai")
        futures: dict[Future[ReportResult], Report] = {}

        def submit_next() -> bool:
            with self._submission_lock:
                if self._stop_event.is_set():
                    return False
                try:
                    report = next(report_iter)
                except StopIteration:
                    return False
                futures[executor.submit(self._check_report, report)] = report
            return True

        # 只保留与并发数相同的在途任务，避免大文件把全部报告一次性压入内存。
        for _ in range(min(self.ai_workers, total)):
            submit_next()

        stopped = False
        try:
            while futures:
                if self._stop_event.is_set():
                    stopped = True
                    for pending in futures:
                        pending.cancel()
                    break
                completed, _ = wait(tuple(futures), timeout=0.1, return_when=FIRST_COMPLETED)
                if not completed:
                    continue
                for future in completed:
                    report = futures.pop(future)
                    try:
                        result = future.result()
                        results.append(result)
                        if on_log:
                            rule_ids = ",".join(issue.rule_id for issue in result.issues) or "无"
                            on_log(
                                f"{report.report_id} {result.status.value} 规则={rule_ids} "
                                f"AI={result.ai_status.value}"
                            )
                        progress_result = result
                    except Exception as exc:
                        errors.append((report.report_id, str(exc)))
                        if on_log:
                            on_log(f"{report.report_id} 运行异常：{exc}")
                        progress_result = None
                    if on_progress:
                        on_progress(len(results) + len(errors), total, progress_result)
                    if not self._stop_event.is_set():
                        submit_next()
        finally:
            stopped = stopped or self._stop_event.is_set()
            # 停止时不等待正在进行的网络请求；它们会在既定超时后自行结束。
            executor.shutdown(wait=not stopped, cancel_futures=True)
        results.sort(key=lambda result: report_order.get(result.report.report_id, total))
        errors.sort(key=lambda item: report_order.get(item[0], total))
        return results, errors, stopped

    def _check_report(self, report: Report) -> ReportResult:
        local_issues = self.engine.check(report)
        result = ReportResult(report=report, issues=local_issues)
        if not self.semantic_checker:
            return result
        ai_result = self.semantic_checker.check(report, local_issues)
        result.issues.extend(ai_result.issues)
        result.ai_status = ai_result.status
        result.system_message = ai_result.system_message
        result.ai_raw_json = ai_result.raw_json
        result.ai_input_tokens = ai_result.input_tokens
        result.ai_output_tokens = ai_result.output_tokens
        return result
