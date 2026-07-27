"""Tests für Konfiguration und Kommandozeilenauswertung."""

from __future__ import annotations

import pytest

from dbeaver_ui_mcp.cli import build_parser, settings_from_args
from dbeaver_ui_mcp.config import Settings
from dbeaver_ui_mcp.errors import ExecutableNotFound, WorkspaceError


class TestSettingsDefaults:
    def test_read_only_by_default(self, monkeypatch):
        monkeypatch.delenv("DBEAVER_MCP_READ_ONLY", raising=False)
        assert Settings().read_only is True

    def test_read_only_from_env(self, monkeypatch):
        monkeypatch.setenv("DBEAVER_MCP_READ_ONLY", "false")
        assert Settings().read_only is False

    @pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on"])
    def test_truthy_values(self, monkeypatch, value):
        monkeypatch.setenv("DBEAVER_MCP_ALLOW_AUTOEXECUTE", value)
        assert Settings().allow_autoexecute is True

    @pytest.mark.parametrize("value", ["0", "false", "no", "off", "quatsch"])
    def test_falsy_values(self, monkeypatch, value):
        monkeypatch.setenv("DBEAVER_MCP_ALLOW_AUTOEXECUTE", value)
        assert Settings().allow_autoexecute is False

    def test_paths_from_env(self, monkeypatch, tmp_path):
        monkeypatch.setenv("DBEAVER_MCP_DBEAVER_PATH", str(tmp_path / "dbeaverc.exe"))
        monkeypatch.setenv("DBEAVER_MCP_WORKSPACE", str(tmp_path / "ws"))
        settings = Settings()
        assert settings.dbeaver_path == tmp_path / "dbeaverc.exe"
        assert settings.workspace == tmp_path / "ws"

    def test_invalid_float_falls_back_to_default(self, monkeypatch):
        monkeypatch.setenv("DBEAVER_MCP_DBVR_TIMEOUT", "keine-zahl")
        assert Settings().dbvr_timeout == 60.0


class TestRequireHelpers:
    def test_missing_dbeaver_raises_with_guidance(self, tmp_path):
        settings = Settings()
        settings.dbeaver_path = tmp_path / "gibtsnicht.exe"
        with pytest.raises(ExecutableNotFound, match="DBEAVER_PATH"):
            settings.require_dbeaver()

    def test_missing_dbvr_mentions_install(self, tmp_path):
        settings = Settings()
        settings.dbvr_path = tmp_path / "gibtsnicht"
        with pytest.raises(ExecutableNotFound, match="dbvr"):
            settings.require_dbvr()

    def test_missing_workspace_raises(self, tmp_path):
        settings = Settings()
        settings.workspace = tmp_path / "gibtsnicht"
        with pytest.raises(WorkspaceError, match="WORKSPACE"):
            settings.require_workspace()

    def test_existing_workspace_returns_path(self, tmp_path):
        settings = Settings()
        settings.workspace = tmp_path
        assert settings.require_workspace() == tmp_path


class TestCliParsing:
    def test_stdio_is_default(self):
        assert build_parser().parse_args([]).transport == "stdio"

    def test_http_options(self):
        args = build_parser().parse_args(
            ["--transport", "http", "--host", "0.0.0.0", "--port", "9000", "--token", "geheim"]
        )
        assert (args.transport, args.host, args.port, args.token) == (
            "http",
            "0.0.0.0",
            9000,
            "geheim",
        )

    def test_allow_write_disables_read_only(self):
        args = build_parser().parse_args(["--allow-write"])
        assert settings_from_args(args).read_only is False

    def test_read_only_stays_on_without_flag(self, monkeypatch):
        monkeypatch.delenv("DBEAVER_MCP_READ_ONLY", raising=False)
        args = build_parser().parse_args([])
        assert settings_from_args(args).read_only is True

    def test_no_autoexecute(self):
        args = build_parser().parse_args(["--no-autoexecute"])
        assert settings_from_args(args).allow_autoexecute is False

    def test_cli_overrides_environment(self, monkeypatch, tmp_path):
        monkeypatch.setenv("DBEAVER_MCP_WORKSPACE", str(tmp_path / "aus-env"))
        args = build_parser().parse_args(["--workspace", str(tmp_path / "aus-cli")])
        assert settings_from_args(args).workspace == tmp_path / "aus-cli"

    def test_token_from_cli(self):
        args = build_parser().parse_args(["--token", "abc"])
        assert settings_from_args(args).auth_token == "abc"
