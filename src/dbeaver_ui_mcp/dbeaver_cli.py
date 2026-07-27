"""Aufrufe an ``dbeaverc.exe`` — die eigentliche GUI-Brücke.

Grundlage ist die dokumentierte Kommandozeile von DBeaver. Zwei Eigenheiten
prägen dieses Modul:

*Verbindungen werden über die ID adressiert, nie über den Namen.* Die
``-con``-Syntax trennt Parameter mit ``|`` und Werte mit ``=``. Ein
Verbindungsname wie ``Prod | Readonly`` oder ``DB=Test`` würde das Parsing
zerlegen. Die ID ist ein von DBeaver vergebener Bezeichner ohne solche
Zeichen, deshalb löst der Server Namen vorher über den Workspace auf.

*Exit-Code -1 bedeutet Erfolg.* Laut Doku heißt ``-1`` „CONTINUE — Prozess
läuft weiter“. Das ist der Normalfall, wenn DBeaver im Vordergrund
weiterarbeitet.
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .config import Settings
from .errors import DBeaverCliError

#: Exit-Codes, die keinen Fehler darstellen.
_OK_EXIT_CODES = frozenset({0, -1})

#: Zeichen, die einen Wert für die ``-con``-Syntax unbrauchbar machen.
_CON_FORBIDDEN = ("|", "=", "\n", "\r", "\x00")


@dataclass
class CliResult:
    """Ergebnis eines ``dbeaverc``-Aufrufs."""

    exit_code: int | None
    stdout: str
    stderr: str
    args: list[str]
    still_running: bool = False

    @property
    def ok(self) -> bool:
        return self.still_running or self.exit_code in _OK_EXIT_CODES


def _check_con_value(key: str, value: str) -> str:
    """Stellt sicher, dass ein ``-con``-Wert die Syntax nicht zerlegt."""
    for char in _CON_FORBIDDEN:
        if char in value:
            raise DBeaverCliError(
                2,
                f"Der Wert für {key!r} enthält das Zeichen {char!r}, das die "
                "-con-Syntax von DBeaver zerlegen würde. Bitte die "
                "Connection-ID statt des Namens verwenden.",
                [],
            )
    return value


def build_con_argument(
    connection_id: str,
    *,
    create: bool = False,
    connect: bool = True,
    open_console: bool = False,
) -> str:
    """Baut den Wert für ``-con``.

    ``create=false`` ist entscheidend: Ohne diesen Parameter legt DBeaver laut
    Doku eine *neue* Verbindung an (``create`` ist standardmäßig ``true``),
    statt die gespeicherte zu verwenden.
    """
    _check_con_value("id", connection_id)
    parts = [
        f"id={connection_id}",
        f"create={'true' if create else 'false'}",
        f"connect={'true' if connect else 'false'}",
    ]
    if open_console:
        parts.append("openConsole=true")
    return "|".join(parts)


def build_args(
    *,
    connection_id: str | None = None,
    file: Path | None = None,
    open_console: bool = False,
    bring_to_front: bool = True,
    reuse_workspace: bool = True,
    close_tabs: bool = False,
    disconnect_all: bool = False,
) -> list[str]:
    """Stellt die Argumentliste für ``dbeaverc`` zusammen (ohne Programmpfad)."""
    args: list[str] = []

    if reuse_workspace:
        args.append("-reuseWorkspace")
    if bring_to_front:
        args.append("-bringToFront")
    if close_tabs:
        args.append("-closeTabs")
    if disconnect_all:
        args.append("-disconnectAll")

    if connection_id:
        args += ["-con", build_con_argument(connection_id, open_console=open_console)]

    if file is not None:
        args += ["-f", str(file)]

    return args


#: Dateiendungen, die Windows über ``cmd.exe`` startet.
_SHELL_SUFFIXES = frozenset({".bat", ".cmd"})


def _reject_shell_wrapper(executable: Path) -> None:
    """Lehnt Batch-Dateien als DBeaver-Programm ab.

    Startet Windows eine ``.bat`` oder ``.cmd``, schiebt es ``cmd.exe``
    dazwischen — und die deutet das ``|`` in der ``-con``-Syntax als
    Pipe-Operator. Aus ``id=x|create=false`` wird dann der Versuch, ein
    Programm namens ``create`` auszuführen.

    Hier wird bewusst abgelehnt statt escaped: Ein Escaping für ``cmd.exe``
    richtig hinzubekommen ist notorisch fehleranfällig, und ein Fehler dabei
    bedeutet nicht bloß eine kaputte Abfrage, sondern eine Stelle, an der
    Werte in einer Shell ausgeführt werden. Der Ausweg für den Nutzer ist
    einfach: auf die echte ausführbare Datei zeigen.
    """
    if executable.suffix.lower() in _SHELL_SUFFIXES:
        raise DBeaverCliError(
            2,
            f"{executable.name} ist eine Batch-Datei. Windows startet solche "
            "Dateien über cmd.exe, die das '|' in der -con-Syntax von DBeaver "
            "als Pipe-Operator deuten würde. Bitte "
            "DBEAVER_MCP_DBEAVER_PATH direkt auf dbeaverc.exe setzen.",
            [str(executable)],
        )


def run(settings: Settings, args: list[str]) -> CliResult:
    """Ruft ``dbeaverc`` auf und wertet den Exit-Code aus.

    Läuft DBeaver noch nicht, startet der Aufruf die Anwendung und kehrt nicht
    zurück, solange die GUI offen ist. Dieser Fall wird als Erfolg gewertet und
    der Prozess ausdrücklich *nicht* beendet — ein ``kill`` würde das gerade
    gestartete DBeaver des Nutzers wieder abschießen.
    """
    executable = settings.require_dbeaver()
    _reject_shell_wrapper(executable)
    argv = [str(executable), *args]

    kwargs: dict = {}
    if sys.platform == "win32":
        # Verhindert, dass ein Konsolenfenster aufblitzt.
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    process = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **kwargs,
    )

    try:
        stdout, stderr = process.communicate(timeout=settings.dbeaver_timeout)
    except subprocess.TimeoutExpired:
        # Kein kill: Das ist der Kaltstart-Fall, DBeaver läuft jetzt.
        return CliResult(
            exit_code=None,
            stdout="",
            stderr="",
            args=argv,
            still_running=True,
        )

    result = CliResult(process.returncode, stdout, stderr, argv)
    if not result.ok:
        raise DBeaverCliError(process.returncode, stderr or stdout, argv)
    return result


def write_sql_file(settings: Settings, sql: str, stem: str) -> Path:
    """Schreibt SQL in eine ``.sql``-Datei, die DBeaver per ``-f`` öffnen kann.

    Der Dateiname wird für den Nutzer sichtbar (als Editor-Tab), deshalb bekommt
    er einen sprechenden Stamm. Nicht dateisystemtaugliche Zeichen werden
    ersetzt.
    """
    safe_stem = "".join(c if c.isalnum() or c in "-_." else "_" for c in stem)[:60]
    safe_stem = safe_stem.strip("._") or "query"

    directory = Path(settings.scratch_dir)
    directory.mkdir(parents=True, exist_ok=True)

    path = directory / f"{safe_stem}.sql"
    counter = 1
    while path.exists():
        path = directory / f"{safe_stem}-{counter}.sql"
        counter += 1

    # UTF-8 mit BOM: DBeaver erkennt die Kodierung sonst je nach
    # Windows-Systemgebietsschema falsch und zerlegt Umlaute in Kommentaren.
    path.write_text(sql if sql.endswith("\n") else sql + "\n", encoding="utf-8-sig")
    return path
