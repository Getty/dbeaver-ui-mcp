"""Fehlertypen der DBeaver-Brücke.

Alle Fehler, die dem Modell sinnvoll gemeldet werden können, erben von
:class:`BridgeError`. Der Server übersetzt sie in ``ToolError``, damit das
Modell eine verwertbare Meldung bekommt statt eines Stacktraces.
"""

from __future__ import annotations


class BridgeError(Exception):
    """Basisklasse für erwartbare Fehler, die an das Modell gehen."""


class WorkspaceError(BridgeError):
    """Der DBeaver-Workspace wurde nicht gefunden oder ist unlesbar."""


class ConnectionNotFound(BridgeError):
    """Die angeforderte Verbindung existiert im Workspace nicht."""

    def __init__(self, wanted: str, available: list[str] | None = None) -> None:
        self.wanted = wanted
        self.available = available or []
        msg = f"Keine DBeaver-Verbindung gefunden für {wanted!r}."
        if self.available:
            joined = ", ".join(repr(name) for name in self.available[:20])
            if len(self.available) > 20:
                joined += f" … (+{len(self.available) - 20} weitere)"
            msg += f" Verfügbar: {joined}"
        super().__init__(msg)


class AmbiguousConnection(BridgeError):
    """Mehrere Verbindungen tragen denselben Namen."""

    def __init__(self, wanted: str, ids: list[str]) -> None:
        self.wanted = wanted
        self.ids = ids
        super().__init__(
            f"Der Name {wanted!r} ist im Workspace mehrfach vergeben "
            f"({len(ids)} Treffer). Bitte die Connection-ID angeben: "
            + ", ".join(ids)
        )


class ExecutableNotFound(BridgeError):
    """Ein benötigtes Programm (dbeaverc.exe oder dbvr) fehlt."""


class DBeaverCliError(BridgeError):
    """dbeaverc.exe hat einen Fehler-Exit-Code geliefert."""

    def __init__(self, exit_code: int, stderr: str, args: list[str]) -> None:
        self.exit_code = exit_code
        self.stderr = stderr
        self.args = args
        super().__init__(
            f"DBeaver-CLI beendet mit Exit-Code {exit_code} "
            f"({EXIT_CODES.get(exit_code, 'unbekannt')}): {stderr.strip() or '<keine Ausgabe>'}"
        )


class DbvrError(BridgeError):
    """dbvr hat einen Fehler gemeldet."""

    def __init__(self, exit_code: int, stderr: str, stdout: str = "") -> None:
        self.exit_code = exit_code
        self.stderr = stderr
        self.stdout = stdout
        detail = stderr.strip() or stdout.strip() or "<keine Ausgabe>"
        super().__init__(f"dbvr beendet mit Exit-Code {exit_code}: {detail}")


class UnsafeStatement(BridgeError):
    """Das SQL wurde vom Read-only-Guard abgelehnt."""


class GuiAutomationError(BridgeError):
    """Fenstersuche oder Tastatureingabe ist fehlgeschlagen."""


#: Exit-Codes laut DBeaver-Doku (Command Line).
EXIT_CODES = {
    0: "SUCCESS",
    1: "ERROR",
    2: "ILLEGAL_ARGUMENTS",
    -1: "CONTINUE — Prozess läuft weiter",
}
