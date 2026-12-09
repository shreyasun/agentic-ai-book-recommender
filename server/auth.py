import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from server import models
from server.services import get_db

COOKIE_NAME = "access_token"
TOKEN_TTL_SECONDS = int(os.getenv("AUTH_TOKEN_TTL_SECONDS", str(60 * 60 * 24 * 7)))

# Lazily initialized fallback secret for local development when AUTH_SECRET_KEY is unset.
_EPHEMERAL_DEV_SECRET: Optional[str] = None
_USERS_TABLE_ENSURED = False


def _get_secret_key() -> bytes:
    global _EPHEMERAL_DEV_SECRET
    configured = (os.getenv("AUTH_SECRET_KEY") or os.getenv("JWT_SECRET_KEY") or "").strip()
    if configured:
        return configured.encode("utf-8")
    if _EPHEMERAL_DEV_SECRET is None:
        print(
            "[Warning] AUTH_SECRET_KEY is not set; using an ephemeral secret for this process."
        )
        _EPHEMERAL_DEV_SECRET = secrets.token_urlsafe(32)
    return _EPHEMERAL_DEV_SECRET.encode("utf-8")


def ensure_users_table(db: Session) -> None:
    """Creates the users table if missing on a live SQLAlchemy engine."""
    global _USERS_TABLE_ENSURED
    if _USERS_TABLE_ENSURED:
        return
    try:
        bind = db.get_bind()
    except Exception:
        return
    if isinstance(bind, (Engine, Connection)):
        models.UserRecord.__table__.create(bind=bind, checkfirst=True)
        _USERS_TABLE_ENSURED = True


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def hash_password(password: str) -> str:
    """Hashes a password using salted scrypt."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verifies a plaintext password against a stored scrypt hash in constant time."""
    try:
        scheme, salt_hex, digest_hex = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, TypeError):
        return False

    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=len(expected),
    )
    return hmac.compare_digest(derived, expected)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def create_access_token(
    user_id: str,
    email: str,
    ttl_seconds: int = TOKEN_TTL_SECONDS,
) -> str:
    """Creates a signed HS256 JWT containing sub, email, iat, and exp claims."""
    now = int(time.time())
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64url_encode(
        json.dumps(
            {
                "sub": user_id,
                "email": email,
                "iat": now,
                "exp": now + ttl_seconds,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(_get_secret_key(), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> dict:
    """Validates an HS256 JWT signature and expiration and returns its claims."""
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
        header = json.loads(_b64url_decode(header_b64))
        if header.get("alg") != "HS256":
            raise ValueError("Unsupported JWT algorithm")

        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(_get_secret_key(), signing_input, hashlib.sha256).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            raise ValueError("Invalid token signature")

        claims = json.loads(_b64url_decode(payload_b64))
        exp = claims.get("exp")
        if not isinstance(exp, (int, float)) or int(time.time()) >= exp:
            raise ValueError("Token has expired")
        if not claims.get("sub"):
            raise ValueError("Missing subject claim")
        return claims
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def extract_token_from_request(request: Request) -> Optional[str]:
    auth_header = request.headers.get("Authorization") or ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    cookie_token = request.cookies.get(COOKIE_NAME)
    if cookie_token:
        return cookie_token.strip()
    return None


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
) -> models.UserRecord:
    """FastAPI dependency returning the authenticated UserRecord or raising 401."""
    token = extract_token_from_request(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    claims = decode_access_token(token)
    ensure_users_table(db)
    user = db.query(models.UserRecord).filter(models.UserRecord.id == claims["sub"]).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user no longer exists.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user
