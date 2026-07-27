"""Tests für den Aufbau der dbeaverc-Kommandozeile."""

from __future__ import annotations

import pytest

from dbeaver_ui_mcp import dbeaver_cli
from dbeaver_ui_mcp.config import Settings
from dbeaver_ui_mcp.errors import DBeaverCliError


class TestConArgument:
    def test_defaults_prevent_creating_a_new_connection(self):
        # create=false ist der wichtigste Teil: Ohne ihn legt DBeaver laut
        # Doku eine neue Verbindung an, statt die gespeicherte zu nehmen.
        arg = dbeaver_cli.build_con_argument("postgres-jdbc-abc")
        assert "create=false" in arg
        assert "id=postgres-jdbc-abc" in arg
        assert "connect=true" in arg

    def test_open_console_flag(self):
        arg = dbeaver_cli.build_con_argument("x-1", open_console=True)
        assert "openConsole=true" in arg

    def test_open_console_absent_by_default(self):
        assert "openConsole" not in dbeaver_cli.build_con_argument("x-1")

    def test_pipe_separated_format(self):
        parts = dbeaver_cli.build_con_argument("x-1").split("|")
        assert all("=" in p for p in parts)

    @pytest.mark.parametrize("evil", ["a|b", "a=b", "a\nb", "a\r\nb", "a\x00b"])
    def test_syntax_breaking_values_rejected(self, evil):
        # Genau deshalb adressiert der Server über die ID statt über den Namen.
        with pytest.raises(DBeaverCliError):
            dbeaver_cli.build_con_argument(evil)


class TestBuildArgs:
    def test_default_flags(self):
        args = dbeaver_cli.build_args()
        assert "-reuseWorkspace" in args
        assert "-bringToFront" in args

    def test_connection_and_file(self, tmp_path):
        path = tmp_path / "q.sql"
        args = dbeaver_cli.build_args(connection_id="x-1", file=path)

        assert "-con" in args
        assert args[args.index("-con") + 1].startswith("id=x-1")
        assert "-f" in args
        assert args[args.index("-f") + 1] == str(path)

    def test_file_comes_after_connection(self, tmp_path):
        # Reihenfolge zählt: -f ohne vorheriges -con landet ohne Datenquelle.
        args = dbeaver_cli.build_args(connection_id="x-1", file=tmp_path / "q.sql")
        assert args.index("-con") < args.index("-f")

    def test_optional_flags(self):
        args = dbeaver_cli.build_args(
            bring_to_front=False, reuse_workspace=False, close_tabs=True, disconnect_all=True
        )
        assert "-bringToFront" not in args
        assert "-reuseWorkspace" not in args
        assert "-closeTabs" in args
        assert "-disconnectAll" in args


class TestWriteSqlFile:
    @pytest.fixture
    def settings(self, tmp_path):
        s = Settings()
        s.scratch_dir = tmp_path / "scratch"
        return s

    def test_writes_and_returns_path(self, settings):
        path = dbeaver_cli.write_sql_file(settings, "SELECT 1", "test")
        assert path.exists()
        assert path.suffix == ".sql"
        assert "SELECT 1" in path.read_text(encoding="utf-8-sig")

    def test_uses_bom_so_dbeaver_reads_utf8(self, settings):
        # Ohne BOM interpretiert DBeaver die Datei je nach Systemgebietsschema.
        path = dbeaver_cli.write_sql_file(settings, "SELECT 'Grüße'", "umlaut")
        assert path.read_bytes().startswith(b"\xef\xbb\xbf")
        assert "Grüße" in path.read_text(encoding="utf-8-sig")

    def test_stem_is_sanitised(self, settings):
        path = dbeaver_cli.write_sql_file(settings, "SELECT 1", "public/orders: 4711")
        assert "/" not in path.name
        assert ":" not in path.name

    def test_path_traversal_in_stem_is_neutralised(self, settings):
        path = dbeaver_cli.write_sql_file(settings, "SELECT 1", "../../evil")
        assert path.parent == settings.scratch_dir

    def test_collisions_get_suffixes(self, settings):
        first = dbeaver_cli.write_sql_file(settings, "SELECT 1", "same")
        second = dbeaver_cli.write_sql_file(settings, "SELECT 2", "same")
        assert first != second
        assert first.exists() and second.exists()

    def test_empty_stem_falls_back(self, settings):
        path = dbeaver_cli.write_sql_file(settings, "SELECT 1", "...")
        assert path.stem.startswith("query")

    def test_creates_directory(self, settings):
        assert not settings.scratch_dir.exists()
        dbeaver_cli.write_sql_file(settings, "SELECT 1", "x")
        assert settings.scratch_dir.is_dir()

    def test_filename_appears_in_content_free_way(self, settings):
        # Der Dateiname dient als Marker im Fenstertitel — er muss stabil
        # aus dem Stamm ableitbar sein.
        path = dbeaver_cli.write_sql_file(settings, "SELECT 1", "bestellung-4711")
        assert path.name == "bestellung-4711.sql"


class TestCliResult:
    @pytest.mark.parametrize("code", [0, -1])
    def test_success_codes(self, code):
        assert dbeaver_cli.CliResult(code, "", "", []).ok

    @pytest.mark.parametrize("code", [1, 2])
    def test_failure_codes(self, code):
        assert not dbeaver_cli.CliResult(code, "", "", []).ok

    def test_still_running_counts_as_ok(self):
        # Kaltstart: DBeaver läuft weiter, der Aufruf kehrt nicht zurück.
        assert dbeaver_cli.CliResult(None, "", "", [], still_running=True).ok
