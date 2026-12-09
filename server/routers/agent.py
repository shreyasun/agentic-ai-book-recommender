import json
import os
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import StreamingResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel

from server import models
from server.agents.librarian import librarian_agent, run_agent_with_fallback
from server.auth import get_current_user

APP_NAME = "book_librarian_app"

session_service = InMemorySessionService()
runner = Runner(
    agent=librarian_agent,
    app_name=APP_NAME,
    session_service=session_service,
)

router = APIRouter(prefix="/api/v1/agent", tags=["agent"])


class AgentChatRequest(BaseModel):
    prompt: str
    user_id: str = "default_user"
    session_id: Optional[str] = None


def _extract_events_data(events) -> tuple[list[str], list[dict], str]:
    tools_used: list[str] = []
    books: list[dict] = []
    seen_keys: set[str] = set()
    final_response_parts: list[str] = []

    for event in events:
        if event.content and event.content.parts:
            for part in event.content.parts:
                func_call = getattr(part, "function_call", None)
                if func_call and func_call.name:
                    if func_call.name not in tools_used:
                        tools_used.append(func_call.name)

                func_resp = getattr(part, "function_response", None)
                if func_resp and isinstance(func_resp.response, dict):
                    resp = func_resp.response
                    raw_list = (
                        (resp.get("matches") or [])
                        + (resp.get("books") or [])
                        + (resp.get("candidates") or [])
                    )
                    for item in raw_list:
                        if isinstance(item, dict) and item.get("title"):
                            key = (
                                f"{item.get('title', '').strip().lower()}::"
                                f"{item.get('author', '').strip().lower()}"
                            )
                            if key not in seen_keys:
                                seen_keys.add(key)
                                books.append(item)

                if event.is_final_response() and getattr(part, "text", None):
                    final_response_parts.append(part.text)

    return tools_used, books, "".join(final_response_parts).strip()


@router.post("/chat")
async def chat_with_librarian(
    request: AgentChatRequest,
    current_user: models.UserRecord = Depends(get_current_user),
    x_gemini_api_key: Optional[str] = Header(None, description="Optional personal Gemini API Key"),
):
    start_time = datetime.now()
    prompt_text = request.prompt.strip()
    if not prompt_text:
        raise HTTPException(status_code=400, detail="Prompt cannot be empty.")

    effective_key = x_gemini_api_key or os.getenv("GEMINI_API_KEY")
    if not effective_key:
        raise HTTPException(
            status_code=400,
            detail="Gemini API Key is missing. Provide X-Gemini-API-Key or set GEMINI_API_KEY.",
        )

    user_id = current_user.id
    raw_session_id = (request.session_id or "default").strip() or "default"
    adk_session_id = f"{user_id}:{raw_session_id}"

    try:
        existing_session = await session_service.get_session(
            app_name=APP_NAME,
            user_id=user_id,
            session_id=adk_session_id,
        )
        if not existing_session:
            await session_service.create_session(
                app_name=APP_NAME,
                user_id=user_id,
                session_id=adk_session_id,
                state={"user_id": user_id},
            )
        elif isinstance(getattr(existing_session, "state", None), dict):
            existing_session.state["user_id"] = user_id

        content = types.Content(
            role="user",
            parts=[types.Part.from_text(text=prompt_text)],
        )

        events, active_model = await run_agent_with_fallback(
            runner=runner,
            user_id=user_id,
            session_id=adk_session_id,
            new_message=content,
            agent=librarian_agent,
        )

        tools_used, books, reply = _extract_events_data(events)

        return {
            "user_id": user_id,
            "session_id": raw_session_id,
            "model_used": active_model,
            "tools_used": tools_used,
            "books": books,
            "reply": reply,
            "duration_seconds": round((datetime.now() - start_time).total_seconds(), 2),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Librarian agent failed: {e}")


@router.post("/chat/stream")
async def chat_with_librarian_stream(
    request: AgentChatRequest,
    current_user: models.UserRecord = Depends(get_current_user),
    x_gemini_api_key: Optional[str] = Header(None, description="Optional personal Gemini API Key"),
):
    """Streams the librarian agent response via Server-Sent Events (SSE) with model fallback."""
    prompt_text = request.prompt.strip()
    if not prompt_text:
        raise HTTPException(status_code=400, detail="Prompt cannot be empty.")

    effective_key = x_gemini_api_key or os.getenv("GEMINI_API_KEY")
    if not effective_key:
        raise HTTPException(
            status_code=400,
            detail="Gemini API Key is missing. Provide X-Gemini-API-Key or set GEMINI_API_KEY.",
        )

    user_id = current_user.id
    raw_session_id = (request.session_id or "default").strip() or "default"
    adk_session_id = f"{user_id}:{raw_session_id}"

    existing_session = await session_service.get_session(
        app_name=APP_NAME,
        user_id=user_id,
        session_id=adk_session_id,
    )
    if not existing_session:
        await session_service.create_session(
            app_name=APP_NAME,
            user_id=user_id,
            session_id=adk_session_id,
            state={"user_id": user_id},
        )
    elif isinstance(getattr(existing_session, "state", None), dict):
        existing_session.state["user_id"] = user_id

    content = types.Content(
        role="user",
        parts=[types.Part.from_text(text=prompt_text)],
    )

    async def event_generator():
        try:
            events, active_model = await run_agent_with_fallback(
                runner=runner,
                user_id=user_id,
                session_id=adk_session_id,
                new_message=content,
                agent=librarian_agent,
            )

            tools_used, books, reply = _extract_events_data(events)

            for tool_name in tools_used:
                yield f"data: {json.dumps({'type': 'tool', 'tool': tool_name})}\n\n"

            if books:
                yield f"data: {json.dumps({'type': 'books', 'books': books})}\n\n"

            if reply:
                yield f"data: {json.dumps({'type': 'content', 'delta': reply})}\n\n"

            yield f"data: {json.dumps({'type': 'done', 'model_used': active_model})}\n\n"
        except Exception as err:
            yield f"data: {json.dumps({'type': 'error', 'error': str(err)})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )