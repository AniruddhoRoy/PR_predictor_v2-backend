import json
from datetime import date
from typing import Literal
from uuid import uuid4

import pymysql
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field, field_validator, model_validator

from database import get_db
from github_api import fetch_pull_request, fetch_pull_requests, github_repository
from llm_api import generate_text
from routes.auth import get_current_user
from routes.llms import visible_model

router = APIRouter()


class Project(BaseModel):
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    description: str | None = None
    status: Literal["planned", "active", "on_hold", "completed", "archived"] = "planned"
    start_date: date | None = None
    deadline: date | None = None

    @model_validator(mode="after")
    def check_dates(self):
        if self.start_date and self.deadline and self.deadline < self.start_date:
            raise ValueError("Deadline cannot be before the start date")
        return self


class Member(BaseModel):
    user_id: str = Field(min_length=1, max_length=36)


class CodeInput(BaseModel):
    code: str = Field(min_length=1, max_length=100, pattern=r"\S")


class JoinCode(CodeInput):
    status: Literal["active", "inactive"] = "active"


class Repository(BaseModel):
    name: str = Field(min_length=1, max_length=255, pattern=r"\S")
    repo_url: str = Field(max_length=2048)
    default_branch: str = Field(default="main", min_length=1, max_length=255, pattern=r"\S")

    @field_validator("repo_url")
    @classmethod
    def check_github_url(cls, value):
        return "https://github.com/" + github_repository(value)


class AnalyzePullRequest(BaseModel):
    llm_id: str = Field(min_length=1, max_length=36)


def project_member(project_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT p.* FROM projects p JOIN project_members m ON m.project_id = p.id "
            "WHERE p.id = %s AND m.user_id = %s",
            (project_id, user["id"]),
        )
        project = cursor.fetchone()
    if project is None:
        raise HTTPException(404, "Project not found")
    return project


def project_owner(project=Depends(project_member), user=Depends(get_current_user)):
    if project["owner_id"] != user["id"]:
        raise HTTPException(403, "Only the project owner can manage this project")
    return project


@router.get("")
def list_projects(user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT p.* FROM projects p JOIN project_members m ON m.project_id = p.id "
            "WHERE m.user_id = %s ORDER BY p.created_at DESC, p.id DESC",
            (user["id"],),
        )
        return cursor.fetchall()


@router.post("", status_code=201)
def create_project(data: Project, user=Depends(get_current_user), db=Depends(get_db)):
    project_id = str(uuid4())
    try:
        db.begin()
        with db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO projects (id, name, description, status, start_date, deadline, owner_id) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (project_id, data.name.strip(), data.description, data.status, data.start_date, data.deadline, user["id"]),
            )
            cursor.execute(
                "INSERT INTO project_members (id, project_id, user_id, join_code_id) VALUES (%s, %s, %s, NULL)",
                (str(uuid4()), project_id, user["id"]),
            )
            cursor.execute("SELECT * FROM projects WHERE id = %s", (project_id,))
            project = cursor.fetchone()
        db.commit()
    except Exception:
        db.rollback()
        raise
    return project


@router.post("/join", status_code=201)
def join_project(data: CodeInput, user=Depends(get_current_user), db=Depends(get_db)):
    try:
        db.begin()
        with db.cursor() as cursor:
            cursor.execute("SELECT project_id FROM project_join_codes WHERE code = %s", (data.code.strip(),))
            code = cursor.fetchone()
            if code is None:
                raise HTTPException(404, "Active join code not found")
            # Lock the project before the code, matching project deletion's lock order.
            cursor.execute("SELECT * FROM projects WHERE id = %s FOR UPDATE", (code["project_id"],))
            project = cursor.fetchone()
            if project is None:
                raise HTTPException(404, "Project not found")
            cursor.execute(
                "SELECT * FROM project_join_codes WHERE code = %s AND project_id = %s AND status = 'active' FOR UPDATE",
                (data.code.strip(), project["id"]),
            )
            code = cursor.fetchone()
            if code is None:
                raise HTTPException(404, "Active join code not found")
            try:
                cursor.execute(
                    "INSERT INTO project_members (id, project_id, user_id, join_code_id) VALUES (%s, %s, %s, %s)",
                    (str(uuid4()), project["id"], user["id"], code["id"]),
                )
            except pymysql.IntegrityError as error:
                if error.args[0] == 1062:
                    raise HTTPException(409, "You are already a project member")
                raise
        db.commit()
    except Exception:
        db.rollback()
        raise
    return project


@router.get("/{project_id}")
def get_project(project=Depends(project_member)):
    return project


@router.put("/{project_id}")
def update_project(data: Project, project=Depends(project_owner), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "UPDATE projects SET name = %s, description = %s, status = %s, start_date = %s, deadline = %s WHERE id = %s",
            (data.name.strip(), data.description, data.status, data.start_date, data.deadline, project["id"]),
        )
        cursor.execute("SELECT * FROM projects WHERE id = %s", (project["id"],))
        return cursor.fetchone()


@router.delete("/{project_id}")
def delete_project(project=Depends(project_owner), db=Depends(get_db)):
    try:
        db.begin()
        with db.cursor() as cursor:
            cursor.execute("SELECT id FROM projects WHERE id = %s FOR UPDATE", (project["id"],))
            if cursor.fetchone() is None:
                raise HTTPException(404, "Project not found")
            # Delete child records before their parent rows.
            cursor.execute(
                "DELETE qr FROM query_runs qr JOIN db_connections dc ON dc.id = qr.db_connection_id "
                "WHERE dc.project_id = %s",
                (project["id"],),
            )
            cursor.execute(
                "DELETE sq FROM saved_queries sq JOIN db_connections dc ON dc.id = sq.db_connection_id "
                "WHERE dc.project_id = %s",
                (project["id"],),
            )
            cursor.execute("DELETE FROM db_connections WHERE project_id = %s", (project["id"],))
            cursor.execute(
                "DELETE ar FROM ai_reviews ar JOIN repositories r ON r.id = ar.repo_id WHERE r.project_id = %s",
                (project["id"],),
            )
            cursor.execute("DELETE FROM tasks WHERE project_id = %s", (project["id"],))
            cursor.execute("DELETE FROM messages WHERE project_id = %s", (project["id"],))
            cursor.execute("DELETE FROM project_members WHERE project_id = %s", (project["id"],))
            cursor.execute("DELETE FROM project_join_codes WHERE project_id = %s", (project["id"],))
            cursor.execute("DELETE FROM repositories WHERE project_id = %s", (project["id"],))
            cursor.execute("DELETE FROM projects WHERE id = %s", (project["id"],))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"message": "Project deleted"}


#! problem
@router.get("/{project_id}/users")
def search_users(q: str = Query(min_length=1, max_length=254, pattern=r"\S"), project=Depends(project_owner), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT u.id, u.full_name, u.email FROM users u "
            "WHERE (LOCATE(%s, u.full_name) > 0 OR LOCATE(%s, u.email) > 0) "
            "AND NOT EXISTS (SELECT 1 FROM project_members m WHERE m.project_id = %s AND m.user_id = u.id) "
            "ORDER BY u.full_name, u.id LIMIT 50",
            (q.strip(), q.strip(), project["id"]),
        )
        return cursor.fetchall()


@router.get("/{project_id}/members")
def list_members(project=Depends(project_member), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT m.id, m.user_id, u.full_name, u.email, m.joined_at, m.join_code_id "
            "FROM project_members m JOIN users u ON u.id = m.user_id "
            "WHERE m.project_id = %s ORDER BY m.joined_at, m.id",
            (project["id"],),
        )
        return cursor.fetchall()


@router.post("/{project_id}/members", status_code=201)
def add_member(data: Member, project=Depends(project_owner), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT id FROM users WHERE id = %s", (data.user_id,))
        if cursor.fetchone() is None:
            raise HTTPException(404, "User not found")
        member_id = str(uuid4())
        try:
            cursor.execute(
                "INSERT INTO project_members (id, project_id, user_id, join_code_id) VALUES (%s, %s, %s, NULL)",
                (member_id, project["id"], data.user_id),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "User is already a project member")
            raise
        cursor.execute("SELECT * FROM project_members WHERE id = %s", (member_id,))
        return cursor.fetchone()


@router.delete("/{project_id}/members/{user_id}")
def remove_member(user_id: str, project=Depends(project_owner), db=Depends(get_db)):
    if user_id == project["owner_id"]:
        raise HTTPException(400, "The project owner cannot be removed")
    with db.cursor() as cursor:
        try:
            cursor.execute("DELETE FROM project_members WHERE project_id = %s AND user_id = %s", (project["id"], user_id))
        except pymysql.IntegrityError as error:
            if error.args[0] == 1451:
                raise HTTPException(409, "Member still has assigned project tasks")
            raise
        if cursor.rowcount == 0:
            raise HTTPException(404, "Member not found")
    return {"message": "Member removed"}


@router.get("/{project_id}/join-codes")
def list_join_codes(project=Depends(project_owner), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM project_join_codes WHERE project_id = %s ORDER BY id DESC", (project["id"],))
        return cursor.fetchall()


@router.post("/{project_id}/join-codes", status_code=201)
def create_join_code(data: JoinCode, project=Depends(project_owner), db=Depends(get_db)):
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "INSERT INTO project_join_codes (project_id, code, status, created_by) VALUES (%s, %s, %s, %s)",
                (project["id"], data.code.strip(), data.status, project["owner_id"]),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Join code already exists")
            raise
        cursor.execute("SELECT * FROM project_join_codes WHERE id = %s", (cursor.lastrowid,))
        return cursor.fetchone()


@router.put("/{project_id}/join-codes/{code_id}")
def update_join_code(code_id: int, data: JoinCode, project=Depends(project_owner), db=Depends(get_db)):
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "UPDATE project_join_codes SET code = %s, status = %s WHERE id = %s AND project_id = %s",
                (data.code.strip(), data.status, code_id, project["id"]),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Join code already exists")
            raise
        cursor.execute("SELECT * FROM project_join_codes WHERE id = %s AND project_id = %s", (code_id, project["id"]))
        code = cursor.fetchone()
    if code is None:
        raise HTTPException(404, "Join code not found")
    return code


@router.get("/{project_id}/repositories")
def list_repositories(project=Depends(project_member), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM repositories WHERE project_id = %s ORDER BY name", (project["id"],))
        return cursor.fetchall()


@router.post("/{project_id}/repositories", status_code=201)
def create_repository(data: Repository, project=Depends(project_owner), db=Depends(get_db)):
    repo_id = str(uuid4())
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "INSERT INTO repositories (id, project_id, name, repo_url, default_branch) VALUES (%s, %s, %s, %s, %s)",
                (repo_id, project["id"], data.name.strip(), data.repo_url, data.default_branch.strip()),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Repository name already exists in this project")
            raise
        cursor.execute("SELECT * FROM repositories WHERE id = %s", (repo_id,))
        return cursor.fetchone()


@router.get("/{project_id}/repositories/{repo_id}")
def get_repository(repo_id: str, project=Depends(project_member), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM repositories WHERE id = %s AND project_id = %s", (repo_id, project["id"]))
        repository = cursor.fetchone()
    if repository is None:
        raise HTTPException(404, "Repository not found")
    return repository


@router.put("/{project_id}/repositories/{repo_id}")
def update_repository(repo_id: str, data: Repository, project=Depends(project_owner), db=Depends(get_db)):
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "UPDATE repositories SET name = %s, repo_url = %s, default_branch = %s WHERE id = %s AND project_id = %s",
                (data.name.strip(), data.repo_url, data.default_branch.strip(), repo_id, project["id"]),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Repository name already exists in this project")
            raise
        cursor.execute("SELECT * FROM repositories WHERE id = %s AND project_id = %s", (repo_id, project["id"]))
        repository = cursor.fetchone()
    if repository is None:
        raise HTTPException(404, "Repository not found")
    return repository


@router.delete("/{project_id}/repositories/{repo_id}")
def delete_repository(repo_id: str, project=Depends(project_owner), db=Depends(get_db)):
    with db.cursor() as cursor:
        try:
            cursor.execute("DELETE FROM repositories WHERE id = %s AND project_id = %s", (repo_id, project["id"]))
        except pymysql.IntegrityError as error:
            if error.args[0] == 1451:
                raise HTTPException(409, "Repository still has tasks or AI reviews")
            raise
        if cursor.rowcount == 0:
            raise HTTPException(404, "Repository not found")
    return {"message": "Repository removed"}


@router.get("/{project_id}/repositories/{repo_id}/pull-requests")
def list_pull_requests(page: int = Query(1, ge=1), limit: int = Query(50, ge=1, le=100),
                       repository=Depends(get_repository)):
    return fetch_pull_requests(repository["repo_url"], page, limit)


@router.post("/{project_id}/repositories/{repo_id}/pull-requests/{pull_number}/analyze")
def analyze_pull_request(data: AnalyzePullRequest, pull_number: int = Path(ge=1),
                         repository=Depends(get_repository), user=Depends(get_current_user), db=Depends(get_db)):
    llm = visible_model(data.llm_id, user, db)
    if not llm["is_active"]:
        raise HTTPException(409, "Model is inactive")
    with db.cursor() as cursor:
        cursor.execute("SELECT prompt FROM prompts WHERE use_for = 'PR' AND in_use = TRUE AND is_active = TRUE ORDER BY RAND() LIMIT 1")
        prompt = cursor.fetchone()
    if prompt is None:
        raise HTTPException(409, "model not configured")
    pull = fetch_pull_request(repository["repo_url"], pull_number)
    message = json.dumps(pull)
    if len(message.encode("utf-8")) > 2_000_000:
        raise HTTPException(413, "Pull request is too large to analyze in one request")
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
            analysis = generate_text(llm, message, prompt["prompt"])
            cursor.execute("UPDATE users SET pr_analysis_count = pr_analysis_count + 1 WHERE id = %s", (user["id"],))
            cursor.execute("SELECT usage_limit FROM ai_use_limits WHERE user_id = %s", (user["id"],))
            balance = cursor.fetchone()
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "number": pull["number"], "url": pull["url"], "head_sha": pull["head"]["sha"],
        "analysis": analysis, "llm_id": llm["id"], "cost": cost,
        "usage_limit": balance["usage_limit"] if balance else 0,
        "warnings": pull["warnings"], "files_without_patch": pull["files_without_patch"],
        "files_with_partial_patch": pull["files_with_partial_patch"],
    }
