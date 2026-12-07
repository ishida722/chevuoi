from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from pathlib import Path

from chevuoi.domain.entities.exec_run import RunFiles


class RunLauncher(ABC):
    """vuoi exec を別プロセスで起動・監視するポート。

    起動したプロセスは呼び出し元（MCP サーバー）が終了しても動き続ける。
    """

    @abstractmethod
    def launch(
        self,
        workflow: str,
        files: RunFiles,
        *,
        cwd: Path,
        test_commands: Sequence[str] = (),
        workflow_commands: Mapping[str, str] | None = None,
    ) -> int:
        """起動して pid を返す。起動できなければ RunLaunchError。

        workflow_commands: テストゲート以外のコマンド（種類 → コマンド）。vuoi exec に渡す。
        """

    @abstractmethod
    def is_running(self, files: RunFiles) -> bool:
        """起動したプロセスがまだ動いているか。

        pid では判定しない（終了後に pid が別のプロセスへ再利用されると誤判定するため）。
        """

    @abstractmethod
    def terminate(self, pid: int, files: RunFiles) -> None:
        """プロセス（とその子プロセス）を止め、止まったことを確かめてから戻る。

        既に終了していれば何もしない。止められなければ RunError。
        """
