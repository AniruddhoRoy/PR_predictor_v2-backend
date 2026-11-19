from datetime import datetime
from uuid import uuid4

import pymysql
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, HttpUrl, field_validator

from database import get_db
from llm_api import generate_text
from routes.auth import get_current_user

router = APIRouter()


class ModelSettings(BaseModel):
    model: str = Field(min_length=1, max_length=191, pattern=r"\S")
    server_url: HttpUrl = Field(max_length=2048)
    is_active: bool = True

    #! no need of it
    # @field_validator("server_url")
    # @classmethod
    # def check_server_url(cls, value):
    #     if value.username or value.password or value.query or value.fragment:
    #         raise ValueError("Server URL must not contain credentials, query parameters, or a fragment")
    #     return value


class CreateModel(ModelSettings):
    api_key: str = Field(default="", max_length=4096, pattern=r"^[^\r\n]*$")


class UpdateModel(ModelSettings):
    api_key: str | None = Field(default=None, max_length=4096, pattern=r"^[^\r\n]*$")


class ModelResponse(ModelSettings):
    id: str
    owner_id: str
    is_shared: bool
    created_at: datetime
    updated_at: datetime


class ModelUse(BaseModel):
    message: str = Field(min_length=1, max_length=20000, pattern=r"\S")


def visible_model(llm_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT l.*, u.is_admin AS is_shared FROM llms l JOIN users u ON u.id = l.owner_id "
            "WHERE l.id = %s AND (l.owner_id = %s OR (u.is_admin = TRUE AND l.is_active = TRUE))",
            (llm_id, user["id"]),
        )
        llm = cursor.fetchone()
    if llm is None:
        raise HTTPException(404, "Model not found")
    return llm


def owned_model(llm=Depends(visible_model), user=Depends(get_current_user)):
    if llm["owner_id"] != user["id"]:
        raise HTTPException(403, "Only the model owner can manage it")
    return llm


@router.get("", response_model=list[ModelResponse])
def list_models(user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT l.*, u.is_admin AS is_shared FROM llms l JOIN users u ON u.id = l.owner_id "
            "WHERE l.owner_id = %s OR (u.is_admin = TRUE AND l.is_active = TRUE) "
            "ORDER BY l.created_at DESC, l.id DESC",
            (user["id"],),
        )
        return cursor.fetchall()


@router.post("", status_code=201, response_model=ModelResponse)
def create_model(data: CreateModel, user=Depends(get_current_user), db=Depends(get_db)):
    llm_id = str(uuid4())
    with db.cursor() as cursor:
        cursor.execute(
            "INSERT INTO llms (id, owner_id, model, server_url, api_key, is_active) VALUES (%s, %s, %s, %s, %s, %s)",
            (llm_id, user["id"], data.model.strip(), str(data.server_url).rstrip("/"), data.api_key, data.is_active),
        )
    return visible_model(llm_id, user, db)


@router.get("/{llm_id}", response_model=ModelResponse)
def get_model(llm=Depends(visible_model)):
    return llm


@router.put("/{llm_id}", response_model=ModelResponse)
def update_model(data: UpdateModel, llm=Depends(owned_model), user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "UPDATE llms SET model = %s, server_url = %s, api_key = COALESCE(%s, api_key), is_active = %s WHERE id = %s",
            (data.model.strip(), str(data.server_url).rstrip("/"), data.api_key, data.is_active, llm["id"]),
        )
    return visible_model(llm["id"], user, db)


@router.delete("/{llm_id}")
def delete_model(llm=Depends(owned_model), db=Depends(get_db)):
    with db.cursor() as cursor:
        try:
            cursor.execute("DELETE FROM llms WHERE id = %s", (llm["id"],))
        except pymysql.IntegrityError as error:
            if error.args[0] == 1451:
                raise HTTPException(409, "Model has reviews or query history; deactivate it instead")
            raise
    return {"message": "Model deleted"}


@router.post("/{llm_id}/use")
def use_model(data: ModelUse, llm=Depends(visible_model), user=Depends(get_current_user), db=Depends(get_db)):
    if not llm["is_active"]:
        raise HTTPException(409, "Model is inactive")
    cost = 3 if llm["is_shared"] else 0
    try:
        db.begin()
        with db.cursor() as cursor:
            if cost:
                # This update also locks the balance, preventing concurrent overspending.
                cursor.execute(
                    "UPDATE ai_use_limits SET usage_limit = usage_limit - %s "
                    "WHERE user_id = %s AND usage_limit >= %s",
                    (cost, user["id"], cost),
                )
                if cursor.rowcount == 0:
                    raise HTTPException(402, "At least 3 AI credits are required")
            content = generate_text(llm, data.message)
            cursor.execute("SELECT usage_limit FROM ai_use_limits WHERE user_id = %s", (user["id"],))
            balance = cursor.fetchone()
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"content": content, "cost": cost, "usage_limit": balance["usage_limit"] if balance else 0}
