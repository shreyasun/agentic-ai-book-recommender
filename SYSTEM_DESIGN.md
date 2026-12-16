# System Architecture & Design Decisions
**Agentic AI Book Recommender**

---

## 1. Executive Summary & Goals
The Agentic AI Book Recommender is a full-stack, multi-user AI book discovery and personal library assistant. Unlike generic chatbots that hallucinate book titles or suggest books the user has already read or disliked, the system grounds every recommendation in:
1. The user's **personal Goodreads / reading library** stored in PostgreSQL with **pgvector** (`1536`-dimensional `gemini-embedding-001` vectors).
2. **External catalog discovery** via the Google Books API with a structured **Gemini JSON fallback** and a shared `global_books_cache` vector cache.
3. An autonomous **Google ADK Librarian Agent** with session-level memory (`shown_titles`) and persistent like/dislike feedback loops.

---

## 2. High-Level Architecture

```mermaid
flowchart TD
    User["Next.js Web Client (React 19 + Tailwind v4)"] -->|"REST + SSE + JWT Cookie/Bearer"| API["FastAPI Server"]

    subgraph Auth & Ingestion Routers
        API --> AuthR["/api/v1/auth/* (Register, Login, Me, Logout)"]
        API --> BooksR["/api/v1/books/* (Upload, Status, Like, Dislike)"]
        API --> DiscR["/api/v1/books/search & /discover"]
        API --> AgentR["/api/v1/agent/chat & /chat/stream"]
    end

    AgentR --> Agent["Librarian Agent (Google ADK + Gemini Fallback Chain)"]

    subgraph Agent Tools
        Agent -->|"1. Own Library Search"| LibTool["search_my_library"]
        Agent -->|"2. External Discovery"| GlobTool["find_similar_global_books"]
        Agent -->|"3. Taste / Shelf Updates"| UpdateTool["update_book_status"]
    end

    AuthR --> DB[("PostgreSQL + pgvector")]
    BooksR -->|"Background CSV / Like / Dislike Tasks"| DB
    DiscR -->|"Vector Search + Cache"| DB
    LibTool -->|"Cosine Similarity / Rating / Keyword"| DB
    GlobTool -->|"Authenticated Query"| GBooks["Google Books API"]
    GlobTool -.->|"Failover (if 429/Empty)"| GeminiFallback["Gemini Structured Catalog Fallback"]
    GlobTool -->|"Async Cache (Daemon Thread)"| DB
    UpdateTool -->|"Upsert / Shelf Change"| DB

    Agent -->|"Synthesized Grounded Response"| AgentR
    AgentR -->|"JSON Response or SSE Stream"| User
```

---

## 3. Core Architecture & Design Decisions

### A. Authentication & Multi-User Isolation
* **Password & Token Security (`server/auth.py`, `server/routers/auth.py`):**
  * Passwords are hashed using salted `scrypt` (`scrypt$salt$digest`) and verified with constant-time `hmac.compare_digest`.
  * Sessions use HS256 JWTs (`create_access_token` / `decode_access_token`) delivered both in an `HttpOnly` cookie (`book_recommender_access_token`) and in the JSON response body (`access_token`) for `Authorization: Bearer` clients.
  * `ensure_users_table` lazily ensures the `users` table exists on a live SQLAlchemy engine.
* **Tool-Level User Isolation:**
  * Protected routes depend on `get_current_user`.
  * Agent sessions are scoped as `{user_id}:{session_id}` with `state={"user_id": user_id}`.
  * Librarian tools resolve `user_id` via `_resolve_user_id(tool_context, fallback_user_id)`, preferring the authenticated ADK session state/invocation context so a client cannot spoof another user's ID.

### B. Dual Search & Recommendation Architecture
* **Internal Library Search (`search_my_library`):**
  * **Rating Queries:** Detects queries asking for top/highest-rated/5-star/favorite books, queries rated books (falling back to `"read"` books if ratings are unpopulated), excludes `"currently-reading"` / `"dnf"` shelves, and normalizes scores.
  * **Semantic Vector Search:** Embeds the query with `gemini-embedding-001` and runs a pgvector `cosine_distance` query scoped to `user_id` and optional `shelf`. Excludes finished/disliked shelves (`read`, `currently-reading`, `did-not-finish`, `dnf`, `disliked`) unless the query explicitly asks for them.
  * **Keyword Fallback:** If embedding generation fails (e.g., quota/429), falls back to case-insensitive `ilike` keyword matching scored by term hits and rating.
* **External Catalog Discovery (`find_similar_global_books`):**
  * Queries Google Books (`search_google_books`) and falls back to `_generate_candidate_books` (Gemini structured JSON output) when Google Books returns empty or rate-limits.
  * Filters out books already in the user's library (`BookRecord`), disliked titles (`get_disliked_titles`), and titles already shown in the current ADK session (`shown_titles` in `tool_context.state`).
  * Batch-embeds candidates (`_batch_embed_texts`), ranks by cosine similarity against the query vector (falling back to an unranked pool if embedding fails), and persists uncached records to `global_books_cache` asynchronously in a daemon thread (`_async_persist_cache`).
* **Direct Discovery Endpoints (`server/routers/discovery.py`):**
  * `POST /api/v1/books/search`: Direct pgvector cosine similarity search over the authenticated user's `books` table with optional `shelf_filter`.
  * `POST /api/v1/books/discover`: Searches Google Books, caches uncached items in `global_books_cache`, and ranks results via pgvector.

### C. Persistent Feedback & Goodreads CSV Ingestion (`server/routers/books.py`)
* **Background Goodreads CSV Import (`POST /api/v1/books/upload` & `GET /api/v1/books/upload/status`):**
  * Accepts `.csv` Goodreads exports (`202 Accepted`), tracks per-user progress in memory (`_set_upload_progress`), cleans Goodreads series suffixes (`_clean_goodreads_title`) and ISBNs (`_clean_isbn`), resolves descriptions (`global_books_cache` -> Google Books), batch-embeds books, and upserts `BookRecord` rows in a background task (`process_csv_in_background`).
* **Like & Dislike Feedback Loop:**
  * `POST /api/v1/books/like` (`202 Accepted`): Schedules `process_liked_book_in_background` to add/update the book in `books` (defaulting to `to-read`, `source="thumbs_up"`), enrich metadata, and compute embeddings (committing even if embedding fails).
  * `POST /api/v1/books/dislike` (`202 Accepted`): Schedules `process_disliked_book_in_background` to mark the book with `shelf="disliked"` and `source="thumbs_down"` so it is excluded from future recommendations.
* **Conversational Updates (`update_book_status`):**
  * Allows the agent to update shelves (`read`, `to-read`, `currently-reading`, `dnf`, `disliked`), log ratings (`1`–`5`), or record taste feedback notes.

### D. Model Selection, Fallbacks & Streaming
* **Model Fallback Chain (`server/agents/librarian.py`):**
  * Defaults to `GEMINI_CHAT_MODEL` (`gemini-3.5-flash-lite`) with `GEMINI_FALLBACK_MODELS` (`gemini-3.5-flash,gemini-3.6-flash`).
  * `run_agent_with_fallback` catches retryable errors (`429`, `resource_exhausted`, `503`, `unavailable`, `overloaded`, `deadline`, `timeout`, etc.) and transparently switches to the next model in the chain before restoring the primary model.
* **Server-Sent Events Streaming (`POST /api/v1/agent/chat/stream`):**
  * Emits structured SSE events:
    * `{"type": "tool", "tool": "<tool_name>"}`
    * `{"type": "books", "books": [...]}`
    * `{"type": "content", "delta": "..."}`
    * `{"type": "done", "model_used": "..."}`
    * `{"type": "error", "error": "..."}`

---

## 4. Database Schema Overview (PostgreSQL + pgvector)

### `users`
| Column | Type | Description |
|---|---|---|
| `id` | `VARCHAR PRIMARY KEY` | UUID string |
| `email` | `VARCHAR UNIQUE NOT NULL` | Normalized lowercase email (indexed) |
| `name` | `VARCHAR` | Optional display name |
| `password_hash` | `VARCHAR NOT NULL` | Salted `scrypt` password hash |
| `created_at` | `TIMESTAMPTZ` | Account creation timestamp (UTC) |

### `books` (User's Personal Library)
| Column | Type | Description |
|---|---|---|
| `id` | `INTEGER PRIMARY KEY` | Auto-incrementing ID |
| `user_id` | `VARCHAR` | Owning user ID (indexed) |
| `title` | `VARCHAR` | Book title (indexed) |
| `author` | `VARCHAR` | Author name (indexed) |
| `shelf` | `VARCHAR` | `to-read`, `read`, `currently-reading`, `dnf`, `disliked` |
| `rating` | `INTEGER` | User rating (`1`–`5`, or null) |
| `source` | `VARCHAR` | `csv_import`, `thumbs_up`, `thumbs_down`, etc. |
| `thumbnail` | `VARCHAR` | Book cover image URL (HTTPS) |
| `preview_link` | `VARCHAR` | Google Books preview URL (HTTPS) |
| `description` | `TEXT` | Book description / summary |
| `embedding` | `vector(1536)` | Vector embedding for semantic search |

### `global_books_cache` (Shared Global Catalog Cache)
| Column | Type | Description |
|---|---|---|
| `id` | `VARCHAR PRIMARY KEY` | MD5 hash of `"{title}_{author}"` |
| `title` | `VARCHAR` | Title (indexed) |
| `author` | `VARCHAR` | Author |
| `description` | `TEXT` | Book summary / hook |
| `thumbnail` | `VARCHAR` | Book cover image URL |
| `preview_link` | `VARCHAR` | Preview URL |
| `embedding` | `vector(1536)` | Vector embedding for semantic recommendation |

---

## 5. API Endpoints Summary

| Endpoint | Method | Auth | Format | Purpose |
|---|---|---|---|---|
| `/` | `GET` | No | JSON | API welcome / root health check |
| `/api/v1/books/health` | `GET` | No | JSON | Books router health check |
| `/api/v1/auth/register` | `POST` | No | JSON | Create user account, set auth cookie, return JWT |
| `/api/v1/auth/login` | `POST` | No | JSON | Verify credentials, set auth cookie, return JWT |
| `/api/v1/auth/logout` | `POST` | No | JSON | Clear auth cookie |
| `/api/v1/auth/me` | `GET` | Yes | JSON | Return current authenticated user |
| `/api/v1/books/upload` | `POST` | Yes | Multipart CSV | Background Goodreads CSV ingestion (`202 Accepted`) |
| `/api/v1/books/upload/status` | `GET` | Yes | JSON | Poll CSV ingestion progress and percentage |
| `/api/v1/books/like` | `POST` | Yes | JSON | Save/like book to library in background (`202 Accepted`) |
| `/api/v1/books/dislike` | `POST` | Yes | JSON | Mark book as `disliked` in background (`202 Accepted`) |
| `/api/v1/books/search` | `POST` | Yes | Query Params | Direct semantic search over user's library |
| `/api/v1/books/discover` | `POST` | Yes | Query Params | Google Books + `global_books_cache` vector discovery |
| `/api/v1/agent/chat` | `POST` | Yes | JSON | Synchronous Librarian Agent response |
| `/api/v1/agent/chat/stream` | `POST` | Yes | SSE | Streaming Librarian Agent response (`tool`, `books`, `content`, `done`, `error`) |

---

## 6. Frontend Architecture (`/client`)
* **Stack:** Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS v4, Lucide React.
* **Key Modules & Components:**
  * `client/src/lib/books.tsx`: `authFetch` (attaches `Bearer` token from `localStorage` and `credentials: "include"`), `extractBooksFromResponse` (structured array extraction + markdown fallback parsing), `getGoodreadsUrl`, and `renderFormattedText`.
  * `client/src/components/AuthScreen.tsx`: Sign-in / registration UI.
  * `client/src/components/LibrarianChat.tsx`: Conversational chat interface with SSE streaming, starter prompts, and tool-status indicators.
  * `client/src/components/BookGrid.tsx`: Responsive book card grid with cover rendering (Google Books + Open Library fallbacks), Goodreads/preview links, and persistent Like / Dislike ("Don't recommend") actions.
  * `client/src/components/GoodreadsUploadModal.tsx` & `UploadProgressBadge.tsx`: Goodreads CSV upload flow and live progress polling badge.

---

## 7. Deployment, Infrastructure & Testing
* **Containerization & Local Dev:**
  * `server/Dockerfile` (`python:3.12-slim`, Uvicorn on port `8080`) and `client/Dockerfile` (`node:22-alpine`, Next.js standalone build).
  * `docker-compose.yml` for local multi-container orchestration.
  * `server/cloudbuild.yaml` and `client/cloudbuild.yaml` for Google Cloud Build -> Cloud Run (`us-central1`).
  * CORS origins configured in `server/main.py` for local dev (`localhost:3000`, `127.0.0.1:3000`) and production Cloud Run URLs.
* **Automated Unit Tests (`tests/`):**
  * Built with Python `unittest` and `FastAPI TestClient` (run via `.venv/bin/python3 -m unittest discover -s tests -v`), covering:
    * `tests/test_auth.py`: Password hashing, JWT lifecycle, request token extraction, user isolation, and auth endpoints.
    * `tests/test_books_router.py`: CSV parsing/background ingestion, upload status, description caching, `/like`, and `/dislike` background workflows.
    * `tests/test_discovery_and_agent_router.py`: `/search`, `/discover`, `/chat`, `/chat/stream` SSE events, and event extraction.
    * `tests/test_librarian_agent.py`: `search_my_library`, `find_similar_global_books`, `update_book_status`, `get_disliked_titles`, candidate generation, async cache persistence, and model fallback.
    * `tests/test_services_and_google_books.py`: DB session lifecycle, Gemini client caching, Google Books API normalization, and `hybrid_search`.
    * `tests/test_endpoints.py`: Root/health endpoints and input validation.
