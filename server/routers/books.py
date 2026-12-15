import csv
import hashlib
import io
import os
import re
import threading
import time

import pandas as pd
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Header,
    HTTPException,
    UploadFile,
    status,
)
from pydantic import BaseModel
from server import models
from server.agents.librarian import _to_https
from server.auth import get_current_user
from server.google_books import search_google_books
from server.services import SessionLocal
from sqlalchemy import func

router = APIRouter(prefix="/api/v1/books", tags=["books"])

@router.get("/health")
def health_check():
    return {"status": "healthy"}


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
    filename: str | None = None,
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
def get_upload_status(current_user: models.UserRecord = Depends(get_current_user)):
    with UPLOAD_PROGRESS_LOCK:
        state = UPLOAD_PROGRESS.get(current_user.id)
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


def _get_book_id(title: str, author: str) -> str:
    clean_str = f"{title.lower().strip()}_{author.lower().strip()}"
    return hashlib.md5(clean_str.encode("utf-8")).hexdigest()


def _resolve_book_description(
    db, title: str, author: str, isbn: str = ""
) -> tuple[str, str | None, str | None]:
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
    api_key: str | None = None,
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
    current_user: models.UserRecord = Depends(get_current_user),
    x_gemini_api_key: str | None = Header(None, description="User's personal Gemini API Key"),
):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file format. Please upload a CSV file.",
        )

    user_id = current_user.id
    _set_upload_progress(
        user_id=user_id,
        status="processing",
        processed=0,
        total=0,
        message="Starting CSV processing...",
        filename=file.filename,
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


class LikeBookRequest(BaseModel):
    title: str
    author: str = "Unknown Author"
    description: str | None = None
    thumbnail: str | None = None
    preview_link: str | None = None
    shelf: str | None = None


def process_liked_book_in_background(
    *,
    title: str,
    author: str,
    user_id: str,
    shelf: str | None = None,
    description: str | None = None,
    thumbnail: str | None = None,
    preview_link: str | None = None,
    api_key: str | None = None,
) -> None:
    """Enriches, upserts, and embeds a liked book into the user's library memory."""
    from server.agents.librarian import _batch_embed_texts

    clean_title = title.strip()
    clean_author = (author or "Unknown Author").strip() or "Unknown Author"
    if not clean_title:
        return

    db = SessionLocal()
    try:
        resolved_desc = (description or "").strip()
        resolved_thumb = _to_https(thumbnail)
        resolved_preview = _to_https(preview_link)

        if not resolved_desc or not resolved_thumb or not resolved_preview:
            gb_desc, gb_thumb, gb_preview = _resolve_book_description(
                db=db, title=clean_title, author=clean_author
            )
            resolved_desc = resolved_desc or gb_desc
            resolved_thumb = resolved_thumb or gb_thumb
            resolved_preview = resolved_preview or gb_preview

        existing = (
            db.query(models.BookRecord)
            .filter(
                models.BookRecord.user_id == user_id,
                func.lower(models.BookRecord.title) == clean_title.lower(),
            )
            .first()
        )

        if existing:
            if shelf and shelf.strip():
                existing.shelf = shelf.strip()
            if resolved_desc and not existing.description:
                existing.description = resolved_desc
            if resolved_thumb and not existing.thumbnail:
                existing.thumbnail = resolved_thumb
            if resolved_preview and not existing.preview_link:
                existing.preview_link = resolved_preview
            record = existing
        else:
            record = models.BookRecord(
                user_id=user_id,
                title=clean_title,
                author=clean_author,
                shelf=(shelf or "to-read").strip(),
                source="thumbs_up",
                description=resolved_desc or None,
                thumbnail=resolved_thumb,
                preview_link=resolved_preview,
            )
            db.add(record)

        book_id = _get_book_id(clean_title, clean_author)
        if (
            resolved_desc
            and not db.query(models.GlobalBookCache).filter_by(id=book_id).first()
        ):
            db.add(
                models.GlobalBookCache(
                    id=book_id,
                    title=clean_title,
                    author=clean_author,
                    description=resolved_desc,
                    thumbnail=resolved_thumb,
                    preview_link=resolved_preview,
                    embedding=None,
                )
            )

        if record.embedding is None:
            embed_input = (
                f"Title: {clean_title}. Author: {clean_author}. Shelf: {record.shelf}. "
                f"Description: {resolved_desc[:600]}"
                if resolved_desc
                else f"Title: {clean_title}. Author: {clean_author}. Shelf: {record.shelf}."
            )
            try:
                vectors = _batch_embed_texts([embed_input], api_key=api_key)
                if vectors:
                    record.embedding = vectors[0]
            except Exception as emb_err:
                print(f"[Warning] Liked book embedding failed for '{clean_title}': {emb_err}")

        db.commit()
    except Exception as e:
        db.rollback()
        print(f"[Error] Background like-book job failed for '{clean_title}': {e}")
    finally:
        db.close()


@router.post("/like", status_code=status.HTTP_202_ACCEPTED)
async def like_book(
    payload: LikeBookRequest,
    background_tasks: BackgroundTasks,
    current_user: models.UserRecord = Depends(get_current_user),
    x_gemini_api_key: str | None = Header(None, description="User's personal Gemini API Key"),
):
    clean_title = (payload.title or "").strip()
    if not clean_title:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Book title is required.",
        )

    db = SessionLocal()
    try:
        existing = (
            db.query(models.BookRecord)
            .filter(
                models.BookRecord.user_id == current_user.id,
                func.lower(models.BookRecord.title) == clean_title.lower(),
            )
            .first()
        )
    finally:
        db.close()

    target_shelf = (
        payload.shelf.strip()
        if payload.shelf and payload.shelf.strip()
        else (existing.shelf if existing and existing.shelf else "to-read")
    )
    effective_key = x_gemini_api_key or os.getenv("GEMINI_API_KEY")

    background_tasks.add_task(
        process_liked_book_in_background,
        title=clean_title,
        author=payload.author,
        user_id=current_user.id,
        shelf=payload.shelf,
        description=payload.description,
        thumbnail=payload.thumbnail,
        preview_link=payload.preview_link,
        api_key=effective_key,
    )

    msg = (
        f"Already on your '{target_shelf}' shelf — reinforcing in your library memory."
        if existing
        else f"Saving '{clean_title}' to your '{target_shelf}' library memory in the background."
    )
    return {
        "status": "accepted",
        "title": clean_title,
        "shelf": target_shelf,
        "already_in_library": bool(existing),
        "message": msg,
    }

class DislikeBookRequest(BaseModel):
    title: str
    author: str | None = None
    description: str | None = None
    thumbnail: str | None = None
    preview_link: str | None = None


def process_disliked_book_in_background(
    *,
    title: str,
    author: str | None,
    user_id: str,
    description: str | None,
    thumbnail: str | None,
    preview_link: str | None,
) -> None:
    db = SessionLocal()
    try:
        clean_author = (author or "").strip() or None
        existing = (
            db.query(models.BookRecord)
            .filter(
                models.BookRecord.user_id == user_id,
                func.lower(models.BookRecord.title) == title.lower(),
            )
            .first()
        )

        if existing:
            existing.shelf = "disliked"
            existing.source = "thumbs_down"
            if clean_author:
                existing.author = clean_author
            if description:
                existing.description = description
            if thumbnail:
                existing.thumbnail = thumbnail
            if preview_link:
                existing.preview_link = preview_link
        else:
            db.add(
                models.BookRecord(
                    user_id=user_id,
                    title=title,
                    author=clean_author,
                    shelf="disliked",
                    source="thumbs_down",
                    description=description,
                    thumbnail=thumbnail,
                    preview_link=preview_link,
                )
            )
        db.commit()
    finally:
        db.close()


@router.post("/dislike", status_code=status.HTTP_202_ACCEPTED)
async def dislike_book(
    payload: DislikeBookRequest,
    background_tasks: BackgroundTasks,
    current_user: models.UserRecord = Depends(get_current_user),
):
    clean_title = (payload.title or "").strip()
    if not clean_title:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Book title is required.",
        )

    db = SessionLocal()
    try:
        existing = (
            db.query(models.BookRecord)
            .filter(
                models.BookRecord.user_id == current_user.id,
                func.lower(models.BookRecord.title) == clean_title.lower(),
            )
            .first()
        )
    finally:
        db.close()

    background_tasks.add_task(
        process_disliked_book_in_background,
        title=clean_title,
        author=payload.author,
        user_id=current_user.id,
        description=payload.description,
        thumbnail=payload.thumbnail,
        preview_link=payload.preview_link,
    )

    msg = (
        f"Updated '{clean_title}' so we won't recommend it again."
        if existing and existing.shelf == "disliked"
        else f"Marking '{clean_title}' as disliked so we won't recommend it again."
    )
    return {
        "status": "accepted",
        "title": clean_title,
        "shelf": "disliked",
        "already_disliked": bool(existing and existing.shelf == "disliked"),
        "message": msg,
    }