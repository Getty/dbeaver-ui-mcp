"""Kommandozeileneinstieg — wählt Transport und Konfiguration."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import Settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dbeaver-ui-mcp",
        description=(
            "MCP-Server, der eine laufende DBeaver-Installation für einen "
            "KI-Assistenten ansprechbar macht."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Beispiele:\n"
            "  dbeaver-ui-mcp\n"
            "      stdio-Transport, für einen Assistenten auf derselben Maschine.\n\n"
            "  dbeaver-ui-mcp --transport http --host 0.0.0.0 --port 8000 \\\n"
            "                     --token geheim\n"
            "      erreichbar über das Netz, mit Bearer-Token abgesichert.\n\n"
            "  dbeaver-ui-mcp --status\n"
            "      prüft die Installation und beendet sich wieder.\n"
        ),
    )

    parser.add_argument(
        "--transport",
        choices=("stdio", "http"),
        default="stdio",
        help="Transport. stdio für lokal, http für über das Netz (Vorgabe: stdio).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Adresse für den HTTP-Transport (Vorgabe: 127.0.0.1).",
    )
    parser.add_argument(
        "--port", type=int, default=8000, help="Port für den HTTP-Transport."
    )
    parser.add_argument(
        "--token",
        default=None,
        help=(
            "Bearer-Token für den HTTP-Transport. Ohne Token ist der Server "
            "für jeden erreichbar, der den Port erreicht."
        ),
    )

    parser.add_argument("--dbeaver-path", type=Path, help="Pfad zu dbeaverc.exe.")
    parser.add_argument("--dbvr-path", type=Path, help="Pfad zur dbvr-CLI.")
    parser.add_argument(
        "--workspace", type=Path, help="DBeaver-Workspace (workspace6-Verzeichnis)."
    )

    parser.add_argument(
        "--allow-write",
        action="store_true",
        help=(
            "Hebt den Read-only-Schutz auf. Danach kann der Assistent Daten "
            "verändern und löschen."
        ),
    )
    parser.add_argument(
        "--no-autoexecute",
        action="store_true",
        help=(
            "Öffnet Abfragen im Editor, führt sie aber nicht per Strg+Enter aus."
        ),
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Zeigt die erkannte Installation und beendet sich.",
    )

    return parser


def settings_from_args(args: argparse.Namespace) -> Settings:
    """Baut die Konfiguration; Kommandozeile schlägt Umgebungsvariablen."""
    settings = Settings()

    if args.dbeaver_path:
        settings.dbeaver_path = args.dbeaver_path
    if args.dbvr_path:
        settings.dbvr_path = args.dbvr_path
    if args.workspace:
        settings.workspace = args.workspace
    if args.allow_write:
        settings.read_only = False
    if args.no_autoexecute:
        settings.allow_autoexecute = False
    if args.token:
        settings.auth_token = args.token

    return settings


def _print_status(settings: Settings) -> int:
    """Gibt einen Installationsbericht aus. Rückgabe ist der Exit-Code."""
    from . import server

    server.configure(settings)

    # Je nach FastMCP-Version ist das registrierte Werkzeug entweder die
    # Funktion selbst oder ein Wrapper, der sie unter .fn führt.
    tool = getattr(server.dbeaver_status, "fn", server.dbeaver_status)
    status = tool()

    print("DBeaver-UI-MCP — Installationsbericht\n")
    for key in (
        "platform",
        "dbeaver_executable",
        "dbvr_executable",
        "workspace",
        "connection_count",
        "read_only",
        "autoexecute_allowed",
        "autoexecute_backend",
        "autoexecute_usable",
    ):
        if key in status:
            print(f"  {key:22} {status[key]}")

    if status.get("projects"):
        print(f"  {'projects':22} {', '.join(status['projects'])}")

    if status.get("autoexecute_note"):
        print(f"\n  Hinweis zum Autoexecute: {status['autoexecute_note']}")

    if status.get("workspace_error"):
        print(f"\n  Workspace-Fehler: {status['workspace_error']}")

    if status.get("missing"):
        print("\nNicht gefunden:")
        for item in status["missing"]:
            print(f"  - {item}")
        return 1

    print("\nAlles gefunden.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = settings_from_args(args)

    if args.status:
        return _print_status(settings)

    from . import server

    server.configure(settings)

    if args.transport == "http":
        if not settings.auth_token:
            print(
                "Warnung: HTTP-Transport ohne --token. Jeder, der den Port "
                "erreicht, kann Abfragen auf deinen Datenbanken ausführen.",
                file=sys.stderr,
            )
        server.mcp.run(transport="http", host=args.host, port=args.port)
    else:
        server.mcp.run()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
