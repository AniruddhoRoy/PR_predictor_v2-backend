from decimal import Decimal
from typing import Literal
from uuid import uuid4

import pymysql
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from database import get_db
from routes.auth import get_current_user, get_optional_user

router = APIRouter()


class Plan(BaseModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    added_limits: int = Field(gt=0, le=4294967295)
    cost: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    status: Literal["active", "inactive"] = "active"


def require_admin(user=Depends(get_current_user)):
    if not user["is_admin"]:
        raise HTTPException(403, "Admin access required")


@router.get("")
def list_plans(user=Depends(get_optional_user), db=Depends(get_db)):
    sql = "SELECT * FROM plans"
    if not user or not user["is_admin"]:
        sql += " WHERE status = 'active'"
    with db.cursor() as cursor:
        cursor.execute(sql + " ORDER BY cost, name")
        return cursor.fetchall()


@router.get("/purchases")
def list_purchases(user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT * FROM purchases WHERE user_id = %s ORDER BY purchased_at DESC, id DESC",
            (user["id"],),
        )
        return cursor.fetchall()


@router.get("/{plan_id}")
def get_plan(plan_id: str, user=Depends(get_optional_user), db=Depends(get_db)):
    sql = "SELECT * FROM plans WHERE id = %s"
    if not user or not user["is_admin"]:
        sql += " AND status = 'active'"
    with db.cursor() as cursor:
        cursor.execute(sql, (plan_id,))
        plan = cursor.fetchone()
    if plan is None:
        raise HTTPException(404, "Plan not found")
    return plan


###! problem

@router.post("/{plan_id}/purchase", status_code=201)
def purchase_plan(plan_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    try:
        db.begin()
        with db.cursor() as cursor:
            #! Lock the plan until the purchase and limit increase are saved.
            cursor.execute(
                "SELECT * FROM plans WHERE id = %s AND status = 'active' FOR UPDATE",
                (plan_id,),
            )
            plan = cursor.fetchone()
            if plan is None:
                raise HTTPException(404, "Active plan not found")

            purchase_id = str(uuid4())
            cursor.execute(
                "INSERT INTO purchases (id, plan_id, user_id, amount_paid, currency, status) "
                "VALUES (%s, %s, %s, %s, %s, 'paid')",
                (purchase_id, plan_id, user["id"], plan["cost"], plan["currency"]),
            )
            #! Create the user's limit on their first purchase, otherwise increase it.
            cursor.execute(
                "INSERT INTO ai_use_limits (id, user_id, usage_limit) VALUES (%s, %s, %s) "
                "ON DUPLICATE KEY UPDATE usage_limit = usage_limit + %s",
                (str(uuid4()), user["id"], plan["added_limits"], plan["added_limits"]),
            )
            cursor.execute("SELECT * FROM purchases WHERE id = %s", (purchase_id,))
            purchase = cursor.fetchone()
            cursor.execute("SELECT usage_limit FROM ai_use_limits WHERE user_id = %s", (user["id"],))
            usage_limit = cursor.fetchone()["usage_limit"]
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {"purchase": purchase, "usage_limit": usage_limit}


@router.post("", status_code=201, dependencies=[Depends(require_admin)])
def create_plan(data: Plan, db=Depends(get_db)):
    plan_id = str(uuid4())
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "INSERT INTO plans (id, name, added_limits, cost, currency, status) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (plan_id, data.name.strip(), data.added_limits, data.cost, data.currency, data.status),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Plan name already exists")
            raise
        cursor.execute("SELECT * FROM plans WHERE id = %s", (plan_id,))
        return cursor.fetchone()


@router.put("/{plan_id}", dependencies=[Depends(require_admin)])
def update_plan(plan_id: str, data: Plan, db=Depends(get_db)):
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "UPDATE plans SET name = %s, added_limits = %s, cost = %s, currency = %s, status = %s "
                "WHERE id = %s",
                (data.name.strip(), data.added_limits, data.cost, data.currency, data.status, plan_id),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Plan name already exists")
            raise
        cursor.execute("SELECT * FROM plans WHERE id = %s", (plan_id,))
        plan = cursor.fetchone()
    if plan is None:
        raise HTTPException(404, "Plan not found")
    return plan


@router.delete("/{plan_id}", dependencies=[Depends(require_admin)])
def delete_plan(plan_id: str, db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("DELETE FROM plans WHERE id = %s", (plan_id,))
        if cursor.rowcount == 0:
            raise HTTPException(404, "Plan not found")
    return {"message": "Plan deleted"}
