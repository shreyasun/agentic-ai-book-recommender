import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from server import models
from server.auth import get_current_user
from server.main import app
from server.routers import agent as agent_router
from server.services import get_db


def _make_event(
    *,
    func_call_name=None,
    func_resp=None,
    text=None,
    is_final=False,
):
    part = SimpleNamespace()
    if func_call_name:
        part.function_call = SimpleNamespace(name=func_call_name)
    if func_resp is not None:
        part.function_response = SimpleNamespace(response=func_resp)
    if text is not None:
        part.text = text

    return SimpleNamespace(
        content=SimpleNamespace(parts=[part]),
        is_final_response=lambda: is_final,
    )


class TestDiscoveryRouter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        app.dependency_overrides[get_current_user] = lambda: models.UserRecord(
            id="reader1",
            email="reader1@example.com",
            name="Reader 1",
            password_hash="scrypt$00$00",
        )

    def tearDown(self):
        app.dependency_overrides.clear()

    @patch("server.routers.discovery.get_gemini_client")
    def test_search_library_with_shelf_filter_and_all(self, mock_get_client):
        mock_client = MagicMock()
        mock_client.models.embed_content.return_value = SimpleNamespace(
            embeddings=[SimpleNamespace(values=[0.1, 0.2])]
        )
        mock_get_client.return_value = mock_client

        mock_db = MagicMock()
        mock_db.execute.return_value.fetchall.return_value = [
            SimpleNamespace(
                title="Dune",
                author="Frank Herbert",
                shelf="to-read",
                rating=5,
                similarity_score=0.91234,
            )
        ]
        app.dependency_overrides[get_db] = lambda: mock_db

        res = self.client.post(
            "/api/v1/books/search",
            params={"query": "desert sci-fi", "shelf_filter": "to-read", "limit": 5},
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["shelf_filter"], "to-read")
        self.assertEqual(len(body["results"]), 1)
        self.assertEqual(body["results"][0]["similarity_score"], 0.9123)

        sql_obj, params = mock_db.execute.call_args[0]
        self.assertIn("AND shelf = :shelf_filter", str(sql_obj))
        self.assertEqual(params["shelf_filter"], "to-read")

        # Now verify shelf_filter="all" omits the shelf clause
        res_all = self.client.post(
            "/api/v1/books/search",
            params={"query": "desert sci-fi", "shelf_filter": "all", "limit": 2},
        )
        self.assertEqual(res_all.status_code, 200)
        sql_obj_all, params_all = mock_db.execute.call_args[0]
        self.assertNotIn("AND shelf = :shelf_filter", str(sql_obj_all))
        self.assertNotIn("shelf_filter", params_all)

    @patch("server.routers.discovery.get_gemini_client")
    def test_search_library_returns_500_on_db_error(self, mock_get_client):
        mock_client = MagicMock()
        mock_client.models.embed_content.return_value = SimpleNamespace(
            embeddings=[SimpleNamespace(values=[0.1])]
        )
        mock_get_client.return_value = mock_client

        mock_db = MagicMock()
        mock_db.execute.side_effect = RuntimeError("pgvector error")
        app.dependency_overrides[get_db] = lambda: mock_db

        res = self.client.post("/api/v1/books/search", params={"query": "sci-fi"})
        self.assertEqual(res.status_code, 500)
        self.assertIn("pgvector error", res.json()["detail"])

    @patch("server.routers.discovery.search_google_books", return_value=[])
    @patch("server.routers.discovery.get_gemini_client")
    def test_discover_global_books_empty_catalog_returns_empty(self, mock_get_client, _mock_gb):
        mock_db = MagicMock()
        app.dependency_overrides[get_db] = lambda: mock_db

        res = self.client.post("/api/v1/books/discover", params={"query": "cozy mystery"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"query": "cozy mystery", "results": []})

    @patch("server.routers.discovery.search_google_books")
    @patch("server.routers.discovery.get_gemini_client")
    def test_discover_global_books_caches_uncached_and_ranks_results(
        self, mock_get_client, mock_gb
    ):
        mock_client = MagicMock()
        mock_client.models.embed_content.return_value = SimpleNamespace(
            embeddings=[SimpleNamespace(values=[0.25, 0.75])]
        )
        mock_get_client.return_value = mock_client

        mock_gb.return_value = [
            {
                "title": "New Book",
                "author": "Author A",
                "description": "Short desc",
                "thumbnail": "https://thumb1",
                "preview_link": "https://prev1",
                "embedding_text": "Title: New Book",
            },
            {
                "title": "Cached Book",
                "author": "Author B",
                "description": "Longer",
                "thumbnail": "https://thumb2",
                "preview_link": "https://prev2",
                "embedding_text": "Title: Cached Book",
            },
        ]

        cached_record = SimpleNamespace(id="cached-id")
        mock_db = MagicMock()
        mock_db.query.return_value.filter_by.return_value.first.side_effect = [
            None,
            cached_record,
        ]
        long_desc = "x" * 250
        short_desc = "Concise summary."
        mock_db.execute.return_value.fetchall.return_value = [
            SimpleNamespace(
                title="New Book",
                author="Author A",
                description=long_desc,
                thumbnail="https://thumb1",
                preview_link="https://prev1",
                similarity_score=0.88888,
            ),
            SimpleNamespace(
                title="Cached Book",
                author="Author B",
                description=short_desc,
                thumbnail="https://thumb2",
                preview_link="https://prev2",
                similarity_score=0.77771,
            ),
        ]
        app.dependency_overrides[get_db] = lambda: mock_db

        res = self.client.post(
            "/api/v1/books/discover",
            params={"query": "mystery", "limit": 2},
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["source"], "google_books_vector_ranked")
        self.assertEqual(len(body["results"]), 2)
        self.assertTrue(body["results"][0]["description"].endswith("..."))
        self.assertEqual(len(body["results"][0]["description"]), 203)
        self.assertEqual(body["results"][0]["similarity_score"], 0.8889)
        self.assertEqual(body["results"][1]["description"], short_desc)

        # Uncached book triggers db.add + db.commit, cached book does not
        mock_db.add.assert_called_once()
        mock_db.commit.assert_called_once()
        # 1 embedding for uncached book + 1 embedding for query
        self.assertEqual(mock_client.models.embed_content.call_count, 2)


class TestAgentRouter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        app.dependency_overrides[get_current_user] = lambda: models.UserRecord(
            id="reader1",
            email="reader1@example.com",
            name="Reader 1",
            password_hash="scrypt$00$00",
        )

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_extract_events_data_deduplicates_tools_and_books(self):
        events = [
            _make_event(func_call_name="search_my_library"),
            _make_event(func_call_name="search_my_library"),
            _make_event(
                func_resp={
                    "matches": [{"title": "Dune", "author": "Frank Herbert"}],
                    "candidates": [
                        {"title": " dune ", "author": "frank herbert"},
                        {"title": "Piranesi", "author": "Susanna Clarke"},
                    ],
                }
            ),
            _make_event(text="draft thought", is_final=False),
            _make_event(func_call_name="find_similar_global_books"),
            _make_event(text="Final answer.", is_final=True),
        ]

        tools_used, books, reply = agent_router._extract_events_data(events)
        self.assertEqual(tools_used, ["search_my_library", "find_similar_global_books"])
        self.assertEqual(len(books), 2)
        self.assertEqual([b["title"] for b in books], ["Dune", "Piranesi"])
        self.assertEqual(reply, "Final answer.")

    def test_chat_and_stream_require_api_key(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            res = self.client.post("/api/v1/agent/chat", json={"prompt": "Recommend sci-fi"})
            self.assertEqual(res.status_code, 400)
            self.assertIn("Gemini API Key is missing", res.json()["detail"])

            res_stream = self.client.post(
                "/api/v1/agent/chat/stream", json={"prompt": "Recommend sci-fi"}
            )
            self.assertEqual(res_stream.status_code, 400)
            self.assertIn("Gemini API Key is missing", res_stream.json()["detail"])

    @patch("server.routers.agent.run_agent_with_fallback", new_callable=AsyncMock)
    @patch("server.routers.agent.session_service")
    def test_chat_creates_session_and_returns_structured_payload(
        self, mock_session_service, mock_run_agent
    ):
        mock_session_service.get_session = AsyncMock(return_value=None)
        mock_session_service.create_session = AsyncMock(return_value=SimpleNamespace(id="reader1:s1"))
        mock_run_agent.return_value = (
            [
                _make_event(func_call_name="search_my_library"),
                _make_event(
                    func_resp={"matches": [{"title": "Dune", "author": "Frank Herbert"}]}
                ),
                _make_event(text="Try **Dune** by Frank Herbert.", is_final=True),
            ],
            "gemini-3.5-flash-lite",
        )

        res = self.client.post(
            "/api/v1/agent/chat",
            headers={"X-Gemini-API-Key": "test-key"},
            json={"prompt": "Recommend sci-fi", "user_id": "spoofed_user", "session_id": "s1"},
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["user_id"], "reader1")
        self.assertEqual(body["session_id"], "s1")
        self.assertEqual(body["model_used"], "gemini-3.5-flash-lite")
        self.assertEqual(body["tools_used"], ["search_my_library"])
        self.assertEqual(len(body["books"]), 1)
        self.assertEqual(body["reply"], "Try **Dune** by Frank Herbert.")
        self.assertIn("duration_seconds", body)
        mock_session_service.create_session.assert_awaited_once_with(
            app_name=agent_router.APP_NAME,
            user_id="reader1",
            session_id="reader1:s1",
            state={"user_id": "reader1"},
        )

    @patch("server.routers.agent.run_agent_with_fallback", new_callable=AsyncMock)
    @patch("server.routers.agent.session_service")
    def test_chat_stream_emits_sse_events_and_handles_errors(
        self, mock_session_service, mock_run_agent
    ):
        mock_session_service.get_session = AsyncMock(return_value=SimpleNamespace(id="s2"))
        mock_session_service.create_session = AsyncMock()
        mock_run_agent.return_value = (
            [
                _make_event(func_call_name="find_similar_global_books"),
                _make_event(
                    func_resp={"candidates": [{"title": "Dark Matter", "author": "Blake Crouch"}]}
                ),
                _make_event(text="Read Dark Matter.", is_final=True),
            ],
            "gemini-3.5-flash",
        )

        res = self.client.post(
            "/api/v1/agent/chat/stream",
            headers={"X-Gemini-API-Key": "test-key"},
            json={"prompt": "Fast thriller", "user_id": "reader1", "session_id": "s2"},
        )
        self.assertEqual(res.status_code, 200)
        mock_session_service.create_session.assert_not_awaited()

        events = [
            json.loads(line.removeprefix("data: "))
            for line in res.text.splitlines()
            if line.startswith("data: ")
        ]
        self.assertEqual(
            [e["type"] for e in events],
            ["tool", "books", "content", "done"],
        )
        self.assertEqual(events[0]["tool"], "find_similar_global_books")
        self.assertEqual(events[1]["books"][0]["title"], "Dark Matter")
        self.assertEqual(events[2]["delta"], "Read Dark Matter.")
        self.assertEqual(events[3]["model_used"], "gemini-3.5-flash")

        # Error inside stream generator yields SSE error event instead of crashing stream
        mock_run_agent.side_effect = RuntimeError("stream failure")
        res_err = self.client.post(
            "/api/v1/agent/chat/stream",
            headers={"X-Gemini-API-Key": "test-key"},
            json={"prompt": "Fast thriller", "user_id": "reader1", "session_id": "s2"},
        )
        self.assertEqual(res_err.status_code, 200)
        err_events = [
            json.loads(line.removeprefix("data: "))
            for line in res_err.text.splitlines()
            if line.startswith("data: ")
        ]
        self.assertEqual(err_events, [{"type": "error", "error": "stream failure"}])


if __name__ == "__main__":
    unittest.main()
