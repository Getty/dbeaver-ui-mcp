"""Aufrufe an die ``dbvr``-CLI — das Daten-Backend.

dbvr ist die eigenständige Kommandozeile von DBeaver (Apache-2.0,
https://github.com/dbeaver/dbvr). Sie liest Metadaten und führt SQL aus, ohne
die GUI anzufassen. Damit deckt sie genau das ab, was die GUI-Brücke nicht
kann: dem Modell tatsächlich Daten zurückgeben.

Das README von dbvr weist ausdrücklich darauf hin, dass sich Optionen und
Unterbefehle je Version unterscheiden können. Dieses Modul geht deshalb
defensiv vor: Es parst JSON, wenn JSON kommt, und reicht sonst den Rohtext
durch, statt an einer Formatänderung zu zerbrechen.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Settings
from .errors import DbvrError


@dataclass
class DbvrResult:
    """Ergebnis eines dbvr-Aufrufs."""

    stdout: str
    stderr: str
    exit_code: int

    def parsed(self) -> Any:
        """Gibt geparstes JSON zurück — oder den Rohtext, wenn es keins ist."""
        text = self.stdout.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text


def run(settings: Settings, args: list[str], stdin: str | None = None) -> DbvrResult:
    """Führt dbvr mit den übergebenen Argumenten aus."""
    executable = settings.require_dbvr()
    argv = [str(executable), *args]

    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        proc = subprocess.run(
            argv,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=settings.dbvr_timeout,
            **kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        raise DbvrError(
            -1,
            f"dbvr hat nach {settings.dbvr_timeout:.0f}s nicht geantwortet. "
            "Läuft die Abfrage zu lange, oder wartet dbvr auf eine "
            "Passworteingabe? Zugangsdaten müssen in DBeaver gespeichert sein.",
        ) from exc

    if proc.returncode != 0:
        raise DbvrError(proc.returncode, proc.stderr, proc.stdout)

    return DbvrResult(proc.stdout, proc.stderr, proc.returncode)


def query(
    settings: Settings,
    datasource: str,
    sql: str,
    output_format: str = "json",
) -> Any:
    """Führt SQL aus und gibt das Ergebnis zurück.

    Das SQL geht über stdin statt als Argument — so gibt es kein Problem mit
    Anführungszeichen, Zeilenumbrüchen oder der Längenbegrenzung der
    Windows-Kommandozeile (rund 32 000 Zeichen).
    """
    result = run(
        settings,
        ["sql", "-ds", datasource, "-format", output_format],
        stdin=sql,
    )
    return result.parsed()


def list_datasources(settings: Settings) -> Any:
    """Listet die dbvr bekannten Datenquellen."""
    return run(settings, ["datasource", "list"]).parsed()


def list_schemas(settings: Settings, datasource: str) -> Any:
    """Listet die Schemata einer Datenquelle."""
    return run(settings, ["meta", "schema", "list", "-ds", datasource]).parsed()


def list_databases(settings: Settings, datasource: str) -> Any:
    """Listet die Datenbanken einer Datenquelle."""
    return run(settings, ["meta", "database", "list", "-ds", datasource]).parsed()


def list_tables(
    settings: Settings, datasource: str, schema: str | None = None
) -> Any:
    """Listet die Tabellen — optional auf ein Schema eingeschränkt."""
    args = ["meta", "table", "list", "-ds", datasource]
    if schema:
        args.append(f"-sn={schema}")
    return run(settings, args).parsed()


def table_ddl(
    settings: Settings, datasource: str, table: str, schema: str | None = None
) -> Any:
    """Liefert das DDL einer Tabelle."""
    args = ["meta", "table", "ddl", "-ds", datasource, f"-tn={table}"]
    if schema:
        args.append(f"-sn={schema}")
    return run(settings, args).parsed()


def help_text(settings: Settings, command: str | None = None) -> str:
    """Ruft die Hilfe von dbvr ab.

    Nützlich, weil sich die Befehlsoberfläche zwischen dbvr-Versionen
    unterscheidet: Statt zu raten, kann das Modell nachsehen, was die
    installierte Version kann.
    """
    args = command.split() if command else []
    args.append("--help")
    try:
        result = run(settings, args)
        return result.stdout or result.stderr
    except DbvrError as exc:
        # Manche CLIs geben bei --help einen Exit-Code != 0 zurück.
        return exc.stdout or exc.stderr or str(exc)


def is_available(settings: Settings) -> bool:
    """Prüft, ob dbvr benutzbar ist, ohne eine Ausnahme zu werfen."""
    try:
        path = settings.dbvr_path
        return path is not None and Path(path).exists()
    except Exception:
        return False
