import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, String, Text
from sqlalchemy.ext.declarative import declarative_base
from pgvector.sqlalchemy import Vector

Base = declarative_base()


class UserRecord(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    email = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=True)
    password_hash = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class BookRecord(Base):
    __tablename__ = "books"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String, index=True, default="default_user")
    title = Column(String, index=True)
    author = Column(String, index=True)
    shelf = Column(String)
    rating = Column(Integer, nullable=True)
    source = Column(String, default="csv_import")
    thumbnail = Column(String, nullable=True)
    preview_link = Column(String, nullable=True)
    description = Column(Text, nullable=True)
    embedding = Column(Vector(1536), nullable=True)

class GlobalBookCache(Base):
    __tablename__ = "global_books_cache"

    id = Column(String, primary_key=True)
    title = Column(String, index=True)
    author = Column(String)
    description = Column(Text)
    thumbnail = Column(String)
    preview_link = Column(String)
    embedding = Column(Vector(1536))