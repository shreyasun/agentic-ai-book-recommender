import os

import requests


def search_google_books(query: str, max_results: int = 5) -> list:
    """Searches the global Google Books catalog for books outside the user's library."""
    url = "https://www.googleapis.com/books/v1/volumes"
    params = {
        "q": query,
        "maxResults": max(1, min(max_results, 40)),
        "printType": "books",
        "langRestrict": "en",
    }

    api_key = os.getenv("GOOGLE_BOOKS_API_KEY")
    if api_key:
        params["key"] = api_key

    try:
        response = requests.get(url, params=params, timeout=6.0)
        if response.status_code != 200:
            return []
        data = response.json()
    except Exception as e:
        print(f"[Warning] Google Books API call failed: {e}")
        return []

    items = data.get("items", []) or []
    results = []
    for item in items:
        volume_info = item.get("volumeInfo", {}) or {}
        title = (volume_info.get("title") or "").strip()
        if not title:
            continue

        raw_authors = volume_info.get("authors") or ["Unknown Author"]
        author_str = ", ".join(raw_authors) if isinstance(raw_authors, list) else str(raw_authors)
        description = volume_info.get("description", "") or ""
        categories = volume_info.get("categories", []) or []

        image_links = volume_info.get("imageLinks", {}) or {}
        thumb = image_links.get("thumbnail") or image_links.get("smallThumbnail")
        if thumb and thumb.startswith("http://"):
            thumb = thumb.replace("http://", "https://", 1)

        preview_link = volume_info.get("previewLink")
        if preview_link and preview_link.startswith("http://"):
            preview_link = preview_link.replace("http://", "https://", 1)

        embedding_text = f"Title: {title}. Author: {author_str}. Description: {description}"

        results.append({
            "title": title,
            "author": author_str,
            "authors": author_str,
            "description": description,
            "categories": categories,
            "thumbnail": thumb,
            "preview_link": preview_link,
            "embedding_text": embedding_text,
            "source": "google_books",
        })

    return results