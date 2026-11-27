# System Architecture & Design Decisions
**Agentic AI Book Recommender**

---

## 1. Executive Summary & Goals
The goal of this system is to provide a fast, grounded, and personalized AI book recommendation assistant. Unlike generic chatbots that hallucinate book titles or recommend books the user has already read, this assistant connects directly to the user's personal Goodreads library and an external book catalog using **semantic vector search (pgvector)** and an **autonomous LLM Agent (Google ADK)**.

---

## 2. High-Level Architecture

```mermaid
flowchart TD
    User["Client / Web UI"] -->|"HTTP POST /api/v1/agent/chat (or /chat/stream)"| API["FastAPI Server"]
    API --> Agent["Librarian Agent (Google ADK + Gemini 3.5 Flash)"]

    subgraph Agent Tools
        Agent -->|"1. Own Library Search"| LibTool["search_my_library"]
        Agent -->|"2. External Discovery"| GlobTool["find_similar_global_books"]
        Agent -->|"3. Taste / Shelf Updates"| UpdateTool["update_book_status"]
    end

    LibTool -->|"Cosine Similarity Query"| DB[("Supabase PostgreSQL + pgvector")]
    GlobTool -->|"Authenticated Query"| GBooks["Google Books API"]
    GlobTool -.->|"Failover (if 429/Empty)"| GeminiFallback["Gemini Structured Catalog Fallback"]
    GlobTool -->|"Async Cache (Threaded)"| DB
    UpdateTool -->|"Upsert / Shelf Change"| DB

    Agent -->|"Synthesized Grounded Response"| API
    API -->|"JSON Response or SSE Stream"| User
```

---

## 3. Key Design Decisions

### A. Dual Search Architecture (Personal vs. Global)
* **Problem:** Users have two distinct intents: exploring what they already own (or saved to their Goodreads TBR) vs. discovering brand-new books.
* **Decision:**
  * **Internal Library Search (`search_my_library`):** Queries the user's `books` table using pgvector (`gemini-embedding-001`, 1536 dimensions) filtered by user and shelf (`to-read`, `read`, etc.).
  * **External Catalog Discovery (`find_similar_global_books`):** Queries Google Books (or our structured AI catalog fallback) to search outside the user's library, ranking candidates against the user's query vector.
* **Why:** This prevents the model from hallucinating books as "owned" and allows the model to say: *"Here is a book you already saved on your to-read list, plus two new suggestions."*

---

### B. Hybrid Ingestion & Query Latency Optimization
* **Problem:** Initial implementation called Google Books, embedded every uncached book synchronously in a loop, and committed them to Supabase before replying, causing 60–90s latency. Later, shelf search queries hit 91s due to 40 sequential round-trips for 20 books, and rating updates took 202s due to full-table scans and unnecessary tool cascading.
* **Decisions:**
  1. **Single-Query Batching for Personal Library:** `search_my_library` was refactored from an N+1 query loop (which made 40+ roundtrips to Supabase for 20 books) into a single SQL statement that selects `id, title, author, shelf, rating, thumbnail, preview_link` in one trip.
  2. **Fast Indexed Queries on Status Updates:** In `update_book_status`, unindexed `func.lower(...)` full-table scans were replaced with PostgreSQL `ilike` operations against the indexed `title` column.
  3. **Prevention of Tool Cascading:** Agent system instructions were refined so that state-mutation events (e.g., logging a rating or finishing a book) invoke strictly `update_book_status`, preventing cascading into external search and global recommendations unless explicitly asked.
  4. **Non-Blocking Background Caching:** When new books are fetched from Google Books, candidate metadata is returned immediately to the agent while database inserts into `global_books_cache` happen in a detached daemon thread (`_async_persist_cache`).
  5. **Batch Embeddings:** Missing book descriptions are embedded in a single array call to `embed_content(contents=[...])` rather than iterating one API request per book.
  6. **Concise Recommendation Output Capping:** Instructed the agent to default to the top 3–5 most relevant picks with 1–2 sentence hooks, cutting LLM output token generation time significantly.
* **Result:** Latency dropped from **91s down to 5.69s** for shelf queries, and status updates now execute without multi-tool loops.

---

### C. Resiliency & Rate-Limit Fallbacks
* **Problem:** Public APIs like Google Books frequently rate limit unauthenticated IP addresses (HTTP 429), leaving the agent with zero candidates and causing retry loops.
* **Decisions:**
  1. **Authenticated Google Books Access:** Utilizes a restricted `GOOGLE_BOOKS_API_KEY` from Google Cloud Console.
  2. **Structured AI Fallback (`_generate_candidate_books`):** If Google Books ever returns 429 or empty, the server automatically asks `gemini-3.5-flash` with a strict Pydantic JSON schema (`response_schema=BookList`) to generate real, recognizable published titles matching the query.

---

### D. Streaming for Perceived Performance (SSE)
* **Problem:** Even a 15-second response feels long if the user is staring at a blank screen or a frozen button.
* **Decision:** Added `/api/v1/agent/chat/stream` using **Server-Sent Events (SSE)**.
  * **Event Types:**
    * `{"type": "tool", "tool": "search_my_library"}`: Signals the UI to show an active badge ("Checking your shelf...").
    * `{"type": "content", "delta": "word "}`: Streams words in real-time as the LLM generates them.
    * `{"type": "done"}`: Signals turn completion.
* **Result:** Time-to-First-Token drops to **under 2–3 seconds**, making the application feel instantaneous to end users.

---

### E. Model Selection: `gemini-3.5-flash`
* **Decision:** Default to `gemini-3.5-flash` over preview models like `gemini-3.8-flash`.
* **Rationale:** During benchmarking, `gemini-3.8-flash` frequently experienced high demand (503 Service Unavailable). `gemini-3.5-flash` offers steady throughput, low latency, and full support for tool calling and structured schema generation.

---

## 4. Database Schema Overview (Supabase / PostgreSQL)

### `books` (User's Personal Library)
| Column | Type | Description |
|---|---|---|
| `id` | `INTEGER PRIMARY KEY` | Auto-incrementing ID |
| `user_id` | `VARCHAR` | User identifier (e.g. `default_user`) |
| `title` | `VARCHAR` | Book title |
| `author` | `VARCHAR` | Author name |
| `shelf` | `VARCHAR` | Goodreads shelf (`to-read`, `read`, `currently-reading`) |
| `rating` | `INTEGER` | User rating (1–5, or null) |
| `thumbnail` | `VARCHAR` | Book cover image URL (HTTPS) |
| `preview_link` | `VARCHAR` | Google Books preview URL (HTTPS) |
| `embedding` | `vector(1536)` | Vector embedding of `"Title: ... Author: ..."` |

### `global_books_cache` (Shared Global Catalog Cache)
| Column | Type | Description |
|---|---|---|
| `id` | `VARCHAR PRIMARY KEY` | MD5 hash of `"{title}_{author}"` |
| `title` | `VARCHAR` | Title |
| `author` | `VARCHAR` | Author |
| `description` | `TEXT` | Book summary / hook |
| `thumbnail` | `VARCHAR` | Book cover image URL |
| `preview_link` | `VARCHAR` | Preview URL |
| `embedding` | `vector(1536)` | Vector embedding for semantic recommendation |

---

## 5. Summary of Endpoints & Use Cases

| Endpoint | Method | Format | Recommended Use Case |
|---|---|---|---|
| `GET /` | `GET` | JSON | Health check & API welcome message. |
| `GET /api/v1/books/health` | `GET` | JSON | Subsystem health check. |
| `POST /api/v1/books/upload` | `POST` | Multipart / CSV | Non-blocking Goodreads CSV export ingestion. |
| `POST /api/v1/agent/chat` | `POST` | JSON | **Automations, CLI, Webhooks, Scripts:** Standard synchronous REST response where the client wants a clean JSON payload all at once. |
| `POST /api/v1/agent/chat/stream` | `POST` | Server-Sent Events (SSE) | **Web & Mobile Frontends:** Real-time token streaming with tool status events (`search_my_library`, `find_similar_global_books`) providing immediate UI feedback (TTFT < 2s). |

