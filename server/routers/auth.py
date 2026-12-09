import os
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from server import models
from server.auth import (
    COOKIE_NAME,
    TOKEN_TTL_SECONDS,
    create_access_token,
    ensure_users_table,
    get_current_user,
    hash_password,
    normalize_email,
    verify_password,
)
from server.services import get_db

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterRequest(BaseModel):
    email: str
    password: str
    name: Optional[str] = None


class LoginRequest(BaseModel):
    email: str
    password: str


def _serialize_user(user: models.UserRecord) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


def _set_auth_cookie(response: Response, token: str) -> None:
    is_prod = os.getenv("ENV", "").lower() == "production"
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_prod,
        max_age=TOKEN_TTL_SECONDS,
        path="/",
    )


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_user(
    payload: RegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    email = normalize_email(payload.email)
    if not EMAIL_REGEX.match(email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid email address.",
        )
    if len(payload.password or "") < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters long.",
        )

    ensure_users_table(db)
    existing = db.query(models.UserRecord).filter(models.UserRecord.email == email).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    clean_name = (payload.name or "").strip() or email.split("@", 1)[0]
    user = models.UserRecord(
        email=email,
        name=clean_name,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(user_id=user.id, email=user.email)
    _set_auth_cookie(response, token)
    return {
        "user": _serialize_user(user),
        "access_token": token,
        "token_type": "bearer",
    }


@router.post("/login")
def login_user(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    email = normalize_email(payload.email)
    if not email or not payload.password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email and password are required.",
        )

    ensure_users_table(db)
    user = db.query(models.UserRecord).filter(models.UserRecord.email == email).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    token = create_access_token(user_id=user.id, email=user.email)
    _set_auth_cookie(response, token)
    return {
        "user": _serialize_user(user),
        "access_token": token,
        "token_type": "bearer",
    }


@router.post("/logout")
def logout_user(response: Response):
    response.delete_cookie(key=COOKIE_NAME, path="/")
    return {"status": "logged_out"}


@router.get("/me")
def get_me(current_user: models.UserRecord = Depends(get_current_user)):
    return {"user": _serialize_user(current_user)}
