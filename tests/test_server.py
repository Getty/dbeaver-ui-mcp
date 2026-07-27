"""End-to-End-Tests über einen In-Memory-MCP-Client.

Statt echte Programme aufzurufen, kommt ein Platzhalter zum Einsatz, der seine
Argumente protokolliert. Damit lässt sich der vollständige Weg prüfen —
Werkzeugaufruf, Verbindungsauflösung, SQL-Erzeugung, Kommandozeilenaufbau —
und zwar plattformunabhängig, ohne Windows, DBeaver oder dbvr.
"""

from __future__ import annotations

import json
import stat
import sys

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from dbeaver_ui_mcp import server
from dbeaver_ui_mcp.config import Settings

from .test_workspace import SAMPLE, make_workspace

# Ein Platzhalter, der seine Argumente nach $FAKE_LOG schreibt und sich
# beendet — so wie dbeaverc es tut, wenn DBeaver bereits läuft.
FAKE_BODY = """\
import json, os, sys
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
sys.stdout.write({stdout!r})
sys.exit({exit_code})
"""


def make_fake_executable(tmp_path, name, stdout="", exit_code=0):
    """Legt ein ausführbares Platzhalterprogramm an.

    Windows wertet keine Shebang-Zeile aus, deshalb kommt dort ein
    ``.cmd``-Wrapper zum Einsatz, der den Python-Interpreter aufruft. Unter
    POSIX genügt das Skript mit Shebang.
    """
    body = FAKE_BODY.format(stdout=stdout, exit_code=exit_code)

    if sys.platform == "win32":
        script = tmp_path / f"{name}.py"
        script.write_text(body, encoding="utf-8")

        launcher = tmp_path / f"{name}.cmd"
        launcher.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8"
        )
        return launcher

    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IRUSR)
    return path


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Baut eine vollständige Testumgebung und verdrahtet den Server damit."""
    log = tmp_path / "calls.log"
    monkeypatch.setenv("FAKE_LOG", str(log))

    settings = Settings()
    settings.workspace = make_workspace(tmp_path, {"General": SAMPLE})
    settings.dbeaver_path = make_fake_executable(tmp_path, "dbeaverc")
    settings.dbvr_path = make_fake_executable(
        tmp_path, "dbvr", stdout=json.dumps([{"id": 4711, "total": 99}])
    )
    settings.scratch_dir = tmp_path / "scratch"
    settings.allow_autoexecute = False  # Keine Tastatureingaben im Test.
    settings.read_only = True

    server.configure(settings)

    class Env:
        def __init__(self):
            self.settings = settings
            self.log = log

        def calls(self):
            if not self.log.exists():
                return []
            return [json.loads(line) for line in self.log.read_text().splitlines()]

        def last_call(self):
            calls = self.calls()
            return calls[-1] if calls else None

    return Env()


async def call(tool: str, **kwargs):
    """Ruft ein Werkzeug über einen echten MCP-Client auf."""
    async with Client(server.mcp) as client:
        result = await client.call_tool(tool, kwargs)
        return result.data


class TestStatus:
    async def test_reports_found_installation(self, env):
        status = await call("dbeaver_status")
        assert status["connection_count"] == 2
        assert status["read_only"] is True
        assert "missing" not in status

    async def test_reports_missing_pieces(self, env, tmp_path):
        env.settings.dbvr_path = tmp_path / "gibtsnicht"
        status = await call("dbeaver_status")
        assert any("dbvr" in m for m in status["missing"])


class TestListConnections:
    async def test_lists_all(self, env):
        result = await call("db_list_connections")
        assert result["count"] == 2
        names = {c["name"] for c in result["connections"]}
        assert names == {"Produktion Readonly", "Legacy MySQL"}

    async def test_filter(self, env):
        result = await call("db_list_connections", name_contains="legacy")
        assert result["count"] == 1

    async def test_exposes_id_for_disambiguation(self, env):
        result = await call("db_list_connections")
        assert all("id" in c for c in result["connections"])


class TestOpenTable:
    async def test_builds_correct_command_line(self, env):
        result = await call(
            "dbeaver_open_table",
            connection="Produktion Readonly",
            table="orders",
            schema="public",
            where="id = 4711",
        )
        assert result["opened"] is True

        args = env.last_call()
        assert "-reuseWorkspace" in args
        assert "-bringToFront" in args

        # Die Verbindung wird über die ID adressiert, nicht über den Namen.
        con = args[args.index("-con") + 1]
        assert "id=postgres-jdbc-abc123" in con
        assert "create=false" in con

        # Und die erzeugte Datei wird übergeben.
        sql_file = args[args.index("-f") + 1]
        assert sql_file.endswith(".sql")

    async def test_generated_sql_is_written_to_file(self, env):
        result = await call(
            "dbeaver_open_table",
            connection="Produktion Readonly",
            table="orders",
            schema="public",
            where="id = 4711",
            order_by="created_at DESC",
        )
        from pathlib import Path

        content = Path(result["file"]).read_text(encoding="utf-8-sig")
        assert 'FROM "public"."orders"' in content
        assert "WHERE id = 4711" in content
        assert "ORDER BY created_at DESC" in content

    async def test_dialect_aware_quoting(self, env):
        result = await call(
            "dbeaver_open_table", connection="Legacy MySQL", table="orders", schema="old"
        )
        assert "`old`.`orders`" in result["sql"]

    async def test_default_limit_applied(self, env):
        result = await call(
            "dbeaver_open_table", connection="Produktion Readonly", table="orders"
        )
        assert f"LIMIT {env.settings.default_limit}" in result["sql"]

    async def test_limit_zero_removes_clause(self, env):
        result = await call(
            "dbeaver_open_table", connection="Produktion Readonly", table="orders", limit=0
        )
        assert "LIMIT" not in result["sql"]

    async def test_unknown_connection_is_a_tool_error(self, env):
        with pytest.raises(ToolError):
            await call("dbeaver_open_table", connection="Gibt es nicht", table="orders")

    async def test_autoexecute_disabled_is_reported(self, env):
        result = await call(
            "dbeaver_open_table", connection="Produktion Readonly", table="orders"
        )
        assert result["executed"] is False
        assert "hint" in result


class TestOpenQuery:
    async def test_opens_and_reports(self, env):
        result = await call(
            "dbeaver_open_query",
            connection="Produktion Readonly",
            sql="SELECT * FROM orders WHERE id = 1",
            title="bestellung-1",
        )
        assert result["opened"] is True
        assert result["file"].endswith("bestellung-1.sql")

    async def test_read_only_guard_blocks_writes(self, env):
        with pytest.raises(ToolError, match="[Rr]ead-only"):
            await call(
                "dbeaver_open_query",
                connection="Produktion Readonly",
                sql="DELETE FROM orders",
            )

    async def test_nothing_is_opened_when_guard_rejects(self, env):
        with pytest.raises(ToolError):
            await call(
                "dbeaver_open_query",
                connection="Produktion Readonly",
                sql="DROP TABLE orders",
            )
        # Der Platzhalter darf gar nicht erst aufgerufen worden sein.
        assert env.calls() == []

    async def test_write_allowed_when_read_only_off(self, env):
        env.settings.read_only = False
        result = await call(
            "dbeaver_open_query",
            connection="Produktion Readonly",
            sql="DELETE FROM orders WHERE id = 1",
        )
        assert result["opened"] is True


class TestOpenConsole:
    async def test_passes_open_console_flag(self, env):
        await call("dbeaver_open_console", connection="Produktion Readonly")
        con = env.last_call()[env.last_call().index("-con") + 1]
        assert "openConsole=true" in con
        assert "create=false" in con

    async def test_no_file_argument(self, env):
        await call("dbeaver_open_console", connection="Produktion Readonly")
        assert "-f" not in env.last_call()


class TestQuery:
    async def test_returns_parsed_json(self, env):
        result = await call(
            "db_query", connection="Produktion Readonly", sql="SELECT * FROM orders"
        )
        assert result["result"] == [{"id": 4711, "total": 99}]

    async def test_passes_datasource_id(self, env):
        await call("db_query", connection="Produktion Readonly", sql="SELECT 1")
        args = env.last_call()
        assert args[:2] == ["sql", "-ds"]
        assert args[2] == "postgres-jdbc-abc123"
        assert "-format" in args

    async def test_read_only_guard_applies(self, env):
        with pytest.raises(ToolError):
            await call(
                "db_query", connection="Produktion Readonly", sql="UPDATE orders SET x=1"
            )
        assert env.calls() == []

    async def test_sql_goes_via_stdin_not_argv(self, env):
        # Sonst bricht langes SQL an der Längengrenze der Windows-Kommandozeile.
        await call(
            "db_query", connection="Produktion Readonly", sql="SELECT " + "1," * 100 + "1"
        )
        assert not any("SELECT" in a for a in env.last_call())


class TestMetadata:
    async def test_list_tables_passes_schema(self, env):
        await call("db_list_tables", connection="Produktion Readonly", schema="public")
        args = env.last_call()
        assert args[:3] == ["meta", "table", "list"]
        assert "-sn=public" in args

    async def test_describe_table(self, env):
        await call(
            "db_describe_table",
            connection="Produktion Readonly",
            table="orders",
            schema="public",
        )
        args = env.last_call()
        assert args[:3] == ["meta", "table", "ddl"]
        assert "-tn=orders" in args


class TestErrorPropagation:
    async def test_failing_dbvr_becomes_tool_error(self, env, tmp_path, monkeypatch):
        env.settings.dbvr_path = make_fake_executable(
            tmp_path, "dbvr_fail", stdout="boom", exit_code=1
        )
        monkeypatch.setenv("FAKE_LOG", str(env.log))
        with pytest.raises(ToolError):
            await call("db_query", connection="Produktion Readonly", sql="SELECT 1")

    async def test_missing_workspace_becomes_tool_error(self, env, tmp_path):
        env.settings.workspace = tmp_path / "gibtsnicht"
        with pytest.raises(ToolError):
            await call("db_list_connections")


class TestCliStatusEntryPoint:
    def test_status_command_runs(self, env, capsys):
        from dbeaver_ui_mcp.cli import build_parser, settings_from_args

        args = build_parser().parse_args(["--status"])
        settings = settings_from_args(args)
        settings.workspace = env.settings.workspace
        settings.dbeaver_path = env.settings.dbeaver_path
        settings.dbvr_path = env.settings.dbvr_path

        from dbeaver_ui_mcp.cli import _print_status

        code = _print_status(settings)
        output = capsys.readouterr().out

        assert "Installationsbericht" in output
        assert code == 0
