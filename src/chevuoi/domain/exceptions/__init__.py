class ChevuoiError(Exception):
    """chevuoi のドメイン例外の基底。"""


class ClaimError(ChevuoiError):
    """カードのクレーム操作に失敗した。"""


class ProjectNotFoundError(ChevuoiError):
    """タグに対応するプロジェクトが対応表に無い。"""


class ProjectNotResolvedError(ChevuoiError):
    """未解決のプロジェクトのリポジトリを参照しようとした（is_null の判定漏れ）。"""


class WorktreeError(ChevuoiError):
    """git worktree の操作に失敗した。"""


class CardIssueError(ChevuoiError):
    """カードの発行に失敗した（Inbox 未設定・API エラーなど）。"""


class ReviewRequestError(ChevuoiError):
    """レビュー依頼中の PR の取得に失敗した（gh の実行失敗・出力の解釈失敗など）。"""


class WorkflowError(ChevuoiError):
    """ワークフローのロード・設定に失敗した。"""


class WorkflowNotFound(WorkflowError):
    """条件に合うワークフローが存在しない。"""


class WorkflowCommandError(WorkflowError):
    """ワークフローに渡す追加のコマンド（coverage など）の指定が不正。"""


class AmbiguousSelection(WorkflowError):
    """候補が 1 件に定まらない。silent fallback はしない（仕様 §7）。"""


class TriageError(ChevuoiError):
    """トリアージ対象カードの取得・更新に失敗した（Inbox 未設定・API エラーなど）。"""


class WorkspaceError(ChevuoiError):
    """作業ツリー（vuoi exec の実行場所）を git リポジトリとして扱えない。"""


class RunError(ChevuoiError):
    """バックグラウンド実行（MCP の start / status）の操作に失敗した。"""


class RunNotFound(RunError):
    """指定した run_id の実行記録が無い。"""


class RunConflict(RunError):
    """同じ作業ツリーで別の実行が動いている。"""


class RunLaunchError(RunError):
    """vuoi exec のプロセスを起動できなかった。"""
