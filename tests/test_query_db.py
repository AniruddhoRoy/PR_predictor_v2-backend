import unittest

from fastapi import HTTPException
from sqlglot import parse_one

from query_db import validate_sql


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


if __name__ == "__main__":
    unittest.main()
