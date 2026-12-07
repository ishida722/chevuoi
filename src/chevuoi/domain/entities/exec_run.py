from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict

from chevuoi.domain.exceptions import WorkflowCommandError

# MCP の start / vuoi exec でワークフローに渡せる、テストゲート以外のコマンドの種類。
# ワークフローの設定 "<種類>_commands"（プロジェクトのタグ → コマンドの表。config.toml の
# [workflow_defaults.<種類>_commands]）に、この実行のプロジェクトの分として差し込む。
# 設定に登録していないプロジェクトでも、網羅確認などの工程を有効にできるようにするため
WorkflowCommandKind = Literal["coverage", "mutation", "e2e", "repro"]
WORKFLOW_COMMAND_KINDS: tuple[str, ...] = get_args(WorkflowCommandKind)


def workflow_command_setting(kind: str) -> str:
    """種類に対応するワークフローの設定名（例: coverage → coverage_commands）。"""
    return f"{kind}_commands"


def validate_workflow_commands(commands: Mapping[str, str]) -> dict[str, str]:
    """種類が既知で、コマンドが空でないことを確かめる。不正なら WorkflowCommandError。

    綴り違いの種類を黙って捨てると、渡したつもりの工程が飛ばされる。
    """
    validated: dict[str, str] = {}
    for kind, command in commands.items():
        if kind not in WORKFLOW_COMMAND_KINDS:
            raise WorkflowCommandError(
                f"コマンドの種類 {kind!r} は無効です（指定できる種類: {', '.join(WORKFLOW_COMMAND_KINDS)}）"
            )
        if not isinstance(command, str) or not command.strip():
            raise WorkflowCommandError(f"{kind} のコマンドが空です")
        validated[kind] = command
    return validated

# ワークフローの工程（LangGraph のノード）を始めたときに、ホストがログへ出す行の目印。
# 書くのは LangGraphExecutor、読むのは RunStore（status の現在の工程）。
# ログの書式（LOG_FORMAT）の行頭の日付時刻を、工程の開始時刻として読む
STEP_LOG_MARKER = "工程開始: "


class RunStep(BaseModel):
    """実行中の工程。ログの最後の「工程開始」の行から読む。"""

    model_config = ConfigDict(frozen=True)

    name: str  # ノード名。ワークフローがラベルを付けていれば「ノード名（ラベル）」
    started_at: datetime


class RunFiles(BaseModel):
    """1 回の実行に付随するファイル。どれも作業ツリーの外に置く。"""

    model_config = ConfigDict(frozen=True)

    brief: Path  # ワークフローに渡すブリーフ
    result: Path  # vuoi exec が書き出す結果の JSON
    log: Path  # vuoi exec の標準出力・標準エラー
    # vuoi exec が生きている間、排他ロックが保持されるファイル。生存の判定に使う
    # （pid だけでは、終了後に別のプロセスへ再利用された場合を見分けられない）
    lock: Path


class ExecRun(BaseModel):
    """バックグラウンドで起動した vuoi exec の記録（MCP の start / status 用）。

    状態（実行中・終了）は持たない。状態はプロセスの生存と結果ファイルから
    その都度求める（記録を書き換えるのは pid の記入と取り消しのときだけ）。
    """

    run_id: str
    workflow: str
    workdir: Path  # 作業ツリーのルート
    started_at: datetime
    test_commands: list[str] = []
    # テストゲート以外のコマンド（種類 → コマンド）。WORKFLOW_COMMAND_KINDS を参照
    workflow_commands: dict[str, str] = {}
    changed_before: list[str] = []  # 開始時点の git status --porcelain
    pid: int | None = None  # プロセスグループ ID を兼ねる（停止に使う）
    cancelled_at: datetime | None = None
