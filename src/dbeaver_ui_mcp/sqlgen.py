"""SQL-Erzeugung und Read-only-Prüfung.

Zwei Aufgaben:

1. Aus Schema/Tabelle/Filter ein ``SELECT`` bauen, bei dem die *Bezeichner*
   korrekt für den jeweiligen Dialekt gequotet sind.
2. Prüfen, ob ein Statement im Read-only-Modus laufen darf.

Zur Ehrlichkeit über die Grenzen: ``where`` und ``order_by`` sind
SQL-Ausdrücke und werden unverändert übernommen — sie lassen sich nicht
quoten, ohne sie unbrauchbar zu machen. Der Schutz dagegen ist der
Read-only-Guard, der das *fertige* Statement prüft, plus die Tatsache, dass
das SQL im Editor sichtbar wird, bevor es Wirkung entfaltet.
"""

from __future__ import annotations

import re

from .errors import UnsafeStatement

#: Quoting-Zeichen je DBeaver-Provider-ID.
_QUOTES: dict[str, tuple[str, str]] = {
    "mysql": ("`", "`"),
    "mariadb": ("`", "`"),
    "sqlserver": ("[", "]"),
    "mssql": ("[", "]"),
    "sybase": ("[", "]"),
}
_DEFAULT_QUOTE = ('"', '"')

#: Statements, die im Read-only-Modus erlaubt sind.
_READ_KEYWORDS = frozenset(
    {"select", "with", "show", "describe", "desc", "explain", "values", "table", "call"}
)

#: Statements, die im Read-only-Modus immer abgelehnt werden.
_WRITE_KEYWORDS = frozenset(
    {
        "insert", "update", "delete", "merge", "upsert", "replace",
        "drop", "create", "alter", "truncate", "rename", "comment",
        "grant", "revoke", "commit", "rollback", "savepoint",
        "set", "reset", "vacuum", "analyze", "reindex", "cluster",
        "copy", "load", "import", "export", "lock", "unlock",
        "begin", "start", "do", "execute", "prepare", "deallocate", "refresh",
    }
)

_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)


def quote_identifier(name: str, provider: str | None = None) -> str:
    """Quotet einen einzelnen Bezeichner für den Dialekt des Providers.

    Das schließende Quote-Zeichen wird nach SQL-Konvention verdoppelt, bei
    ``[…]`` wird nur ``]`` verdoppelt. Ein Bezeichner mit einem Nullbyte oder
    Zeilenumbruch wird abgelehnt — das ist nie ein legitimer Tabellenname und
    wäre ein Versuch, aus dem Quoting auszubrechen.
    """
    if not name or not name.strip():
        raise UnsafeStatement("Leerer Bezeichner ist nicht zulässig.")
    if "\x00" in name or "\n" in name or "\r" in name:
        raise UnsafeStatement(f"Unzulässige Zeichen im Bezeichner: {name!r}")

    open_q, close_q = _QUOTES.get((provider or "").lower(), _DEFAULT_QUOTE)
    return f"{open_q}{name.replace(close_q, close_q * 2)}{close_q}"


def quote_qualified_name(
    table: str, schema: str | None = None, provider: str | None = None
) -> str:
    """Baut einen qualifizierten Tabellennamen wie ``"public"."orders"``.

    Enthält ``table`` bereits einen Punkt, wird es als schon qualifiziert
    behandelt und Stück für Stück gequotet — so funktioniert sowohl
    ``open_table(schema="public", table="orders")`` als auch
    ``open_table(table="public.orders")``.
    """
    parts: list[str] = []
    if schema:
        parts.append(schema)
    parts.extend(p for p in table.split(".") if p)

    if not parts:
        raise UnsafeStatement("Es wurde kein Tabellenname angegeben.")

    return ".".join(quote_identifier(p, provider) for p in parts)


def strip_comments(sql: str) -> str:
    """Entfernt Kommentare, damit der Guard nicht durch sie getäuscht wird."""
    return _BLOCK_COMMENT.sub(" ", _LINE_COMMENT.sub(" ", sql))


def split_statements(sql: str) -> list[str]:
    """Zerlegt SQL an Semikolons — Semikolons in Literalen ausgenommen.

    Ein bewusst einfacher Scanner: Er kennt einfache Anführungszeichen,
    doppelte Anführungszeichen, Backticks und eckige Klammern. Für die
    Guard-Entscheidung reicht das; er wird nicht zum Ausführen benutzt.
    """
    statements: list[str] = []
    current: list[str] = []
    quote: str | None = None
    i = 0

    while i < len(sql):
        char = sql[i]

        if quote:
            current.append(char)
            if char == quote:
                # Verdoppeltes Quote innerhalb eines Literals überspringen.
                if i + 1 < len(sql) and sql[i + 1] == quote:
                    current.append(sql[i + 1])
                    i += 2
                    continue
                quote = None
            i += 1
            continue

        if char in "'\"`":
            quote = char
            current.append(char)
        elif char == "[":
            quote = "]"
            current.append(char)
        elif char == ";":
            statements.append("".join(current))
            current = []
        else:
            current.append(char)
        i += 1

    statements.append("".join(current))
    return [s.strip() for s in statements if s.strip()]


def first_keyword(statement: str) -> str:
    """Liefert das erste Schlüsselwort eines Statements in Kleinschreibung."""
    cleaned = strip_comments(statement).strip()
    # Führende Klammern erlauben: (SELECT …) UNION (SELECT …)
    cleaned = cleaned.lstrip("( \t\n\r")
    match = re.match(r"[A-Za-z_]+", cleaned)
    return match.group(0).lower() if match else ""


def assert_read_only(sql: str) -> None:
    """Wirft :class:`UnsafeStatement`, wenn ``sql`` etwas verändern könnte.

    Geprüft wird *jedes* Statement, nicht nur das erste — sonst könnte ein
    angehängtes ``; DELETE FROM …`` durchrutschen. Unbekannte Schlüsselwörter
    werden abgelehnt, nicht durchgewinkt.
    """
    statements = split_statements(strip_comments(sql))
    if not statements:
        raise UnsafeStatement("Das Statement ist leer.")

    for statement in statements:
        keyword = first_keyword(statement)
        if not keyword:
            raise UnsafeStatement(f"Kein SQL-Schlüsselwort erkannt in: {statement[:80]!r}")
        if keyword in _WRITE_KEYWORDS:
            raise UnsafeStatement(
                f"{keyword.upper()} ist im Read-only-Modus gesperrt. "
                "Der Server läuft mit DBEAVER_MCP_READ_ONLY=true; zum Schreiben "
                "muss der Betreiber das bewusst abschalten."
            )
        if keyword not in _READ_KEYWORDS:
            raise UnsafeStatement(
                f"Unbekanntes Statement {keyword.upper()!r} — im Read-only-Modus "
                "sind nur lesende Abfragen erlaubt."
            )


def build_select(
    table: str,
    schema: str | None = None,
    columns: str | None = None,
    where: str | None = None,
    order_by: str | None = None,
    limit: int | None = None,
    provider: str | None = None,
) -> str:
    """Baut ein lesbares ``SELECT`` für den Editor.

    Das Ergebnis ist mehrzeilig formatiert, weil ein Mensch es im SQL-Editor
    zu sehen bekommt.
    """
    target = quote_qualified_name(table, schema, provider)
    select_list = (columns or "*").strip() or "*"

    lines = [f"SELECT {select_list}", f"FROM {target}"]

    if where and where.strip():
        lines.append(f"WHERE {where.strip()}")
    if order_by and order_by.strip():
        lines.append(f"ORDER BY {order_by.strip()}")
    if limit is not None and limit > 0:
        lines.append(_limit_clause(limit, provider))

    return "\n".join(lines) + ";"


def _limit_clause(limit: int, provider: str | None) -> str:
    """Dialektgerechte Zeilenbegrenzung.

    Oracle und SQL Server kennen kein ``LIMIT``. Für Oracle ab 12c und
    SQL Server ab 2012 ist ``FETCH FIRST … ROWS ONLY`` der Standardweg —
    er setzt allerdings ein ``ORDER BY`` voraus, weshalb der aufrufende Code
    das anbieten sollte.
    """
    prov = (provider or "").lower()
    if prov in {"oracle", "sqlserver", "mssql", "db2"}:
        return f"FETCH FIRST {int(limit)} ROWS ONLY"
    return f"LIMIT {int(limit)}"
