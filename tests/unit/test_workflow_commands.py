"""テストゲート以外のコマンド（coverage / mutation / e2e / repro）の受け渡しと、
ワークフローが飛ばした工程（skipped）の返し方の仕様。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from vuoi_sdk import END, START, BaseState, StateGraph

from chevuoi.application.usecases.exec_usecase import ExecOutcome, ExecUsecase
from chevuoi.application.usecases.workflow_registry import WorkflowRegistry
from chevuoi.domain.entities.exec_run import (
    WORKFLOW_COMMAND_KINDS,
    validate_workflow_commands,
)
from chevuoi.domain.entities.workflow_meta import WorkflowMeta
from chevuoi.domain.exceptions import WorkflowCommandError, WorkflowNotFound
from chevuoi.domain.ports.workflow_loader import LoadedWorkflow, WorkflowLoader
from chevuoi.infrastructure.config.settings import AppConfig, ProjectConfig
from chevuoi.infrastructure.runs.subprocess_run_launcher import SubprocessRunLauncher
from chevuoi.infrastructure.workflows.langgraph_executor import LangGraphExecutor
from chevuoi.interfaces.cli.commands.exec_command import parse_workflow_commands
from chevuoi.interfaces.mcp.server import build_server
from tests.integration.test_run_launcher import make_files
from tests.unit.fakes import make_config
from tests.unit.test_exec import (
    ROOT,
    FakeExecUsecase,
    FakeInspector,
    run_cli,
    simple_graph,
)
from tests.unit.test_exec_run import make_usecase as make_run_usecase
from tests.unit.test_run_workflow_usecase import FakeScanner, make_meta


class SettingsRecordingLoader(WorkflowLoader):
    """読み込んだ時点の workflow_defaults を記録する。

    実物の PythonWorkflowLoader も、読み込み（build）の時点の設定を ctx.settings に固定する。
    """

    def __init__(self, config: AppConfig, graph: LoadedWorkflow) -> None:
        self._config = config
        self._graph = graph
        self.seen: list[dict] = []

    def load(self, meta: WorkflowMeta) -> LoadedWorkflow:
        self.seen.append(json.loads(json.dumps(self._config.workflow_defaults)))
        return self._graph


def exec_usecase(graph=None, *, projects=None, defaults=None):
    config = make_config(projects=projects or {}, workflow_defaults=defaults or {})
    loader = SettingsRecordingLoader(config, graph or simple_graph(lambda s: {}))
    registry = WorkflowRegistry(FakeScanner({"rec": make_meta("rec")}), loader)
    inspector = FakeInspector()
    return ExecUsecase(registry, LangGraphExecutor(), inspector, config), loader, inspector


class TestValidate:
    def test_known_kinds(self):
        assert WORKFLOW_COMMAND_KINDS == ("coverage", "mutation", "e2e", "repro")
        commands = {"coverage": "a", "mutation": "b", "e2e": "c", "repro": "d {tests}"}
        assert validate_workflow_commands(commands) == commands

    def test_unknown_kind_is_rejected(self):
        """綴り違いを黙って捨てると、渡したつもりの工程が飛ばされる。"""
        with pytest.raises(WorkflowCommandError, match="coverag"):
            validate_workflow_commands({"coverag": "x"})

    @pytest.mark.parametrize("command", ["", "   "])
    def test_empty_command_is_rejected(self, command):
        with pytest.raises(WorkflowCommandError, match="空"):
            validate_workflow_commands({"coverage": command})


class TestExecUsecaseInjection:
    def test_commands_are_injected_for_unregistered_project_before_loading(self):
        """未登録のプロジェクトでは、作業ツリー本体のディレクトリ名をタグとして差し込む
        （ワークフローの ctx.project.name と同じ値）。"""
        usecase, loader, _ = exec_usecase(
            defaults={"coverage_commands": {"other": "keep"}, "unrelated": 1}
        )

        outcome = usecase.execute(
            "rec",
            "x",
            cwd=ROOT,
            test_commands=["pytest -q"],
            workflow_commands={"coverage": "cov", "repro": "pytest {tests}"},
        )

        assert loader.seen == [
            {
                "coverage_commands": {"other": "keep", "repo": "cov"},
                "repro_commands": {"repo": "pytest {tests}"},
                "unrelated": 1,
            }
        ]
        assert outcome.workflow_commands == {"coverage": "cov", "repro": "pytest {tests}"}

    def test_registered_project_uses_its_tag_and_overrides_config(self):
        projects = {"app": ProjectConfig(path=ROOT, test_commands=["pytest"])}
        usecase, loader, _ = exec_usecase(
            projects=projects, defaults={"mutation_commands": {"app": "old"}}
        )

        usecase.execute("rec", "x", cwd=ROOT, workflow_commands={"mutation": "new"})

        assert loader.seen[0]["mutation_commands"] == {"app": "new"}

    def test_without_commands_settings_are_untouched(self):
        usecase, loader, _ = exec_usecase(defaults={"coverage_commands": {"app": "x"}})
        usecase.execute("rec", "x", cwd=ROOT)
        assert loader.seen == [{"coverage_commands": {"app": "x"}}]

    def test_invalid_commands_fail_before_touching_workspace(self):
        usecase, loader, inspector = exec_usecase()
        with pytest.raises(WorkflowCommandError):
            usecase.execute("rec", "x", cwd=ROOT, workflow_commands={"lint": "ruff"})
        assert inspector.located == [] and loader.seen == []

    def test_unknown_workflow_fails_before_touching_workspace(self):
        usecase, loader, inspector = exec_usecase()
        with pytest.raises(WorkflowNotFound):
            usecase.execute("nope", "x", cwd=ROOT, workflow_commands={"coverage": "c"})
        assert inspector.located == [] and loader.seen == []


class TestSkipped:
    class State(BaseState, total=False):
        skipped: object

    def run_with(self, value: object) -> ExecOutcome:
        g = StateGraph(self.State)
        g.add_node("work", lambda s: {"skipped": value})
        g.add_edge(START, "work")
        g.add_edge("work", END)
        usecase, _, _ = exec_usecase(LoadedWorkflow(name="rec", graph=g.compile()))
        return usecase.execute("rec", "x", cwd=ROOT)

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (["網羅確認: 未登録", "  ", "E2E: 未登録 "], ["網羅確認: 未登録", "E2E: 未登録"]),
            ("網羅確認: 未登録\n\nE2E: 未登録\n", ["網羅確認: 未登録", "E2E: 未登録"]),
            (None, []),
            ([], []),
            ({"bad": "type"}, []),  # 型が違えば読み飛ばす（結果そのものは返す）
        ],
    )
    def test_state_skipped_reaches_the_outcome(self, value, expected):
        outcome = self.run_with(value)
        assert outcome.status == "done"
        assert outcome.skipped == expected

    def test_cli_prints_skipped_steps(self, tmp_path, capsys):
        brief = tmp_path / "brief.md"
        brief.write_text("x", encoding="utf-8")
        usecase = FakeExecUsecase(
            ExecOutcome(status="done", workflow="dev", skipped=["網羅確認: コマンドが未登録"])
        )
        assert run_cli(["exec", "dev", "--brief", str(brief)], usecase) == 0
        assert "飛ばした工程 (1 件):\n  - 網羅確認: コマンドが未登録" in capsys.readouterr().out


class TestCli:
    def test_workflow_commands_are_parsed_and_passed(self, tmp_path):
        brief = tmp_path / "brief.md"
        brief.write_text("x", encoding="utf-8")
        usecase = FakeExecUsecase(ExecOutcome(status="done", workflow="dev"))

        code = run_cli(
            [
                "exec", "dev", "--brief", str(brief),
                "--workflow-command", "coverage=uv run pytest --cov=a --cov-fail-under=100",
                "--workflow-command", "repro=pytest {tests}",
            ],
            usecase,
        )

        assert code == 0
        assert usecase.calls[0]["workflow_commands"] == {
            "coverage": "uv run pytest --cov=a --cov-fail-under=100",
            "repro": "pytest {tests}",
        }

    def test_malformed_option_is_an_error_without_running(self, tmp_path):
        brief = tmp_path / "brief.md"
        brief.write_text("x", encoding="utf-8")
        usecase = FakeExecUsecase(ExecOutcome(status="done", workflow="dev"))
        out = tmp_path / "r.json"

        code = run_cli(
            ["exec", "dev", "--brief", str(brief), "--json", str(out), "--workflow-command", "cov"],
            usecase,
        )

        assert code == 1
        assert usecase.calls == []
        assert "種類=コマンド" in json.loads(out.read_text(encoding="utf-8"))["error"]

    @pytest.mark.parametrize(
        ("values", "expected"),
        [
            ([], {}),
            (["coverage=a=b"], {"coverage": "a=b"}),  # 最初の = で分ける
            ([" e2e =make e2e"], {"e2e": "make e2e"}),
        ],
    )
    def test_parse(self, values, expected):
        assert parse_workflow_commands(values) == expected

    @pytest.mark.parametrize("values", [["coverage"], ["=x"], ["coverage=a", "coverage=b"]])
    def test_parse_rejects(self, values):
        with pytest.raises(ValueError):
            parse_workflow_commands(values)


class TestStartAndLauncher:
    def test_start_records_and_passes_commands(self, tmp_path):
        usecase, store, launcher = make_run_usecase(tmp_path)

        status = usecase.start("dev", "x", workdir=ROOT, workflow_commands={"e2e": "make e2e"})

        assert launcher.workflow_commands == [{"e2e": "make e2e"}]
        assert store.get(status.run_id).workflow_commands == {"e2e": "make e2e"}

    def test_start_rejects_invalid_commands_without_launching(self, tmp_path):
        usecase, store, launcher = make_run_usecase(tmp_path)
        with pytest.raises(WorkflowCommandError):
            usecase.start("dev", "x", workdir=ROOT, workflow_commands={"lint": "x"})
        assert launcher.launched == [] and store.list() == []

    def test_launcher_passes_commands_to_vuoi_exec(self):
        cmd = SubprocessRunLauncher(Path("/c.toml")).command(
            "dev", make_files(Path("/r")), ["pytest"], {"coverage": "cov run", "repro": "t {tests}"}
        )
        assert cmd[0] == sys.executable
        assert cmd[-6:] == [
            "--test-command", "pytest",
            "--workflow-command", "coverage=cov run",
            "--workflow-command", "repro=t {tests}",
        ]


class TestMcpStart:
    def test_start_tool_accepts_workflow_commands(self, tmp_path):
        usecase, _, launcher = make_run_usecase(tmp_path)
        server = build_server(usecase)

        asyncio.run(
            server.call_tool(
                "start",
                {
                    "workflow": "dev",
                    "brief": "x",
                    "workdir": str(ROOT),
                    "workflow_commands": {"coverage": "cov", "mutation": "mut"},
                },
            )
        )

        assert launcher.workflow_commands == [{"coverage": "cov", "mutation": "mut"}]

    def test_start_tool_schema_lists_the_kinds(self, tmp_path):
        usecase, _, _ = make_run_usecase(tmp_path)
        tools = asyncio.run(build_server(usecase).list_tools())
        start = next(t for t in tools if t.name == "start")
        schema = json.dumps(start.input_schema, ensure_ascii=False)
        for kind in WORKFLOW_COMMAND_KINDS:
            assert f'"{kind}"' in schema

    def test_unknown_kind_is_rejected_by_the_tool(self, tmp_path):
        usecase, _, launcher = make_run_usecase(tmp_path)
        with pytest.raises(ToolError):
            asyncio.run(
                build_server(usecase).call_tool(
                    "start",
                    {
                        "workflow": "dev",
                        "brief": "x",
                        "workdir": str(ROOT),
                        "workflow_commands": {"lint": "ruff"},
                    },
                )
            )
        assert launcher.launched == []
