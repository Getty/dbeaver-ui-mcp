"""Der MCP-Server: Werkzeuge, Authentifizierung, Transport.

Die Werkzeuge zerfallen in zwei Gruppen:

**GUI-Brücke** (``dbeaver_open_*``) — öffnet etwas im laufenden DBeaver, damit
ein Mensch es ansieht. Diese Werkzeuge geben *keine* Daten zurück, sondern
melden, was auf dem Bildschirm passiert ist.

**Daten-Backend** (``db_*``) — liest über dbvr Metadaten und Abfrageergebnisse
und gibt sie an das Modell zurück, ohne die GUI anzufassen.

Zusammen ergibt das den eigentlichen Zweck: Das Modell recherchiert mit der
zweiten Gruppe und legt das Ergebnis mit der ersten dem Menschen vor.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_headers
from fastmcp.server.middleware import Middleware, MiddlewareContext
from pydantic import Field

from . import config as config_module
from . import dbeaver_cli, dbvr, sqlgen, ui
from .config import Settings
from .errors import BridgeError
from .workspace import Connection, load_connections, resolve_connection

INSTRUCTIONS = """\
Brücke zu einer laufenden DBeaver-Installation auf einem Windows-Rechner.

Zwei Arten von Werkzeugen:

- `db_*` liest Daten und Metadaten (über die dbvr-CLI) und gibt sie dir zurück.
  Damit recherchierst du.
- `dbeaver_open_*` öffnet etwas im DBeaver-Fenster des Nutzers, damit ein
  Mensch es ansieht. Diese Werkzeuge geben dir keine Daten zurück.

Typischer Ablauf für "zeig mir den Kunden mit dem fehlgeschlagenen Payment":
Erst mit `db_list_tables`/`db_query` den passenden Datensatz finden, dann mit
`dbeaver_open_table` oder `dbeaver_open_query` genau diesen Fall im Editor des
Nutzers öffnen.

Verbindungen werden über ihren Namen oder ihre ID angesprochen; `db_list_connections`
zeigt beides. Ist ein Name mehrdeutig, musst du die ID verwenden.
"""


settings = Settings()
mcp: FastMCP = FastMCP("dbeaver-bridge", instructions=INSTRUCTIONS)


class BearerTokenAuth(Middleware):
    """Prüft ein statisches Bearer-Token bei HTTP-Anfragen.

    Über stdio greift das nicht — dort gibt es keine HTTP-Header, und der
    Transport ist ohnehin auf den lokalen Elternprozess beschränkt.

    Zwei Fallstricke, die hier bewusst behandelt sind:

    ``get_http_headers()`` entfernt in der Voreinstellung genau die Header,
    die hier gebraucht werden — ``authorization`` steht auf seiner
    Ausschlussliste. Ohne ``include_all=True`` käme das Token nie an, und
    *jede* Anfrage würde abgewiesen.

    Die Unterscheidung zwischen HTTP und stdio läuft über die Frage, ob
    überhaupt Header vorliegen. Sie darf nicht am ``authorization``-Header
    allein hängen: Eine Anfrage ohne Token sähe sonst aus wie stdio und käme
    ungeprüft durch.

    Das Verfahren ist bewusst einfach gehalten — ein geteiltes Geheimnis für
    einen selbst betriebenen Server im eigenen Netz. Für eine Anbindung übers
    offene Internet wäre ein richtiger OAuth-Provider die passende Wahl.
    """

    def __init__(self, token: str) -> None:
        self.token = token

    async def on_request(self, context: MiddlewareContext, call_next):
        headers = get_http_headers(include_all=True) or {}

        # Ein echter HTTP-Request bringt immer Header mit (``host`` ist in
        # HTTP/1.1 Pflicht). Ein leeres Ergebnis bedeutet daher stdio.
        if headers:
            provided = headers.get("authorization", "")
            expected = f"Bearer {self.token}"
            if not _constant_time_equals(provided, expected):
                raise ToolError("Ungültiges oder fehlendes Bearer-Token.")

        return await call_next(context)


def _constant_time_equals(a: str, b: str) -> bool:
    """Vergleicht zwei Zeichenketten ohne Zeitseitenkanal."""
    import hmac

    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _connections() -> list[Connection]:
    return load_connections(settings.require_workspace())


def _resolve(connection: str) -> Connection:
    return resolve_connection(_connections(), connection)


def _guard(sql: str) -> None:
    """Wendet den Read-only-Guard an, sofern aktiv."""
    if settings.read_only:
        sqlgen.assert_read_only(sql)


def _open_in_editor(
    conn: Connection,
    sql: str,
    title: str,
    execute: bool,
) -> dict[str, Any]:
    """Gemeinsamer Weg für alle Werkzeuge, die SQL im Editor öffnen."""
    path = dbeaver_cli.write_sql_file(settings, sql, title)

    args = dbeaver_cli.build_args(connection_id=conn.id, file=path)
    result = dbeaver_cli.run(settings, args)

    response: dict[str, Any] = {
        "opened": True,
        "connection": conn.name,
        "connection_id": conn.id,
        "file": str(path),
        "sql": sql,
        "executed": False,
    }

    if result.still_running:
        response["note"] = (
            "DBeaver lief noch nicht und wurde gestartet — das kann einen "
            "Moment dauern."
        )

    if not execute:
        response["hint"] = "Nicht ausgeführt. Im Editor führt Strg+Enter die Abfrage aus."
        return response

    if not settings.allow_autoexecute:
        response["hint"] = (
            "Automatisches Ausführen ist auf diesem Server abgeschaltet "
            "(DBEAVER_MCP_ALLOW_AUTOEXECUTE=false). Im Editor führt Strg+Enter "
            "die Abfrage aus."
        )
        return response

    # Der Dateiname erscheint im DBeaver-Fenstertitel und dient als Beleg,
    # dass wirklich dieser Editor vorne liegt.
    ok, message = ui.autoexecute(
        path.name,
        timeout=max(settings.autoexecute_delay * 6, 15.0),
    )
    response["executed"] = ok
    response["execute_note"] = message
    return response


# ---------------------------------------------------------------------------
# Daten-Backend (dbvr)
# ---------------------------------------------------------------------------


@mcp.tool
def db_list_connections(
    name_contains: Annotated[
        str | None,
        Field(description="Optionaler Filter auf den Verbindungsnamen."),
    ] = None,
) -> dict[str, Any]:
    """Listet die in DBeaver gespeicherten Datenbankverbindungen.

    Zeigt Name und ID jeder Verbindung. Die ID wird gebraucht, wenn mehrere
    Verbindungen denselben Namen tragen.
    """
    try:
        connections = _connections()
    except BridgeError as exc:
        raise ToolError(str(exc)) from exc

    if name_contains:
        needle = name_contains.casefold()
        connections = [c for c in connections if needle in c.name.casefold()]

    return {
        "count": len(connections),
        "connections": [c.to_dict() for c in connections],
    }


@mcp.tool
def db_query(
    connection: Annotated[str, Field(description="Name oder ID der Verbindung.")],
    sql: Annotated[str, Field(description="Auszuführendes SQL.")],
    output_format: Annotated[
        Literal["json", "csv"],
        Field(description="Format des Ergebnisses."),
    ] = "json",
) -> Any:
    """Führt SQL aus und gibt das Ergebnis zurück, ohne die GUI zu berühren.

    Zum Recherchieren gedacht. Soll ein Mensch das Ergebnis sehen, gehört es
    mit `dbeaver_open_query` in den Editor.
    """
    try:
        _guard(sql)
        conn = _resolve(connection)
        result = dbvr.query(settings, conn.id, sql, output_format)
    except BridgeError as exc:
        raise ToolError(str(exc)) from exc

    return {"connection": conn.name, "format": output_format, "result": result}


@mcp.tool
def db_list_schemas(
    connection: Annotated[str, Field(description="Name oder ID der Verbindung.")],
) -> Any:
    """Listet die Schemata einer Verbindung."""
    try:
        conn = _resolve(connection)
        return {"connection": conn.name, "schemas": dbvr.list_schemas(settings, conn.id)}
    except BridgeError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool
def db_list_tables(
    connection: Annotated[str, Field(description="Name oder ID der Verbindung.")],
    schema: Annotated[
        str | None, Field(description="Schema, auf das eingeschränkt wird.")
    ] = None,
) -> Any:
    """Listet die Tabellen einer Verbindung, optional je Schema."""
    try:
        conn = _resolve(connection)
        return {
            "connection": conn.name,
            "schema": schema,
            "tables": dbvr.list_tables(settings, conn.id, schema),
        }
    except BridgeError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool
def db_describe_table(
    connection: Annotated[str, Field(description="Name oder ID der Verbindung.")],
    table: Annotated[str, Field(description="Tabellenname.")],
    schema: Annotated[str | None, Field(description="Schema der Tabelle.")] = None,
) -> Any:
    """Liefert das DDL einer Tabelle — Spalten, Typen, Schlüssel."""
    try:
        conn = _resolve(connection)
        return {
            "connection": conn.name,
            "table": table,
            "schema": schema,
            "ddl": dbvr.table_ddl(settings, conn.id, table, schema),
        }
    except BridgeError as exc:
        raise ToolError(str(exc)) from exc


# ---------------------------------------------------------------------------
# GUI-Brücke (dbeaverc.exe)
# ---------------------------------------------------------------------------


@mcp.tool
def dbeaver_open_query(
    connection: Annotated[str, Field(description="Name oder ID der Verbindung.")],
    sql: Annotated[str, Field(description="SQL, das im Editor stehen soll.")],
    title: Annotated[
        str | None,
        Field(
            description="Sprechender Name für den Editor-Tab, z. B. "
            "'bestellung-4711'. Wird zum Dateinamen."
        ),
    ] = None,
    execute: Annotated[
        bool,
        Field(description="Nach dem Öffnen automatisch mit Strg+Enter ausführen."),
    ] = True,
) -> dict[str, Any]:
    """Öffnet SQL im DBeaver-Fenster des Nutzers und führt es aus.

    Das ist der Weg, einem Menschen ein Ergebnis vorzulegen: Die Abfrage
    landet in einem echten SQL-Editor auf der richtigen Verbindung, das
    Ergebnisraster füllt sich, und der Nutzer kann von dort aus
    weiterarbeiten — filtern, sortieren, exportieren.
    """
    try:
        _guard(sql)
        conn = _resolve(connection)
        return _open_in_editor(conn, sql, title or "abfrage", execute)
    except BridgeError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool
def dbeaver_open_table(
    connection: Annotated[str, Field(description="Name oder ID der Verbindung.")],
    table: Annotated[
        str, Field(description="Tabellenname, auch qualifiziert wie 'public.orders'.")
    ],
    schema: Annotated[str | None, Field(description="Schema der Tabelle.")] = None,
    where: Annotated[
        str | None, Field(description="Filterausdruck ohne das Wort WHERE.")
    ] = None,
    order_by: Annotated[
        str | None, Field(description="Sortierung ohne die Worte ORDER BY.")
    ] = None,
    columns: Annotated[
        str | None, Field(description="Spaltenliste; Vorgabe ist '*'.")
    ] = None,
    limit: Annotated[
        int | None, Field(description="Zeilenbegrenzung; 0 hebt sie auf.")
    ] = None,
    execute: Annotated[
        bool, Field(description="Nach dem Öffnen automatisch ausführen.")
    ] = True,
) -> dict[str, Any]:
    """Zeigt Tabellendaten im DBeaver-Fenster des Nutzers an.

    Baut aus den Angaben ein SELECT mit korrekt gequoteten Bezeichnern und
    öffnet es im Editor. Für "zeig mir Bestellung 4711" ist das das richtige
    Werkzeug.
    """
    try:
        conn = _resolve(connection)
        effective_limit = settings.default_limit if limit is None else limit
        sql = sqlgen.build_select(
            table=table,
            schema=schema,
            columns=columns,
            where=where,
            order_by=order_by,
            limit=effective_limit or None,
            provider=conn.provider,
        )
        _guard(sql)

        stem = table.replace(".", "-")
        return _open_in_editor(conn, sql, stem, execute)
    except BridgeError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool
def dbeaver_open_console(
    connection: Annotated[str, Field(description="Name oder ID der Verbindung.")],
) -> dict[str, Any]:
    """Öffnet eine leere SQL-Konsole auf einer Verbindung.

    Nützlich, wenn der Nutzer selbst weiterarbeiten will, statt ein fertiges
    Ergebnis zu sehen.
    """
    try:
        conn = _resolve(connection)
        args = dbeaver_cli.build_args(connection_id=conn.id, open_console=True)
        result = dbeaver_cli.run(settings, args)
    except BridgeError as exc:
        raise ToolError(str(exc)) from exc

    return {
        "opened": True,
        "connection": conn.name,
        "connection_id": conn.id,
        "note": (
            "DBeaver wurde gestartet — das kann einen Moment dauern."
            if result.still_running
            else "SQL-Konsole geöffnet."
        ),
    }


@mcp.tool
def dbeaver_bring_to_front() -> dict[str, Any]:
    """Holt das DBeaver-Fenster in den Vordergrund."""
    try:
        result = dbeaver_cli.run(settings, dbeaver_cli.build_args())
    except BridgeError as exc:
        raise ToolError(str(exc)) from exc
    return {"ok": True, "started": result.still_running}


# ---------------------------------------------------------------------------
# Diagnose
# ---------------------------------------------------------------------------


@mcp.tool
def dbeaver_status() -> dict[str, Any]:
    """Zeigt, was der Server gefunden hat und was fehlt.

    Erste Anlaufstelle, wenn ein Werkzeug meldet, es finde DBeaver, dbvr oder
    den Workspace nicht.
    """
    def _describe(path: Path | None) -> tuple[str | None, bool]:
        """Beschreibt einen konfigurierten Pfad und ob er wirklich existiert.

        Ein *gesetzter* Pfad ist nicht dasselbe wie ein *vorhandenes* Programm:
        Ein Tippfehler in der Konfiguration soll hier auffallen und nicht erst
        beim ersten Werkzeugaufruf.
        """
        if path is None:
            return None, False
        exists = Path(path).exists()
        return (str(path) if exists else f"{path} (nicht gefunden)"), exists

    dbeaver_desc, dbeaver_ok = _describe(settings.dbeaver_path)
    dbvr_desc, dbvr_ok = _describe(settings.dbvr_path)
    workspace_desc, workspace_ok = _describe(settings.workspace)

    backend = ui.backend_status()

    status: dict[str, Any] = {
        "dbeaver_executable": dbeaver_desc,
        "dbvr_executable": dbvr_desc,
        "workspace": workspace_desc,
        "read_only": settings.read_only,
        "autoexecute_allowed": settings.allow_autoexecute,
        "platform": sys.platform,
        # Das Öffnen im Editor läuft über die DBeaver-Kommandozeile und
        # funktioniert überall. Nur das automatische Ausführen braucht ein
        # Backend für die Fenstersteuerung.
        "autoexecute_backend": backend["backend"],
        "autoexecute_usable": backend["available"] and settings.allow_autoexecute,
    }
    if not backend["available"]:
        status["autoexecute_note"] = backend["reason"]

    try:
        connections = _connections()
        status["connection_count"] = len(connections)
        status["projects"] = sorted({c.project for c in connections})
    except BridgeError as exc:
        status["connection_count"] = 0
        status["workspace_error"] = str(exc)

    missing = []
    if not dbeaver_ok:
        missing.append(
            f"{config_module.dbeaver_executable_name()} (GUI-Werkzeuge nicht verfügbar)"
        )
    if not dbvr_ok:
        missing.append("dbvr (Datenabfragen nicht verfügbar)")
    if not workspace_ok:
        missing.append("DBeaver-Workspace (keine Verbindungen auflösbar)")
    if missing:
        status["missing"] = missing

    return status


@mcp.tool
def dbvr_help(
    command: Annotated[
        str | None,
        Field(description="Unterbefehl, z. B. 'meta table'. Leer = Übersicht."),
    ] = None,
) -> str:
    """Zeigt die Hilfe der installierten dbvr-Version.

    Die Befehlsoberfläche von dbvr unterscheidet sich zwischen Versionen. Wenn
    ein `db_*`-Werkzeug mit einer Optionsmeldung scheitert, steht hier, was die
    installierte Version tatsächlich kann.
    """
    try:
        return dbvr.help_text(settings, command)
    except BridgeError as exc:
        raise ToolError(str(exc)) from exc


def configure(new_settings: Settings) -> None:
    """Ersetzt die Konfiguration — für Tests und den CLI-Einstieg."""
    global settings
    settings = new_settings
    if new_settings.auth_token:
        mcp.add_middleware(BearerTokenAuth(new_settings.auth_token))


__all__ = ["mcp", "settings", "configure", "BearerTokenAuth"]
