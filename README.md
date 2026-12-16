# Agentic AI Book Recommender

An AI-powered book recommendation web app that combines a conversational Google ADK librarian agent with semantic vector search (`pgvector`), persistent taste tracking, and external book metadata.

Notes: 
- There definitely could be errors or issues in how this is working, please feel free to file issues if you see them.
- This is truly an MVP and I have a LOT of features I'd love to add. Maybe I will someday! I'm always open to suggestions :)

## Demo

# [![Watch the demo on YouTube](https://www.youtube.com/watch?v=Ik_Ss-Nl0Ts)](https://www.youtube.com/watch?v=Ik_Ss-Nl0Ts)

---

## Key Features

- **Agentic Librarian Recommendations:** Conversational Google ADK agent (`server/agents/librarian.py`) powered by Gemini (`gemini-3.5-flash-lite` with automatic fallback to `gemini-3.5-flash` / `gemini-3.6-flash`) and real-time SSE streaming (`/api/v1/agent/chat/stream`).
- **Dual Personal & Global Search:** Searches your own Goodreads library (`search_my_library`) via pgvector cosine similarity, rating queries, and keyword fallback, or discovers new titles (`find_similar_global_books`) via Google Books and a structured Gemini catalog fallback.
- **Persistent Feedback Loop:** Like (`/api/v1/books/like`) or dismiss (`/api/v1/books/dislike`) recommendations so future suggestions adapt and exclude disliked books across sessions.
- **Goodreads CSV Import & Library Management:** Non-blocking background CSV ingestion (`/api/v1/books/upload`) with live progress polling (`/api/v1/books/upload/status`), plus multi-user `scrypt` + JWT authentication (`/api/v1/auth/*`).
- **Rich Book Metadata & Cover Fallbacks:** Enriches book cards with Google Books previews, Goodreads links, and resilient cover rendering (including Open Library fallbacks).

---

## Tech Stack

### Frontend (`/client`)
- **Framework:** Next.js 16 (App Router) & React 19
- **Styling & Icons:** Tailwind CSS v4, Lucide React
- **Language:** TypeScript

### Backend (`/server`)
- **API Framework:** FastAPI (Python 3.12) + Uvicorn
- **AI & Agent Framework:** Google ADK (`google-adk`), Google GenAI (`google-genai`, `gemini-embedding-001`), Google Books API
- **Database & Auth:** PostgreSQL + `pgvector`, SQLAlchemy, Pydantic, salted `scrypt` + HS256 JWT (`HttpOnly` cookie & `Bearer` token)

### Infrastructure & Deployment
- **Hosting:** Google Cloud Run (`book-recommender-api` & `book-recommender-web` in `us-central1`)
- **Containerization:** Multi-stage Docker builds (`python:3.12-slim` and `node:22-alpine`) and `docker-compose.yml`

---

## Project Structure

```text
agentic-ai-book-recommender/
├── client/                     # Next.js frontend application
│   ├── src/
│   │   ├── app/                # App Router pages & layout
│   │   ├── components/         # AuthScreen, BookGrid, LibrarianChat, GoodreadsUploadModal, UploadProgressBadge
│   │   ├── lib/                # API client (authFetch), response parsing, text formatting
│   │   └── types/              # Shared TypeScript book types
│   ├── Dockerfile              # Production container build for Cloud Run
│   ├── cloudbuild.yaml         # Cloud Build config for web service
│   └── package.json
├── server/                     # FastAPI backend & AI agent
│   ├── agents/                 # Librarian ADK agent & tools (librarian.py)
│   ├── routers/                # API routers (agent, auth, books, discovery)
│   ├── auth.py                 # Password hashing, JWT helpers, user isolation
│   ├── google_books.py         # Google Books API client
│   ├── models.py               # SQLAlchemy models (users, books, global_books_cache)
│   ├── services.py             # DB session & cached Gemini client
│   ├── main.py                 # FastAPI entrypoint & CORS config
│   ├── Dockerfile              # Python container build for Cloud Run
│   ├── cloudbuild.yaml         # Cloud Build config for API service
│   └── requirements.txt
├── tests/                      # Python unittest suite (77 unit tests)
├── docker-compose.yml          # Local PostgreSQL (pgvector) + API + Web stack
├── SYSTEM_DESIGN.md            # Detailed architecture, schema, and design decisions
└── README.md
```

---

## Running Locally

### Option 1: Docker Compose
```bash
docker compose up --build
```
- Web UI: `http://localhost:3000`
- FastAPI API: `http://localhost:8000`
- PostgreSQL (`pgvector/pgvector:pg16`): `localhost:5432`

### Option 2: Run Services Individually
1. **Backend:**
   ```bash
   uvicorn server.main:app --reload --port 8000
   ```
   Requires `DATABASE_URL`, `GEMINI_API_KEY`, and `AUTH_SECRET_KEY` (plus optional `GOOGLE_BOOKS_API_KEY`).
2. **Frontend:**
   ```bash
   cd client && npm install && npm run dev
   ```

---

## Running Unit Tests

```bash
.venv/bin/python3 -m unittest discover -s tests -v
```

For full architectural details, database schemas, and endpoint specifications, see [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md).
