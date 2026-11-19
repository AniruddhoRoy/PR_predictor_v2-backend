from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from database import get_db
from routes.auth import get_current_user
from routes.projects import project_member

router = APIRouter()

MESSAGE_SELECT = "SELECT m.*, u.full_name AS sender_name FROM messages m JOIN users u ON u.id = m.sender_id"


class Message(BaseModel):
    body: str = Field(min_length=1, max_length=20000, pattern=r"\S")


def direct_user(user_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT id, full_name FROM users WHERE id = %s", (user_id,))
        recipient = cursor.fetchone()
    if recipient is None:
        raise HTTPException(404, "User not found")
    if recipient["id"] == user["id"]:
        raise HTTPException(400, "Choose another user for a direct conversation")
    return recipient


def visible_message(message_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(MESSAGE_SELECT + " WHERE m.id = %s AND m.deleted_at IS NULL", (message_id,))
        message = cursor.fetchone()
    if message is None:
        raise HTTPException(404, "Message not found")
    if message["is_personal"]:
        if user["id"] not in (message["sender_id"], message["receiver_id"]):
            raise HTTPException(404, "Message not found")
    else:
        project_member(message["project_id"], user, db)
    return message


def own_message(message=Depends(visible_message), user=Depends(get_current_user)):
    if message["sender_id"] != user["id"]:
        raise HTTPException(403, "Only the sender can change this message")
    return message


def message_page(condition, params, limit, offset, db):
    with db.cursor() as cursor:
        cursor.execute(
            MESSAGE_SELECT + " WHERE m.deleted_at IS NULL AND " + condition +
            " ORDER BY m.created_at DESC, m.id DESC LIMIT %s OFFSET %s",
            (*params, limit, offset),
        )
        return list(reversed(cursor.fetchall()))


def save_message(body, user, db, receiver_id=None, project_id=None):
    message_id = str(uuid4())
    with db.cursor() as cursor:
        cursor.execute(
            "INSERT INTO messages (id, sender_id, receiver_id, project_id, body, is_personal) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (message_id, user["id"], receiver_id, project_id, body, receiver_id is not None),
        )
    return visible_message(message_id, user, db)


@router.get("")
def list_conversations(user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT u.id, u.full_name, MAX(m.created_at) AS last_message_at FROM messages m "
            "JOIN users u ON u.id = CASE WHEN m.sender_id = %s THEN m.receiver_id ELSE m.sender_id END "
            "WHERE m.is_personal = TRUE AND m.deleted_at IS NULL AND (m.sender_id = %s OR m.receiver_id = %s) "
            "GROUP BY u.id, u.full_name ORDER BY last_message_at DESC, u.id",
            (user["id"], user["id"], user["id"]),
        )
        users = cursor.fetchall()
        cursor.execute(
            "SELECT p.id, p.name, MAX(m.created_at) AS last_message_at FROM projects p "
            "JOIN project_members pm ON pm.project_id = p.id "
            "LEFT JOIN messages m ON m.project_id = p.id AND m.deleted_at IS NULL "
            "WHERE pm.user_id = %s GROUP BY p.id, p.name ORDER BY last_message_at DESC, p.name, p.id",
            (user["id"],),
        )
        return {"users": users, "projects": cursor.fetchall()}


@router.get("/users/{user_id}/messages")
def list_direct_messages(limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0),
                         recipient=Depends(direct_user), user=Depends(get_current_user), db=Depends(get_db)):
    return message_page(
        "m.is_personal = TRUE AND ((m.sender_id = %s AND m.receiver_id = %s) OR (m.sender_id = %s AND m.receiver_id = %s))",
        (user["id"], recipient["id"], recipient["id"], user["id"]), limit, offset, db,
    )


@router.post("/users/{user_id}/messages", status_code=201)
def send_direct_message(data: Message, recipient=Depends(direct_user), user=Depends(get_current_user), db=Depends(get_db)):
    return save_message(data.body, user, db, receiver_id=recipient["id"])


@router.get("/projects/{project_id}/messages")
def list_project_messages(limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0),
                          project=Depends(project_member), db=Depends(get_db)):
    return message_page("m.project_id = %s AND m.is_personal = FALSE", (project["id"],), limit, offset, db)


@router.post("/projects/{project_id}/messages", status_code=201)
def send_project_message(data: Message, project=Depends(project_member), user=Depends(get_current_user), db=Depends(get_db)):
    return save_message(data.body, user, db, project_id=project["id"])


@router.get("/messages/{message_id}")
def get_message(message=Depends(visible_message)):
    return message


@router.put("/messages/{message_id}")
def edit_message(data: Message, message=Depends(own_message), user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "UPDATE messages SET body = %s, edited_at = CURRENT_TIMESTAMP WHERE id = %s AND deleted_at IS NULL",
            (data.body, message["id"]),
        )
    return visible_message(message["id"], user, db)


@router.delete("/messages/{message_id}")
def delete_message(message=Depends(own_message), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "UPDATE messages SET body = '', deleted_at = CURRENT_TIMESTAMP WHERE id = %s AND deleted_at IS NULL",
            (message["id"],),
        )
    return {"message": "Message deleted"}
