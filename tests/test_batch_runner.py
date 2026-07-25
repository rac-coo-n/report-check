from __future__ import annotations

import threading
import time

from report_qc.ai_checker import SemanticCheckResult
from report_qc.batch_runner import BatchRunner
from report_qc.models import AIStatus, Report


class EmptyEngine:
    def check(self, _report):
        return []


class CountingEngine:
    def __init__(self):
        self.calls = 0

    def check(self, _report):
        self.calls += 1
        return []


class CountingChecker:
    def __init__(self):
        self.calls = 0

    def check(self, _report, _local_issues):
        self.calls += 1
        return SemanticCheckResult(AIStatus.SUCCESS)


class FailingMiddleEngine:
    def check(self, report):
        if report.excel_row == 3:
            raise RuntimeError("synthetic row failure")
        return []


class DelayedChecker:
    def __init__(self):
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()

    def check(self, report, _local_issues):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            time.sleep((8 - report.excel_row) * 0.005)
            return SemanticCheckResult(AIStatus.SUCCESS)
        finally:
            with self.lock:
                self.active -= 1


class BlockingChecker:
    def __init__(self, expected_started: int):
        self.expected_started = expected_started
        self.calls = 0
        self.lock = threading.Lock()
        self.started = threading.Event()
        self.release = threading.Event()

    def check(self, _report, _local_issues):
        with self.lock:
            self.calls += 1
            if self.calls == self.expected_started:
                self.started.set()
        self.release.wait(timeout=2)
        return SemanticCheckResult(AIStatus.SUCCESS)


def make_reports(count: int) -> list[Report]:
    return [
        Report(
            sheet_name="体检",
            excel_row=index + 2,
            report_id=f"体检!{index + 2}",
            findings="肝未见异常",
            diagnosis="肝未见异常声像",
        )
        for index in range(count)
    ]


def test_parallel_results_keep_input_order_and_respect_worker_limit():
    checker = DelayedChecker()
    reports = make_reports(6)
    results, errors, stopped = BatchRunner(EmptyEngine(), checker, ai_workers=2).run(reports)

    assert not stopped
    assert errors == []
    assert [result.report.report_id for result in results] == [report.report_id for report in reports]
    assert checker.max_active == 2


def test_local_mode_keeps_processing_after_one_row_error():
    progress = []
    results, errors, stopped = BatchRunner(FailingMiddleEngine()).run(
        make_reports(3),
        on_progress=lambda done, total, result: progress.append((done, total, result is not None)),
    )

    assert not stopped
    assert [result.report.excel_row for result in results] == [2, 4]
    assert errors == [("体检!3", "synthetic row failure")]
    assert progress == [(1, 3, True), (2, 3, False), (3, 3, True)]


def test_stop_does_not_enqueue_the_whole_workbook():
    checker = BlockingChecker(expected_started=2)
    runner = BatchRunner(EmptyEngine(), checker, ai_workers=2)
    outcome = {}

    worker = threading.Thread(
        target=lambda: outcome.setdefault("value", runner.run(make_reports(20))),
        daemon=True,
    )
    worker.start()
    assert checker.started.wait(timeout=1)

    runner.stop()
    worker.join(timeout=1)
    checker.release.set()

    assert not worker.is_alive()
    results, errors, stopped = outcome["value"]
    assert stopped
    assert results == []
    assert errors == []
    assert checker.calls == 2


def test_stop_before_local_worker_enters_run_is_not_lost():
    engine = CountingEngine()
    runner = BatchRunner(engine)
    runner.reset_stop()
    runner.stop()

    results, errors, stopped = runner.run(make_reports(3))

    assert stopped
    assert results == []
    assert errors == []
    assert engine.calls == 0


def test_stop_before_ai_worker_enters_run_submits_no_requests():
    engine = CountingEngine()
    checker = CountingChecker()
    runner = BatchRunner(engine, checker, ai_workers=2)
    runner.reset_stop()
    runner.stop()

    results, errors, stopped = runner.run(make_reports(3))

    assert stopped
    assert results == []
    assert errors == []
    assert engine.calls == 0
    assert checker.calls == 0


def test_reset_stop_explicitly_prepares_reused_runner():
    engine = CountingEngine()
    runner = BatchRunner(engine)
    runner.stop()
    runner.reset_stop()

    results, errors, stopped = runner.run(make_reports(1))

    assert not stopped
    assert errors == []
    assert len(results) == 1
    assert engine.calls == 1
