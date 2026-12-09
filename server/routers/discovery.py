import hashlib
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import text
from google.genai import types

from server.services import get_db, get_gemini_client
from server.google_books import search_google_books
from server.auth import get_current_user
from server import models

router = APIRouter(prefix="/api/v1/books", tags=["books"])

@router.post("/search")
def search_library(
    query: str = Query(..., description="Search your personal library"),
    shelf_filter: str = Query("to-read", description="Filter by shelf: to-read, read, currently-reading, or all"),
    limit: int = Query(5),
    db: Session = Depends(get_db),
    current_user: models.UserRecord = Depends(get_current_user),
):
    """Searches the user's personal PostgreSQL/pgvector library using semantic similarity."""
    client = get_gemini_client()
    user_id = current_user.id
    
    try:
        # 1. Embed query
        response = client.models.embed_content(
            model="gemini-embedding-001",
            contents=query,
            config=types.EmbedContentConfig(output_dimensionality=1536)
        )
        query_vector = list(response.embeddings[0].values)
        vector_str = str(query_vector)

        # 2. Build conditional shelf clause safely
        shelf_clause = ""
        params = {
            "user_id": user_id,
            "query_vector": vector_str,
            "limit": limit
        }
        
        if shelf_filter != "all":
            shelf_clause = "AND shelf = :shelf_filter"
            params["shelf_filter"] = shelf_filter

        # 3. Use text() with explicit parameter binding to bypass SQLAlchemy core type coercion issues
        sql = text("""
            SELECT id, title, author, shelf, rating, 
                   1 - (embedding <=> CAST(:query_vector AS vector)) AS similarity_score
            FROM books
            WHERE user_id = :user_id 
              AND embedding IS NOT NULL 
              {shelf_clause}
            ORDER BY embedding <=> CAST(:query_vector AS vector)
            LIMIT :limit;
        """.format(shelf_clause=shelf_clause))

        results = db.execute(sql, params).fetchall()
        
        return {
            "query": query,
            "shelf_filter": shelf_filter,
            "results": [
                {
                    "title": r.title, 
                    "author": r.author, 
                    "shelf": r.shelf, 
                    "rating": r.rating, 
                    "similarity_score": round(float(r.similarity_score), 4)
                } for r in results
            ]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _get_book_id(title: str, author: str) -> str:
    """Generates a consistent unique ID for global book caching."""
    clean_str = f"{title.lower().strip()}_{author.lower().strip()}"
    return hashlib.md5(clean_str.encode("utf-8")).hexdigest()


@router.post("/discover")
def discover_global_books(
    query: str = Query(..., description="Describe the vibe or topic for global book recommendations"),
    limit: int = Query(3, description="Number of books to return"),
    db: Session = Depends(get_db),
    current_user: models.UserRecord = Depends(get_current_user),
):
    """
    Fetches global candidates from Google Books API, embeds/caches them on-demand, 
    and ranks them using pgvector semantic similarity.
    """
    client = get_gemini_client()
    
    try:
        # 1. Fetch raw candidates from Google Books API
        google_books = search_google_books(query=query, max_results=limit * 2)
        if not google_books:
            return {"query": query, "results": []}

        embedded_books = []
        
        # 2. Check cache & embed missing books on-demand using Gemini
        for b in google_books:
            book_id = _get_book_id(b["title"], b["author"])
            cached_book = db.query(models.GlobalBookCache).filter_by(id=book_id).first()

            if not cached_book:
                response = client.models.embed_content(
                    model="gemini-embedding-001",
                    contents=b["embedding_text"],
                    config=types.EmbedContentConfig(output_dimensionality=1536)
                )
                vector_list = list(response.embeddings[0].values)
                
                cached_book = models.GlobalBookCache(
                    id=book_id,
                    title=b["title"],
                    author=b["author"],
                    description=b["description"],
                    thumbnail=b["thumbnail"],
                    preview_link=b["preview_link"],
                    embedding=vector_list
                )
                db.add(cached_book)
                db.commit()
                db.refresh(cached_book)

            embedded_books.append(cached_book.id)

        # 3. Embed the user query to rank candidates using pgvector cosine distance
        query_response = client.models.embed_content(
            model="gemini-embedding-001",
            contents=query,
            config=types.EmbedContentConfig(output_dimensionality=1536)
        )
        query_vector = str(list(query_response.embeddings[0].values))

        sql = text("""
            SELECT title, author, description, thumbnail, preview_link,
                   1 - (embedding <=> CAST(:query_vector AS vector)) AS similarity_score
            FROM global_books_cache
            WHERE id = ANY(:book_ids) AND embedding IS NOT NULL
            ORDER BY embedding <=> CAST(:query_vector AS vector)
            LIMIT :limit;
        """)

        results = db.execute(
            sql, 
            {"query_vector": query_vector, "book_ids": embedded_books, "limit": limit}
        ).fetchall()

        return {
            "query": query,
            "source": "google_books_vector_ranked",
            "results": [
                {
                    "title": r.title,
                    "author": r.author,
                    "description": (
                        (r.description[:200] + "...")
                        if r.description and len(r.description) > 200
                        else (r.description or "")
                    ),
                    "thumbnail": r.thumbnail,
                    "preview_link": r.preview_link,
                    "similarity_score": round(float(r.similarity_score), 4)
                }
                for r in results
            ]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))