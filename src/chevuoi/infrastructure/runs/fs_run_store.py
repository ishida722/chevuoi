from __future__ import annotations

import logging
import os
import re
from collections import deque
from datetime import datetime
from pathlib import Path

from injector import inject
from pydantic import ValidationError

from chevuoi.domain.entities.exec_run import STEP_LOG_MARKER, ExecRun, RunFiles, RunStep
from chevuoi.domain.exceptions import RunError, RunNotFound
from chevuoi.domain.ports.run_store import RunStore
from chevuoi.infrastructure.config.settings import AppConfig

logger = logging.getLogger(__name__)

RECORD = "run.json"

# 「工程開始」の行。書式は LOG_FORMAT（"%(asctime)s %(levelname)s %(name)s: %(message)s"）で、
# asctime はローカル時刻の "YYYY-MM-DD HH:MM:SS,mmm"
_STEP_LINE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3}) \S+ \S+: "
    + re.escape(STEP_LOG_MARKER)
    + r"(.+?)\s*$"
)


class FsRunStore(RunStore):
    """runs_dir/<run_id>/ に記録・ブリーフ・結果・ログを置く。

    作業ツリーの外に置くので、ワークフローの変更（changed_files）に混ざらない。
    """

    @inject
    def __init__(self, config: AppConfig) -> None:
        self._root = config.runs_dir

    def create(self, run: ExecRun, brief: str) -> RunFiles:
        directory = self._dir(run.run_id)
        try:
            directory.mkdir(parents=True, exist_ok=False)
            files = self.files(run.run_id)
            files.brief.write_text(brief, encoding="utf-8")
        except OSError as e:
            raise RunError(f"実行記録を作成できません（{directory}）: {e}") from e
        self.save(run)
        return files

    def save(self, run: ExecRun) -> None:
        path = self._dir(run.run_id) / RECORD
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(run.model_dump_json(indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, path)
        except OSError as e:
            raise RunError(f"実行記録を保存できません（{path}）: {e}") from e

    def get(self, run_id: str) -> ExecRun:
        # run_id は外部（MCP の引数）から来るので、runs_dir の外を指せないようにする
        if not run_id or "/" in run_id or "\\" in run_id or run_id.startswith("."):
            raise RunNotFound(f"実行記録がありません: {run_id}")
        path = self._dir(run_id) / RECORD
        try:
            return ExecRun.model_validate_json(path.read_text(encoding="utf-8"))
        except FileNotFoundError as e:
            raise RunNotFound(f"実行記録がありません: {run_id}") from e
        except (OSError, ValidationError) as e:
            raise RunError(f"実行記録を読めません（{path}）: {e}") from e

    def list(self) -> list[ExecRun]:
        if not self._root.is_dir():
            return []
        runs: list[ExecRun] = []
        for record in self._root.glob(f"*/{RECORD}"):
            try:
                runs.append(ExecRun.model_validate_json(record.read_text(encoding="utf-8")))
            except (OSError, ValidationError) as e:
                logger.warning("実行記録を読めないため飛ばします: %s (%s)", record, e)
        return runs

    def files(self, run_id: str) -> RunFiles:
        directory = self._dir(run_id)
        return RunFiles(
            brief=directory / "brief.md",
            result=directory / "result.json",
            log=directory / "exec.log",
            lock=directory / "exec.lock",
        )

    def read_result(self, run_id: str) -> str | None:
        try:
            return self.files(run_id).result.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise RunError(f"結果を読めません: {e}") from e

    def log_tail(self, run_id: str, lines: int) -> str:
        try:
            with self.files(run_id).log.open(encoding="utf-8", errors="replace") as f:
                return "".join(deque(f, maxlen=lines)).rstrip("\n")
        except OSError:
            return ""

    def current_step(self, run_id: str) -> RunStep | None:
        """ログを先頭から読み、最後の「工程開始」の行を返す。

        工程の行はラン 1 回で数十行なので、末尾の数行（log_tail）では取りこぼす。
        ファイル全体を 1 行ずつ読み、最後に一致した行だけを残す。
        """
        last: re.Match[str] | None = None
        try:
            with self.files(run_id).log.open(encoding="utf-8", errors="replace") as f:
                for line in f:
                    if STEP_LOG_MARKER in line and (m := _STEP_LINE.match(line)):
                        last = m
        except OSError:
            return None
        if last is None:
            return None
        stamp, millis, name = last.groups()
        # ログの時刻はローカル時刻（タイムゾーンなし）。astimezone で現在の地域の時差を付ける
        started = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(
            microsecond=int(millis) * 1000
        )
        return RunStep(name=name, started_at=started.astimezone())

    def _dir(self, run_id: str) -> Path:
        return self._root / run_id
