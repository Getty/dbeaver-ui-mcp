"""Windows-Backend: Fenstersteuerung über ``user32``.

Die Umsetzung nutzt ``ctypes`` statt pywin32 — es werden nur wenige
``user32``-Funktionen gebraucht, und so bleibt die Installation auf der
Windows-Maschine auf ``pip install`` ohne kompilierte Abhängigkeiten
beschränkt.
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass

from ..errors import GuiAutomationError

_IS_WINDOWS = sys.platform == "win32"

# Virtuelle Tastencodes.
VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_MENU = 0x12  # ALT
KEYEVENTF_KEYUP = 0x0002

SW_RESTORE = 9


@dataclass(frozen=True)
class Window:
    """Ein gefundenes Fenster."""

    hwnd: int
    title: str
    pid: int


def _user32():
    if not _IS_WINDOWS:
        raise GuiAutomationError(
            "Fenstersteuerung über user32 ist nur unter Windows verfügbar."
        )
    return ctypes.WinDLL("user32", use_last_error=True)


def list_windows(title_contains: str = "DBeaver") -> list[Window]:
    """Findet sichtbare Top-Level-Fenster, deren Titel den Text enthält."""
    user32 = _user32()
    windows: list[Window] = []
    needle = title_contains.casefold()

    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True

        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value

        if needle in title.casefold():
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            windows.append(Window(hwnd=hwnd, title=title, pid=pid.value))
        return True

    user32.EnumWindows(enum_proc_type(callback), 0)
    return windows


def focus_window(hwnd: int, verify: bool = True) -> bool:
    """Holt ein Fenster in den Vordergrund.

    Windows verhindert, dass ein Hintergrundprozess einfach den Fokus an sich
    reißt (Foreground Lock). Die hier verwendete Abfolge ist der übliche Weg
    darum herum: kurzer ALT-Anschlag, um die Sperre zu lösen, dann
    ``AttachThreadInput`` an den Thread des aktuellen Vordergrundfensters, um
    als berechtigter Aufrufer zu gelten.

    Gibt zurück, ob das Fenster danach wirklich vorne ist.
    """
    user32 = _user32()

    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)

    foreground = user32.GetForegroundWindow()
    if foreground == hwnd:
        return True

    # ALT-Anschlag: löst die Foreground-Sperre für den nächsten Aufruf.
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)

    current_thread = ctypes.windll.kernel32.GetCurrentThreadId()
    target_thread = user32.GetWindowThreadProcessId(hwnd, None)
    foreground_thread = (
        user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    )

    attached = []
    for thread in {target_thread, foreground_thread}:
        if (
            thread
            and thread != current_thread
            and user32.AttachThreadInput(current_thread, thread, True)
        ):
            attached.append(thread)
    try:
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
        user32.SetFocus(hwnd)
    finally:
        for thread in attached:
            user32.AttachThreadInput(current_thread, thread, False)

    if not verify:
        return True

    # Kurz nachfassen — der Fensterwechsel ist asynchron.
    for _ in range(10):
        if user32.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.05)
    return False


class WindowsBackend:
    """Backend für Windows."""

    name = "windows/user32"

    def is_available(self) -> tuple[bool, str]:
        if not _IS_WINDOWS:
            return False, "Läuft nicht unter Windows."
        return True, "user32 verfügbar."

    def find_window(self, marker: str, title_contains: str) -> Window | None:
        marker_folded = marker.casefold()
        for window in list_windows(title_contains):
            if marker_folded in window.title.casefold():
                return window
        return None

    def window_title(self, handle: Window) -> str:
        return handle.title

    def focus_and_send_ctrl_enter(self, handle: Window) -> None:
        """Sendet Strg+Enter — nur wenn das Fenster wirklich den Fokus hat.

        In DBeaver führt Strg+Enter das Statement unter dem Cursor aus. Die
        Fokusprüfung ist nicht optional: Ohne sie könnte die Tastenkombination
        in einem beliebigen anderen Programm landen, das gerade vorne ist.
        """
        user32 = _user32()

        if not focus_window(handle.hwnd):
            raise GuiAutomationError(
                "Das DBeaver-Fenster ließ sich nicht in den Vordergrund holen — "
                "Strg+Enter wurde deshalb nicht gesendet, um die Tastenkombination "
                "nicht an ein fremdes Fenster zu schicken. Die Abfrage steht im "
                "Editor und kann von Hand ausgeführt werden. (Häufige Ursache: ein "
                "Vollbild-Fenster oder eine Anwendung mit Administratorrechten "
                "blockiert den Fokuswechsel.)"
            )

        # Sicherstellen, dass keine Modifier aus vorherigen Eingaben hängen.
        time.sleep(0.1)

        user32.keybd_event(VK_CONTROL, 0, 0, 0)
        user32.keybd_event(VK_RETURN, 0, 0, 0)
        time.sleep(0.05)
        user32.keybd_event(VK_RETURN, 0, KEYEVENTF_KEYUP, 0)
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
