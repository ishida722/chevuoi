from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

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
    changed_before: list[str] = []  # 開始時点の git status --porcelain
    pid: int | None = None  # プロセスグループ ID を兼ねる（停止に使う）
    cancelled_at: datetime | None = None
