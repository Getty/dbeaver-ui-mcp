"""Tests der Fenstersteuerung.

Die plattformspezifischen Aufrufe selbst lassen sich ohne Bildschirm nicht
prüfen. Testbar — und wichtiger — ist die Ablaufsteuerung darüber: dass auf
den richtigen Fenstertitel gewartet wird, dass ohne bestätigten Fokus nichts
gesendet wird, und dass ein fehlgeschlagenes Autoexecute als Meldung statt als
Ausnahme zurückkommt.
"""

from __future__ import annotations

import stat
import sys

import pytest

from dbeaver_ui_mcp import ui
from dbeaver_ui_mcp.errors import GuiAutomationError


class FakeBackend:
    """Backend-Attrappe, die protokolliert, was mit ihr geschieht."""

    name = "fake"

    def __init__(
        self,
        titles: list[str] | None = None,
        available: bool = True,
        reason: str = "verfügbar",
        focus_fails: bool = False,
        appear_after: int = 0,
    ):
        self.titles = titles if titles is not None else ["bestellung-4711.sql - DBeaver"]
        self._available = available
        self._reason = reason
        self.focus_fails = focus_fails
        self.appear_after = appear_after
        self.lookups = 0
        self.keys_sent = 0

    def is_available(self):
        return self._available, self._reason

    def find_window(self, marker, title_contains):
        self.lookups += 1
        if self.lookups <= self.appear_after:
            return None
        for title in self.titles:
            if marker.casefold() in title.casefold() and title_contains in title:
                return title
        return None

    def window_title(self, handle):
        return handle

    def focus_and_send_ctrl_enter(self, handle):
        if self.focus_fails:
            raise GuiAutomationError("Fokus konnte nicht bestätigt werden.")
        self.keys_sent += 1


@pytest.fixture
def use_backend(monkeypatch):
    def _install(backend):
        monkeypatch.setattr(ui, "get_backend", lambda: backend)
        return backend

    return _install


class TestAutoexecute:
    def test_success(self, use_backend):
        backend = use_backend(FakeBackend())
        ok, message = ui.autoexecute("bestellung-4711.sql", timeout=1)
        assert ok is True
        assert backend.keys_sent == 1
        assert "bestellung-4711.sql" in message

    def test_nothing_sent_when_focus_cannot_be_confirmed(self, use_backend):
        # Der sicherheitskritische Fall: Lieber nicht ausführen, als
        # Strg+Enter an ein fremdes Fenster zu schicken.
        backend = use_backend(FakeBackend(focus_fails=True))
        ok, message = ui.autoexecute("bestellung-4711.sql", timeout=1)
        assert ok is False
        assert backend.keys_sent == 0
        assert "Fokus" in message

    def test_editor_never_appears(self, use_backend):
        backend = use_backend(FakeBackend(titles=["Etwas anderes - DBeaver"]))
        ok, message = ui.autoexecute("bestellung-4711.sql", timeout=0.5)
        assert ok is False
        assert backend.keys_sent == 0
        assert "Strg+Enter" in message  # Handlungsanweisung für den Nutzer

    def test_waits_for_slow_editor(self, use_backend):
        # Ein kalt startendes DBeaver braucht länger — es wird gepollt, nicht
        # blind gewartet.
        backend = use_backend(FakeBackend(appear_after=2))
        ok, _ = ui.autoexecute("bestellung-4711.sql", timeout=5)
        assert ok is True
        assert backend.lookups > 2

    def test_unavailable_backend_reports_reason(self, use_backend):
        backend = use_backend(
            FakeBackend(available=False, reason="xdotool ist nicht installiert.")
        )
        ok, message = ui.autoexecute("x.sql", timeout=1)
        assert ok is False
        assert "xdotool" in message
        assert backend.keys_sent == 0

    def test_no_backend_at_all(self, monkeypatch):
        monkeypatch.setattr(ui, "get_backend", lambda: None)
        ok, message = ui.autoexecute("x.sql", timeout=1)
        assert ok is False
        assert "Strg+Enter" in message

    def test_never_raises(self, use_backend):
        """Ein Fehlschlag darf den Werkzeugaufruf nicht scheitern lassen —
        die Abfrage steht ja im Editor."""
        use_backend(FakeBackend(focus_fails=True))
        ok, message = ui.autoexecute("x.sql", timeout=0.3)
        assert (ok, isinstance(message, str)) == (False, True)


class TestBackendSelection:
    def test_returns_backend_for_current_platform(self):
        backend = ui.get_backend()
        if sys.platform == "win32":
            assert backend.name == "windows/user32"
        elif sys.platform.startswith("linux"):
            assert backend.name == "linux/xdotool"
        else:
            assert backend is None

    def test_status_shape(self):
        status = ui.backend_status()
        assert set(status) >= {"backend", "available", "reason"}
        assert isinstance(status["available"], bool)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="nur Linux")
class TestLinuxBackend:
    def test_missing_xdotool_is_reported(self, monkeypatch):
        from dbeaver_ui_mcp.ui.linux import LinuxBackend

        monkeypatch.setattr("shutil.which", lambda _: None)
        available, reason = LinuxBackend().is_available()
        assert available is False
        assert "xdotool" in reason
        assert "install" in reason  # Der Nutzer bekommt eine Anleitung.

    def test_missing_display_is_reported(self, monkeypatch):
        from dbeaver_ui_mcp.ui.linux import LinuxBackend

        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/xdotool")
        monkeypatch.delenv("DISPLAY", raising=False)
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        available, reason = LinuxBackend().is_available()
        assert available is False
        assert "DISPLAY" in reason

    def test_wayland_is_detected(self, monkeypatch):
        from dbeaver_ui_mcp.ui.linux import LinuxBackend

        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/xdotool")
        monkeypatch.setenv("DISPLAY", ":0")
        monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
        available, reason = LinuxBackend().is_available()
        assert available is False
        assert "Wayland" in reason

    def test_x11_session_is_usable(self, monkeypatch):
        from dbeaver_ui_mcp.ui.linux import LinuxBackend

        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/xdotool")
        monkeypatch.setenv("DISPLAY", ":0")
        monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
        available, _ = LinuxBackend().is_available()
        assert available is True

    def test_find_window_matches_title(self, tmp_path, monkeypatch):
        """Prüft den xdotool-Aufruf gegen eine Attrappe im PATH."""
        fake = tmp_path / "xdotool"
        fake.write_text(
            f"""#!{sys.executable}
import sys
args = sys.argv[1:]
if args[0] == "search":
    print("111\\n222")
elif args[0] == "getwindowname":
    print({{"111": "Anderes Fenster - DBeaver",
            "222": "bestellung-4711.sql - DBeaver 26.0"}}[args[1]])
""",
            encoding="utf-8",
        )
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setenv("PATH", str(tmp_path))

        from dbeaver_ui_mcp.ui.linux import LinuxBackend

        window = LinuxBackend().find_window("bestellung-4711.sql", "DBeaver")
        assert window is not None
        assert window.window_id == "222"
        assert "bestellung-4711.sql" in window.title

    def test_find_window_returns_none_without_match(self, tmp_path, monkeypatch):
        fake = tmp_path / "xdotool"
        fake.write_text(
            f"""#!{sys.executable}
import sys
args = sys.argv[1:]
if args[0] == "search":
    print("111")
elif args[0] == "getwindowname":
    print("Ganz was anderes - DBeaver")
""",
            encoding="utf-8",
        )
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setenv("PATH", str(tmp_path))

        from dbeaver_ui_mcp.ui.linux import LinuxBackend

        assert LinuxBackend().find_window("gibtsnicht.sql", "DBeaver") is None
