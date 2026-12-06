import io
import time
import os
import json
from typing import Optional
from fastapi import APIRouter, Depends, Query, HTTPException, UploadFile, File, BackgroundTasks, Header, status
from sqlalchemy.orm import Session
from sqlalchemy import text
import pandas as pd
from google import genai
from google.genai import types
import requests
import threading
import csv
import io
import time
from server.services import SessionLocal, get_gemini_client, get_db
from server import models
import hashlib
from server.agents.librarian import _to_https, _batch_embed_texts
from sqlalchemy import func
from server.google_books import search_google_books

router = APIRouter(prefix="/api/v1/books", tags=["books"])

@router.get("/health")
def health_check():
    return {"status": "healthy"}


import re


def _clean_goodreads_title(title: str) -> str:
    # Strip Goodreads series tags like "(Harry Potter, #5)" so Google Books matches cleanly
    cleaned = re.sub(r"\s*\([^)]*#[^)]*\)\s*$", "", title or "").strip()
    return cleaned or (title or "").strip()

def _clean_isbn(raw_val) -> str:
    if pd.isna(raw_val):
        return ""
    cleaned = str(raw_val).replace('="', "").replace('"', "").strip()
    return cleaned if cleaned.isdigit() else ""

def _lookup_cover_and_preview(title: str, author: str) -> tuple[str | None, str | None]:
    clean_title = _clean_goodreads_title(title)
    clean_author = (author or "").strip()
    query = f"intitle:{clean_title} inauthor:{clean_author}".strip()

    try:
        matches = search_google_books(query=query, max_results=1)
        if not matches and clean_author:
            # Fallback to title-only search if strict author filter misses
            matches = search_google_books(query=f"intitle:{clean_title}", max_results=1)

        if matches:
            top = matches[0]
            return top.get("thumbnail"), top.get("preview_link")
    except Exception as e:
        print(f"[COVER LOOKUP WARNING] Failed for '{title}': {e}")

    return None, None

def _enrich_from_google_books(title: str, author: str, isbn13: str = "", isbn: str = "") -> dict:
    clean_title = _clean_goodreads_title(title)
    clean_author = (author or "").strip()

    queries = []
    if isbn13:
        queries.append(f"isbn:{isbn13}")
    if isbn:
        queries.append(f"isbn:{isbn}")
    if clean_title and clean_author:
        queries.append(f"intitle:{clean_title} inauthor:{clean_author}")
    if clean_title:
        queries.append(f"intitle:{clean_title}")

    for q in queries:
        matches = search_google_books(query=q, max_results=1)
        if matches:
            return matches[0]
    return {}


UPLOAD_PROGRESS_LOCK = threading.Lock()
UPLOAD_PROGRESS: dict[str, dict] = {}


def _set_upload_progress(
    user_id: str,
    *,
    status: str,
    processed: int,
    total: int,
    message: str = "",
    filename: Optional[str] = None,
) -> None:
    with UPLOAD_PROGRESS_LOCK:
        prev = UPLOAD_PROGRESS.get(user_id) or {}
        UPLOAD_PROGRESS[user_id] = {
            "status": status,
            "filename": filename if filename is not None else prev.get("filename"),
            "processed": processed,
            "total": total,
            "message": message,
        }


@router.get("/upload/status")
def get_upload_status(user_id: str = "default_user"):
    with UPLOAD_PROGRESS_LOCK:
        state = UPLOAD_PROGRESS.get(user_id)
    if not state:
        return {"status": "idle", "processed": 0, "total": 0, "percent": 0}

    total = state.get("total", 0)
    processed = state.get("processed", 0)
    percent = int((processed / total) * 100) if total > 0 else 0
    return {
        "status": state.get("status", "idle"),
        "filename": state.get("filename"),
        "processed": processed,
        "total": total,
        "percent": min(percent, 100),
        "message": state.get("message", ""),
    }


def _set_upload_progress(
    user_id: str,
    *,
    status: str,
    processed: int,
    total: int,
    message: str = "",
    filename: Optional[str] = None,
) -> None:
    with UPLOAD_PROGRESS_LOCK:
        prev = UPLOAD_PROGRESS.get(user_id) or {}
        UPLOAD_PROGRESS[user_id] = {
            "status": status,
            "filename": filename if filename is not None else prev.get("filename"),
            "processed": processed,
            "total": total,
            "message": message,
        }


def _get_book_id(title: str, author: str) -> str:
    clean_str = f"{title.lower().strip()}_{author.lower().strip()}"
    return hashlib.md5(clean_str.encode("utf-8")).hexdigest()


def process_csv_in_background(file_bytes: bytes, user_id: str = "default_user"):
    db = SessionLocal()
    client = get_gemini_client()

    try:
        df = pd.read_csv(io.BytesIO(file_bytes))

        total_rows = len(df)
        _set_upload_progress(
            user_id,
            status="processing",
            processed=0,
            total=total_rows,
            message=f"Processing 0 / {total_rows} books...",
        )

        print(f"[Info] Processing {len(df)} rows from CSV with 1536-dim constraint...")

        # Snapshot existing csv_import IDs so chat/search still has data during import
        old_rows = (
            db.query(models.BookRecord.id)
            .filter(
                models.BookRecord.user_id == user_id,
                models.BookRecord.source == "csv_import",
            )
            .all()
        )
        old_ids = [row_id for (row_id,) in old_rows]

        seen_books: set[tuple[str, str]] = set()

        for index, row in df.iterrows():
            completed_count = index + 1
            _set_upload_progress(
                user_id,
                status="processing",
                processed=completed_count,
                total=total_rows,
                message=f"Importing {completed_count} / {total_rows} books...",
            )

            title = str(row.get("Title", "")).strip()
            author = str(row.get("Author", "")).strip()

            if not title:
                continue

            dedupe_key = (title.lower(), author.lower())
            if dedupe_key in seen_books:
                continue
            seen_books.add(dedupe_key)

            if not title:
                continue

            shelf = str(row.get("Exclusive Shelf", "read")).strip()
            rating_val = row.get("My Rating", None)
            clean_rating = (
                int(rating_val)
                if pd.notna(rating_val) and int(rating_val) > 0
                else None
            )

            isbn13 = _clean_isbn(row.get("ISBN13"))
            isbn = _clean_isbn(row.get("ISBN"))
            shelves = (
                str(row.get("Bookshelves", "")).strip()
                if pd.notna(row.get("Bookshelves"))
                else ""
            )
            review = (
                str(row.get("My Review", "")).strip()
                if pd.notna(row.get("My Review"))
                else ""
            )

            gb_meta = _enrich_from_google_books(
                title, author, isbn13=isbn13, isbn=isbn
            )
            thumbnail = gb_meta.get("thumbnail")
            preview_link = gb_meta.get("preview_link")
            description = gb_meta.get("description", "")
            categories = ", ".join(gb_meta.get("categories") or [])

            parts = [
                f"Title: {title}",
                f"Author: {author}" if author else "",
                f"Shelves: {shelves}" if shelves else "",
                f"Categories: {categories}" if categories else "",
                f"Description: {description[:800]}" if description else "",
                f"Review: {review[:400]}" if review else "",
            ]
            text_to_embed = ". ".join(p for p in parts if p)

            embedding_vector = None
            try:
                response = client.models.embed_content(
                    model="gemini-embedding-001",
                    contents=text_to_embed,
                    config=types.EmbedContentConfig(output_dimensionality=1536),
                )
                embedding_vector = response.embeddings[0].values
            except Exception as emb_err:
                print(f"[EMBEDDING ERROR] Failed for '{title}': {emb_err}")

            book_record = models.BookRecord(
                user_id=user_id,
                title=title,
                author=author,
                shelf=shelf,
                rating=clean_rating,
                thumbnail=thumbnail,
                preview_link=preview_link,
                embedding=embedding_vector,
                source="csv_import",
            )
            db.add(book_record)

            time.sleep(0.7)

            if index > 0 and index % 50 == 0:
                db.commit()
                print(f"[Progress] Processed {index} / {len(df)} books...")

        db.commit()

        _set_upload_progress(
            user_id,
            status="completed",
            processed=total_rows,
            total=total_rows,
            message=f"Imported {total_rows} books into your library.",
        )

        # Remove superseded csv_import rows only after new rows are committed
        if old_ids:
            db.query(models.BookRecord).filter(
                models.BookRecord.id.in_(old_ids)
            ).delete(synchronize_session=False)
            db.commit()

        print("[Info] CSV ingestion and embedding complete successfully!")

    except Exception as e:
        db.rollback()
        print(f"[Error] Failed to ingest CSV: {str(e)}")
    finally:
        db.close()


def _resolve_book_description(
    db, title: str, author: str, isbn: str = ""
) -> tuple[str, Optional[str], Optional[str]]:
    """Checks GlobalBookCache first, then falls back to search_google_books."""
    clean_title = title.strip()
    clean_author = author.strip()

    # 1. Check GlobalBookCache first (free & fast)
    book_id = _get_book_id(clean_title, clean_author)
    cached = db.query(models.GlobalBookCache).filter_by(id=book_id).first()
    if not cached:
        cached = (
            db.query(models.GlobalBookCache)
            .filter(func.lower(models.GlobalBookCache.title) == clean_title.lower())
            .first()
        )

    if cached and cached.description:
        return (
            cached.description.strip(),
            _to_https(cached.thumbnail),
            _to_https(cached.preview_link),
        )

    # 2. Fallback to Google Books API
    query = f"isbn:{isbn.strip()}" if isbn and isbn.strip() else f'intitle:"{clean_title}" inauthor:"{clean_author}"'
    results = search_google_books(query=query, max_results=1)
    if not results and isbn and isbn.strip():
        results = search_google_books(
            query=f'intitle:"{clean_title}" inauthor:"{clean_author}"',
            max_results=1,
        )

    if results:
        top = results[0]
        return (
            (top.get("description") or "").strip(),
            _to_https(top.get("thumbnail")),
            _to_https(top.get("preview_link")),
        )

    return "", None, None


def process_csv_in_background(
    contents: bytes,
    user_id: str = "default_user",
    api_key: Optional[str] = None,
) -> None:
    """Parses Goodreads CSV, enriches missing descriptions via GlobalBookCache /
    Google Books, batch-embeds records, and updates upload progress.
    """
    from server.agents.librarian import _batch_embed_texts

    db = SessionLocal()
    total = 0
    processed = 0
    try:
        decoded = contents.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(decoded))
        rows = [r for r in reader if (r.get("Title") or "").strip()]
        total = len(rows)

        _set_upload_progress(
            user_id=user_id,
            status="processing",
            processed=0,
            total=total,
            message=f"Enriching 0 of {total} books...",
        )

        pending_books: list[tuple[models.BookRecord, str]] = []
        cache_to_add: list[models.GlobalBookCache] = []
        seen_cache_ids: set[str] = set()

        for row in rows:
            title = (row.get("Title") or "").strip()
            author = (row.get("Author") or "Unknown Author").strip()
            shelf = (row.get("Exclusive Shelf") or "to-read").strip()
            raw_isbn = (
                (row.get("ISBN13") or row.get("ISBN") or "")
                .replace("=", "")
                .replace('"', "")
                .strip()
            )
            raw_rating = (row.get("My Rating") or "").strip()
            rating = int(raw_rating) if raw_rating.isdigit() and int(raw_rating) > 0 else None

            description, thumb, preview = _resolve_book_description(
                db=db, title=title, author=author, isbn=raw_isbn
            )

            existing = (
                db.query(models.BookRecord)
                .filter(
                    models.BookRecord.user_id == user_id,
                    func.lower(models.BookRecord.title) == title.lower(),
                )
                .first()
            )

            if existing:
                existing.author = author
                existing.shelf = shelf
                if rating is not None:
                    existing.rating = rating
                if description and hasattr(existing, "description"):
                    existing.description = description
                if thumb and hasattr(existing, "thumbnail") and not existing.thumbnail:
                    existing.thumbnail = thumb
                if preview and hasattr(existing, "preview_link") and not existing.preview_link:
                    existing.preview_link = preview
                record = existing
            else:
                record_kwargs = {
                    "user_id": user_id,
                    "title": title,
                    "author": author,
                    "shelf": shelf,
                    "rating": rating,
                    "source": "goodreads_csv",
                }
                if hasattr(models.BookRecord, "description") and description:
                    record_kwargs["description"] = description
                if hasattr(models.BookRecord, "thumbnail") and thumb:
                    record_kwargs["thumbnail"] = thumb
                if hasattr(models.BookRecord, "preview_link") and preview:
                    record_kwargs["preview_link"] = preview

                record = models.BookRecord(**record_kwargs)
                db.add(record)

            book_id = _get_book_id(title, author)
            if (
                description
                and book_id not in seen_cache_ids
                and not db.query(models.GlobalBookCache).filter_by(id=book_id).first()
            ):
                seen_cache_ids.add(book_id)
                cache_to_add.append(
                    models.GlobalBookCache(
                        id=book_id,
                        title=title,
                        author=author,
                        description=description,
                        thumbnail=thumb,
                        preview_link=preview,
                        embedding=None,
                    )
                )

            embed_input = (
                f"Title: {title}. Author: {author}. Shelf: {shelf}. "
                f"Description: {description[:600]}"
                if description
                else f"Title: {title}. Author: {author}. Shelf: {shelf}."
            )
            pending_books.append((record, embed_input))

            processed += 1
            if processed % 5 == 0 or processed == total:
                _set_upload_progress(
                    user_id=user_id,
                    status="processing",
                    processed=processed,
                    total=total,
                    message=f"Enriched {processed} of {total} books...",
                )

            if not description:
                time.sleep(0.15)

        if cache_to_add:
            db.bulk_save_objects(cache_to_add)

        db.flush()

        chunk_size = 50
        for i in range(0, len(pending_books), chunk_size):
            batch = pending_books[i : i + chunk_size]
            batch_texts = [text_str for _, text_str in batch]
            try:
                vectors = _batch_embed_texts(batch_texts, api_key=api_key)
                for (rec, _), vec in zip(batch, vectors):
                    rec.embedding = vec
            except Exception as emb_err:
                print(f"[Warning] Embedding batch {i // chunk_size + 1} failed: {emb_err}")

            done_embeds = min(i + chunk_size, len(pending_books))
            _set_upload_progress(
                user_id=user_id,
                status="processing",
                processed=done_embeds,
                total=total,
                message=f"Embedding {done_embeds} of {total} books...",
            )

        db.commit()
        _set_upload_progress(
            user_id=user_id,
            status="completed",
            processed=total,
            total=total,
            message=f"Finished processing {total} books.",
        )
    except Exception as e:
        db.rollback()
        print(f"[Error] Background CSV processing failed: {e}")
        _set_upload_progress(
            user_id=user_id,
            status="error",
            processed=processed,
            total=total,
            message=f"Upload failed: {e}",
        )
    finally:
        db.close()
        

@router.post("/upload", status_code=status.HTTP_202_ACCEPTED)
async def upload_goodreads_library(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    user_id: str = "default_user",
    x_gemini_api_key: Optional[str] = Header(None, description="User's personal Gemini API Key"),
):
    _set_upload_progress(
        user_id=user_id,
        status="processing",
        processed=0,
        total=0,
        message="Starting CSV processing...",
        filename=file.filename,
    )

    if not file.filename or not file.filename.endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file format. Please upload a CSV file.",
        )

    contents = await file.read()
    effective_key = x_gemini_api_key or os.getenv("GEMINI_API_KEY")
    background_tasks.add_task(
        process_csv_in_background,
        contents=contents,
        user_id=user_id,
        api_key=effective_key,
    )

    return {
        "status": "accepted",
        "message": f"File '{file.filename}' accepted for processing in the background.",
    }