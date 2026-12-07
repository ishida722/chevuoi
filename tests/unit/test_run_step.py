"""実行中の工程（工程開始のログ → status の current_step）の仕様。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pytest

from vuoi_sdk import END, START, STEP_LABEL_KEY, BaseState, StateGraph

from chevuoi.domain.entities.exec_run import STEP_LOG_MARKER
from chevuoi.domain.ports.workflow_loader import LoadedWorkflow
from chevuoi.infrastructure.runs.fs_run_store import FsRunStore
from chevuoi.infrastructure.workflows.langgraph_executor import LangGraphExecutor, step_name
from chevuoi.interfaces.cli.main import LOG_FORMAT
from tests.unit.fakes import make_config
from tests.unit.test_exec import ROOT
from tests.unit.test_exec_run import finish, make_usecase

EXECUTOR_LOGGER = "chevuoi.infrastructure.workflows.langgraph_executor"


class State(BaseState):
    trail: list[str]


def chain(*names: str, labels: dict[str, str] | None = None) -> LoadedWorkflow:
    """names の順に 1 本道でつないだグラフ。各ノードは trail に自分の名前を足す。"""
    g = StateGraph(State)
    for name in names:
        metadata = {STEP_LABEL_KEY: labels[name]} if labels and name in labels else None
        g.add_node(
            name,
            lambda s, name=name: {"trail": [*s.get("trail", []), name]},
            metadata=metadata,
        )
    for a, b in zip((START, *names), (*names, END)):
        g.add_edge(a, b)
    return LoadedWorkflow(name="chain", graph=g.compile(name="chain"))


def step_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage().removeprefix(STEP_LOG_MARKER)
        for r in caplog.records
        if r.name == EXECUTOR_LOGGER and r.getMessage().startswith(STEP_LOG_MARKER)
    ]


class TestExecutorLogsSteps:
    def test_logs_each_step_in_order_and_keeps_final_state(self, caplog):
        caplog.set_level(logging.INFO, logger=EXECUTOR_LOGGER)

        result = LangGraphExecutor().execute(chain("plan", "gate", "review"), "")

        assert step_lines(caplog) == ["plan", "gate", "review"]
        # stream に変えても最終の state は invoke と同じ（全ノードの更新が載る）
        assert result.state["trail"] == ["plan", "gate", "review"]

    def test_label_is_appended_to_node_name(self, caplog):
        caplog.set_level(logging.INFO, logger=EXECUTOR_LOGGER)

        LangGraphExecutor().execute(
            chain("a", "exception__review", labels={"exception__review": "観点「例外」のレビュー"}),
            "",
        )

        assert step_lines(caplog) == ["a", "exception__review（観点「例外」のレビュー）"]

    def test_failing_step_is_the_last_logged_step(self, caplog):
        """落ちた工程がログの最後に残るので、どこで止まったかを status から読める。"""
        caplog.set_level(logging.INFO, logger=EXECUTOR_LOGGER)
        g = StateGraph(State)
        g.add_node("ok", lambda s: {})
        g.add_node("boom", lambda s: (_ for _ in ()).throw(RuntimeError("x")))
        g.add_edge(START, "ok")
        g.add_edge("ok", "boom")
        g.add_edge("boom", END)

        with pytest.raises(RuntimeError):
            LangGraphExecutor().execute(LoadedWorkflow(name="w", graph=g.compile()), "")

        assert step_lines(caplog) == ["ok", "boom"]


class TestStepName:
    @pytest.mark.parametrize(
        ("task", "expected"),
        [
            ({"name": "plan"}, "plan"),
            ({"name": "plan", "metadata": None}, "plan"),
            ({"name": "plan", "metadata": {}}, "plan"),
            ({"name": "plan", "metadata": {STEP_LABEL_KEY: ""}}, "plan"),
            ({"name": "plan", "metadata": {"other": "x"}}, "plan"),
            ({"name": "plan", "metadata": {STEP_LABEL_KEY: "実装"}}, "plan（実装）"),
            # 改行を含むラベルは 1 行に寄せる（ログの 1 行から読めなくならないように）
            ({"name": "plan", "metadata": {STEP_LABEL_KEY: "設計\n実装 "}}, "plan（設計 実装）"),
        ],
    )
    def test_step_name(self, task, expected):
        assert step_name(task) == expected


def log_line(when: datetime, message: str, *, name: str = EXECUTOR_LOGGER) -> str:
    return f"{when:%Y-%m-%d %H:%M:%S},{when.microsecond // 1000:03d} INFO {name}: {message}\n"


class TestCurrentStep:
    def store_with_log(self, tmp_path, text: str | None) -> FsRunStore:
        store = FsRunStore(make_config(runs_dir=tmp_path / "runs"))
        store.files("r").log.parent.mkdir(parents=True)
        if text is not None:
            store.files("r").log.write_text(text, encoding="utf-8")
        return store

    def test_returns_last_step_and_its_start_time(self, tmp_path):
        t0 = datetime(2026, 12, 7, 10, 0, 0, 120000)
        t1 = t0 + timedelta(minutes=3, milliseconds=5)
        store = self.store_with_log(
            tmp_path,
            log_line(t0, f"{STEP_LOG_MARKER}plan")
            + log_line(t0, "claude 実行: ok=True", name="vuoi.workflows.runner")
            + log_line(t1, f"{STEP_LOG_MARKER}exception__review（観点「例外」のレビュー）")
            + log_line(t1, "claude 実行: ok=True", name="vuoi.workflows.runner"),
        )

        step = store.current_step("r")

        assert step is not None
        assert step.name == "exception__review（観点「例外」のレビュー）"
        # ログの時刻はローカル時刻として読む（ミリ秒まで）
        assert step.started_at == t1.astimezone()

    @pytest.mark.parametrize(
        "text",
        [
            None,  # ログが無い
            "",
            "2026-12-07 10:00:00,000 INFO x: ワークフロー実行開始\n",
            # 目印が行頭の書式に続いていない（ツールの出力などに紛れた文字列）は拾わない
            f"Traceback: {STEP_LOG_MARKER}plan\n",
            f"{STEP_LOG_MARKER}plan\n",
        ],
    )
    def test_none_without_step_line(self, tmp_path, text):
        assert self.store_with_log(tmp_path, text).current_step("r") is None

    def test_reads_what_the_executor_wrote_with_the_cli_log_format(self, tmp_path):
        """書く側（executor + LOG_FORMAT）と読む側（FsRunStore）の書式が噛み合っている。"""
        store = self.store_with_log(tmp_path, None)
        handler = logging.FileHandler(store.files("r").log, encoding="utf-8")
        handler.setFormatter(logging.Formatter(LOG_FORMAT))
        logger = logging.getLogger(EXECUTOR_LOGGER)
        logger.addHandler(handler)
        previous = logger.level
        logger.setLevel(logging.INFO)
        try:
            before = datetime.now().astimezone().replace(microsecond=0)
            LangGraphExecutor().execute(chain("plan", "review", labels={"review": "レビュー"}), "")
        finally:
            logger.removeHandler(handler)
            logger.setLevel(previous)
            handler.close()

        step = store.current_step("r")

        assert step is not None
        assert step.name == "review（レビュー）"
        assert before <= step.started_at <= datetime.now().astimezone()


class TestStatusShowsStep:
    def test_running_shows_current_step_and_its_elapsed_time(self, tmp_path):
        usecase, store, _ = make_usecase(tmp_path)
        run_id = usecase.start("dev", "x", workdir=ROOT).run_id
        started = datetime.now() - timedelta(seconds=90)
        store.files(run_id).log.write_text(
            log_line(started - timedelta(minutes=5), f"{STEP_LOG_MARKER}plan")
            + log_line(started, f"{STEP_LOG_MARKER}code_review（/code-review）"),
            encoding="utf-8",
        )

        status = usecase.status(run_id)

        assert status.state == "running"
        assert status.current_step == "code_review（/code-review）"
        assert status.step_elapsed_sec is not None
        assert 90 <= status.step_elapsed_sec < 120

    def test_running_without_step_line_leaves_step_empty(self, tmp_path):
        usecase, _, _ = make_usecase(tmp_path)
        run_id = usecase.start("dev", "x", workdir=ROOT).run_id

        status = usecase.status(run_id)

        assert (status.current_step, status.step_elapsed_sec) == ("", None)

    def test_step_in_the_future_does_not_go_negative(self, tmp_path):
        usecase, store, _ = make_usecase(tmp_path)
        run_id = usecase.start("dev", "x", workdir=ROOT).run_id
        store.files(run_id).log.write_text(
            log_line(datetime.now() + timedelta(minutes=1), f"{STEP_LOG_MARKER}plan"),
            encoding="utf-8",
        )

        assert usecase.status(run_id).step_elapsed_sec == 0

    def test_finished_run_has_no_current_step(self, tmp_path):
        usecase, store, launcher = make_usecase(tmp_path)
        run_id = usecase.start("dev", "x", workdir=ROOT).run_id
        store.files(run_id).log.write_text(
            log_line(datetime.now(), f"{STEP_LOG_MARKER}summarize"), encoding="utf-8"
        )
        finish(store, run_id, launcher)

        status = usecase.status(run_id)

        assert status.state == "done"
        assert (status.current_step, status.step_elapsed_sec) == ("", None)
