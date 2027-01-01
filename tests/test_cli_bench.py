import json
from pathlib import Path

import pytest

from benchhelpers import CASE, ByTool, chain_answers, factory_of, write_case
from masterba.cli import main


@pytest.fixture(autouse=True)
def _git_identity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for kind in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{kind}_NAME", "MasterBA")
        monkeypatch.setenv(f"GIT_{kind}_EMAIL", "masterba@localhost")


def lines(out: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in out.splitlines() if line.startswith("{")]


def test_bench_run_report_and_replay(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cases = tmp_path / "cases"
    write_case(cases)
    prices = tmp_path / "prices.json"
    prices.write_text(
        json.dumps({"currency": "JPY", "models": {"m1": {"input": 450, "output": 2250}}}), "utf-8"
    )
    out = tmp_path / "batch"
    code = main(
        [
            "bench",
            "run",
            "--case",
            CASE,
            "--cases",
            str(cases),
            "--model",
            "m1",
            "--out",
            str(out),
            "--prices",
            str(prices),
            "--transcripts",
        ],  # fmt: skip
        llm_factory=factory_of(ByTool(chain_answers())),
    )
    assert code == 0
    printed = lines(capsys.readouterr().out)
    assert printed[0]["result"] == "done"
    assert printed[-1] == {"batch": str(out), "runs": 1, "done": 1}

    assert main(["bench", "report", str(out), "--thresholds", str(tmp_path / "none.json")]) == 0
    report = capsys.readouterr().out
    assert "| login-en | 1/1 |" in report and "JPY" in report
    assert "Verdict fail: missing sections in" in report  # the scripted drafts skip sections

    target = tmp_path / "report.md"
    assert main(["bench", "report", str(out), "--against", str(out), "--out", str(target)]) == 0
    assert "| login-en | tokens per run |" in target.read_text("utf-8")

    recording = out / CASE / "run-1"
    assert main(["bench", "replay", str(recording), "--cases", str(cases)]) == 0
    assert lines(capsys.readouterr().out)[-1]["ok"] is True
    assert json.loads((recording / "replay.json").read_text("utf-8"))["ok"] is True

    answers = sorted((recording / "transcripts" / "detail").glob("*-response.txt"))
    answers[-1].unlink()  # the last call now got no answer
    assert main(["bench", "replay", str(recording), "--cases", str(cases)]) == 1


def test_bench_errors_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cases = tmp_path / "cases"
    write_case(cases)
    common = ["--cases", str(cases), "--model", "m1", "--out", str(tmp_path / "o")]
    assert main(["bench", "run", "--all", "--case", CASE, *common]) == 1
    assert "not both" in capsys.readouterr().err
    assert main(["bench", "run", "--case", "other", *common]) == 1
    assert "no case 'other'" in capsys.readouterr().err
    assert main(["bench", "report", str(tmp_path)]) == 1
    assert "not a benchmark batch" in capsys.readouterr().err
