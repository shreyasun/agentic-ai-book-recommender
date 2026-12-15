from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from server.routers import agent, auth, books, discovery

app = FastAPI(title="Book Recommendation System", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "https://ai-book-recs.cloud.run",
        "https://book-recommender-web-182691131875.us-central1.run.app",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(books.router)
app.include_router(discovery.router)
app.include_router(agent.router)

@app.get("/")
def root():
    return {"message": "Welcome to the Book Recommendation API!"}

