"""Linux-Backend: Fenstersteuerung über ``xdotool``.

``xdotool`` spricht das X11-Protokoll und ist in praktisch jeder Distribution
paketiert (``apt install xdotool``, ``dnf install xdotool``). Damit bleibt das
Backend abhängigkeitsfrei auf Python-Seite.

Zur Wahl der Methode: ``xdotool key --window <id>`` würde die Tasten ohne
Fokuswechsel direkt an das Fenster schicken. Das ist verlockend, funktioniert
bei DBeaver aber nicht verlässlich — die Anwendung ist SWT/Java, und Java-
Oberflächen verwerfen über ``XSendEvent`` zugestellte Ereignisse häufig als
synthetisch. Deshalb wird das Fenster erst aktiviert und die Tastenkombination
dann global gesendet, genau wie unter Windows.

Wayland: Unter einer nativen Wayland-Sitzung kann ``xdotool`` fremde Fenster
weder auflisten noch fokussieren. Das wird erkannt und ehrlich gemeldet,
statt es zu versuchen und stumm zu scheitern.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass

from ..errors import GuiAutomationError

_TIMEOUT = 5.0


@dataclass(frozen=True)
class Window:
    """Ein gefundenes X11-Fenster."""

    window_id: str
    title: str


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["xdotool", *args],
        capture_output=True,
        text=True,
        timeout=_TIMEOUT,
        check=False,
    )


def _is_wayland() -> bool:
    if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
        return True
    return bool(os.environ.get("WAYLAND_DISPLAY")) and not os.environ.get("DISPLAY")


class LinuxBackend:
    """Backend für X11-Sitzungen unter Linux."""

    name = "linux/xdotool"

    def is_available(self) -> tuple[bool, str]:
        if shutil.which("xdotool") is None:
            return False, (
                "xdotool ist nicht installiert. Zum automatischen Ausführen: "
                "'apt install xdotool' bzw. 'dnf install xdotool'. Ohne das "
                "Werkzeug werden Abfragen geöffnet, aber nicht ausgeführt."
            )
        if not os.environ.get("DISPLAY"):
            return False, (
                "Keine X11-Anzeige gefunden (DISPLAY ist nicht gesetzt). Läuft "
                "der Server in einer Sitzung ohne grafische Oberfläche?"
            )
        if _is_wayland():
            return False, (
                "Die Sitzung läuft unter Wayland, wo xdotool fremde Fenster "
                "nicht steuern kann. Abfragen werden geöffnet, aber nicht "
                "ausgeführt — bitte im Editor Strg+Enter drücken."
            )
        return True, "xdotool verfügbar."

    def find_window(self, marker: str, title_contains: str) -> Window | None:
        result = _run(["search", "--name", title_contains])
        if result.returncode != 0:
            return None

        marker_folded = marker.casefold()
        for window_id in result.stdout.split():
            title_result = _run(["getwindowname", window_id])
            if title_result.returncode != 0:
                continue
            title = title_result.stdout.strip()
            if marker_folded in title.casefold():
                return Window(window_id=window_id, title=title)
        return None

    def window_title(self, handle: Window) -> str:
        return handle.title

    def focus_and_send_ctrl_enter(self, handle: Window) -> None:
        """Aktiviert das Fenster und sendet Strg+Enter.

        Wie unter Windows gilt: Lässt sich der Fokus nicht bestätigen, wird
        nichts gesendet — sonst landet die Tastenkombination in dem Programm,
        das gerade vorne ist.
        """
        activate = _run(["windowactivate", "--sync", handle.window_id])
        if activate.returncode != 0:
            raise GuiAutomationError(
                f"Das DBeaver-Fenster ließ sich nicht aktivieren: "
                f"{activate.stderr.strip() or 'unbekannter Fehler'}. Strg+Enter "
                "wurde nicht gesendet; die Abfrage steht im Editor."
            )

        # Der Fensterwechsel ist asynchron — kurz nachfassen.
        for _ in range(10):
            active = _run(["getactivewindow"])
            if active.returncode == 0 and active.stdout.strip() == handle.window_id:
                break
            time.sleep(0.05)
        else:
            raise GuiAutomationError(
                "Das DBeaver-Fenster kam nicht in den Vordergrund — Strg+Enter "
                "wurde deshalb nicht gesendet, um die Tastenkombination nicht an "
                "ein fremdes Fenster zu schicken. Die Abfrage steht im Editor und "
                "kann von Hand ausgeführt werden."
            )

        # --clearmodifiers löst hängende Modifier, die sonst die Kombination
        # verfälschen würden (etwa ein noch gedrücktes Alt).
        send = _run(["key", "--clearmodifiers", "ctrl+Return"])
        if send.returncode != 0:
            raise GuiAutomationError(
                f"Strg+Enter konnte nicht gesendet werden: "
                f"{send.stderr.strip() or 'unbekannter Fehler'}."
            )
