import os
import unittest
from unittest.mock import patch

import pymysql
from pydantic import ValidationError

from fastapi import HTTPException
from sqlglot import parse_one

from query_db import connect_database, database_schema, validate_sql
with patch.dict(os.environ, {"JWT_SECRET": "unit-test-secret"}):
    from routes.queries import ConnectionSettings


class QueryValidationTests(unittest.TestCase):
    def test_supported_operations(self):
        for sql in (
            "SELECT id, name FROM items WHERE price > 5 ORDER BY id LIMIT 10",
            "INSERT INTO items (name) VALUES ('a; b')",
            "UPDATE items SET name = 'new' WHERE id = 1",
            "DELETE FROM items WHERE id = 1",
            "SELECT name, COUNT(*) FROM items GROUP BY name",
            "WITH recent AS (SELECT * FROM items) SELECT * FROM recent",
            "SELECT id FROM items UNION SELECT id FROM archived_items",
            "SELECT * FROM example.items",
            "SELECT JSON_EXTRACT(data, '$.name') FROM items",
        ):
            with self.subTest(sql=sql):
                self.assertTrue(validate_sql(sql, "example"))

    def test_forbidden_statements_and_bypasses(self):
        for sql in (
            "", "-- comment only", "DROP TABLE items", "TRUNCATE TABLE items",
            "CREATE TABLE x (id INT)", "ALTER TABLE items ADD x INT", "SHOW TABLES",
            "GRANT ALL ON *.* TO someone", "CALL cleanup()", "SET autocommit = 1",
            "REPLACE INTO items (id) VALUES (1)", "SELECT 1; DELETE FROM items",
            "SELECT 1; /* comment */ DROP TABLE items",
            "SELECT 1 /*! INTO OUTFILE '/tmp/a' */",
            "SELECT /*+ SET_VAR(sql_mode='') */ 1",
            "SELECT * FROM items INTO OUTFILE '/tmp/a'", "SELECT 1 INTO @x",
            "SELECT LOAD_FILE('/tmp/a')", "SELECT SLEEP(1)", "SELECT BENCHMARK(1, 1)",
            "SELECT GET_LOCK('lock', 1)", "SELECT custom_function()",
            "SELECT other.custom_function()", "SELECT other.count(1)",
            "SELECT * FROM items FOR UPDATE", "SELECT @x := 1",
            "SELECT * FROM other.items", "DELETE FROM other.items",
            "INSERT INTO items SELECT * FROM other.items", "SELECT (SELECT id FROM other.items)",
            "WITH stolen AS (SELECT * FROM other.items) SELECT * FROM stolen",
            "SELECT FROM", "SELECT 'unterminated",
        ):
            with self.subTest(sql=sql), self.assertRaises(HTTPException) as error:
                validate_sql(sql, "example")
            self.assertEqual(error.exception.status_code, 422)

    def test_model_fences_and_comments(self):
        sql = validate_sql("```sql\nSELECT id FROM items;\n```", "example")
        self.assertEqual(sql, "SELECT id FROM items")
        self.assertNotIn("comment", validate_sql("SELECT /* comment */ id FROM items", "example"))

    def test_result_limit_preserves_small_limits_and_offsets(self):
        for sql, expected in (("SELECT * FROM items", 501), ("SELECT * FROM items LIMIT 10", 10),
                              ("SELECT * FROM items LIMIT 1000 OFFSET 20", 501),
                              ("SELECT 1 UNION SELECT 2", 501)):
            with self.subTest(sql=sql):
                tree = parse_one(validate_sql(sql, "example", limit_rows=True), read="mysql")
                self.assertEqual(int(tree.args["limit"].expression.this), expected)
                if "OFFSET" in sql:
                    self.assertEqual(int(tree.args["offset"].expression.this), 20)
        self.assertIsNone(parse_one(validate_sql("SELECT * FROM items", "example"), read="mysql").args.get("limit"))


class DatabaseConnectionTests(unittest.TestCase):
    connection = {"host": "localhost", "port": 13309, "user_name": "test_user",
                  "password": "test-password", "database_name": "test_database"}

    def test_docker_alias_uses_host_port_for_all_loopback_addresses(self):
        with patch.dict(os.environ, {"MYSQL_LOCALHOST": "host.docker.internal"}):
            for host in ("localhost", " LOCALHOST ", "127.0.0.1", "::1"):
                with self.subTest(host=host), patch("query_db.pymysql.connect") as connect:
                    connect_database({**self.connection, "host": host})
                    self.assertEqual(connect.call_args.kwargs["host"], "host.docker.internal")
                    self.assertEqual(connect.call_args.kwargs["port"], 13309)

    def test_direct_python_keeps_localhost_when_alias_missing_or_empty(self):
        for environment in ({}, {"MYSQL_LOCALHOST": ""}):
            with patch.dict(os.environ, environment, clear=True):
                for host in ("localhost", "127.0.0.1", "::1"):
                    with self.subTest(environment=environment, host=host), patch("query_db.pymysql.connect") as connect:
                        connect_database({**self.connection, "host": host})
                        self.assertEqual(connect.call_args.kwargs["host"], host)
                        self.assertEqual(connect.call_args.kwargs["port"], 13309)

    def test_remote_connections_preserve_settings_and_disable_ssl(self):
        with patch.dict(os.environ, {"MYSQL_LOCALHOST": "host.docker.internal"}):
            for host in ("db.example.com", "192.0.2.25", "2001:db8::25", "mysql_test"):
                with self.subTest(host=host), patch("query_db.pymysql.connect") as connect:
                    connect_database({**self.connection, "host": " " + host + " "})
                    settings = connect.call_args.kwargs
                    self.assertEqual(settings["host"], host)
                    self.assertEqual(settings["port"], 13309)
                    self.assertEqual(settings["user"], "test_user")
                    self.assertEqual(settings["password"], "test-password")
                    self.assertEqual(settings["database"], "test_database")
                    self.assertTrue(settings["ssl_disabled"])
                    self.assertFalse(any(key.startswith("ssl") and key != "ssl_disabled" for key in settings))

    def test_connection_form_accepts_hosts_and_rejects_urls(self):
        data = {"name": "Test", "database_name": "test_database", "user_name": "test_user", "port": 13309}
        for host in ("db.example.com", "localhost", "127.0.0.1", "::1", "2001:db8::25", "mysql_test"):
            with self.subTest(host=host):
                settings = ConnectionSettings(**data, host=" " + host + " ")
                self.assertEqual(settings.host, host)
                self.assertEqual(settings.port, 13309)
        for host in ("", " ", "mysql://user:password@db.example.com/app", "https://db.example.com",
                     "db.example.com/app", "user@db.example.com", "db.example.com?ssl=true",
                     "db.example.com#app", "db example.com", "db\\example.com", "db\texample.com"):
            with self.subTest(host=host), self.assertRaises(ValidationError):
                ConnectionSettings(**data, host=host)

    def test_schema_errors_explain_problem_without_exposing_database_details(self):
        cases = {1044: "cannot access", 1045: "login failed", 1049: "not found",
                 2003: "Cannot reach", 3159: "requires SSL", 9999: "Could not read"}
        for code, message in cases.items():
            for failure_at in ("connect", "query"):
                with self.subTest(code=code, failure_at=failure_at), patch("query_db.connect_database") as connect:
                    failure = pymysql.OperationalError(code, "private-password private-host private-database")
                    if failure_at == "connect":
                        connect.side_effect = failure
                    else:
                        cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
                        cursor.execute.side_effect = failure
                    with self.assertRaises(HTTPException) as error:
                        database_schema(self.connection)
                    self.assertEqual(error.exception.status_code, 502)
                    self.assertIn(message, error.exception.detail)
                    self.assertNotIn("private-", error.exception.detail)


if __name__ == "__main__":
    unittest.main()
