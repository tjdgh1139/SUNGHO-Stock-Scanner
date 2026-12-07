"""Reproduce real delayed publication runs without accessing market data."""
import os
import subprocess
from datetime import datetime
from pathlib import Path
from textwrap import dedent
from unittest.mock import patch
import pytest
import atlas_preopen_job as job

HERE = Path(__file__).resolve().parent
@pytest.fixture(params=[
    "2026-11-20T02:47:26.285351+00:00",
    "2026-12-07T02:58:00.983177+00:00",
])
def logged(request):
    return datetime.fromisoformat(request.param)


def test_actual_delay_rejects_oct30_snapshot(tmp_path, monkeypatch, capsys, logged):
    monkeypatch.delenv("ATLAS_EXPECTED_PHASE", raising=False)
    report = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(report))
    old = tmp_path / "snapshot.json"
    stale = b'{"session_date":"20261030","candidates":[{}]}'
    old.write_bytes(stale)
    data_calls = []
    with patch.object(job, "OUTPUT", old), patch.object(job, "UNIVERSE", tmp_path / "not_read"):
        assert job.main(logged, expected_phase="recheck", load_history=data_calls.append) == 2
    assert old.read_bytes() == stale and not data_calls and not report.exists()
    assert "MISSED" in capsys.readouterr().out


@pytest.mark.parametrize(
    "outcome,dirty,worker_rc,expected",
    [("closed", False, 0, 0), ("built", False, 0, 1), ("built", True, 0, 0),
     ("", False, 0, 1), ("", False, 2, 2)],
)
def test_workflow_gate(tmp_path, outcome, dirty, worker_rc, expected):
    workflow = (HERE / ".github/workflows/atlas-scheduled-preopen.yml").read_text()
    shell = dedent(workflow.split("          python atlas_preopen_job.py\n", 1)[1].split("      - name:", 1)[0])
    shell = "python atlas_preopen_job.py\n" + shell
    out = tmp_path / "github_output"; out.touch()
    py = tmp_path / "python"
    py.write_text("#!/bin/sh\n" + (f'echo atlas_result={outcome} >> "$GITHUB_OUTPUT"\n' if outcome else "") + f"exit {worker_rc}\n")
    git = tmp_path / "git"
    git.write_text("#!/bin/sh\n" + ("echo ' M data/atlas_preopen_kr_latest.json'\n" if dirty else "exit 0\n"))
    for p in [py, git]:
        p.chmod(0o700)
    env = dict(os.environ, PATH=str(tmp_path) + ":" + os.environ["PATH"], GITHUB_OUTPUT=str(out))
    result = subprocess.run(["bash", "-e", "-c", shell], cwd=tmp_path, env=env, capture_output=True)
    assert result.returncode == expected


@pytest.mark.parametrize("published_blob,expected_result", [("verified", 0), ("old", 1)])
def test_remote_receipt_check(tmp_path, published_blob, expected_result):
    workflow = (HERE / ".github/workflows/atlas-scheduled-preopen.yml").read_text()
    shell = dedent(workflow.split("      - name: Publish and verify remote receipt\n", 1)[1].split("        run: |\n", 1)[1])
    git = tmp_path / "git"
    git.write_text(
        "#!/bin/sh\ncase \"$1\" in\n"
        "hash-object) echo verified;;\n"
        f"rev-parse) echo {published_blob};;\n"
        "config|add|commit|fetch|rebase|push) :;;\n"
        "*) exit 90;;\nesac\n"
    )
    git.chmod(0o700)
    env = dict(os.environ, PATH=str(tmp_path) + ":" + os.environ["PATH"])
    result = subprocess.run(["bash", "-e", "-c", shell], cwd=tmp_path, env=env, capture_output=True)
    assert result.returncode == expected_result
