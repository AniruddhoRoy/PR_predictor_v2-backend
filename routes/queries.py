import json
from typing import Literal
from uuid import uuid4

import pymysql
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from database import get_db
from llm_api import generate_text
from query_db import database_schema, execute_sql, validate_sql
from routes.auth import get_current_user
from routes.llms import visible_model
from routes.projects import project_member

router = APIRouter()


class ConnectionSettings(BaseModel):
    name: str = Field(min_length=1, max_length=150, pattern=r"\S")
    database_type: Literal["mysql"] = "mysql"
    host: str = Field(min_length=1, max_length=255, description="MySQL hostname or IP address only, without mysql:// or credentials")
    port: int = Field(default=3306, ge=1, le=65535)
    database_name: str = Field(min_length=1, max_length=128, pattern=r"\S")
    user_name: str = Field(min_length=1, max_length=128, pattern=r"\S")

    @field_validator("host")
    @classmethod
    def hostname_only(cls, value):
        value = value.strip()
        if not value or any(char.isspace() or char in "/\\@?#" for char in value):
            raise ValueError("Enter only a MySQL hostname or IP address; use the separate port and credential fields")
        return value


class CreateConnection(ConnectionSettings):
    project_id: str = Field(min_length=1, max_length=36)
    password: str = Field(default="", max_length=4096)


class UpdateConnection(ConnectionSettings):
    password: str | None = Field(default=None, max_length=4096)


class GenerateQuery(BaseModel):
    llm_id: str = Field(min_length=1, max_length=36)
    message: str = Field(min_length=1, max_length=20000, pattern=r"\S")


class SQLQuery(BaseModel):
    sql_code: str = Field(min_length=1, max_length=20000, pattern=r"\S")


class ExecuteQuery(SQLQuery):
    llm_id: str | None = Field(default=None, min_length=1, max_length=36)


class SavedQuery(SQLQuery):
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    description: str | None = None


def member_connection(connection_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT c.*, p.owner_id FROM db_connections c JOIN projects p ON p.id = c.project_id "
            "JOIN project_members m ON m.project_id = p.id WHERE c.id = %s AND m.user_id = %s",
            (connection_id, user["id"]),
        )
        connection = cursor.fetchone()
    if connection is None:
        raise HTTPException(404, "Database connection not found")
    return connection


def can_manage(item, user):
    if user["id"] not in (item["created_by"], item["owner_id"]):
        raise HTTPException(403, "Only the creator or project owner can change this")


def public_connection(connection):
    return {key: value for key, value in connection.items() if key not in ("password", "owner_id")}


def member_saved_query(saved_query_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT s.*, c.project_id, c.database_name, p.owner_id, "
            "(SELECT COUNT(*) FROM query_runs r WHERE r.saved_query_id = s.id "
            "AND (p.owner_id = %s OR r.executed_by = %s)) AS run_count "
            "FROM saved_queries s JOIN db_connections c ON c.id = s.db_connection_id "
            "JOIN projects p ON p.id = c.project_id JOIN project_members m ON m.project_id = p.id "
            "WHERE s.id = %s AND m.user_id = %s",
            (user["id"], user["id"], saved_query_id, user["id"]),
        )
        saved = cursor.fetchone()
    if saved is None:
        raise HTTPException(404, "Saved query not found")
    return saved


def public_saved_query(saved):
    return {key: value for key, value in saved.items() if key not in ("owner_id", "database_name")}


def decode_run(run):
    if isinstance(run["result_json"], str):
        run["result_json"] = json.loads(run["result_json"])
    return run


@router.get("/connections")
def list_connections(project=Depends(project_member), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM db_connections WHERE project_id = %s ORDER BY name, id", (project["id"],))
        return [public_connection(row) for row in cursor.fetchall()]


@router.post("/connections", status_code=201)
def create_connection(data: CreateConnection, user=Depends(get_current_user), db=Depends(get_db)):
    project_member(data.project_id, user, db)
    connection_id = str(uuid4())
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "INSERT INTO db_connections "
                "(id, project_id, created_by, name, database_type, host, port, database_name, user_name, password) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (connection_id, data.project_id, user["id"], data.name.strip(), data.database_type,
                 data.host.strip(), data.port, data.database_name.strip(), data.user_name.strip(), data.password),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Connection name already exists in this project")
            raise
    return public_connection(member_connection(connection_id, user, db))


@router.get("/connections/{connection_id}")
def get_connection(connection=Depends(member_connection)):
    return public_connection(connection)


@router.put("/connections/{connection_id}")
def update_connection(data: UpdateConnection, connection=Depends(member_connection), user=Depends(get_current_user), db=Depends(get_db)):
    can_manage(connection, user)
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "UPDATE db_connections SET name = %s, database_type = %s, host = %s, port = %s, "
                "database_name = %s, user_name = %s, password = COALESCE(%s, password) WHERE id = %s",
                (data.name.strip(), data.database_type, data.host.strip(), data.port, data.database_name.strip(),
                 data.user_name.strip(), data.password, connection["id"]),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Connection name already exists in this project")
            raise
    return public_connection(member_connection(connection["id"], user, db))


@router.delete("/connections/{connection_id}")
def delete_connection(connection=Depends(member_connection), user=Depends(get_current_user), db=Depends(get_db)):
    can_manage(connection, user)
    with db.cursor() as cursor:
        try:
            cursor.execute("DELETE FROM db_connections WHERE id = %s", (connection["id"],))
        except pymysql.IntegrityError as error:
            if error.args[0] == 1451:
                raise HTTPException(409, "Connection still has saved queries or run history")
            raise
    return {"message": "Database connection deleted"}


@router.get("/connections/{connection_id}/schema")
def get_schema(connection=Depends(member_connection)):
    return database_schema(connection)


@router.post("/connections/{connection_id}/generate")
def generate_query(data: GenerateQuery, connection=Depends(member_connection), user=Depends(get_current_user), db=Depends(get_db)):
    llm = visible_model(data.llm_id, user, db)
    if not llm["is_active"]:
        raise HTTPException(409, "Model is inactive")
    with db.cursor() as cursor:
        cursor.execute("SELECT prompt FROM prompts WHERE use_for = 'SQL' AND in_use = TRUE AND is_active = TRUE ORDER BY RAND() LIMIT 1")
        prompt = cursor.fetchone()
    if prompt is None:
        raise HTTPException(409, "model not configured")
    schema = database_schema(connection)
    message = "Database schema:\n" + json.dumps(schema) + "\n\nRequest:\n" + data.message
    cost = 3 if llm["is_shared"] else 0
    try:
        db.begin()
        with db.cursor() as cursor:
            if cost:
                cursor.execute(
                    "UPDATE ai_use_limits SET usage_limit = usage_limit - %s WHERE user_id = %s AND usage_limit >= %s",
                    (cost, user["id"], cost),
                )
                if cursor.rowcount == 0:
                    raise HTTPException(402, "At least 3 AI credits are required")
            content = generate_text(llm, message, prompt["prompt"])
            try:
                sql_code = validate_sql(content, connection["database_name"])
            except HTTPException:
                raise HTTPException(502, "Model returned an unsupported SQL query")
            cursor.execute("SELECT usage_limit FROM ai_use_limits WHERE user_id = %s", (user["id"],))
            balance = cursor.fetchone()
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"sql_code": sql_code, "llm_id": llm["id"], "cost": cost, "usage_limit": balance["usage_limit"] if balance else 0}


def run_query(connection, sql_code, user, db, saved_query_id=None, llm_id=None):
    sql_code = validate_sql(sql_code, connection["database_name"])
    run_id = str(uuid4())
    with db.cursor() as cursor:
        cursor.execute(
            "INSERT INTO query_runs (id, db_connection_id, executed_by, saved_query_id, sql_code, status, llm_id) "
            "VALUES (%s, %s, %s, %s, %s, 'running', %s)",
            (run_id, connection["id"], user["id"], saved_query_id, sql_code, llm_id),
        )
    result, error_message, status = None, None, "succeeded"
    try:
        result = execute_sql(connection, sql_code)
    except (pymysql.MySQLError, HTTPException) as error:
        status = "failed"
        error_message = error.detail if isinstance(error, HTTPException) else f"Database query failed (MySQL error {error.args[0]})"
    with db.cursor() as cursor:
        cursor.execute(
            "UPDATE query_runs SET status = %s, result_json = %s, error_message = %s WHERE id = %s",
            (status, json.dumps(result) if result is not None else None, error_message, run_id),
        )
    return get_run(run_id, user, db)


@router.post("/connections/{connection_id}/execute", status_code=201)
def execute_query(data: ExecuteQuery, connection=Depends(member_connection), user=Depends(get_current_user), db=Depends(get_db)):
    if data.llm_id is not None:
        visible_model(data.llm_id, user, db)
    return run_query(connection, data.sql_code, user, db, llm_id=data.llm_id)


@router.get("/connections/{connection_id}/saved")
def list_saved_queries(connection=Depends(member_connection), user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT s.*, (SELECT COUNT(*) FROM query_runs r WHERE r.saved_query_id = s.id "
            "AND (%s OR r.executed_by = %s)) AS run_count FROM saved_queries s "
            "WHERE s.db_connection_id = %s ORDER BY s.name, s.id",
            (user["id"] == connection["owner_id"], user["id"], connection["id"]),
        )
        return cursor.fetchall()


@router.post("/connections/{connection_id}/saved", status_code=201)
def create_saved_query(data: SavedQuery, connection=Depends(member_connection), user=Depends(get_current_user), db=Depends(get_db)):
    sql_code = validate_sql(data.sql_code, connection["database_name"])
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "INSERT INTO saved_queries (db_connection_id, name, description, sql_code, created_by) VALUES (%s, %s, %s, %s, %s)",
                (connection["id"], data.name.strip(), data.description, sql_code, user["id"]),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "You already have a saved query with this name on this connection")
            raise
        saved_query_id = cursor.lastrowid
    return public_saved_query(member_saved_query(saved_query_id, user, db))


@router.get("/saved/{saved_query_id}")
def get_saved_query(saved=Depends(member_saved_query)):
    return public_saved_query(saved)


@router.put("/saved/{saved_query_id}")
def update_saved_query(data: SavedQuery, saved=Depends(member_saved_query), user=Depends(get_current_user), db=Depends(get_db)):
    can_manage(saved, user)
    sql_code = validate_sql(data.sql_code, saved["database_name"])
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "UPDATE saved_queries SET name = %s, description = %s, sql_code = %s WHERE id = %s",
                (data.name.strip(), data.description, sql_code, saved["id"]),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "This creator already has a saved query with that name on this connection")
            raise
    return public_saved_query(member_saved_query(saved["id"], user, db))


@router.delete("/saved/{saved_query_id}")
def delete_saved_query(saved=Depends(member_saved_query), user=Depends(get_current_user), db=Depends(get_db)):
    can_manage(saved, user)
    try:
        db.begin()
        with db.cursor() as cursor:
            cursor.execute("SELECT id FROM saved_queries WHERE id = %s FOR UPDATE", (saved["id"],))
            if cursor.fetchone() is None:
                raise HTTPException(404, "Saved query not found")
            cursor.execute("DELETE FROM query_runs WHERE saved_query_id = %s", (saved["id"],))
            cursor.execute("DELETE FROM saved_queries WHERE id = %s", (saved["id"],))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"message": "Saved query deleted"}


@router.post("/saved/{saved_query_id}/execute", status_code=201)
def execute_saved_query(saved=Depends(member_saved_query), user=Depends(get_current_user), db=Depends(get_db)):
    connection = member_connection(saved["db_connection_id"], user, db)
    return run_query(connection, saved["sql_code"], user, db, saved_query_id=saved["id"])


@router.get("/connections/{connection_id}/runs")
def list_runs(saved_query_id: int | None = None, limit: int = Query(default=50, ge=1, le=100),
              offset: int = Query(default=0, ge=0), connection=Depends(member_connection), user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT r.*, u.full_name AS executed_by_name FROM query_runs r JOIN users u ON u.id = r.executed_by "
            "WHERE r.db_connection_id = %s AND (%s OR r.executed_by = %s) "
            "AND (%s IS NULL OR r.saved_query_id = %s) ORDER BY r.executed_at DESC, r.id DESC LIMIT %s OFFSET %s",
            (connection["id"], user["id"] == connection["owner_id"], user["id"], saved_query_id, saved_query_id, limit, offset),
        )
        return [decode_run(row) for row in cursor.fetchall()]


@router.get("/runs/{run_id}")
def get_run(run_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT r.*, u.full_name AS executed_by_name FROM query_runs r "
            "JOIN users u ON u.id = r.executed_by JOIN db_connections c ON c.id = r.db_connection_id "
            "JOIN projects p ON p.id = c.project_id JOIN project_members m ON m.project_id = p.id "
            "WHERE r.id = %s AND m.user_id = %s AND (p.owner_id = %s OR r.executed_by = %s)",
            (run_id, user["id"], user["id"], user["id"]),
        )
        run = cursor.fetchone()
    if run is None:
        raise HTTPException(404, "Query run not found")
    return decode_run(run)
