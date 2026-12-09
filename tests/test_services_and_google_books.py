import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from server.agent import get_query_embedding, hybrid_search
from server.google_books import search_google_books
from server.services import _cached_client, get_db, get_gemini_client


class TestServices(unittest.TestCase):
    def setUp(self):
        _cached_client.cache_clear()

    def tearDown(self):
        _cached_client.cache_clear()

    @patch("server.services.genai.Client")
    def test_get_gemini_client_explicit_key_and_caching(self, mock_client_cls):
        sentinel = MagicMock()
        mock_client_cls.return_value = sentinel

        c1 = get_gemini_client(api_key="test-key-123")
        c2 = get_gemini_client(api_key="test-key-123")

        self.assertIs(c1, sentinel)
        self.assertIs(c2, sentinel)
        mock_client_cls.assert_called_once_with(api_key="test-key-123")

    @patch("server.services.genai.Client")
    def test_get_gemini_client_uses_env_and_raises_when_missing(self, mock_client_cls):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "env-key-abc"}, clear=False):
            get_gemini_client()
            mock_client_cls.assert_called_once_with(api_key="env-key-abc")

        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("GEMINI_API_KEY", None)
            with self.assertRaises(ValueError):
                get_gemini_client()

    @patch("server.services.SessionLocal")
    def test_get_db_closes_session_normally_and_on_error(self, mock_session_local):
        mock_session = MagicMock()
        mock_session_local.return_value = mock_session

        gen = get_db()
        yielded = next(gen)
        self.assertIs(yielded, mock_session)
        with self.assertRaises(StopIteration):
            next(gen)
        mock_session.close.assert_called_once()

        mock_session_err = MagicMock()
        mock_session_local.return_value = mock_session_err
        gen_err = get_db()
        next(gen_err)
        with self.assertRaises(RuntimeError):
            gen_err.throw(RuntimeError("boom"))
        mock_session_err.close.assert_called_once()


class TestGoogleBooksCatalog(unittest.TestCase):
    @patch("server.google_books.requests.get")
    def test_clamps_max_results_and_includes_api_key(self, mock_get):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"items": []}
        mock_get.return_value = mock_resp

        with patch.dict(os.environ, {"GOOGLE_BOOKS_API_KEY": "gb-key"}, clear=False):
            search_google_books("dune", max_results=100)
            _, kwargs = mock_get.call_args
            self.assertEqual(kwargs["params"]["maxResults"], 40)
            self.assertEqual(kwargs["params"]["key"], "gb-key")

            search_google_books("dune", max_results=0)
            _, kwargs = mock_get.call_args
            self.assertEqual(kwargs["params"]["maxResults"], 1)

    @patch("server.google_books.requests.get")
    def test_omits_api_key_when_unset_and_handles_non_200(self, mock_get):
        mock_get.return_value = MagicMock(status_code=429)

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GOOGLE_BOOKS_API_KEY", None)
            res = search_google_books("dune", max_results=5)

        self.assertEqual(res, [])
        _, kwargs = mock_get.call_args
        self.assertNotIn("key", kwargs["params"])

    @patch("server.google_books.requests.get")
    def test_skips_missing_titles_and_normalizes_fields(self, mock_get):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {
            "items": [
                {"volumeInfo": {"title": "   "}},
                {
                    "volumeInfo": {
                        "title": "Piranesi",
                        "authors": ["Susanna Clarke", "Editor"],
                        "categories": ["Fantasy"],
                        "imageLinks": {"smallThumbnail": "http://books.google.com/small.jpg"},
                        "previewLink": "https://books.google.com/preview",
                    }
                },
                {
                    "volumeInfo": {
                        "title": "Anonymous Book",
                    }
                },
            ]
        }
        mock_get.return_value = mock_resp

        results = search_google_books("labyrinth")
        self.assertEqual(len(results), 2)

        first = results[0]
        self.assertEqual(first["title"], "Piranesi")
        self.assertEqual(first["author"], "Susanna Clarke, Editor")
        self.assertEqual(first["authors"], "Susanna Clarke, Editor")
        self.assertEqual(first["categories"], ["Fantasy"])
        self.assertEqual(first["thumbnail"], "https://books.google.com/small.jpg")
        self.assertEqual(first["preview_link"], "https://books.google.com/preview")
        self.assertEqual(first["source"], "google_books")

        second = results[1]
        self.assertEqual(second["author"], "Unknown Author")
        self.assertIsNone(second["thumbnail"])
        self.assertEqual(second["description"], "")


class TestAgentHybridSearch(unittest.TestCase):
    @patch("server.agent.genai.Client")
    def test_get_query_embedding(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client.models.embed_content.return_value = SimpleNamespace(
            embeddings=[SimpleNamespace(values=(0.1, 0.2, 0.3))]
        )
        mock_client_cls.return_value = mock_client

        vec = get_query_embedding("space opera", api_key="k")
        self.assertEqual(vec, [0.1, 0.2, 0.3])
        mock_client_cls.assert_called_once_with(api_key="k")

    @patch("server.agent.get_query_embedding", return_value=[0.5, 0.5])
    def test_hybrid_search_formats_results_and_handles_null_score(self, _mock_embed):
        mock_db = MagicMock()
        mock_db.execute.return_value.fetchall.return_value = [
            SimpleNamespace(
                id=1,
                title="Project Hail Mary",
                author="Andy Weir",
                shelf="to-read",
                rating=5,
                vector_similarity=0.875,
            ),
            SimpleNamespace(
                id=2,
                title="Unknown Score",
                author="Someone",
                shelf="read",
                rating=None,
                vector_similarity=None,
            ),
        ]

        results = hybrid_search(
            db=mock_db,
            query_text="sci-fi survival",
            user_id="user-1",
            api_key="k",
            limit=3,
        )

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["title"], "Project Hail Mary")
        self.assertEqual(results[0]["score"], 0.875)
        self.assertEqual(results[1]["score"], 0.0)

        _, params = mock_db.execute.call_args[0]
        self.assertEqual(params["user_id"], "user-1")
        self.assertEqual(params["limit"], 3)
        self.assertEqual(params["embedding"], "[0.5, 0.5]")


if __name__ == "__main__":
    unittest.main()
