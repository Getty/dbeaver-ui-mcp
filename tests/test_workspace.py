"""Tests für den Workspace-Parser."""

from __future__ import annotations

import json

import pytest

from dbeaver_ui_mcp.errors import (
    AmbiguousConnection,
    ConnectionNotFound,
    WorkspaceError,
)
from dbeaver_ui_mcp.workspace import load_connections, resolve_connection


def make_workspace(tmp_path, projects: dict[str, dict]):
    """Baut einen Workspace mit den übergebenen data-sources.json-Inhalten."""
    workspace = tmp_path / "workspace6"
    for project, content in projects.items():
        dbeaver_dir = workspace / project / ".dbeaver"
        dbeaver_dir.mkdir(parents=True)
        (dbeaver_dir / "data-sources.json").write_text(
            json.dumps(content), encoding="utf-8"
        )
    return workspace


SAMPLE = {
    "folders": {"Prod": {}},
    "connections": {
        "postgres-jdbc-abc123": {
            "provider": "postgresql",
            "driver": "postgres-jdbc",
            "name": "Produktion Readonly",
            "save-password": True,
            "folder": "Prod",
            "configuration": {
                "host": "db.example.com",
                "port": "5432",
                "database": "shop",
                "url": "jdbc:postgresql://db.example.com:5432/shop",
                "type": "prod",
                "user": "readonly",
            },
        },
        "mysql-jdbc-def456": {
            "provider": "mysql",
            "driver": "mysql8",
            "name": "Legacy MySQL",
            "configuration": {"host": "localhost", "port": "3306", "database": "old"},
        },
    },
}


class TestLoadConnections:
    def test_parses_sample(self, tmp_path):
        workspace = make_workspace(tmp_path, {"General": SAMPLE})
        connections = load_connections(workspace)

        assert len(connections) == 2
        by_name = {c.name: c for c in connections}

        prod = by_name["Produktion Readonly"]
        assert prod.id == "postgres-jdbc-abc123"
        assert prod.provider == "postgresql"
        assert prod.database == "shop"
        assert prod.host == "db.example.com"
        assert prod.folder == "Prod"
        assert prod.project == "General"

    def test_multiple_projects(self, tmp_path):
        second = {"connections": {"x-1": {"name": "Andere DB", "provider": "sqlite"}}}
        workspace = make_workspace(tmp_path, {"General": SAMPLE, "Zweitprojekt": second})
        connections = load_connections(workspace)

        assert len(connections) == 3
        assert {c.project for c in connections} == {"General", "Zweitprojekt"}

    def test_missing_configuration_is_tolerated(self, tmp_path):
        workspace = make_workspace(
            tmp_path, {"General": {"connections": {"id-1": {"name": "Nackt"}}}}
        )
        connections = load_connections(workspace)
        assert connections[0].name == "Nackt"
        assert connections[0].database is None

    def test_connection_without_name_falls_back_to_id(self, tmp_path):
        workspace = make_workspace(
            tmp_path, {"General": {"connections": {"id-1": {"provider": "sqlite"}}}}
        )
        assert load_connections(workspace)[0].name == "id-1"

    def test_broken_project_is_skipped_not_fatal(self, tmp_path):
        workspace = make_workspace(tmp_path, {"General": SAMPLE})
        broken = workspace / "Kaputt" / ".dbeaver"
        broken.mkdir(parents=True)
        (broken / "data-sources.json").write_text("{ kaputt", encoding="utf-8")

        connections = load_connections(workspace)
        assert len(connections) == 2  # Das intakte Projekt bleibt nutzbar.

    def test_all_broken_raises(self, tmp_path):
        workspace = tmp_path / "workspace6"
        broken = workspace / "Kaputt" / ".dbeaver"
        broken.mkdir(parents=True)
        (broken / "data-sources.json").write_text("{ kaputt", encoding="utf-8")

        with pytest.raises(WorkspaceError):
            load_connections(workspace)

    def test_empty_workspace_raises(self, tmp_path):
        workspace = tmp_path / "workspace6"
        workspace.mkdir()
        with pytest.raises(WorkspaceError, match="kein Projekt"):
            load_connections(workspace)

    def test_nonexistent_path_raises(self, tmp_path):
        with pytest.raises(WorkspaceError):
            load_connections(tmp_path / "gibtsnicht")

    def test_configuration_wrong_type_is_tolerated(self, tmp_path):
        workspace = make_workspace(
            tmp_path,
            {"General": {"connections": {"id-1": {"name": "X", "configuration": "kaputt"}}}},
        )
        assert load_connections(workspace)[0].database is None


class TestResolveConnection:
    @pytest.fixture
    def connections(self, tmp_path):
        return load_connections(make_workspace(tmp_path, {"General": SAMPLE}))

    def test_by_exact_name(self, connections):
        assert resolve_connection(connections, "Produktion Readonly").id == "postgres-jdbc-abc123"

    def test_by_id(self, connections):
        assert resolve_connection(connections, "mysql-jdbc-def456").name == "Legacy MySQL"

    def test_case_insensitive(self, connections):
        assert resolve_connection(connections, "produktion readonly").id == "postgres-jdbc-abc123"

    def test_whitespace_is_trimmed(self, connections):
        assert resolve_connection(connections, "  Legacy MySQL  ").id == "mysql-jdbc-def456"

    def test_unknown_raises_with_suggestions(self, connections):
        with pytest.raises(ConnectionNotFound) as exc:
            resolve_connection(connections, "Gibt es nicht")
        assert "Produktion Readonly" in str(exc.value)

    def test_ambiguous_name_raises(self, tmp_path):
        duplicate = {
            "connections": {
                "a-1": {"name": "Doppelt", "provider": "postgresql"},
                "b-2": {"name": "Doppelt", "provider": "mysql"},
            }
        }
        connections = load_connections(make_workspace(tmp_path, {"General": duplicate}))

        with pytest.raises(AmbiguousConnection) as exc:
            resolve_connection(connections, "Doppelt")
        # Die Meldung muss die IDs nennen, sonst kommt der Aufrufer nicht weiter.
        assert "a-1" in str(exc.value) and "b-2" in str(exc.value)

    def test_id_wins_over_ambiguous_name(self, tmp_path):
        duplicate = {
            "connections": {
                "a-1": {"name": "Doppelt"},
                "b-2": {"name": "Doppelt"},
            }
        }
        connections = load_connections(make_workspace(tmp_path, {"General": duplicate}))
        assert resolve_connection(connections, "a-1").id == "a-1"
