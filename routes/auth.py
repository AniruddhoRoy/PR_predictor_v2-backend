import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pymysql
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPBearer
from pydantic import BaseModel, EmailStr, Field

from database import get_db

router = APIRouter()
bearer = HTTPBearer(auto_error=False)
hasher = PasswordHasher()
JWT_SECRET = os.environ["JWT_SECRET"]


class Profile(BaseModel):
    full_name: str = Field(min_length=1, max_length=150, pattern=r"\S")
    email: EmailStr = Field(max_length=254)


class Register(Profile):
    password: str = Field(min_length=8, max_length=128)


class Login(BaseModel):
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)


class ChangePassword(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class UserResponse(Profile):
    id: str
    is_admin: bool


def password_matches(password, password_hash):
    try:
        return hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def get_current_user(credentials=Depends(bearer), db=Depends(get_db)):
    error = HTTPException(401, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"})
    if credentials is None:
        raise error
    try:
        payload = jwt.decode(
            credentials.credentials,
            JWT_SECRET,
            algorithms=["HS256"],
            options={"require": ["sub", "exp"]},
        )
    except jwt.InvalidTokenError:
        raise error

    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM users WHERE id = %s", (payload["sub"],))
        user = cursor.fetchone()
    if user is None:
        raise error
    return user


def require_admin(user=Depends(get_current_user)):
    if not user["is_admin"]:
        raise HTTPException(403, "Admin access required")


def get_optional_user(credentials=Depends(bearer), db=Depends(get_db)):
    if credentials is None:
        return None
    return get_current_user(credentials, db)


@router.post("/register", status_code=201, response_model=UserResponse)
def register(data: Register, db=Depends(get_db)):
    user_id = str(uuid4())
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "INSERT INTO users (id, full_name, email, password_hash, is_admin) "
                "VALUES (%s, %s, %s, %s, FALSE)",
                (user_id, data.full_name.strip(), str(data.email).lower(), hasher.hash(data.password)),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Email is already registered")
            raise
        cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
        return cursor.fetchone()


@router.post("/login")
def login(data: Login, db=Depends(get_db)):
    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM users WHERE email = %s", (str(data.email).lower(),))
        user = cursor.fetchone()
    if user is None or not password_matches(data.password, user["password_hash"]):
        raise HTTPException(401, "Invalid email or password")
    token = jwt.encode(
        {"sub": user["id"], "exp": datetime.now(timezone.utc) + timedelta(days=30)},
        JWT_SECRET,
        algorithm="HS256",
    )
    return {"access_token": token, "token_type": "bearer", "expires_in": 2592000}


@router.get("/me", response_model=UserResponse)
def me(user=Depends(get_current_user)):
    return user


@router.put("/me", response_model=UserResponse)
def update_profile(data: Profile, user=Depends(get_current_user), db=Depends(get_db)):
    with db.cursor() as cursor:
        try:
            cursor.execute(
                "UPDATE users SET full_name = %s, email = %s WHERE id = %s",
                (data.full_name.strip(), str(data.email).lower(), user["id"]),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, "Email is already registered")
            raise
        cursor.execute("SELECT * FROM users WHERE id = %s", (user["id"],))
        return cursor.fetchone()


@router.post("/change-password")
def change_password(data: ChangePassword, user=Depends(get_current_user), db=Depends(get_db)):
    if not password_matches(data.current_password, user["password_hash"]):
        raise HTTPException(400, "Current password is incorrect")
    with db.cursor() as cursor:
        cursor.execute(
            "UPDATE users SET password_hash = %s WHERE id = %s",
            (hasher.hash(data.new_password), user["id"]),
        )
    return {"message": "Password updated"}
