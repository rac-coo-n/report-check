from pathlib import Path

from report_qc import resources


def test_source_resource_uses_current_working_directory_override(tmp_path, monkeypatch):
    config = tmp_path / "config" / "rules.yaml"
    config.parent.mkdir()
    config.write_text("version: test", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert resources.resolve_resource("config", "rules.yaml") == config


def test_frozen_resource_prefers_file_next_to_executable(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    portable = tmp_path / "portable"
    bundled_prompt = bundle / "prompts" / "semantic_qc.txt"
    portable_prompt = portable / "prompts" / "semantic_qc.txt"
    bundled_prompt.parent.mkdir(parents=True)
    portable_prompt.parent.mkdir(parents=True)
    bundled_prompt.write_text("bundled", encoding="utf-8")
    portable_prompt.write_text("portable", encoding="utf-8")

    monkeypatch.setattr(resources.sys, "frozen", True, raising=False)
    monkeypatch.setattr(resources.sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(resources.sys, "executable", str(portable / "ReportQC.exe"))

    assert resources.resolve_resource("prompts", "semantic_qc.txt") == portable_prompt


def test_frozen_resource_falls_back_to_bundle(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    prompt = bundle / "prompts" / "semantic_qc.txt"
    prompt.parent.mkdir(parents=True)
    prompt.write_text("bundled", encoding="utf-8")

    monkeypatch.setattr(resources.sys, "frozen", True, raising=False)
    monkeypatch.setattr(resources.sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(resources.sys, "executable", str(tmp_path / "ReportQC.exe"))
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(empty)

    assert resources.resolve_resource("prompts", "semantic_qc.txt") == prompt
