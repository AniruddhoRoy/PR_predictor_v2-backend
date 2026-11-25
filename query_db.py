"""MySQL schema lookup, SQL validation, and execution."""

import base64
import json
import os
from decimal import Decimal

import pymysql
import sqlglot
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlglot import exp

MAX_ROWS = 500


def connect_database(connection):
    host = connection["host"].strip()
    if host.lower() in ("localhost", "127.0.0.1", "::1"):
        host = os.environ.get("MYSQL_LOCALHOST") or host
    return pymysql.connect(
        host=host,
        port=connection["port"],
        user=connection["user_name"],
        password=connection["password"] or "",
        database=connection["database_name"],
        charset="utf8mb4",
        sql_mode="STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION",
        connect_timeout=5,
        read_timeout=15,
        write_timeout=15,
        autocommit=False,
        local_infile=False,
        ssl_disabled=True,
    )


def database_schema(connection):
    try:
        with connect_database(connection) as target, target.cursor(pymysql.cursors.DictCursor) as cursor:
            cursor.execute(
                "SELECT TABLE_NAME AS table_name, COLUMN_NAME AS column_name, COLUMN_TYPE AS column_type, "
                "IS_NULLABLE AS is_nullable, COLUMN_KEY AS column_key, EXTRA AS extra "
                "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = %s ORDER BY TABLE_NAME, ORDINAL_POSITION",
                (connection["database_name"],),
            )
            columns = cursor.fetchall()
            cursor.execute(
                "SELECT TABLE_NAME AS table_name, COLUMN_NAME AS column_name, "
                "REFERENCED_TABLE_NAME AS referenced_table, REFERENCED_COLUMN_NAME AS referenced_column "
                "FROM information_schema.KEY_COLUMN_USAGE "
                "WHERE TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME IS NOT NULL ORDER BY TABLE_NAME, ORDINAL_POSITION",
                (connection["database_name"],),
            )
            return {"database": connection["database_name"], "columns": columns, "foreign_keys": cursor.fetchall()}
    except pymysql.MySQLError as error:
        message = {
            1044: "This MySQL user cannot access the selected database",
            1045: "MySQL login failed; check the username and password",
            1049: "MySQL database not found; check the database name",
            2003: "Cannot reach MySQL; check the host, port, and server network access",
            3159: "This MySQL server requires SSL; SSL connections are not enabled",
        }.get(error.args[0], "Could not read the database schema; check the connection settings")
        raise HTTPException(502, message) from None


##! problem
def validate_sql(sql_code, database_name, limit_rows=False):
    sql_code = sql_code.strip()
    if sql_code.startswith("```") and sql_code.endswith("```"):
        sql_code = sql_code.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    if not sql_code or len(sql_code) > 20000 or "/*!" in sql_code or "/*+" in sql_code:
        raise HTTPException(422, "Provide one SELECT, INSERT, UPDATE, or DELETE statement")
    try:
        statements = sqlglot.parse(sql_code, read="mysql")
        if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation, exp.Insert, exp.Update, exp.Delete)):
            raise HTTPException(422, "Only one SELECT, INSERT, UPDATE, or DELETE statement is allowed")
        statement = statements[0]
        for node in statement.walk():
            if isinstance(node, (exp.Into, exp.Lock, exp.Command, exp.Anonymous, exp.Parameter)):
                raise HTTPException(422, "File operations, locking reads, variables, and custom functions are not supported")
            if isinstance(node, exp.DDL) and not isinstance(node, exp.Insert):
                raise HTTPException(422, "Schema changes are not allowed")
            if isinstance(node, exp.Dot) and isinstance(node.expression, exp.Func):
                raise HTTPException(422, "Custom functions are not supported")
            if isinstance(node, exp.DML) and not isinstance(node, (exp.Insert, exp.Update, exp.Delete)):
                raise HTTPException(422, "Only SELECT, INSERT, UPDATE, and DELETE are allowed")
            if isinstance(node, exp.Table) and (node.catalog or (node.db and node.db != database_name)):
                raise HTTPException(422, "Queries must use the selected database only")
        if limit_rows and isinstance(statement, (exp.Select, exp.SetOperation)):
            limit = statement.args.get("limit")
            value = limit.expression if limit else None
            if value is None or not isinstance(value, exp.Literal) or not value.is_int or int(value.this) > MAX_ROWS + 1:
                statement = statement.limit(MAX_ROWS + 1)
        return statement.sql(dialect="mysql", comments=False, unsupported_level=sqlglot.ErrorLevel.RAISE)
    except (sqlglot.errors.SqlglotError, RecursionError):
        raise HTTPException(422, "Invalid or unsupported MySQL query")


def execute_sql(connection, sql_code):
    sql_code = validate_sql(sql_code, connection["database_name"], limit_rows=True)
    with connect_database(connection) as target:
        try:
            with target.cursor() as cursor:
                cursor.execute("SET SESSION MAX_EXECUTION_TIME = 10000")
                cursor.execute("SET SESSION innodb_lock_wait_timeout = 10")
                cursor.execute(sql_code)
                if cursor.description:
                    columns = [column[0] for column in cursor.description]
                    rows = cursor.fetchmany(MAX_ROWS + 1)
                    result = {"columns": columns, "rows": rows[:MAX_ROWS], "row_count": min(len(rows), MAX_ROWS),
                              "affected_rows": 0, "truncated": len(rows) > MAX_ROWS}
                else:
                    result = {"columns": [], "rows": [], "row_count": 0,
                              "affected_rows": cursor.rowcount, "truncated": False}
            result = jsonable_encoder(result, custom_encoder={
                Decimal: str, bytes: lambda value: base64.b64encode(value).decode("ascii"),
            })
            if len(json.dumps(result).encode("utf-8")) > 2_000_000:
                raise HTTPException(422, "Result exceeds 2 MB; select fewer rows or columns")
            target.commit()
            return result
        except Exception:
            if target.open:
                target.rollback()
            raise
