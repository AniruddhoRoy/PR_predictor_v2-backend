from typing import Literal
from uuid import uuid4

import pymysql
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from database import get_db
from routes.auth import get_current_user
from routes.projects import project_member, project_owner

router = APIRouter()

Status = Literal["todo", "in_progress", "blocked", "done", "cancelled"]
Priority = Literal["low", "medium", "high", "urgent"]


class Task(BaseModel):
    title: str = Field(min_length=1, max_length=255, pattern=r"\S")
    description: str | None = None
    status: Status = "todo"
    priority: Priority = "medium"
    repo_id: str | None = Field(default=None, min_length=1, max_length=36)
    assignee_id: str | None = Field(default=None, min_length=1, max_length=36)


class CreateTask(Task):
    project_id: str | None = Field(default=None, min_length=1, max_length=36)


def visible_task(task_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM tasks WHERE id = %s", (task_id,))
        task = cursor.fetchone()
    if task is None:
        raise HTTPException(404, "Task not found")
    if task["is_personal"]:
        if task["created_by"] != user["id"]:
            raise HTTPException(404, "Task not found")
    else:
        project_member(task["project_id"], user, db)
    return task


def managed_task(task=Depends(visible_task), user=Depends(get_current_user), db=Depends(get_db)):
    if not task["is_personal"]:
        project_owner(project_member(task["project_id"], user, db), user)
    return task


def task_links(data, project_id, user, db):
    if project_id is None:
        if data.repo_id is not None:
            raise HTTPException(400, "Private tasks cannot have a repository")
        if data.assignee_id is not None and data.assignee_id.lower() != user["id"].lower():
            raise HTTPException(400, "Private tasks can only be assigned to yourself")
        return None, user["id"]
    repo_id, assignee_id = None, None
    with db.cursor() as cursor:
        if data.repo_id is not None:
            cursor.execute("SELECT id FROM repositories WHERE id = %s AND project_id = %s", (data.repo_id, project_id))
            repository = cursor.fetchone()
            if repository is None:
                raise HTTPException(400, "Repository must belong to this project")
            repo_id = repository["id"]
        if data.assignee_id is not None:
            cursor.execute("SELECT user_id FROM project_members WHERE project_id = %s AND user_id = %s", (project_id, data.assignee_id))
            member = cursor.fetchone()
            if member is None:
                raise HTTPException(400, "Assignee must be a project member")
            assignee_id = member["user_id"]
    return repo_id, assignee_id


@router.get("")
def list_tasks(project_id: str | None = Query(default=None, min_length=1, max_length=36), status: Status | None = None,
               limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0),
               user=Depends(get_current_user), db=Depends(get_db)):
    if project_id is None:
        condition, scope_id = "is_personal = TRUE AND created_by = %s", user["id"]
    else:
        project = project_member(project_id, user, db)
        condition, scope_id = "is_personal = FALSE AND project_id = %s", project["id"]
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT * FROM tasks WHERE " + condition + " AND (%s IS NULL OR status = %s) "
            "ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
            (scope_id, status, status, limit, offset),
        )
        return cursor.fetchall()


@router.post("", status_code=201)
def create_task(data: CreateTask, user=Depends(get_current_user), db=Depends(get_db)):
    project_id = None
    if data.project_id is not None:
        project = project_owner(project_member(data.project_id, user, db), user)
        project_id = project["id"]
    repo_id, assignee_id = task_links(data, project_id, user, db)
    task_id = str(uuid4())
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "INSERT INTO tasks (id, title, description, status, priority, created_by, is_personal, "
                "project_id, repo_id, assignee_id, completed_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, IF(%s = 'done', CURRENT_TIMESTAMP, NULL))",
                (task_id, data.title.strip(), data.description, data.status, data.priority, user["id"],
                 project_id is None, project_id, repo_id, assignee_id, data.status),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1452:
                raise HTTPException(409, "Project, repository, or assignee is no longer available")
            raise
    return visible_task(task_id, user, db)


@router.get("/{task_id}")
def get_task(task=Depends(visible_task)):
    return task


@router.put("/{task_id}")
def update_task(data: Task, task=Depends(managed_task), user=Depends(get_current_user), db=Depends(get_db)):
    repo_id, assignee_id = task_links(data, task["project_id"], user, db)
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "UPDATE tasks SET title = %s, description = %s, priority = %s, repo_id = %s, assignee_id = %s, "
                "completed_at = IF(%s = 'done', COALESCE(completed_at, CURRENT_TIMESTAMP), NULL), status = %s WHERE id = %s",
                (data.title.strip(), data.description, data.priority, repo_id, assignee_id, data.status, data.status, task["id"]),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1452:
                raise HTTPException(409, "Project, repository, or assignee is no longer available")
            raise
    return visible_task(task["id"], user, db)


@router.delete("/{task_id}")
def delete_task(task=Depends(managed_task), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("DELETE FROM tasks WHERE id = %s", (task["id"],))
        if cursor.rowcount == 0:
            raise HTTPException(404, "Task not found")
    return {"message": "Task deleted"}
