import os
from functools import lru_cache

from dotenv import load_dotenv
from google import genai
from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker

load_dotenv()

# Get your Supabase connection string from environment variables
DATABASE_URL = os.getenv("DATABASE_URL")

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args={"connect_timeout": 10},
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    """Dependency that yields a database session for FastAPI requests."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@lru_cache(maxsize=4)
def _cached_client(api_key: str) -> genai.Client:
    return genai.Client(api_key=api_key)


def get_gemini_client(api_key: str | None = None) -> genai.Client:
    resolved_key = api_key or os.getenv("GEMINI_API_KEY")
    if not resolved_key:
        raise ValueError("GEMINI_API_KEY is not set")
    return _cached_client(resolved_key)


