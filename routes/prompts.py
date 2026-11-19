from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from database import get_db
from routes.auth import get_current_user, require_admin

router = APIRouter(dependencies=[Depends(require_admin)])


class Prompt(BaseModel):
    name: str = Field(min_length=1, max_length=150, pattern=r"\S")
    prompt: str = Field(min_length=1, pattern=r"\S")
    use_for: Literal["PR", "SQL"]
    description: str | None = None
    is_active: bool = True
    in_use: bool = False


@router.get("")
def list_prompts(db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM prompts ORDER BY updated_at DESC, id DESC")
        return cursor.fetchall()


@router.get("/{prompt_id}")
def get_prompt(prompt_id: str, db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM prompts WHERE id = %s", (prompt_id,))
        prompt = cursor.fetchone()
    if prompt is None:
        raise HTTPException(404, "Prompt not found")
    return prompt


@router.post("", status_code=201)
def create_prompt(data: Prompt, user=Depends(get_current_user), db=Depends(get_db)):
    prompt_id = str(uuid4())
    with db.cursor() as cursor:
        cursor.execute(
            "INSERT INTO prompts (id, name, description, prompt, created_by, is_active, in_use, use_for) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (prompt_id, data.name.strip(), data.description, data.prompt, user["id"], data.is_active, data.in_use, data.use_for),
        )
    return get_prompt(prompt_id, db)


@router.put("/{prompt_id}")
def update_prompt(prompt_id: str, data: Prompt, db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "UPDATE prompts SET name = %s, description = %s, prompt = %s, is_active = %s, in_use = %s, use_for = %s WHERE id = %s",
            (data.name.strip(), data.description, data.prompt, data.is_active, data.in_use, data.use_for, prompt_id),
        )
    return get_prompt(prompt_id, db)
