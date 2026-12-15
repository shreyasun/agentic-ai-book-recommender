# Agentic AI Book Recommender

An AI-powered book recommendation web app that combines a conversational librarian agent with personalized taste tracking and external book metadata.

## Demo

> **[Watch Demo Video](https://your-demo-video-link-here)**
>
> *Or embed directly on GitHub by dragging and dropping an `.mp4` / `.mov` file here, or using:*
> ```html
> <video src="[https://your-demo-video-url.mp4](https://your-demo-video-url.mp4)" controls width="100%"></video>
> ```

---

## Key Features

- **Agentic Librarian Recommendations:** Conversational AI agent (`agents/librarian.py`) that suggests tailored books based on user preferences, reading history, and natural-language prompts.
- **Persistent Feedback Loop:** Like or dismiss ("Don't recommend") titles so future recommendations adapt and exclude disliked books across sessions.
- **Goodreads CSV Import & Library Management:** Import reading history (e.g., Goodreads exports) and manage personal book lists and authentication.
- **Rich Book Metadata & Cover Fallbacks:** Enriches book cards with Google Books links and descriptions alongside resilient cover rendering (including Open Library fallbacks).
- **Discovery Feed:** Browse curated recommendations in a responsive grid interface.

---

## Tech Stack

### Frontend (`/client`)
- **Framework:** Next.js 16 (App Router, Turbopack) & React 19
- **Styling & Icons:** Tailwind CSS v4, Lucide React
- **Language:** TypeScript

### Backend (`/server`)
- **API Framework:** FastAPI (Python 3.12) + Uvicorn
- **AI & Data Integrations:** Custom Librarian Agent, Google Books API
- **Database & Auth:** PostgreSQL (`libpq` / SQLAlchemy / Pydantic), JWT / Auth routers

### Infrastructure & Deployment
- **Hosting:** Google Cloud Run (`book-recommender-api` & `book-recommender-web` in `us-central1`)
- **Containerization:** Multi-stage Docker builds (`python:3.12-slim` and `node:22-alpine`)

---

## Project Structure

```text
agentic-ai-book-recommender/
├── client/                 # Next.js frontend application
│   ├── src/                # App routes, components (BookGrid, BookCover), API client
│   ├── Dockerfile          # Production container build for Cloud Run
│   └── package.json
├── server/                 # FastAPI backend & AI agent
│   ├── agents/             # Librarian recommendation agent logic
│   ├── routers/            # API endpoints (agent, auth, books, discovery)
│   ├── google_books.py     # Google Books metadata client
│   ├── main.py             # FastAPI entrypoint
│   ├── Dockerfile          # Python container build for Cloud Run
│   └── requirements.txt
└── README.md