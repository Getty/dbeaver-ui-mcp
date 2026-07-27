"""Lesen des DBeaver-Workspace.

Die Verbindungen liegen je Projekt unter
``<workspace6>/<Projekt>/.dbeaver/data-sources.json``. Das Format ist über
DBeaver-Versionen hinweg nicht formal spezifiziert, deshalb parst dieses Modul
bewusst tolerant: Unbekannte Felder werden ignoriert, fehlende Felder führen zu
``None`` statt zu einem Fehler.

Zugangsdaten werden hier *nicht* gelesen. Passwörter liegen verschlüsselt in
``credentials-config.json``; das Entschlüsseln ist nicht Aufgabe der Brücke —
DBeaver und dbvr bringen ihre eigenen Zugangsdaten mit.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .errors import AmbiguousConnection, ConnectionNotFound, WorkspaceError


@dataclass(frozen=True)
class Connection:
    """Eine in DBeaver gespeicherte Verbindung."""

    id: str
    name: str
    project: str
    provider: str | None = None
    driver: str | None = None
    url: str | None = None
    host: str | None = None
    port: str | None = None
    database: str | None = None
    user: str | None = None
    folder: str | None = None
    connection_type: str | None = None
    read_only: bool = False

    def to_dict(self) -> dict:
        """Kompakte Darstellung für die Tool-Antwort (ohne leere Felder)."""
        data = {
            "id": self.id,
            "name": self.name,
            "project": self.project,
            "provider": self.provider,
            "driver": self.driver,
            "database": self.database,
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "folder": self.folder,
            "type": self.connection_type,
            "read_only": self.read_only,
        }
        return {k: v for k, v in data.items() if v not in (None, "", False)}


def _project_dirs(workspace: Path) -> list[Path]:
    """Alle Projektverzeichnisse mit einer ``data-sources.json``."""
    if not workspace.is_dir():
        raise WorkspaceError(f"Workspace-Pfad ist kein Verzeichnis: {workspace}")

    projects = []
    for entry in sorted(workspace.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if (entry / ".dbeaver" / "data-sources.json").is_file():
            projects.append(entry)
    return projects


def _parse_connection(conn_id: str, raw: dict, project: str) -> Connection:
    """Baut eine :class:`Connection` aus einem Eintrag der data-sources.json."""
    cfg = raw.get("configuration") or {}
    if not isinstance(cfg, dict):
        cfg = {}

    def _str_or_none(value: object) -> str | None:
        if value is None or isinstance(value, (dict, list)):
            return None
        text = str(value).strip()
        return text or None

    return Connection(
        id=conn_id,
        name=str(raw.get("name") or conn_id),
        project=project,
        provider=_str_or_none(raw.get("provider")),
        driver=_str_or_none(raw.get("driver")),
        url=_str_or_none(cfg.get("url")),
        host=_str_or_none(cfg.get("host")),
        port=_str_or_none(cfg.get("port")),
        database=_str_or_none(cfg.get("database")),
        user=_str_or_none(cfg.get("user")),
        folder=_str_or_none(raw.get("folder")),
        connection_type=_str_or_none(cfg.get("type")),
        read_only=bool(raw.get("read-only") or cfg.get("read-only") or False),
    )


def load_connections(workspace: Path) -> list[Connection]:
    """Liest alle Verbindungen aller Projekte des Workspace.

    Ein defektes Projekt macht nicht den ganzen Aufruf kaputt — es wird
    übersprungen. Nur wenn *kein* Projekt lesbar ist, fliegt ein Fehler.
    """
    projects = _project_dirs(workspace)
    if not projects:
        raise WorkspaceError(
            f"Unter {workspace} wurde kein Projekt mit einer "
            ".dbeaver/data-sources.json gefunden. Zeigt der Workspace-Pfad "
            "wirklich auf das workspace6-Verzeichnis?"
        )

    connections: list[Connection] = []
    failures: list[str] = []

    for project_dir in projects:
        path = project_dir / ".dbeaver" / "data-sources.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            failures.append(f"{path}: {exc}")
            continue

        raw_connections = data.get("connections")
        if not isinstance(raw_connections, dict):
            continue

        for conn_id, raw in raw_connections.items():
            if isinstance(raw, dict):
                connections.append(_parse_connection(conn_id, raw, project_dir.name))

    if not connections and failures:
        raise WorkspaceError(
            "Keine Verbindung lesbar. Fehler: " + "; ".join(failures)
        )

    return connections


def resolve_connection(connections: list[Connection], wanted: str) -> Connection:
    """Löst Name oder ID auf eine eindeutige Verbindung auf.

    Reihenfolge: exakte ID, exakter Name, Name ohne Beachtung der
    Groß-/Kleinschreibung. Mehrdeutige Namen sind ein Fehler — dann muss die
    ID angegeben werden, sonst würde stillschweigend die falsche Datenbank
    geöffnet.
    """
    wanted = wanted.strip()

    for conn in connections:
        if conn.id == wanted:
            return conn

    exact = [c for c in connections if c.name == wanted]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise AmbiguousConnection(wanted, [c.id for c in exact])

    folded = wanted.casefold()
    loose = [c for c in connections if c.name.casefold() == folded]
    if len(loose) == 1:
        return loose[0]
    if len(loose) > 1:
        raise AmbiguousConnection(wanted, [c.id for c in loose])

    raise ConnectionNotFound(wanted, [c.name for c in connections])
