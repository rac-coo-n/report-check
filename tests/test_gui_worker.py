from __future__ import annotations

import queue
from pathlib import Path

import pytest

from report_qc.gui import ReportQCApp
from report_qc.models import Report, ReportResult


class WorkerHarness:
    def __init__(self):
        self.config_data = object()
        self._worker_events = queue.Queue()

    _post_task_event = ReportQCApp._post_task_event


class EventPollHarness:
    def __init__(self):
        self._sheet_events = queue.Queue()
        self._worker_events = queue.Queue()
        self._active_task_id = 2
        self._closing = True
        self.calls = []

    def _handle_sheet_event(self, *args):
        self.calls.append(("sheet", args))

    def _reports_loaded(self, *args):
        self.calls.append(("loaded", args))

    def _update_progress(self, *args):
        self.calls.append(("progress", args))

    def _append_log(self, *args):
        self.calls.append(("log", args))

    def _exporting(self):
        self.calls.append(("exporting", ()))

    def _finished(self, *args):
        self.calls.append(("finished", args))

    def _no_reports(self):
        self.calls.append(("no_reports", ()))

    def _cancelled(self):
        self.calls.append(("cancelled", ()))

    def _failed(self, *args):
        self.calls.append(("failed", args))


class FakeRunner:
    def __init__(self, *, stopped: bool = False, error: Exception | None = None):
        self.stop_requested = stopped
        self.error = error

    def run(self, reports, progress, log):
        if self.error:
            raise self.error
        result = ReportResult(report=reports[0])
        log("完成一条")
        progress(1, len(reports), result)
        return [result], [], self.stop_requested


def _report() -> Report:
    return Report(sheet_name="体检", excel_row=2, report_id="体检!2")


def _events(harness: WorkerHarness):
    events = []
    while not harness._worker_events.empty():
        events.append(harness._worker_events.get_nowait())
    return events


def test_background_worker_covers_read_run_and_export(monkeypatch, tmp_path):
    harness = WorkerHarness()
    exported = []
    monkeypatch.setattr("report_qc.gui.read_reports", lambda *_args: [_report()])
    monkeypatch.setattr(
        "report_qc.gui.export_results",
        lambda path, results, errors: exported.append((path, results, errors)),
    )

    ReportQCApp._worker(
        harness,
        7,
        FakeRunner(),
        Path("input.xlsx"),
        None,
        tmp_path / "output.xlsx",
    )

    events = _events(harness)
    assert [event for _, event, _ in events] == [
        "loaded",
        "log",
        "progress",
        "exporting",
        "finished",
    ]
    assert all(task_id == 7 for task_id, _, _ in events)
    assert len(exported) == 1


@pytest.mark.parametrize(
    ("failure_stage", "reader_error", "runner_error", "export_error"),
    [
        ("读取 Excel", RuntimeError("bad workbook"), None, None),
        ("执行质检", None, RuntimeError("runner crashed"), None),
        ("导出结果", None, None, RuntimeError("cannot save")),
    ],
)
def test_background_worker_turns_every_stage_exception_into_terminal_event(
    monkeypatch,
    tmp_path,
    failure_stage,
    reader_error,
    runner_error,
    export_error,
):
    harness = WorkerHarness()

    def read(*_args):
        if reader_error:
            raise reader_error
        return [_report()]

    def export(*_args):
        if export_error:
            raise export_error

    monkeypatch.setattr("report_qc.gui.read_reports", read)
    monkeypatch.setattr("report_qc.gui.export_results", export)

    ReportQCApp._worker(
        harness,
        11,
        FakeRunner(error=runner_error),
        Path("input.xlsx"),
        None,
        tmp_path / "output.xlsx",
    )

    task_id, event, args = _events(harness)[-1]
    assert task_id == 11
    assert event == "failed"
    assert args[0] == failure_stage


def test_stop_during_background_read_finishes_as_cancelled(monkeypatch, tmp_path):
    harness = WorkerHarness()
    monkeypatch.setattr("report_qc.gui.read_reports", lambda *_args: [_report()])
    monkeypatch.setattr(
        "report_qc.gui.export_results",
        lambda *_args: pytest.fail("cancelled read must not export"),
    )

    ReportQCApp._worker(
        harness,
        13,
        FakeRunner(stopped=True),
        Path("input.xlsx"),
        None,
        tmp_path / "output.xlsx",
    )

    assert _events(harness) == [(13, "cancelled", ())]


def test_event_poll_ignores_events_from_expired_task():
    harness = EventPollHarness()
    harness._worker_events.put((1, "progress", (99, 100, {})))
    harness._worker_events.put((2, "progress", (1, 10, {})))

    ReportQCApp._poll_worker_events(harness)

    assert harness.calls == [("progress", (1, 10, {}))]


def test_event_poll_limits_each_batch_to_keep_ui_responsive():
    harness = EventPollHarness()
    for index in range(150):
        harness._worker_events.put((2, "log", (f"line {index}",)))

    ReportQCApp._poll_worker_events(harness)

    assert len(harness.calls) == 100
    assert harness._worker_events.qsize() == 50
