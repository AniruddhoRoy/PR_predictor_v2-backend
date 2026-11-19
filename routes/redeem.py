from typing import Literal
from uuid import uuid4

import pymysql
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from database import get_db
from routes.auth import get_current_user, require_admin

router = APIRouter()


class CodeInput(BaseModel):
    code: str = Field(min_length=1, max_length=100, pattern=r"\S")


class RedeemCode(CodeInput):
    added_limits: int = Field(gt=0, le=4294967295)
    purpose: str | None = Field(default=None, max_length=100)
    status: Literal["active", "inactive"] = "active"
    max_redemptions: int = Field(default=1, ge=1, le=4294967295)


@router.get("", dependencies=[Depends(require_admin)])
def list_codes(db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM redeem_codes ORDER BY created_at DESC, id DESC")
        return cursor.fetchall()


@router.get("/{code_id}", dependencies=[Depends(require_admin)])
def get_code(code_id: str, db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM redeem_codes WHERE id = %s", (code_id,))
        code = cursor.fetchone()
    if code is None:
        raise HTTPException(404, "Redeem code not found")
    return code


@router.post("", status_code=201, dependencies=[Depends(require_admin)])
def create_code(data: RedeemCode, db=Depends(get_db)):
    code_id = str(uuid4())
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "INSERT INTO redeem_codes "
                "(id, code, purpose, added_limits, status, max_redemptions) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (code_id, data.code.strip(), data.purpose,
                 data.added_limits, data.status, data.max_redemptions),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Redeem code already exists")
            raise
        cursor.execute("SELECT * FROM redeem_codes WHERE id = %s", (code_id,))
        return cursor.fetchone()

#! problem
@router.put("/{code_id}", dependencies=[Depends(require_admin)])
def update_code(code_id: str, data: RedeemCode, db=Depends(get_db)):
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "UPDATE redeem_codes SET code = %s, purpose = %s, added_limits = %s, "
                "status = IF(redemption_count >= %s, 'inactive', %s), max_redemptions = %s "
                "WHERE id = %s AND redemption_count <= %s",
                (data.code.strip(), data.purpose,
                 data.added_limits, data.max_redemptions, data.status, data.max_redemptions,
                 code_id, data.max_redemptions),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Redeem code already exists")
            raise
        cursor.execute("SELECT * FROM redeem_codes WHERE id = %s", (code_id,))
        code = cursor.fetchone()
    if code is None:
        raise HTTPException(404, "Redeem code not found")
    if code["redemption_count"] > data.max_redemptions:
        raise HTTPException(400, "Maximum redemptions cannot be below the current count")
    return code


@router.delete("/{code_id}", dependencies=[Depends(require_admin)])
def delete_code(code_id: str, db=Depends(get_db)):
    try:
        db.begin()
        with db.cursor() as cursor:
            cursor.execute("SELECT id FROM redeem_codes WHERE id = %s FOR UPDATE", (code_id,))
            if cursor.fetchone() is None:
                raise HTTPException(404, "Redeem code not found")
            cursor.execute("DELETE FROM redeem_code_usages WHERE redeem_code_id = %s", (code_id,))
            cursor.execute("DELETE FROM redeem_codes WHERE id = %s", (code_id,))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"message": "Redeem code deleted"}


@router.post("/use")
def redeem_code(data: CodeInput, user=Depends(get_current_user), db=Depends(get_db)):
    try:
        db.begin()
        with db.cursor() as cursor:
            # Lock the code while checking previous use and adding credits.
            cursor.execute(
                "SELECT * FROM redeem_codes WHERE code = %s FOR UPDATE",
                (data.code.strip(),),
            )
            code = cursor.fetchone()
            if code is None:
                raise HTTPException(404, "Redeem code not found")
            cursor.execute(
                "SELECT id FROM redeem_code_usages WHERE user_id = %s AND redeem_code_id = %s",
                (user["id"], code["id"]),
            )
            if cursor.fetchone() is not None:
                raise HTTPException(409, "You have already redeemed this code")
            if code["status"] != "active" or code["redemption_count"] >= code["max_redemptions"]:
                raise HTTPException(404, "Active redeem code not found")

            cursor.execute(
                "INSERT INTO redeem_code_usages (id, redeem_code_id, user_id, added_limits) "
                "VALUES (%s, %s, %s, %s)",
                (str(uuid4()), code["id"], user["id"], code["added_limits"]),
            )
            redemption_count = code["redemption_count"] + 1
            status = "inactive" if redemption_count >= code["max_redemptions"] else "active"
            cursor.execute(
                "UPDATE redeem_codes SET redemption_count = %s, status = %s WHERE id = %s",
                (redemption_count, status, code["id"]),
            )
            cursor.execute(
                "INSERT INTO ai_use_limits (id, user_id, usage_limit) VALUES (%s, %s, %s) "
                "ON DUPLICATE KEY UPDATE usage_limit = usage_limit + %s",
                (str(uuid4()), user["id"], code["added_limits"], code["added_limits"]),
            )
            cursor.execute("SELECT usage_limit FROM ai_use_limits WHERE user_id = %s", (user["id"],))
            usage_limit = cursor.fetchone()["usage_limit"]
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"message": "Code redeemed", "added_limits": code["added_limits"], "usage_limit": usage_limit}
