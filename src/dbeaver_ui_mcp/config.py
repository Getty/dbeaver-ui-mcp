"""Konfiguration der Brücke.

Alles ist per Umgebungsvariable setzbar (Präfix ``DBEAVER_MCP_``), damit die
Einbindung in einen Assistenten ohne Code-Änderung funktioniert. Die
Autodiscovery deckt die Standardinstallationen ab; abweichende Pfade werden
explizit gesetzt.
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

ENV_PREFIX = "DBEAVER_MCP_"

#: Übliche Installationsorte von dbeaverc.exe unter Windows.
_DBEAVER_CANDIDATES = (
    r"C:\Program Files\DBeaver\dbeaverc.exe",
    r"C:\Program Files (x86)\DBeaver\dbeaverc.exe",
    r"C:\Program Files\DBeaverEE\dbeaverc.exe",
    r"C:\Program Files\DBeaverUE\dbeaverc.exe",
)

#: Workspace-Wurzeln je Plattform. DBeaver legt darunter ``workspace6`` an.
_WORKSPACE_CANDIDATES_WIN = (
    r"%APPDATA%\DBeaverData\workspace6",
    r"%USERPROFILE%\AppData\Roaming\DBeaverData\workspace6",
)
_WORKSPACE_CANDIDATES_POSIX = (
    "~/.local/share/DBeaverData/workspace6",
    "~/Library/DBeaverData/workspace6",
    "~/.dbeaver4",
)


def _env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(ENV_PREFIX + name, default)


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _first_existing(candidates: tuple[str, ...]) -> Path | None:
    for raw in candidates:
        path = Path(os.path.expandvars(os.path.expanduser(raw)))
        if path.exists():
            return path
    return None


#: Installationsorte unter macOS.
_DBEAVER_CANDIDATES_MACOS = (
    "/Applications/DBeaver.app/Contents/MacOS/dbeaver",
    "~/Applications/DBeaver.app/Contents/MacOS/dbeaver",
)


def find_dbeaver_executable() -> Path | None:
    """Sucht die ausführbare DBeaver-Datei der jeweiligen Plattform.

    Unter Windows ist ``dbeaverc.exe`` die richtige Wahl: Es öffnet kein
    eigenes Konsolenfenster und schreibt seine Ausgabe ins aufrufende
    Terminal. Unter Linux heißt das Programm je nach Edition ``dbeaver-ce``
    oder ``dbeaver``, unter macOS liegt es im App-Bundle.

    Die Kommandozeilenparameter sind auf allen drei Plattformen dieselben —
    nur das automatische Ausführen braucht plattformspezifische Hilfe.
    """
    explicit = _env("DBEAVER_PATH")
    if explicit:
        return Path(explicit)

    if sys.platform == "win32":
        found = _first_existing(_DBEAVER_CANDIDATES)
        if found:
            return found
        which = shutil.which("dbeaverc") or shutil.which("dbeaver")
        return Path(which) if which else None

    if sys.platform == "darwin":
        found = _first_existing(_DBEAVER_CANDIDATES_MACOS)
        if found:
            return found

    which = shutil.which("dbeaver-ce") or shutil.which("dbeaver")
    return Path(which) if which else None


def find_dbvr_executable() -> Path | None:
    """Sucht die ``dbvr``-CLI im PATH oder an bekannten Stellen."""
    explicit = _env("DBVR_PATH")
    if explicit:
        return Path(explicit)

    which = shutil.which("dbvr")
    if which:
        return Path(which)

    if sys.platform == "win32":
        return _first_existing(
            (
                r"C:\Program Files\dbvr\dbvr.exe",
                r"%LOCALAPPDATA%\Programs\dbvr\dbvr.exe",
            )
        )
    return None


def dbeaver_executable_name() -> str:
    """Name der ausführbaren DBeaver-Datei auf diesem System."""
    if sys.platform == "win32":
        return "dbeaverc.exe"
    if sys.platform == "darwin":
        return "DBeaver.app"
    return "dbeaver-ce"


def example_dbeaver_path() -> str:
    """Beispielpfad für Fehlermeldungen — plattformgerecht, damit der Hinweis hilft."""
    if sys.platform == "win32":
        return r"C:\Program Files\DBeaver\dbeaverc.exe"
    if sys.platform == "darwin":
        return "/Applications/DBeaver.app/Contents/MacOS/dbeaver"
    return "/usr/bin/dbeaver-ce"


def example_workspace_path() -> str:
    """Beispielpfad für den Workspace, passend zum System."""
    if sys.platform == "win32":
        return r"%APPDATA%\DBeaverData\workspace6"
    if sys.platform == "darwin":
        return "~/Library/DBeaverData/workspace6"
    return "~/.local/share/DBeaverData/workspace6"


def find_workspace() -> Path | None:
    """Ermittelt das DBeaver-Workspace-Verzeichnis (``workspace6``)."""
    explicit = _env("WORKSPACE")
    if explicit:
        return Path(os.path.expandvars(os.path.expanduser(explicit)))

    if sys.platform == "win32":
        return _first_existing(_WORKSPACE_CANDIDATES_WIN)
    return _first_existing(_WORKSPACE_CANDIDATES_POSIX)


@dataclass
class Settings:
    """Laufzeitkonfiguration des Servers."""

    dbeaver_path: Path | None = field(default_factory=find_dbeaver_executable)
    dbvr_path: Path | None = field(default_factory=find_dbvr_executable)
    workspace: Path | None = field(default_factory=find_workspace)

    #: Verhindert alles außer lesenden Statements (SELECT/WITH/SHOW/…).
    read_only: bool = field(default_factory=lambda: _env_bool("READ_ONLY", True))

    #: Erlaubt das Senden von Strg+Enter an das DBeaver-Fenster.
    allow_autoexecute: bool = field(
        default_factory=lambda: _env_bool("ALLOW_AUTOEXECUTE", True)
    )

    #: Wartezeit, bis DBeaver den Editor geöffnet hat, bevor Tasten kommen.
    autoexecute_delay: float = field(
        default_factory=lambda: _env_float("AUTOEXECUTE_DELAY", 2.5)
    )

    #: Obergrenze für generierte SELECTs, wenn kein Limit angegeben wurde.
    default_limit: int = field(
        default_factory=lambda: int(_env("DEFAULT_LIMIT", "200") or 200)
    )

    #: Timeout für dbvr-Aufrufe in Sekunden.
    dbvr_timeout: float = field(default_factory=lambda: _env_float("DBVR_TIMEOUT", 60.0))

    #: Timeout für dbeaverc-Aufrufe in Sekunden.
    dbeaver_timeout: float = field(
        default_factory=lambda: _env_float("DBEAVER_TIMEOUT", 30.0)
    )

    #: Ablageort für generierte .sql-Dateien.
    scratch_dir: Path = field(
        default_factory=lambda: Path(
            os.path.expandvars(
                _env("SCRATCH_DIR")
                or (r"%TEMP%\dbeaver-ui-mcp" if sys.platform == "win32" else "/tmp/dbeaver-ui-mcp")
            )
        )
    )

    #: Bearer-Token für den HTTP-Transport. Leer = keine Authentifizierung.
    auth_token: str | None = field(default_factory=lambda: _env("TOKEN"))

    def require_dbeaver(self) -> Path:
        from .errors import ExecutableNotFound

        if self.dbeaver_path is None or not Path(self.dbeaver_path).exists():
            raise ExecutableNotFound(
                f"{dbeaver_executable_name()} wurde nicht gefunden. Bitte "
                f"{ENV_PREFIX}DBEAVER_PATH auf die ausführbare Datei setzen "
                f"(typisch: {example_dbeaver_path()})."
            )
        return Path(self.dbeaver_path)

    def require_dbvr(self) -> Path:
        from .errors import ExecutableNotFound

        if self.dbvr_path is None or not Path(self.dbvr_path).exists():
            raise ExecutableNotFound(
                "Die dbvr-CLI wurde nicht gefunden. Entweder dbvr installieren "
                "(https://dbeaver.io/dbvr/) und in den PATH legen, oder "
                f"{ENV_PREFIX}DBVR_PATH setzen. Ohne dbvr stehen nur die "
                "GUI-Tools zur Verfügung."
            )
        return Path(self.dbvr_path)

    def require_workspace(self) -> Path:
        from .errors import WorkspaceError

        if self.workspace is None or not Path(self.workspace).exists():
            raise WorkspaceError(
                "Der DBeaver-Workspace wurde nicht gefunden. Bitte "
                f"{ENV_PREFIX}WORKSPACE auf das workspace6-Verzeichnis setzen "
                f"(typisch: {example_workspace_path()})."
            )
        return Path(self.workspace)
