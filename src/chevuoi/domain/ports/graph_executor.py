from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from chevuoi.domain.entities.project import Project
from chevuoi.domain.entities.task_proposal import TaskProposal
from chevuoi.domain.ports.workflow_loader import LoadedWorkflow


class ExecutionResult(BaseModel):
    """グラフ実行の結果。最終 state はワークフロー固有なので素通しする。

    blocked / summary はワークフロー契約の推奨キー（state["blocked"] / state["result"]）。
    ホストの終端処理はこの 2 つと差分の有無だけを見る。
    """

    output: str  # グラフが追加した最後のメッセージ本文（無ければ空文字）
    state: dict[str, Any]
    blocked: str = ""
    summary: str = ""
    proposals: list[TaskProposal] = []  # ワークフローが ctx.propose で申告した追加タスク
    # ワークフローが飛ばした工程（state["skipped"]。1 項目 1 工程で、理由を添える）
    skipped: list[str] = []


class GraphExecutor(ABC):
    """コンパイル済みグラフの実行。実体（CompiledStateGraph）の操作は
    インフラ層に閉じ込める（設計ドキュメント: LoadedWorkflow.graph は不透明）。
    """

    @abstractmethod
    def execute(
        self,
        workflow: LoadedWorkflow,
        message: str,
        *,
        workdir: Path | None = None,
        project: Project | None = None,
        has_changes: Callable[[], bool] | None = None,
    ) -> ExecutionResult:
        """has_changes: 成果となる変更があるかの判定。ワークフローは ctx.has_changes()
        で読む。ホストが終端処理に使うのと同じ判定を渡すこと（同じ事実を見せるため）。
        渡さない実行では、ワークフロー側が「変更あり」として扱う。"""
