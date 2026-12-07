from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage
from pydantic import ValidationError

from vuoi_sdk import (
    STEP_LABEL_KEY,
    ProjectInfo,
    Proposal,
    bind_has_changes,
    bind_project,
    bind_proposals,
    bind_workdir,
)

from chevuoi.domain.entities.exec_run import STEP_LOG_MARKER
from chevuoi.domain.entities.project import Project
from chevuoi.domain.entities.task_proposal import TaskProposal
from chevuoi.domain.ports.graph_executor import ExecutionResult, GraphExecutor
from chevuoi.domain.ports.workflow_loader import LoadedWorkflow

logger = logging.getLogger(__name__)


class LangGraphExecutor(GraphExecutor):
    """CompiledStateGraph を invoke する。初期 state は BaseState 契約に従い
    messages のみ渡す（拡張キーはワークフロー側が既定値を扱う）。
    workdir / project は SDK の ContextVar に束縛し、ワークフローは ctx.workdir / ctx.project で読む。
    差分の有無の判定（has_changes）も同じ流儀で束縛し、ワークフローは ctx.has_changes() で読む。
    ctx.propose の申告も同じ流儀で実行ごとに収集し、ExecutionResult.proposals へ写す。

    invoke ではなく stream で走らせ、工程（ノード）を始めるたびに「工程開始」をログへ出す。
    長いワークフローで、いまどの工程にいるかをログと MCP の status から読めるようにするため。
    最終の state は invoke と同じく、最後の values イベントの値を使う。
    """

    def execute(
        self,
        workflow: LoadedWorkflow,
        message: str,
        *,
        workdir: Path | None = None,
        project: Project | None = None,
        has_changes: Callable[[], bool] | None = None,
    ) -> ExecutionResult:
        initial = [HumanMessage(message)] if message else []
        sink: list[Proposal] = []
        with ExitStack() as stack:
            if workdir is not None:
                stack.enter_context(bind_workdir(workdir))
            if project is not None:
                stack.enter_context(bind_project(_to_info(project)))
            if has_changes is not None:
                stack.enter_context(bind_has_changes(has_changes))
            stack.enter_context(bind_proposals(sink))
            state = _stream(workflow, {"messages": initial})
        messages = state.get("messages", [])
        # グラフが追加したメッセージだけを出力とする（入力の echo を防ぐ）
        produced = messages[len(initial) :]
        output = str(produced[-1].content) if produced else ""
        return ExecutionResult(
            output=output,
            state=dict(state),
            blocked=str(state.get("blocked") or ""),
            summary=str(state.get("result") or output),
            proposals=_to_proposals(sink),
            skipped=_to_skipped(state.get("skipped")),
        )


def _stream(workflow: LoadedWorkflow, initial: dict[str, Any]) -> dict[str, Any]:
    """グラフを最後まで走らせ、最終の state を返す。工程の開始をログへ出す。

    tasks イベントは工程の開始（triggers を持つ）と終了（result / error を持つ）の 2 回届く。
    開始のほうだけを拾う。
    """
    state: dict[str, Any] = dict(initial)
    for mode, event in workflow.graph.stream(initial, stream_mode=["tasks", "values"]):
        if mode == "values":
            state = event
        elif "triggers" in event:
            logger.info("%s%s", STEP_LOG_MARKER, step_name(event))
    return state


def step_name(task: Mapping[str, Any]) -> str:
    """工程の開始イベントから、ログに出す工程名を作る。ラベルがあれば括弧で添える。"""
    name = str(task.get("name", ""))
    label = (task.get("metadata") or {}).get(STEP_LABEL_KEY)
    # ラベルに改行が入ると、ログの 1 行から工程名を読めなくなるので空白に寄せる
    label = " ".join(str(label).split()) if label else ""
    return f"{name}（{label}）" if label else name


def _to_skipped(value: object) -> list[str]:
    """state["skipped"] を 1 項目 1 行のリストにする。リストでも改行区切りの文字列でもよい。"""
    if not value:
        return []
    items = value.splitlines() if isinstance(value, str) else value
    if not isinstance(items, (list, tuple)):
        logger.warning("state['skipped'] の型が不正なので読み飛ばします: %r", type(value).__name__)
        return []
    return [text for item in items if (text := str(item).strip())]


def _to_info(project: Project) -> ProjectInfo:
    """ドメインの Project を SDK の契約型へ写す（SDK はホストに依存しない）。"""
    return ProjectInfo(
        name=project.tag.value,
        path=project.repo_path,
        test_commands=tuple(project.test_commands),
    )


def _to_proposals(sink: list[Proposal]) -> list[TaskProposal]:
    """SDK の Proposal をドメインの TaskProposal へ写す。検証に落ちた申告は警告して落とす。"""
    proposals: list[TaskProposal] = []
    for p in sink:
        try:
            proposals.append(
                TaskProposal(title=p.title, body=p.body, kind=p.kind, evidence=p.evidence)
            )
        except ValidationError as e:
            logger.warning("不正な proposal を捨てます: %r (%s)", p.title, e.errors()[0]["msg"])
    return proposals
