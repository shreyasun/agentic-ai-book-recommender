import hashlib
import os
import random
import threading

from google.adk.agents import Agent
from google.adk.models.google_llm import Gemini
from google.adk.tools.tool_context import ToolContext
from google.genai import types
from pydantic import BaseModel, Field
from server import models
from server.google_books import search_google_books
from server.services import SessionLocal, get_gemini_client
from sqlalchemy import func


def _parse_fallback_models() -> list[str]:
    primary = os.getenv("GEMINI_CHAT_MODEL", "gemini-3.5-flash-lite").strip()
    raw_fallbacks = os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-3.5-flash,gemini-3.6-flash",
    )
    models_list: list[str] = []
    for m in [primary, *raw_fallbacks.split(",")]:
        clean = m.strip()
        if clean and clean not in models_list:
            models_list.append(clean)
    return models_list or ["gemini-3.5-flash-lite"]


MODEL_FALLBACKS = _parse_fallback_models()


def build_gemini_model(model_name: str) -> Gemini:
    return Gemini(
        model=model_name,
        retry_options=types.HttpRetryOptions(attempts=1, initial_delay=0.5),
    )


MODEL = build_gemini_model(MODEL_FALLBACKS[0])


def _is_retryable_model_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "429",
            "resource_exhausted",
            "quota",
            "rate limit",
            "503",
            "500",
            "unavailable",
            "deadline_exceeded",
        )
    )


async def run_agent_with_fallback(
    runner,
    user_id: str,
    session_id: str,
    new_message,
    agent: Agent,
):
    """Runs an ADK Runner across MODEL_FALLBACKS if a model hits quota/rate limits."""
    last_error: Exception | None = None
    original_model = agent.model

    try:
        for idx, model_name in enumerate(MODEL_FALLBACKS):
            agent.model = build_gemini_model(model_name)
            try:
                events = []
                async for event in runner.run_async(
                    user_id=user_id,
                    session_id=session_id,
                    new_message=new_message,
                ):
                    events.append(event)
                return events, model_name
            except Exception as exc:
                last_error = exc
                has_next = idx < len(MODEL_FALLBACKS) - 1
                if has_next and _is_retryable_model_error(exc):
                    print(
                        f"[Fallback] '{model_name}' failed ({exc}); "
                        f"switching to '{MODEL_FALLBACKS[idx + 1]}'"
                    )
                    continue
                raise
    finally:
        agent.model = original_model

    if last_error:
        raise last_error


def _resolve_user_id(tool_context: ToolContext | None, fallback_user_id: str) -> str:
    """Prefers the authenticated ADK session user_id over model-supplied arguments."""
    if tool_context is not None:
        state = getattr(tool_context, "state", None)
        state_uid = state.get("user_id") if state is not None else None
        if isinstance(state_uid, str) and state_uid.strip():
            return state_uid.strip()
        inv_ctx = getattr(tool_context, "_invocation_context", None)
        inv_uid = getattr(inv_ctx, "user_id", None)
        if isinstance(inv_uid, str) and inv_uid.strip():
            return inv_uid.strip()
    return fallback_user_id


def _get_shown_titles(tool_context: ToolContext | None) -> set[str]:
    if not tool_context:
        return set()
    return {
        (t or "").strip().lower()
        for t in tool_context.state.get("shown_titles", [])
        if t
    }


def _record_shown_titles(tool_context: ToolContext | None, books: list[dict]) -> None:
    if not tool_context or not books:
        return
    existing = list(tool_context.state.get("shown_titles", []))
    seen = {t.strip().lower() for t in existing if t}
    for b in books:
        title = (b.get("title") or "").strip()
        if title and title.lower() not in seen:
            existing.append(title)
            seen.add(title.lower())
    tool_context.state["shown_titles"] = existing


def _async_persist_cache(records_to_save: list[dict]):
    """Background helper to persist new books into GlobalBookCache without blocking the user response."""
    if not records_to_save:
        return

    def _worker():
        db = SessionLocal()
        try:
            for item in records_to_save:
                existing = db.query(models.GlobalBookCache).filter_by(id=item["id"]).first()
                if not existing:
                    new_cached = models.GlobalBookCache(
                        id=item["id"],
                        title=item["title"],
                        author=item.get("author", "Unknown"),
                        description=item.get("description", ""),
                        thumbnail=item.get("thumbnail"),
                        preview_link=item.get("preview_link"),
                        embedding=item.get("embedding"),
                    )
                    db.add(new_cached)
            db.commit()
        except Exception as e:
            db.rollback()
            print(f"[Warning] Background cache save failed: {e}")
        finally:
            db.close()

    threading.Thread(target=_worker, daemon=True).start()


class _CandidateBook(BaseModel):
    title: str
    author: str
    description: str = Field(default="", description="Brief 1-2 sentence hook or summary")


class _CandidateBookList(BaseModel):
    books: list[_CandidateBook]


_CandidateBookList.model_rebuild()


def _generate_candidate_books(
    query: str, limit: int = 5, api_key: str | None = None
) -> list[dict]:
    """Generates real published book candidates via Gemini when Google Books is throttled (HTTP 429)."""
    client = get_gemini_client(api_key=api_key)
    prompt = (
        f"Suggest {limit} real published books that match this topic, mood, or query: '{query}'. "
        "Return only real, recognizable published titles and their accurate author names.\n\n"
        'Respond ONLY with valid JSON matching this shape: '
        '{"books": [{"title": "...", "author": "...", "description": "..."}]}'
    )

    for model_name in MODEL_FALLBACKS:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
            data = _CandidateBookList.model_validate_json(response.text)
            return [
                {
                    "title": b.title.strip(),
                    "author": b.author.strip(),
                    "authors": b.author.strip(),
                    "description": b.description.strip(),
                    "thumbnail": None,
                    "preview_link": None,
                    "embedding_text": (
                        f"Title: {b.title.strip()}. Author: {b.author.strip()}. "
                        f"Description: {b.description.strip()}"
                    ),
                    "source": "curated_catalog",
                }
                for b in data.books
                if (b.title or "").strip()
            ]
        except Exception as e:
            print(f"[Warning] Candidate generation failed on '{model_name}': {e}")
            continue

    return []


def _to_https(url: str | None) -> str | None:
    if not url:
        return None
    return url.replace("http://", "https://", 1) if url.startswith("http://") else url


def _get_book_id(title: str, author: str) -> str:
    clean_str = f"{title.lower().strip()}_{author.lower().strip()}"
    return hashlib.md5(clean_str.encode("utf-8")).hexdigest()


def _embed_text(text_to_embed: str, api_key: str | None = None) -> list[float]:
    client = get_gemini_client(api_key=api_key)
    response = client.models.embed_content(
        model="gemini-embedding-001",
        contents=text_to_embed,
        config=types.EmbedContentConfig(output_dimensionality=1536),
    )
    return list(response.embeddings[0].values)


def _batch_embed_texts(texts: list[str], api_key: str | None = None) -> list[list[float]]:
    if not texts:
        return []
    client = get_gemini_client(api_key=api_key)
    response = client.models.embed_content(
        model="gemini-embedding-001",
        contents=texts,
        config=types.EmbedContentConfig(output_dimensionality=1536),
    )
    return [list(emb.values) for emb in response.embeddings]


def _enrich_library_book(db, book: models.BookRecord) -> dict[str, str | None]:
    """Retrieves thumbnail & preview_link quickly without blocking on per-book API calls."""
    thumb = _to_https(getattr(book, "thumbnail", None))
    preview = _to_https(getattr(book, "preview_link", None))

    if not thumb or not preview:
        cached = (
            db.query(models.GlobalBookCache)
            .filter(func.lower(models.GlobalBookCache.title) == (book.title or "").strip().lower())
            .first()
        )
        if cached:
            thumb = thumb or _to_https(cached.thumbnail)
            preview = preview or _to_https(cached.preview_link)

    return {"thumbnail": thumb, "preview_link": preview}


EXCLUDED_SHELVES = {
    "read",
    "currently-reading",
    "currently reading",
    "did-not-finish",
    "did not finish",
    "dnf",
    "disliked",
}

def get_disliked_titles(db, user_id: str) -> set[str]:
    rows = (
        db.query(models.BookRecord.title)
        .filter(
            models.BookRecord.user_id == user_id,
            func.lower(func.coalesce(models.BookRecord.shelf, "")) == "disliked",
        )
        .all()
    )
    return {(t or "").strip().lower() for (t,) in rows if t}


def _sql_excluded_shelves() -> list[str]:
    variants: set[str] = set()
    for s in EXCLUDED_SHELVES:
        base = s.strip().lower().replace("_", "-")
        variants.add(base)
        variants.add(base.replace("-", " "))
        variants.add(f"in {base}")
        variants.add(f"in {base.replace('-', ' ')}")
    return list(variants)


def _normalize_shelf(shelf: str | None) -> str:
    s = (shelf or "").strip().lower()
    if s.startswith("in "):
        s = s[3:].strip()
    return s.replace("_", "-")


def _wants_finished_or_current_shelves(query: str) -> bool:
    q = (query or "").strip().lower()
    return any(
        phrase in q
        for phrase in (
            "currently reading",
            "currently-reading",
            "already read",
            "books i read",
            "5-star reads",
            "5 star reads",
            "finished",
        )
    )


def _should_exclude_shelf(shelf: str | None, query: str) -> bool:
    if _wants_finished_or_current_shelves(query):
        return False
    return _normalize_shelf(shelf) in EXCLUDED_SHELVES


def search_my_library(
    query: str,
    shelf: str = "all",
    limit: int = 5,
    user_id: str = "default_user",
    min_similarity: float = 0.5,
    tool_context: ToolContext = None,
) -> dict:
    """Semantically searches the user's Goodreads library using pgvector, or
    prioritizes high-rated books when the query asks for highest-rated/top/favorite titles.
    """
    if not query or not query.strip():
        return {"query": query, "matches": [], "error": "Query cannot be empty."}

    user_id = _resolve_user_id(tool_context, user_id)
    db = SessionLocal()
    try:
        excluded_titles = _get_shown_titles(tool_context)

        q_lower = query.strip().lower()
        rating_keywords = (
            "top rated",
            "top-rated",
            "highest rated",
            "highest-rated",
            "best rated",
            "best-rated",
            "5-star",
            "5 star",
            "4-star",
            "4 star",
            "rated",
            "favorite",
            "favourites",
            "favorites",
        )
        is_rating_query = any(kw in q_lower for kw in rating_keywords)

        def _format_book(book: models.BookRecord, sim_score: float) -> dict:
            media = _enrich_library_book(db, book)
            return {
                "id": book.id,
                "title": (book.title or "").strip(),
                "author": book.author or "Unknown Author",
                "shelf": book.shelf,
                "rating": book.rating,
                "similarity_score": round(float(sim_score), 3),
                "thumbnail": media["thumbnail"],
                "preview_link": media["preview_link"],
                "source": "library",
            }

        matches = []

        if is_rating_query:
            def _run_rating_query(target_shelf: str, min_rating: int | None):
                q = db.query(models.BookRecord).filter(
                    models.BookRecord.user_id == user_id,
                    models.BookRecord.rating.isnot(None),
                    models.BookRecord.rating > 0,
                )
                if min_rating is not None:
                    q = q.filter(models.BookRecord.rating >= min_rating)
                if target_shelf and target_shelf.strip().lower() != "all":
                    q = q.filter(models.BookRecord.shelf.ilike(target_shelf.strip()))
                return (
                    q.order_by(
                        models.BookRecord.rating.desc(),
                        models.BookRecord.id.desc(),
                    )
                    .limit(max(limit * 4, 20))
                    .all()
                )

            books = _run_rating_query(shelf, 4)
            if not books and shelf and shelf.strip().lower() != "all":
                books = _run_rating_query("all", 4)
            if not books:
                books = _run_rating_query("all", None)

            # Fallback if Goodreads import has NULL/0 ratings on read books
            if not books:
                books = (
                    db.query(models.BookRecord)
                    .filter(
                        models.BookRecord.user_id == user_id,
                        func.lower(func.coalesce(models.BookRecord.shelf, "")) == "read",
                    )
                    .order_by(models.BookRecord.id.desc())
                    .limit(max(limit * 4, 20))
                    .all()
                )

            disallowed_for_rating = {
                "currently-reading",
                "currently reading",
                "did-not-finish",
                "did not finish",
                "dnf",
            }
            for book in books:
                title = (book.title or "").strip()
                if not title or title.lower() in excluded_titles:
                    continue
                if _normalize_shelf(book.shelf) in disallowed_for_rating:
                    continue
                norm_score = 0.5 + (((book.rating or 4) - 1) / 4.0) * 0.5
                matches.append(_format_book(book, norm_score))
                if len(matches) >= limit:
                    break

            _record_shown_titles(tool_context, matches)
            return {"query": query, "shelf": shelf, "matches": matches}

        query_embedding = None
        try:
            query_embedding = _embed_text(query.strip())
        except Exception as emb_err:
            print(f"[Warning] Library query embedding failed; using keyword fallback: {emb_err}")

        if not query_embedding:
            terms = [t for t in query.strip().split() if len(t) >= 3][:5]
            q = db.query(models.BookRecord).filter(models.BookRecord.user_id == user_id)
            if not _wants_finished_or_current_shelves(query):
                q = q.filter(
                    func.lower(func.coalesce(models.BookRecord.shelf, "")).notin_(
                        _sql_excluded_shelves()
                    )
                )
            if shelf and shelf.strip().lower() != "all":
                q = q.filter(models.BookRecord.shelf.ilike(shelf.strip()))
            kw_rows = (
                q.order_by(models.BookRecord.rating.desc().nullslast(), models.BookRecord.id.desc())
                .limit(max(limit * 6, 30))
                .all()
            )

            scored_kw: list[tuple[int, models.BookRecord]] = []
            for book in kw_rows:
                title = (book.title or "").strip()
                if not title or title.lower() in excluded_titles or _should_exclude_shelf(book.shelf, query):
                    continue
                haystack = f"{title} {book.author or ''} {getattr(book, 'description', '') or ''}".lower()
                hits = sum(1 for term in terms if term.lower() in haystack)
                scored_kw.append((hits, book))

            scored_kw.sort(key=lambda pair: (pair[0], pair[1].rating or 0), reverse=True)
            for hits, book in scored_kw[:limit]:
                fallback_score = 0.7 if hits > 0 else 0.5
                matches.append(_format_book(book, fallback_score))

            _record_shown_titles(tool_context, matches)
            return {"query": query, "shelf": shelf, "matches": matches}

        fetch_limit = max(limit * 4, 20)
        similarity_expr = 1 - models.BookRecord.embedding.cosine_distance(query_embedding)

        def _run_vector_query(target_shelf: str):
            q = (
                db.query(models.BookRecord, similarity_expr.label("similarity"))
                .filter(
                    models.BookRecord.user_id == user_id,
                    models.BookRecord.embedding.isnot(None),
                    similarity_expr >= min_similarity,
                )
            )
            if not _wants_finished_or_current_shelves(query):
                q = q.filter(
                    func.lower(func.coalesce(models.BookRecord.shelf, "")).notin_(
                        _sql_excluded_shelves()
                    )
                )
            if target_shelf and target_shelf.strip().lower() != "all":
                q = q.filter(models.BookRecord.shelf.ilike(target_shelf.strip()))
            return (
                q.order_by(models.BookRecord.embedding.cosine_distance(query_embedding))
                .limit(fetch_limit)
                .all()
            )

        rows = _run_vector_query(shelf)
        if not rows and shelf and shelf.strip().lower() != "all":
            rows = _run_vector_query("all")

        for book, sim in rows:
            title = (book.title or "").strip()
            if (
                not title
                or title.lower() in excluded_titles
                or _should_exclude_shelf(book.shelf, query)
            ):
                continue
            matches.append(_format_book(book, float(sim)))
            if len(matches) >= limit:
                break

        _record_shown_titles(tool_context, matches)
        return {"query": query, "shelf": shelf, "matches": matches}
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"query": query, "matches": [], "error": f"Library search failed: {e}"}
    finally:
        db.close()


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    import math
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def find_similar_global_books(
    query: str,
    limit: int = 5,
    user_id: str = "default_user",
    api_key: str | None = None,
    tool_context: ToolContext = None,
    min_similarity: float = 0.5,
) -> dict:
    """Searches Google Books, excludes books already in the user's library
    and titles already shown in this session, scores semantic similarity against
    the query using embeddings, and caches uncached items into global_books_cache.
    """
    if not query or not query.strip():
        return {"query": query, "candidates": [], "error": "Query cannot be empty."}

    user_id = _resolve_user_id(tool_context, user_id)
    db = SessionLocal()
    try:
        effective_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        raw_books = search_google_books(
            query=query.strip(), max_results=max(limit * 5, 25)
        )
        if not raw_books:
            raw_books = _generate_candidate_books(
                query=query.strip(), limit=max(limit * 3, 15), api_key=effective_key
            )

        if not raw_books:
            return {"query": query, "candidates": []}

        existing_library = (
            db.query(models.BookRecord.title, models.BookRecord.author)
            .filter(models.BookRecord.user_id == user_id)
            .all()
        )

        disliked_titles = get_disliked_titles(db, user_id)

        library_pairs = {
            ((t or "").strip().lower(), (a or "").strip().lower())
            for t, a in existing_library
            if t
        }
        library_titles = {(t or "").strip().lower() for t, _ in existing_library if t}
        excluded_titles = _get_shown_titles(tool_context)

        book_map: dict[str, dict] = {}
        for b in raw_books:
            title = (b.get("title") or "").strip()
            author = (b.get("author") or "Unknown").strip()
            if not title:
                continue

            norm_title = title.lower()
            if (
                (norm_title, author.lower()) in library_pairs
                or norm_title in library_titles
                or norm_title in excluded_titles
                or norm_title in disliked_titles
            ):
                continue

            b_id = _get_book_id(title, author)
            if b_id not in book_map:
                book_map[b_id] = b

        if not book_map:
            return {"query": query, "candidates": []}

        quality_pool = [b for b in book_map.values() if (b.get("description") or "").strip()]
        pool = quality_pool if len(quality_pool) >= limit else list(book_map.values())

        query_embedding = None
        try:
            query_embedding = _embed_text(query.strip(), api_key=effective_key)
        except Exception as emb_err:
            print(f"[Warning] Global query embedding failed; using unranked fallback: {emb_err}")

        scored_pool: list[tuple[float, dict]] = []
        selected_with_scores: list[tuple[float, dict]] = []

        if query_embedding:
            candidate_texts = []
            for b in pool:
                t = (b.get("title") or "").strip()
                a = (b.get("author") or "Unknown").strip()
                desc = (b.get("description") or "").strip()
                text = (
                    f"Title: {t}. Author: {a}. Description: {desc[:700]}"
                    if desc
                    else f"Title: {t}. Author: {a}."
                )
                candidate_texts.append(text)

            embeddings: list[list[float]] = []
            try:
                embeddings = _batch_embed_texts(candidate_texts, api_key=effective_key)
            except Exception as batch_err:
                print(f"[Warning] Global batch embedding failed; using unranked fallback: {batch_err}")

            if embeddings:
                for b, emb in zip(pool, embeddings):
                    sim = _cosine_similarity(query_embedding, emb) if emb else 0.0
                    scored_pool.append((sim, b))

                scored_pool.sort(key=lambda pair: pair[0], reverse=True)
                above_threshold = [pair for pair in scored_pool if pair[0] >= min_similarity]

                ranked_pairs = above_threshold if above_threshold else scored_pool[: max(limit * 2, 10)]

                top_slice = ranked_pairs[: max(limit * 2, 10)]
                if len(top_slice) > 1:
                    best_sim = top_slice[0][0]
                    near_ties = [p for p in top_slice if (best_sim - p[0]) <= 0.02]
                    rest = [p for p in top_slice if (best_sim - p[0]) > 0.02]
                    random.shuffle(near_ties)
                    ordered_pairs = near_ties + rest
                else:
                    ordered_pairs = top_slice

                selected_with_scores = ordered_pairs[:limit]

        if not selected_with_scores:
            top_window = pool[: max(limit * 2, 10)]
            random.shuffle(top_window)
            selected_with_scores = [(0.0, b) for b in top_window[:limit]]

        selected = [b for _, b in selected_with_scores]
        selected_ids = [
            _get_book_id(b["title"].strip(), (b.get("author") or "Unknown").strip())
            for b in selected
        ]
        existing_records = {
            rec.id: rec
            for rec in db.query(models.GlobalBookCache)
            .filter(models.GlobalBookCache.id.in_(selected_ids))
            .all()
        }
        uncached_ids = set(selected_ids) - set(existing_records.keys())

        candidates = []
        books_to_persist = []
        for sim_score, b in selected_with_scores:
            title = b["title"].strip()
            author = (b.get("author") or "Unknown").strip()
            b_id = _get_book_id(title, author)
            desc = b.get("description") or ""

            candidates.append({
                "title": title,
                "author": author,
                "description": (desc[:220] + "...") if len(desc) > 220 else desc,
                "similarity_score": round(float(sim_score), 3),
                "thumbnail": _to_https(b.get("thumbnail")),
                "preview_link": _to_https(b.get("preview_link")),
                "source": "global",
            })

            if b_id in uncached_ids:
                books_to_persist.append({
                    "id": b_id,
                    "title": title,
                    "author": author,
                    "description": desc,
                    "thumbnail": _to_https(b.get("thumbnail")),
                    "preview_link": _to_https(b.get("preview_link")),
                    "embedding": None,
                })

        if books_to_persist:
            _async_persist_cache(books_to_persist)

        _record_shown_titles(tool_context, candidates)
        return {"query": query, "candidates": candidates}
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"query": query, "candidates": [], "error": f"Global discovery failed: {e}"}
    finally:
        db.close()


def update_book_status(
    title: str,
    shelf: str | None = None,
    rating: int | None = None,
    feedback_note: str | None = None,
    author: str | None = None,
    user_id: str = "default_user",
    tool_context: ToolContext = None,
) -> dict:
    """Updates a user's book shelf/rating in the database or records taste feedback."""
    if not title or not title.strip():
        return {"updated": False, "error": "Book title or feedback subject is required."}

    if rating is not None and not (1 <= rating <= 5):
        return {"updated": False, "error": "Rating must be between 1 and 5."}

    user_id = _resolve_user_id(tool_context, user_id)
    clean_title = title.strip()
    db = SessionLocal()

    try:
        query = db.query(models.BookRecord).filter(
            models.BookRecord.user_id == user_id,
            models.BookRecord.title.ilike(clean_title),
        )
        if author and author.strip():
            query = query.filter(models.BookRecord.author.ilike(f"%{author.strip()}%"))

        book = query.first()
        if not book:
            book = (
                db.query(models.BookRecord)
                .filter(
                    models.BookRecord.user_id == user_id,
                    models.BookRecord.title.ilike(f"%{clean_title}%"),
                )
                .first()
            )

        if not book and (shelf is not None or rating is not None):
            cached = (
                db.query(models.GlobalBookCache)
                .filter(models.GlobalBookCache.title.ilike(f"%{clean_title}%"))
                .first()
            )
            resolved_author = (
                author.strip()
                if author and author.strip()
                else (cached.author if cached else "Unknown Author")
            )
            resolved_shelf = shelf.strip() if shelf else "read"

            book = models.BookRecord(
                user_id=user_id,
                title=cached.title if cached else clean_title,
                author=resolved_author,
                shelf=resolved_shelf,
                rating=rating,
                embedding=cached.embedding if cached else None,
                source="agent_feedback",
            )
            db.add(book)
            db.commit()
            db.refresh(book)
            media = _enrich_library_book(db, book)

            return {
                "updated": True,
                "action": "created_library_record",
                "reused_cached_embedding": bool(cached and cached.embedding is not None),
                "book": {
                    "id": book.id,
                    "title": book.title,
                    "author": book.author,
                    "shelf": book.shelf,
                    "rating": book.rating,
                    "thumbnail": media["thumbnail"],
                    "preview_link": media["preview_link"],
                },
                "feedback_note": feedback_note,
            }

        if book:
            changes = {}
            if shelf and shelf.strip():
                book.shelf = shelf.strip()
                changes["shelf"] = book.shelf
            if rating is not None:
                book.rating = rating
                changes["rating"] = book.rating

            if changes:
                db.commit()
                db.refresh(book)

            media = _enrich_library_book(db, book)

            return {
                "updated": bool(changes or feedback_note),
                "action": "updated_existing_book",
                "changes": changes,
                "book": {
                    "id": book.id,
                    "title": book.title,
                    "author": book.author,
                    "shelf": book.shelf,
                    "rating": book.rating,
                    "thumbnail": media["thumbnail"],
                    "preview_link": media["preview_link"],
                },
                "feedback_note": feedback_note,
            }

        return {
            "updated": True,
            "action": "recorded_taste_feedback",
            "subject": clean_title,
            "feedback_note": feedback_note,
            "shelf": shelf,
            "rating": rating,
        }
    except Exception as e:
        db.rollback()
        return {"updated": False, "error": f"Failed to update book status: {e}"}
    finally:
        db.close()


librarian_agent = Agent(
    name="librarian_agent",
    model=MODEL,
    instruction=(
        "You are a grounded book recommendation assistant. "
        "NEVER invent books from memory—every book you mention MUST come from tool outputs in the current turn. "
        "1) STRICT CONSTRAINT MATCHING: Respect hard format/genre constraints in the user's prompt "
        "(e.g., if the user asks for 'nonfiction', NEVER include fiction, sci-fi, historical fiction, or thrillers—even if a tool returned them). "
        "Drop mismatched tool results instead of rationalizing them. "
        "2) For general book recommendations, call BOTH search_my_library(query=..., shelf='all', limit=6) "
        "AND find_similar_global_books(query=..., limit=8). "
        "3) Recommend 6 to 8 total books when enough matches are available: "
        "include valid library matches under '**From Your Goodreads Library:**' (0 to 4 books—omit this section completely if 0 library books truly match the user's constraints) "
        "and fill the rest up to 8 total books from '**New Discoveries:**'. "
        "4) If the user specifically asks only about their shelves/TBR, call ONLY search_my_library(limit=8). "
        "5) If the user asks for books outside their library: "
        "   - If they reference their own books, shelves, favorites, or ratings (e.g., 'similar to my 5-star reads' or 'highest-rated books'), "
        "FIRST call search_my_library(query=..., shelf='read', limit=6) to inspect their favorites, THEN call find_similar_global_books(query=..., limit=8) using those titles/authors/themes, and present ONLY the New Discoveries. "
        "   - Otherwise, call ONLY find_similar_global_books(limit=8). "
        "6) When updating a shelf or rating, call ONLY update_book_status. "
        "7) Never recommend books on 'read', 'currently-reading', 'did-not-finish', or 'disliked' shelves unless explicitly asked. "
        "8) Keep descriptions to 1-2 crisp sentences per book and never repeat books already shown in this session. "
        "9) Have a bias towards modern authors / books and popular books"
    ),
    tools=[search_my_library, find_similar_global_books, update_book_status],
)