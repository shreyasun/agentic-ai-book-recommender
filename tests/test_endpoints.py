import unittest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from server import models
from server.auth import get_current_user
from server.main import app
from server.google_books import search_google_books


class TestApiEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        app.dependency_overrides[get_current_user] = lambda: models.UserRecord(
            id="test-user-1",
            email="reader@example.com",
            name="Reader",
            password_hash="scrypt$00$00",
        )

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_root_endpoint(self):
        """Verify the health / welcome root endpoint."""
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("message", res.json())

    def test_books_health(self):
        """Verify the books health check."""
        res = self.client.get("/api/v1/books/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"status": "healthy"})

    def test_chat_empty_prompt_validation(self):
        """Empty prompts should fail validation with HTTP 400."""
        res = self.client.post("/api/v1/agent/chat", json={"prompt": ""})
        self.assertEqual(res.status_code, 400)
        self.assertIn("Prompt cannot be empty", res.json()["detail"])

    def test_chat_stream_empty_prompt_validation(self):
        """Empty stream prompts should fail validation with HTTP 400."""
        res = self.client.post("/api/v1/agent/chat/stream", json={"prompt": "   "})
        self.assertEqual(res.status_code, 400)
        self.assertIn("Prompt cannot be empty", res.json()["detail"])

    def test_upload_invalid_file_extension(self):
        """Non-csv uploads should be rejected with HTTP 400."""
        res = self.client.post(
            "/api/v1/books/upload",
            files={"file": ("test.txt", b"some text", "text/plain")}
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("Invalid file format", res.json()["detail"])


class TestGoogleBooksService(unittest.TestCase):
    @patch("server.google_books.requests.get")
    def test_search_google_books_parsing(self, mock_get):
        """Test search_google_books parses volumeInfo into consistent dictionaries."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "items": [
                {
                    "volumeInfo": {
                        "title": "Dark Matter",
                        "authors": ["Blake Crouch"],
                        "description": "A mind-bending sci-fi thriller.",
                        "imageLinks": {"thumbnail": "http://books.google.com/cover.jpg"},
                        "previewLink": "http://books.google.com/preview",
                    }
                }
            ]
        }
        mock_get.return_value = mock_response

        results = search_google_books(query="Dark Matter", max_results=1)
        self.assertEqual(len(results), 1)
        book = results[0]
        self.assertEqual(book["title"], "Dark Matter")
        self.assertEqual(book["author"], "Blake Crouch")
        # Ensure HTTP links are upgraded to HTTPS
        self.assertTrue(book["thumbnail"].startswith("https://"))
        self.assertTrue(book["preview_link"].startswith("https://"))
        self.assertIn("Dark Matter", book["embedding_text"])

    @patch("server.google_books.requests.get")
    def test_search_google_books_error_handling(self, mock_get):
        """Test search_google_books gracefully returns an empty list on HTTP errors."""
        mock_get.side_effect = Exception("Network timeout")
        results = search_google_books(query="failsafe test")
        self.assertEqual(results, [])


class TestLibrarianTools(unittest.TestCase):
    def test_update_book_status_validation(self):
        """update_book_status should validate input fields."""
        from server.agents.librarian import update_book_status
        
        # Empty title should return an error
        res1 = update_book_status(title="")
        self.assertFalse(res1["updated"])
        self.assertIn("required", res1["error"])

        # Invalid rating (< 1 or > 5) should return an error
        res2 = update_book_status(title="Dune", rating=10)
        self.assertFalse(res2["updated"])
        self.assertIn("between 1 and 5", res2["error"])


if __name__ == "__main__":
    unittest.main()
