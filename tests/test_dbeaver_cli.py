"""Tests für den Aufbau der dbeaverc-Kommandozeile."""

from __future__ import annotations

import sys
from pathlib import Path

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


class TestRealProcess:
    """Prüft den echten Prozessstart — mit dem Python-Interpreter als Programm.

    Der Interpreter ist auf jedem System eine echte ausführbare Datei, unter
    Windows eine ``.exe``. Damit lässt sich überall dasselbe prüfen, ohne
    DBeaver zu installieren.
    """

    @pytest.fixture
    def settings(self, tmp_path):
        s = Settings()
        s.dbeaver_path = Path(sys.executable)
        s.scratch_dir = tmp_path
        return s

    def test_pipe_character_reaches_the_program_intact(self, settings):
        """Die entscheidende Annahme hinter der -con-Syntax.

        ``-con`` trennt seine Parameter mit ``|``. Solange das Programm eine
        echte ausführbare Datei ist, gibt es keine Shell, die das Zeichen
        deuten könnte — es kommt unverändert an. Genau das geht verloren, wenn
        eine Batch-Datei dazwischensteht.
        """
        payload = "id=postgres-jdbc-abc|create=false|connect=true"
        result = dbeaver_cli.run(
            settings,
            ["-c", "import sys; sys.stdout.write(sys.argv[1])", payload],
        )
        assert result.stdout == payload
        assert result.ok

    def test_nonzero_exit_raises(self, settings):
        with pytest.raises(DBeaverCliError) as exc:
            dbeaver_cli.run(settings, ["-c", "raise SystemExit(1)"])
        assert exc.value.exit_code == 1

    def test_zero_exit_is_ok(self, settings):
        assert dbeaver_cli.run(settings, ["-c", "pass"]).ok

    def test_timeout_counts_as_still_running(self, settings):
        """Kaltstart: DBeaver läuft weiter, der Aufruf kehrt nicht zurück.

        Der Prozess darf dabei nicht beendet werden — ein kill würde das
        gerade gestartete DBeaver des Nutzers wieder abschießen.
        """
        settings.dbeaver_timeout = 0.3
        result = dbeaver_cli.run(settings, ["-c", "import time; time.sleep(30)"])
        assert result.still_running is True
        assert result.ok
        assert result.exit_code is None


class TestShellWrapperRejection:
    @pytest.fixture
    def settings(self, tmp_path):
        s = Settings()
        s.scratch_dir = tmp_path
        return s

    @pytest.mark.parametrize("suffix", [".cmd", ".bat", ".CMD", ".BAT"])
    def test_batch_files_are_rejected(self, settings, tmp_path, suffix):
        wrapper = tmp_path / f"dbeaverc{suffix}"
        wrapper.write_bytes(b"")
        settings.dbeaver_path = wrapper

        with pytest.raises(DBeaverCliError, match="[Bb]atch"):
            dbeaver_cli.run(settings, ["-help"])

    def test_message_names_the_way_out(self, settings, tmp_path):
        wrapper = tmp_path / "dbeaverc.cmd"
        wrapper.write_bytes(b"")
        settings.dbeaver_path = wrapper

        with pytest.raises(DBeaverCliError) as exc:
            dbeaver_cli.run(settings, ["-help"])
        assert "DBEAVER_MCP_DBEAVER_PATH" in str(exc.value)

    def test_regular_executable_passes(self, settings):
        settings.dbeaver_path = Path(sys.executable)
        assert dbeaver_cli.run(settings, ["-c", "pass"]).ok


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
