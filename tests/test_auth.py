"""Tests der Bearer-Authentifizierung über einen echten HTTP-Server.

Diese Tests starten den Server als Unterprozess und sprechen ihn über das Netz
an. Das ist aufwendiger als ein Unit-Test, aber notwendig: Der Fehler, den sie
absichern, lässt sich in-process nicht nachstellen.

Hintergrund: ``get_http_headers()`` entfernt in der Voreinstellung den
``authorization``-Header. Eine Middleware, die ihn ohne ``include_all=True``
liest, weist deshalb *jede* Anfrage ab — auch die mit gültigem Token. Umgekehrt
darf die Unterscheidung zwischen HTTP und stdio nicht daran hängen, ob ein
``authorization``-Header vorliegt, sonst käme eine Anfrage ohne Token
ungeprüft durch.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time

import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

TOKEN = "test-token-4711"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_port(port: int, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.1)
    return False


@pytest.fixture(scope="module")
def http_server():
    """Startet den Server mit Token-Schutz und gibt seine URL zurück."""
    port = free_port()
    proc = subprocess.Popen(
        [
            sys.executable, "-m", "dbeaver_ui_mcp",
            "--transport", "http",
            "--host", "127.0.0.1",
            "--port", str(port),
            "--token", TOKEN,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    if not wait_for_port(port):
        proc.kill()
        pytest.fail("Der HTTP-Server ist nicht rechtzeitig gestartet.")

    yield f"http://127.0.0.1:{port}/mcp"

    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


async def list_tools_with(url: str, headers: dict[str, str]):
    async with Client(StreamableHttpTransport(url, headers=headers)) as client:
        return await client.list_tools()


async def assert_denied(url: str, headers: dict[str, str]) -> None:
    """Stellt sicher, dass der Zugriff scheitert.

    Bewusst nicht auf einen Ausnahmetyp festgelegt: Je nachdem, in welcher
    Phase des Handshakes die Middleware greift, meldet der Client einen
    Protokoll- oder einen Transportfehler. Die zu prüfende Aussage ist, dass
    *keine* Werkzeugliste herauskommt.
    """
    try:
        tools = await list_tools_with(url, headers)
    except Exception:
        return
    raise AssertionError(
        f"Zugriff wurde erlaubt, obwohl er hätte scheitern müssen — "
        f"{len(tools)} Werkzeuge sichtbar mit Headern {headers!r}."
    )


class TestBearerAuth:
    async def test_valid_token_grants_access(self, http_server):
        # Der eigentliche Regressionstest: Ein gültiges Token muss durchkommen.
        tools = await list_tools_with(http_server, {"Authorization": f"Bearer {TOKEN}"})
        assert len(tools) > 0
        assert any(t.name == "dbeaver_status" for t in tools)

    async def test_missing_token_is_rejected(self, http_server):
        await assert_denied(http_server, {})

    async def test_wrong_token_is_rejected(self, http_server):
        await assert_denied(http_server, {"Authorization": "Bearer falsch"})

    async def test_token_without_bearer_prefix_is_rejected(self, http_server):
        await assert_denied(http_server, {"Authorization": TOKEN})

    async def test_token_as_prefix_is_rejected(self, http_server):
        # Schutz gegen einen Vergleich, der nur den Anfang prüft.
        await assert_denied(http_server, {"Authorization": f"Bearer {TOKEN}-und-mehr"})

    async def test_empty_bearer_is_rejected(self, http_server):
        await assert_denied(http_server, {"Authorization": "Bearer "})


class TestStdioNeedsNoToken:
    async def test_in_process_client_works_without_headers(self):
        """Über stdio darf die Middleware nicht greifen.

        Sonst wäre der lokale Betrieb unbenutzbar, sobald ein Token
        konfiguriert ist.
        """
        from fastmcp import Client as InProcessClient

        from dbeaver_ui_mcp import server
        from dbeaver_ui_mcp.config import Settings

        settings = Settings()
        settings.auth_token = TOKEN
        server.configure(settings)

        async with InProcessClient(server.mcp) as client:
            tools = await client.list_tools()

        assert len(tools) > 0
