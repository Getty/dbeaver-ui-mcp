"""Fenstersteuerung — plattformabhängig, mit gemeinsamer Ablaufsteuerung.

Nach ``-f query.sql`` steht die Abfrage im Editor, ist aber nicht ausgeführt.
Dafür braucht es Strg+Enter, und das lässt sich nur über die
Fenstersteuerung des jeweiligen Systems senden.

Der Ablauf ist überall derselbe und liegt deshalb hier:

1. Warten, bis der Dateiname im Fenstertitel auftaucht — der Beleg dafür,
   dass DBeaver den gewünschten Editor geöffnet hat.
2. Das Fenster in den Vordergrund holen und **prüfen**, dass es wirklich
   vorne ist.
3. Erst dann Strg+Enter senden.

Was sich je System unterscheidet — Fenster finden, fokussieren, Tasten
senden — steckt in den Backends.

Sicherheitsprinzip: **Es werden nie Tasten ins Blaue gesendet.** Lässt sich
der Fokus nicht bestätigen, wird nichts gesendet und ehrlich gemeldet, dass
die Abfrage geöffnet, aber nicht ausgeführt wurde.
"""

from __future__ import annotations

import sys
import time
from typing import Any, Protocol

DEFAULT_TITLE_MARKER = "DBeaver"


class Backend(Protocol):
    """Was ein plattformspezifisches Backend können muss."""

    name: str

    def is_available(self) -> tuple[bool, str]:
        """Gibt zurück, ob das Backend nutzbar ist, und warum ggf. nicht."""
        ...

    def find_window(self, marker: str, title_contains: str) -> Any | None:
        """Sucht ein Fenster, dessen Titel beide Zeichenketten enthält."""
        ...

    def window_title(self, handle: Any) -> str:
        """Titel des Fensters, für die Rückmeldung an den Nutzer."""
        ...

    def focus_and_send_ctrl_enter(self, handle: Any) -> None:
        """Fokussiert das Fenster und sendet Strg+Enter.

        Wirft :class:`GuiAutomationError`, wenn sich der Fokus nicht
        bestätigen lässt — dann darf nichts gesendet werden.
        """
        ...


def get_backend() -> Backend | None:
    """Wählt das Backend für das laufende System."""
    if sys.platform == "win32":
        from .windows import WindowsBackend

        return WindowsBackend()
    if sys.platform.startswith("linux"):
        from .linux import LinuxBackend

        return LinuxBackend()
    return None


def backend_status() -> dict[str, Any]:
    """Beschreibt für die Diagnose, ob und womit Autoexecute möglich ist."""
    backend = get_backend()
    if backend is None:
        return {
            "backend": None,
            "available": False,
            "reason": (
                f"Für {sys.platform} gibt es kein Backend. Abfragen werden "
                "geöffnet, aber nicht ausgeführt."
            ),
        }

    available, reason = backend.is_available()
    return {"backend": backend.name, "available": available, "reason": reason}


def wait_for_editor(
    backend: Backend,
    marker: str,
    timeout: float,
    poll_interval: float = 0.25,
    title_contains: str = DEFAULT_TITLE_MARKER,
) -> Any | None:
    """Wartet, bis der Editor mit ``marker`` im Titel auftaucht.

    Deutlich verlässlicher als eine feste Wartezeit: Ein laufendes DBeaver
    reagiert in Millisekunden, ein kalt startendes braucht zwanzig Sekunden.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        handle = backend.find_window(marker, title_contains)
        if handle is not None:
            return handle
        time.sleep(poll_interval)
    return None


def autoexecute(
    marker: str,
    timeout: float = 15.0,
    title_contains: str = DEFAULT_TITLE_MARKER,
) -> tuple[bool, str]:
    """Wartet auf den Editor und führt die Abfrage mit Strg+Enter aus.

    Gibt ``(erfolg, meldung)`` zurück statt eine Ausnahme zu werfen: Ein
    fehlgeschlagenes Autoexecute ist kein Fehlschlag des ganzen Vorgangs — die
    Abfrage steht ja im Editor. Das Modell soll das dem Nutzer sagen können,
    ohne dass der Werkzeugaufruf als gescheitert gilt.
    """
    from ..errors import GuiAutomationError

    backend = get_backend()
    if backend is None:
        return False, (
            f"Autoexecute übersprungen: Für {sys.platform} gibt es kein Backend. "
            "Bitte im Editor Strg+Enter drücken."
        )

    available, reason = backend.is_available()
    if not available:
        return False, f"Autoexecute übersprungen: {reason}"

    handle = wait_for_editor(backend, marker, timeout, title_contains=title_contains)
    if handle is None:
        return False, (
            f"Der Editor {marker!r} tauchte innerhalb von {timeout:.0f}s nicht im "
            "Fenstertitel auf. Die Abfrage wurde geöffnet, aber nicht ausgeführt "
            "— bitte im Editor Strg+Enter drücken."
        )

    title = backend.window_title(handle)
    try:
        backend.focus_and_send_ctrl_enter(handle)
    except GuiAutomationError as exc:
        return False, str(exc)

    return True, f"Abfrage in {title!r} mit Strg+Enter ausgeführt."


__all__ = ["autoexecute", "backend_status", "get_backend", "wait_for_editor", "Backend"]
