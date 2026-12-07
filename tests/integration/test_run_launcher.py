"""SubprocessRunLauncher を実際のプロセスで確かめる。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

from chevuoi.domain.entities.exec_run import RunFiles
from chevuoi.infrastructure.runs import subprocess_run_launcher
from chevuoi.infrastructure.runs.subprocess_run_launcher import SubprocessRunLauncher

SLEEP = "import time; time.sleep(60)"
# SIGTERM を無視して居座るプロセス。準備ができたらログに書く
IGNORE_TERM = (
    "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN);"
    " print('ready', flush=True); time.sleep(60)"
)


class ScriptLauncher(SubprocessRunLauncher):
    """vuoi exec の代わりに任意の Python スクリプトを起動する。"""

    def __init__(self, script: str) -> None:
        super().__init__(Path("/unused/config.toml"))
        self._script = script

    def command(self, workflow, files, test_commands=(), workflow_commands=None):
        return [sys.executable, "-c", self._script]


def make_files(tmp_path: Path) -> RunFiles:
    return RunFiles(
        brief=tmp_path / "brief.md",
        result=tmp_path / "result.json",
        log=tmp_path / "exec.log",
        lock=tmp_path / "exec.lock",
    )


def wait_until(cond, timeout=10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_command_runs_vuoi_exec_with_same_config():
    launcher = SubprocessRunLauncher(Path("/abs/config.toml"))
    files = make_files(Path("/r"))
    cmd = launcher.command("dev", files, ["pytest -q", "ruff check"])
    assert cmd[:3] == [sys.executable, "-m", "chevuoi.interfaces.cli.main"]
    assert cmd[3:] == [
        "--config", "/abs/config.toml", "exec", "dev",
        "--brief", "/r/brief.md", "--json", "/r/result.json",
        "--test-command", "pytest -q", "--test-command", "ruff check",
    ]


def test_finished_child_is_not_running_and_output_goes_to_log(tmp_path):
    launcher = ScriptLauncher("import os; print('cwd=' + os.getcwd())")
    files = make_files(tmp_path)
    launcher.launch("dev", files, cwd=tmp_path)

    assert wait_until(lambda: not launcher.is_running(files))
    assert f"cwd={tmp_path.resolve()}" in files.log.read_text()
    assert launcher._children == {}  # 回収済み（ゾンビを残さない）


def test_not_launched_is_not_running(tmp_path):
    assert not SubprocessRunLauncher(Path("/unused")).is_running(make_files(tmp_path))


def test_terminate_stops_running_child(tmp_path):
    launcher = ScriptLauncher(SLEEP)
    files = make_files(tmp_path)
    pid = launcher.launch("dev", files, cwd=tmp_path)
    assert launcher.is_running(files)

    launcher.terminate(pid, files)

    assert not launcher.is_running(files)


def test_process_from_previous_server_is_seen_and_stopped(tmp_path):
    """MCP サーバーを再起動したあと（Popen を持たない）でも、生存の判定と停止ができる。"""
    owner = ScriptLauncher(SLEEP)
    files = make_files(tmp_path)
    pid = owner.launch("dev", files, cwd=tmp_path)
    other = SubprocessRunLauncher(Path("/unused"))
    try:
        assert other.is_running(files)
        other.terminate(pid, files)  # 止まるまで待ってから戻る
        assert not other.is_running(files)
    finally:
        owner.terminate(pid, files)


def test_reused_pid_is_neither_running_nor_signalled(tmp_path):
    """結果を残さずに終了したあと pid が再利用されても、running にせず、シグナルも送らない。"""
    launcher = ScriptLauncher("pass")
    files = make_files(tmp_path)
    launcher.launch("dev", files, cwd=tmp_path)
    assert wait_until(lambda: not launcher.is_running(files))

    # 自分自身の pid を「再利用された pid」とみなす（生きているが、別のプロセス）
    reused = os.getpid()
    with patch.object(subprocess_run_launcher.os, "killpg") as killpg:
        launcher.terminate(reused, files)

    assert not launcher.is_running(files)
    killpg.assert_not_called()


def test_escalates_to_sigkill_when_sigterm_is_ignored(tmp_path):
    launcher = ScriptLauncher(IGNORE_TERM)
    files = make_files(tmp_path)
    pid = launcher.launch("dev", files, cwd=tmp_path)
    assert wait_until(lambda: "ready" in files.log.read_text())

    with patch.object(subprocess_run_launcher, "TERM_GRACE_SEC", 0.3):
        launcher.terminate(pid, files)

    assert not launcher.is_running(files)
