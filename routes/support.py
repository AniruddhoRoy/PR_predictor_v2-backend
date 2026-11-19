from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from database import get_db
from routes.auth import get_current_user, require_admin

router = APIRouter()

Status = Literal["open", "in_progress", "resolved", "closed"]
TICKET_SELECT = "SELECT s.*, u.full_name AS user_name FROM support s JOIN users u ON u.id = s.user_id"
MESSAGE_SELECT = "SELECT m.*, u.full_name AS sender_name FROM support_messages m JOIN users u ON u.id = m.sender_id"


class SupportMessage(BaseModel):
    message: str = Field(min_length=1, max_length=20000, pattern=r"\S")


class CreateTicket(SupportMessage):
    subject: str | None = Field(default=None, min_length=1, max_length=255, pattern=r"\S")


class UpdateTicket(BaseModel):
    status: Status


def visible_ticket(support_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            TICKET_SELECT + " WHERE s.id = %s AND (%s OR s.user_id = %s)",
            (support_id, user["is_admin"], user["id"]),
        )
        ticket = cursor.fetchone()
    if ticket is None:
        raise HTTPException(404, "Support ticket not found")
    return ticket


@router.get("")
def list_tickets(status: Status | None = None, limit: int = Query(default=50, ge=1, le=100),
                 offset: int = Query(default=0, ge=0), user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            TICKET_SELECT + " WHERE (%s OR s.user_id = %s) AND (%s IS NULL OR s.status = %s) "
            "ORDER BY s.updated_at DESC, s.id DESC LIMIT %s OFFSET %s",
            (user["is_admin"], user["id"], status, status, limit, offset),
        )
        return cursor.fetchall()


@router.post("", status_code=201)
def create_ticket(data: CreateTicket, user=Depends(get_current_user), db=Depends(get_db)):
    support_id = str(uuid4())
    try:
        db.begin()
        with db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO support (id, user_id, subject) VALUES (%s, %s, %s)",
                (support_id, user["id"], data.subject.strip() if data.subject is not None else None),
            )
            cursor.execute(
                "INSERT INTO support_messages (id, support_id, sender_id, message, is_from_admin) VALUES (%s, %s, %s, %s, %s)",
                (str(uuid4()), support_id, user["id"], data.message, user["is_admin"]),
            )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return visible_ticket(support_id, user, db)


@router.get("/{support_id}")
def get_ticket(ticket=Depends(visible_ticket)):
    return ticket


@router.put("/{support_id}", dependencies=[Depends(require_admin)])
def update_ticket(data: UpdateTicket, ticket=Depends(visible_ticket), user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("UPDATE support SET status = %s WHERE id = %s", (data.status, ticket["id"]))
    return visible_ticket(ticket["id"], user, db)


@router.get("/{support_id}/messages")
def list_messages(limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0),
                  ticket=Depends(visible_ticket), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            MESSAGE_SELECT + " WHERE m.support_id = %s ORDER BY m.created_at DESC, m.id DESC LIMIT %s OFFSET %s",
            (ticket["id"], limit, offset),
        )
        return list(reversed(cursor.fetchall()))


@router.post("/{support_id}/messages", status_code=201)
def send_message(data: SupportMessage, ticket=Depends(visible_ticket), user=Depends(get_current_user), db=Depends(get_db)):
    message_id = str(uuid4())
    try:
        db.begin()
        with db.cursor() as cursor:
            cursor.execute("SELECT status FROM support WHERE id = %s FOR UPDATE", (ticket["id"],))
            current = cursor.fetchone()
            if current is None:
                raise HTTPException(404, "Support ticket not found")
            if current["status"] == "closed":
                raise HTTPException(409, "Support ticket is closed")
            cursor.execute(
                "INSERT INTO support_messages (id, support_id, sender_id, message, is_from_admin) VALUES (%s, %s, %s, %s, %s)",
                (message_id, ticket["id"], user["id"], data.message, user["is_admin"]),
            )
            cursor.execute("UPDATE support SET updated_at = CURRENT_TIMESTAMP WHERE id = %s", (ticket["id"],))
            cursor.execute(MESSAGE_SELECT + " WHERE m.id = %s", (message_id,))
            message = cursor.fetchone()
        db.commit()
    except Exception:
        db.rollback()
        raise
    return message
