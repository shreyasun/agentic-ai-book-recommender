from typing import Any, Dict, List
from google import genai
from google.genai import types
from sqlalchemy import text
from sqlalchemy.orm import Session


def get_query_embedding(query_text: str, api_key: str) -> List[float]:
    client = genai.Client(api_key=api_key)

    response = client.models.embed_content(
        model="gemini-embedding-001",
        contents=query_text,
        config=types.EmbedContentConfig(output_dimensionality=1536),
    )
    return list(response.embeddings[0].values)


def hybrid_search(
    db: Session,
    query_text: str,
    user_id: str,
    api_key: str,
    limit: int = 5,
) -> List[Dict[str, Any]]:
    query_embedding = get_query_embedding(query_text, api_key)

    sql_query = text("""
        SELECT id, title, author, shelf, rating,
               1 - (embedding <=> CAST(:embedding AS vector)) AS vector_similarity
        FROM books
        WHERE user_id = :user_id
          AND embedding IS NOT NULL
        ORDER BY embedding <=> CAST(:embedding AS vector)
        LIMIT :limit;
    """)

    result = db.execute(
        sql_query,
        {
            "embedding": str(query_embedding),
            "user_id": user_id,
            "limit": limit,
        },
    ).fetchall()

    books = []
    for row in result:
        books.append(
            {
                "id": row.id,
                "title": row.title,
                "author": row.author,
                "shelf": row.shelf,
                "rating": row.rating,
                "score": float(row.vector_similarity) if row.vector_similarity is not None else 0.0,
            }
        )
    return books