from uuid import uuid4

import pymysql
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field

from database import get_db
from routes.auth import Profile, Register, UserResponse, get_current_user, hasher, require_admin

router = APIRouter(dependencies=[Depends(get_current_user)])


class CreateUser(Register):
    is_admin: bool = False


class UpdateUser(Profile):
    is_admin: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)


@router.get("", response_model=list[UserResponse])
def list_users(q: str = Query(default="", max_length=254), limit: int = Query(default=50, ge=1, le=100),
               offset: int = Query(default=0, ge=0), db=Depends(get_db)):
    search = "%" + q.strip() + "%"
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT id, full_name, email, is_admin FROM users WHERE full_name LIKE %s OR email LIKE %s "
            "ORDER BY full_name, id LIMIT %s OFFSET %s",
            (search, search, limit, offset),
        )
        return cursor.fetchall()


@router.get("/me/credits")
def get_credits(user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT usage_limit FROM ai_use_limits WHERE user_id = %s", (user["id"],))
        balance = cursor.fetchone()
    return {"usage_limit": balance["usage_limit"] if balance else 0}


@router.get("/me/summary")
def account_summary(user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT "
            "(SELECT COUNT(*) FROM project_members WHERE user_id = %s) AS total_projects, "
            "(SELECT COUNT(*) FROM llms WHERE owner_id = %s) AS owned_models, "
            "(SELECT COUNT(*) FROM saved_queries WHERE created_by = %s) AS saved_queries, "
            "(SELECT COUNT(*) FROM query_runs WHERE executed_by = %s) AS query_runs, "
            "(SELECT COUNT(*) FROM query_runs WHERE executed_by = %s AND status = 'succeeded') AS successful_queries, "
            "COALESCE((SELECT usage_limit FROM ai_use_limits WHERE user_id = %s), 0) AS credits, "
            "(SELECT pr_analysis_count FROM users WHERE id = %s) AS pr_analyses",
            (user["id"],) * 7,
        )
        return cursor.fetchone()


@router.get("/{user_id}", response_model=UserResponse)
def get_user(user_id: str, db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT id, full_name, email, is_admin FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()
    if user is None:
        raise HTTPException(404, "User not found")
    return user


@router.post("", status_code=201, response_model=UserResponse, dependencies=[Depends(require_admin)])
def create_user(data: CreateUser, db=Depends(get_db)):
    user_id = str(uuid4())
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "INSERT INTO users (id, full_name, email, password_hash, is_admin) VALUES (%s, %s, %s, %s, %s)",
                (user_id, data.full_name.strip(), str(data.email).lower(), hasher.hash(data.password), data.is_admin),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Email is already registered")
            raise
    return get_user(user_id, db)


@router.put("/{user_id}", response_model=UserResponse, dependencies=[Depends(require_admin)])
def update_user(user_id: str, data: UpdateUser, user=Depends(get_current_user), db=Depends(get_db)):
    target = get_user(user_id, db)
    if target["id"] == user["id"] and data.is_admin is False:
        raise HTTPException(400, "You cannot remove your own admin access")
    password_hash = hasher.hash(data.password) if data.password is not None else None
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "UPDATE users SET full_name = %s, email = %s, is_admin = COALESCE(%s, is_admin), "
                "password_hash = COALESCE(%s, password_hash) WHERE id = %s",
                (data.full_name.strip(), str(data.email).lower(), data.is_admin, password_hash, target["id"]),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Email is already registered")
            raise
    return get_user(target["id"], db)


@router.delete("/{user_id}", dependencies=[Depends(require_admin)])
def delete_user(user_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    target = get_user(user_id, db)
    if target["id"] == user["id"]:
        raise HTTPException(400, "You cannot delete your own admin account")
    with db.cursor() as cursor:
        try:
            cursor.execute("DELETE FROM users WHERE id = %s", (target["id"],))
        except pymysql.IntegrityError as error:
            if error.args[0] == 1451:
                raise HTTPException(409, "User still has related records")
            raise
        if cursor.rowcount == 0:
            raise HTTPException(404, "User not found")
    return {"message": "User deleted"}
