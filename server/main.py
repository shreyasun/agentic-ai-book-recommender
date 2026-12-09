from fastapi import FastAPI
from server.routers import auth, books, discovery, agent
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="Book Recommendation System", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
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

