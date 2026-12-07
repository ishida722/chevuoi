from __future__ import annotations

import fcntl
import logging
import os
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from chevuoi.domain.entities.exec_run import RunFiles
from chevuoi.domain.exceptions import RunError, RunLaunchError
from chevuoi.domain.ports.run_launcher import RunLauncher

logger = logging.getLogger(__name__)

# SIGTERM のあと、止まるのを待つ秒数。過ぎたら SIGKILL を送る
TERM_GRACE_SEC = 10.0
# SIGKILL のあと、止まるのを待つ秒数。過ぎたら停止の失敗とする
KILL_GRACE_SEC = 5.0
STOP_POLL_SEC = 0.1


class SubprocessRunLauncher(RunLauncher):
    """vuoi exec を、今動いている Python と同じ環境の別プロセスで起動する。

    - 新しいセッションで起動し、MCP サーバーが終了しても実行が続くようにする
    - 標準入出力は MCP の通信路（stdio）なので、子には渡さずログファイルへ向ける
    - 生存はロックファイルで判定する。起動前に files.lock の排他ロック（flock）を取り、
      その記述子を子に引き継ぐ。ロックは子が終了した時点で OS が解放するので、
      「ロックを取れない ＝ 動いている」と判定できる。pid と違って再利用の心配がなく、
      MCP サーバーを再起動したあとも同じ方法で判定できる
    """

    def __init__(self, config_path: Path) -> None:
        self._config_path = config_path
        self._children: dict[int, subprocess.Popen[bytes]] = {}

    def command(
        self,
        workflow: str,
        files: RunFiles,
        test_commands: Sequence[str] = (),
        workflow_commands: Mapping[str, str] | None = None,
    ) -> list[str]:
        cmd = [
            sys.executable,
            "-m",
            "chevuoi.interfaces.cli.main",
            "--config",
            str(self._config_path),
            "exec",
            workflow,
            "--brief",
            str(files.brief),
            "--json",
            str(files.result),
        ]
        for tc in test_commands:
            cmd += ["--test-command", tc]
        for kind, command in (workflow_commands or {}).items():
            cmd += ["--workflow-command", f"{kind}={command}"]
        return cmd

    def launch(
        self,
        workflow: str,
        files: RunFiles,
        *,
        cwd: Path,
        test_commands: Sequence[str] = (),
        workflow_commands: Mapping[str, str] | None = None,
    ) -> int:
        cmd = self.command(workflow, files, test_commands, workflow_commands)
        try:
            lock_fd = os.open(files.lock, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as e:
            raise RunLaunchError(f"ロックファイルを作成できません: {e}") from e
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with files.log.open("ab") as log:
                proc = subprocess.Popen(
                    cmd,
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    pass_fds=(lock_fd,),  # 子が終了するまでロックが保持される
                )
        except OSError as e:
            raise RunLaunchError(f"vuoi exec を起動できません: {e}") from e
        finally:
            # 親の記述子を閉じても、子が同じ記述子を持つ間はロックが残る
            os.close(lock_fd)
        self._children[proc.pid] = proc
        return proc.pid

    def is_running(self, files: RunFiles) -> bool:
        self._reap()
        try:
            fd = os.open(files.lock, os.O_RDWR)
        except FileNotFoundError:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        finally:
            os.close(fd)

    def terminate(self, pid: int, files: RunFiles) -> None:
        # ロックが保持されている間は元のプロセスが生きているので、pid は再利用されていない。
        # 確かめてからシグナルを送り、無関係なプロセスを止めないようにする
        if not self.is_running(files):
            return
        # 新しいセッションで起動したので pid がプロセスグループ ID。
        # vuoi exec が起動した claude -p などの子プロセスもまとめて止める
        if not self._signal(pid, signal.SIGTERM):
            return
        if self._wait_stopped(files, TERM_GRACE_SEC):
            return
        logger.warning("SIGTERM で止まらないため SIGKILL を送ります: pid=%s", pid)
        if self.is_running(files) and not self._signal(pid, signal.SIGKILL):
            return
        if not self._wait_stopped(files, KILL_GRACE_SEC):
            raise RunError(f"プロセスを止められませんでした: pid={pid}")

    @staticmethod
    def _signal(pid: int, sig: signal.Signals) -> bool:
        """プロセスグループにシグナルを送る。既に居なければ False。"""
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            return False
        except PermissionError as e:
            raise RunError(f"プロセスを止める権限がありません: pid={pid} ({e})") from e
        return True

    def _wait_stopped(self, files: RunFiles, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while self.is_running(files):
            if time.monotonic() >= deadline:
                return False
            time.sleep(STOP_POLL_SEC)
        return True

    def _reap(self) -> None:
        """自分が起動して終了した子を回収する（放置するとゾンビが残る）。"""
        for pid, child in list(self._children.items()):
            if child.poll() is not None:
                del self._children[pid]
