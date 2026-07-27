"""Tests für SQL-Erzeugung und Read-only-Guard."""

from __future__ import annotations

import pytest

from dbeaver_ui_mcp import sqlgen
from dbeaver_ui_mcp.errors import UnsafeStatement


class TestQuoteIdentifier:
    def test_default_dialect_uses_double_quotes(self):
        assert sqlgen.quote_identifier("orders") == '"orders"'
        assert sqlgen.quote_identifier("orders", "postgresql") == '"orders"'

    def test_mysql_uses_backticks(self):
        assert sqlgen.quote_identifier("orders", "mysql") == "`orders`"
        assert sqlgen.quote_identifier("orders", "mariadb") == "`orders`"

    def test_sqlserver_uses_brackets(self):
        assert sqlgen.quote_identifier("orders", "sqlserver") == "[orders]"

    def test_closing_quote_is_doubled(self):
        # Der Kern des Injection-Schutzes: Ein Bezeichner darf nicht aus
        # seinem Quoting ausbrechen können.
        assert sqlgen.quote_identifier('ord"ers') == '"ord""ers"'
        assert sqlgen.quote_identifier("ord`ers", "mysql") == "`ord``ers`"
        assert sqlgen.quote_identifier("ord]ers", "sqlserver") == "[ord]]ers]"

    def test_injection_attempt_stays_contained(self):
        evil = 'orders" ; DROP TABLE users; --'
        quoted = sqlgen.quote_identifier(evil)
        # Alles landet innerhalb eines einzigen Bezeichners.
        assert quoted.startswith('"') and quoted.endswith('"')
        assert quoted == '"orders"" ; DROP TABLE users; --"'

    def test_newline_and_nullbyte_rejected(self):
        with pytest.raises(UnsafeStatement):
            sqlgen.quote_identifier("orders\nDROP")
        with pytest.raises(UnsafeStatement):
            sqlgen.quote_identifier("orders\x00")

    def test_empty_rejected(self):
        with pytest.raises(UnsafeStatement):
            sqlgen.quote_identifier("")
        with pytest.raises(UnsafeStatement):
            sqlgen.quote_identifier("   ")


class TestQualifiedName:
    def test_schema_and_table(self):
        assert sqlgen.quote_qualified_name("orders", "public") == '"public"."orders"'

    def test_dotted_table_is_split(self):
        assert sqlgen.quote_qualified_name("public.orders") == '"public"."orders"'

    def test_three_part_name(self):
        assert (
            sqlgen.quote_qualified_name("db.public.orders", provider="sqlserver")
            == "[db].[public].[orders]"
        )

    def test_schema_plus_dotted_table(self):
        assert sqlgen.quote_qualified_name("a.b", "s") == '"s"."a"."b"'

    def test_empty_rejected(self):
        with pytest.raises(UnsafeStatement):
            sqlgen.quote_qualified_name("")


class TestSplitStatements:
    def test_simple_split(self):
        assert sqlgen.split_statements("SELECT 1; SELECT 2") == ["SELECT 1", "SELECT 2"]

    def test_trailing_semicolon_produces_no_empty(self):
        assert sqlgen.split_statements("SELECT 1;") == ["SELECT 1"]

    def test_semicolon_inside_string_literal_is_kept(self):
        sql = "SELECT 'a;b' FROM t"
        assert sqlgen.split_statements(sql) == [sql]

    def test_semicolon_inside_quoted_identifier_is_kept(self):
        sql = 'SELECT "we;ird" FROM t'
        assert sqlgen.split_statements(sql) == [sql]

    def test_doubled_quote_inside_literal(self):
        sql = "SELECT 'it''s; fine' FROM t"
        assert sqlgen.split_statements(sql) == [sql]

    def test_bracket_identifier(self):
        sql = "SELECT [we;ird] FROM t"
        assert sqlgen.split_statements(sql) == [sql]


class TestFirstKeyword:
    def test_plain(self):
        assert sqlgen.first_keyword("SELECT 1") == "select"

    def test_leading_whitespace_and_comment(self):
        assert sqlgen.first_keyword("  -- hallo\n  SELECT 1") == "select"

    def test_block_comment(self):
        assert sqlgen.first_keyword("/* x */ WITH a AS (SELECT 1) SELECT * FROM a") == "with"

    def test_leading_parenthesis(self):
        assert sqlgen.first_keyword("(SELECT 1) UNION (SELECT 2)") == "select"


class TestReadOnlyGuard:
    @pytest.mark.parametrize(
        "sql",
        [
            "SELECT * FROM orders",
            "select 1",
            "WITH x AS (SELECT 1) SELECT * FROM x",
            "SHOW TABLES",
            "EXPLAIN SELECT * FROM t",
            "DESCRIBE orders",
        ],
    )
    def test_reads_allowed(self, sql):
        sqlgen.assert_read_only(sql)

    @pytest.mark.parametrize(
        "sql",
        [
            "DELETE FROM orders",
            "UPDATE orders SET x = 1",
            "INSERT INTO orders VALUES (1)",
            "DROP TABLE orders",
            "TRUNCATE orders",
            "ALTER TABLE orders ADD COLUMN x INT",
            "GRANT ALL ON orders TO evil",
        ],
    )
    def test_writes_rejected(self, sql):
        with pytest.raises(UnsafeStatement):
            sqlgen.assert_read_only(sql)

    def test_appended_write_is_caught(self):
        # Der eigentliche Angriff: Das erste Statement sieht harmlos aus.
        with pytest.raises(UnsafeStatement):
            sqlgen.assert_read_only("SELECT 1; DELETE FROM orders")

    def test_write_hidden_behind_comment_is_caught(self):
        with pytest.raises(UnsafeStatement):
            sqlgen.assert_read_only("SELECT 1; -- harmlos\nDROP TABLE users")

    def test_write_disguised_by_block_comment_is_caught(self):
        with pytest.raises(UnsafeStatement):
            sqlgen.assert_read_only("SELECT 1; /* nur ein Kommentar */ DELETE FROM t")

    def test_semicolon_in_literal_does_not_split(self):
        # Darf *nicht* als zwei Statements gelesen werden.
        sqlgen.assert_read_only("SELECT 'DELETE FROM x;' AS harmless")

    def test_unknown_keyword_rejected(self):
        with pytest.raises(UnsafeStatement):
            sqlgen.assert_read_only("FROBNICATE orders")

    def test_empty_rejected(self):
        with pytest.raises(UnsafeStatement):
            sqlgen.assert_read_only("   ")


class TestBuildSelect:
    def test_minimal(self):
        sql = sqlgen.build_select("orders", "public")
        assert sql == 'SELECT *\nFROM "public"."orders";'

    def test_full(self):
        sql = sqlgen.build_select(
            table="orders",
            schema="public",
            columns="id, total",
            where="id = 4711",
            order_by="created_at DESC",
            limit=50,
        )
        assert "SELECT id, total" in sql
        assert 'FROM "public"."orders"' in sql
        assert "WHERE id = 4711" in sql
        assert "ORDER BY created_at DESC" in sql
        assert "LIMIT 50" in sql
        assert sql.endswith(";")

    def test_oracle_uses_fetch_first(self):
        sql = sqlgen.build_select("orders", limit=10, provider="oracle")
        assert "FETCH FIRST 10 ROWS ONLY" in sql
        assert "LIMIT" not in sql

    def test_sqlserver_uses_fetch_first(self):
        sql = sqlgen.build_select("orders", limit=10, provider="sqlserver")
        assert "FETCH FIRST 10 ROWS ONLY" in sql

    def test_zero_limit_omits_clause(self):
        sql = sqlgen.build_select("orders", limit=0)
        assert "LIMIT" not in sql

    def test_generated_select_passes_own_guard(self):
        # Selbstkonsistenz: Was das Werkzeug baut, muss den Guard bestehen.
        sql = sqlgen.build_select("orders", "public", where="id = 1", limit=10)
        sqlgen.assert_read_only(sql)

    def test_malicious_table_name_is_neutralised(self):
        sql = sqlgen.build_select('orders"; DROP TABLE users; --')
        # Der Angriff steckt vollständig in einem Bezeichner …
        assert 'DROP TABLE users' in sql
        # … und das Ergebnis bleibt ein einzelnes SELECT.
        assert len(sqlgen.split_statements(sql)) == 1
        sqlgen.assert_read_only(sql)
