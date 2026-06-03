import hashlib
import hmac
from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.model.role import Role
from app.model.user import User
from app.schemas.user import SignupRequest

settings = get_settings()

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except Exception:
        return False


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_access_token(subject: str) -> str:
    expire = datetime.utcnow() + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {"sub": subject, "exp": expire, "type": "access"}
    return jwt.encode(payload, settings.JWT_ACCESS_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(subject: str) -> str:
    expire = datetime.utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    payload = {"sub": subject, "exp": expire, "type": "refresh"}
    return jwt.encode(payload, settings.JWT_REFRESH_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, settings.JWT_ACCESS_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except JWTError:
        return None


def decode_refresh_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, settings.JWT_REFRESH_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except JWTError:
        return None


def get_user_by_id(user_id: str, db: Session) -> User | None:
    return db.query(User).filter(User.id == user_id).first()


def get_user_by_email(email: str, db: Session) -> User | None:
    return db.query(User).filter(User.email == email).first()


def create_user(user_data: SignupRequest, db: Session) -> User:
    default_role = db.query(Role).filter(Role.name == "user").first()
    if default_role is None:
        raise RuntimeError("Default role 'user' is missing from the database")

    user = User(
        email=user_data.email,
        name=user_data.name,
        password_hash=get_password_hash(user_data.password),
        role="user",
        role_id=default_role.id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def authenticate_user(email: str, password: str, db: Session) -> User | None:
    user = get_user_by_email(email, db)
    if not user or user.state != "active":
        return None
    if not verify_password(password, user.password_hash):
        logger.error("Invalid password for user", extra={"email": email})
        return None
    return user


def store_refresh_token(user: User, refresh_token: str, db: Session) -> None:
    try:
        user.refresh_token = _hash_token(refresh_token)
        db.add(user)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise


def validate_refresh_token(user: User, refresh_token: str) -> bool:
    if not user.refresh_token:
        return False
    expected = _hash_token(refresh_token)
    return hmac.compare_digest(user.refresh_token, expected)


def clear_refresh_token(user: User, db: Session) -> None:
    try:
        user.refresh_token = None
        db.add(user)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise

