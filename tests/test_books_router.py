import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd
from fastapi.testclient import TestClient

from server import models
from server.auth import get_current_user
from server.main import app
from server.routers import books as books_router


class TestBookHelpers(unittest.TestCase):
    def test_clean_goodreads_title(self):
        self.assertEqual(
            books_router._clean_goodreads_title("Order of the Phoenix (Harry Potter, #5)"),
            "Order of the Phoenix",
        )
        self.assertEqual(books_router._clean_goodreads_title("Dune"), "Dune")
        self.assertEqual(books_router._clean_goodreads_title(""), "")

    def test_clean_isbn(self):
        self.assertEqual(books_router._clean_isbn('="9780441172719"'), "9780441172719")
        self.assertEqual(books_router._clean_isbn("0123456789"), "0123456789")
        self.assertEqual(books_router._clean_isbn("not-an-isbn"), "")
        self.assertEqual(books_router._clean_isbn(float("nan")), "")
        self.assertEqual(books_router._clean_isbn(pd.NA), "")

    def test_get_book_id_is_deterministic_and_case_insensitive(self):
        id1 = books_router._get_book_id(" Dune ", " Frank Herbert ")
        id2 = books_router._get_book_id("dune", "frank herbert")
        self.assertEqual(id1, id2)
        self.assertEqual(len(id1), 32)

    @patch("server.routers.books.search_google_books")
    def test_lookup_cover_and_preview_falls_back_to_title_only(self, mock_search):
        mock_search.side_effect = [
            [],
            [{"thumbnail": "https://thumb", "preview_link": "https://prev"}],
        ]
        thumb, prev = books_router._lookup_cover_and_preview("Dune (Dune, #1)", "Frank Herbert")
        self.assertEqual((thumb, prev), ("https://thumb", "https://prev"))
        self.assertEqual(mock_search.call_args_list[0].kwargs["query"], "intitle:Dune inauthor:Frank Herbert")
        self.assertEqual(mock_search.call_args_list[1].kwargs["query"], "intitle:Dune")

    @patch("server.routers.books.search_google_books")
    def test_enrich_from_google_books_prefers_isbn13_then_isbn_then_title(self, mock_search):
        mock_search.side_effect = [
            [],
            [{"title": "Dune", "description": "Desert planet"}],
        ]
        meta = books_router._enrich_from_google_books(
            "Dune", "Frank Herbert", isbn13="9780441172719", isbn="0441172717"
        )
        self.assertEqual(meta["title"], "Dune")
        self.assertEqual(mock_search.call_args_list[0].kwargs["query"], "isbn:9780441172719")
        self.assertEqual(mock_search.call_args_list[1].kwargs["query"], "isbn:0441172717")


class TestResolveBookDescription(unittest.TestCase):
    def test_returns_from_global_book_cache_hit(self):
        cached = SimpleNamespace(
            description="  A classic sci-fi novel.  ",
            thumbnail="http://books.google.com/cover.jpg",
            preview_link="http://books.google.com/preview",
        )
        mock_db = MagicMock()
        mock_db.query.return_value.filter_by.return_value.first.return_value = cached

        desc, thumb, prev = books_router._resolve_book_description(mock_db, "Dune", "Frank Herbert")
        self.assertEqual(desc, "A classic sci-fi novel.")
        self.assertEqual(thumb, "https://books.google.com/cover.jpg")
        self.assertEqual(prev, "https://books.google.com/preview")

    @patch("server.routers.books.search_google_books")
    def test_falls_back_to_google_books_when_cache_misses(self, mock_search):
        mock_db = MagicMock()
        mock_db.query.return_value.filter_by.return_value.first.return_value = None
        mock_db.query.return_value.filter.return_value.first.return_value = None

        mock_search.side_effect = [
            [],
            [
                {
                    "description": "Found by title and author",
                    "thumbnail": "http://img",
                    "preview_link": "http://prev",
                }
            ],
        ]

        desc, thumb, prev = books_router._resolve_book_description(
            mock_db, "Piranesi", "Susanna Clarke", isbn="9781635575637"
        )
        self.assertEqual(desc, "Found by title and author")
        self.assertEqual(thumb, "https://img")
        self.assertEqual(prev, "https://prev")
        self.assertEqual(mock_search.call_args_list[0].kwargs["query"], "isbn:9781635575637")
        self.assertIn('intitle:"Piranesi"', mock_search.call_args_list[1].kwargs["query"])


class TestUploadEndpointsAndBackgroundIngestion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        with books_router.UPLOAD_PROGRESS_LOCK:
            books_router.UPLOAD_PROGRESS.clear()
        self.current_user = models.UserRecord(
            id="u1",
            email="u1@example.com",
            name="U1",
            password_hash="scrypt$00$00",
        )
        app.dependency_overrides[get_current_user] = lambda: self.current_user

    def tearDown(self):
        app.dependency_overrides.clear()
        with books_router.UPLOAD_PROGRESS_LOCK:
            books_router.UPLOAD_PROGRESS.clear()

    def test_upload_status_idle_and_percent_calculation(self):
        res_idle = self.client.get("/api/v1/books/upload/status")
        self.assertEqual(res_idle.status_code, 200)
        self.assertEqual(
            res_idle.json(),
            {"status": "idle", "processed": 0, "total": 0, "percent": 0},
        )

        books_router._set_upload_progress(
            "u1",
            status="processing",
            processed=3,
            total=4,
            message="Enriching 3 of 4 books...",
            filename="gr.csv",
        )
        res_active = self.client.get("/api/v1/books/upload/status")
        self.assertEqual(res_active.status_code, 200)
        body = res_active.json()
        self.assertEqual(body["status"], "processing")
        self.assertEqual(body["percent"], 75)
        self.assertEqual(body["filename"], "gr.csv")

        books_router._set_upload_progress("u1", status="completed", processed=10, total=5)
        res_capped = self.client.get("/api/v1/books/upload/status")
        self.assertEqual(res_capped.json()["percent"], 100)

    @patch("server.routers.books.process_csv_in_background")
    def test_upload_invalid_extension_does_not_set_processing_status(self, mock_bg):
        self.current_user.id = "bad_user"
        res = self.client.post(
            "/api/v1/books/upload",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        self.assertEqual(res.status_code, 400)
        mock_bg.assert_not_called()

        status_res = self.client.get("/api/v1/books/upload/status")
        self.assertEqual(status_res.json()["status"], "idle")

    @patch("server.routers.books.process_csv_in_background")
    def test_upload_csv_schedules_background_task_with_header_key(self, mock_bg):
        self.current_user.id = "shreya"
        csv_bytes = b"Title,Author,Exclusive Shelf,My Rating\nDune,Frank Herbert,to-read,5\n"
        res = self.client.post(
            "/api/v1/books/upload",
            headers={"X-Gemini-API-Key": "user-header-key"},
            files={"file": ("LIBRARY.CSV", csv_bytes, "text/csv")},
        )
        self.assertEqual(res.status_code, 202)
        self.assertEqual(res.json()["status"], "accepted")

        mock_bg.assert_called_once_with(
            contents=csv_bytes,
            user_id="shreya",
            api_key="user-header-key",
        )

    @patch("server.routers.books.time.sleep")
    @patch("server.agents.librarian._batch_embed_texts")
    @patch("server.routers.books._resolve_book_description")
    @patch("server.routers.books.SessionLocal")
    def test_process_csv_in_background_creates_updates_and_embeds(
        self, mock_session_local, mock_resolve, mock_batch_embed, _mock_sleep
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        existing_book = models.BookRecord(
            user_id="u1",
            title="Existing Book",
            author="Old Author",
            shelf="to-read",
            rating=None,
            thumbnail=None,
            preview_link=None,
        )

        # BookRecord queries: first row (New Book) -> None; second row (Existing Book) -> existing_book
        book_query = MagicMock()
        book_query.filter.return_value.first.side_effect = [None, existing_book]

        # GlobalBookCache query: return None so cache_to_add gets populated for books with descriptions
        cache_query = MagicMock()
        cache_query.filter_by.return_value.first.return_value = None

        def query_side_effect(model_cls):
            if model_cls is models.BookRecord:
                return book_query
            return cache_query

        mock_db.query.side_effect = query_side_effect
        mock_resolve.side_effect = [
            ("Sci-fi classic", "https://thumb1", "https://prev1"),
            ("", None, None),
        ]
        mock_batch_embed.return_value = [[0.1, 0.2], [0.3, 0.4]]

        csv_content = (
            "Title,Author,Exclusive Shelf,My Rating,ISBN13\n"
            'Dune,Frank Herbert,to-read,5,="9780441172719"\n'
            "Existing Book,New Author,read,4,\n"
            ",Missing Title,read,0,\n"
        ).encode("utf-8")

        books_router.process_csv_in_background(csv_content, user_id="u1", api_key="k1")

        # Only 1 new BookRecord added via db.add; existing_book mutated in place
        mock_db.add.assert_called_once()
        added_record = mock_db.add.call_args[0][0]
        self.assertEqual(added_record.title, "Dune")
        self.assertEqual(added_record.rating, 5)
        self.assertEqual(added_record.embedding, [0.1, 0.2])

        self.assertEqual(existing_book.author, "New Author")
        self.assertEqual(existing_book.shelf, "read")
        self.assertEqual(existing_book.rating, 4)
        self.assertEqual(existing_book.embedding, [0.3, 0.4])

        # GlobalBookCache bulk save called for Dune (which had a description)
        mock_db.bulk_save_objects.assert_called_once()
        saved_cache_objs = mock_db.bulk_save_objects.call_args[0][0]
        self.assertEqual(len(saved_cache_objs), 1)
        self.assertEqual(saved_cache_objs[0].title, "Dune")

        mock_db.flush.assert_called_once()
        mock_db.commit.assert_called_once()
        mock_db.close.assert_called_once()

        status_res = self.client.get("/api/v1/books/upload/status")
        self.assertEqual(status_res.json()["status"], "completed")
        self.assertEqual(status_res.json()["processed"], 2)
        self.assertEqual(status_res.json()["total"], 2)

    @patch("server.routers.books.SessionLocal")
    def test_process_csv_in_background_rolls_back_and_sets_error_on_failure(self, mock_session_local):
        mock_db = MagicMock()
        mock_db.query.side_effect = RuntimeError("db exploded")
        mock_session_local.return_value = mock_db

        csv_content = b"Title,Author\nDune,Frank Herbert\n"
        books_router.process_csv_in_background(csv_content, user_id="u_err", api_key="k1")

        mock_db.rollback.assert_called_once()
        mock_db.close.assert_called_once()

        self.current_user.id = "u_err"
        status_res = self.client.get("/api/v1/books/upload/status")
        self.assertEqual(status_res.json()["status"], "error")
        self.assertIn("db exploded", status_res.json()["message"])


class TestLikeBookEndpointAndBackgroundJob(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        self.current_user = models.UserRecord(
            id="reader-like-1",
            email="reader@example.com",
            name="Reader",
            password_hash="scrypt$00$00",
        )
        app.dependency_overrides[get_current_user] = lambda: self.current_user

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_like_book_requires_non_empty_title(self):
        res = self.client.post("/api/v1/books/like", json={"title": "   "})
        self.assertEqual(res.status_code, 400)
        self.assertIn("required", res.json()["detail"])

    @patch("server.routers.books.process_liked_book_in_background")
    @patch("server.routers.books.SessionLocal")
    def test_like_book_schedules_background_job_for_new_and_existing_books(
        self, mock_session_local, mock_bg
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        # New discovery -> defaults to to-read
        mock_db.query.return_value.filter.return_value.first.return_value = None
        res_new = self.client.post(
            "/api/v1/books/like",
            headers={"X-Gemini-API-Key": "user-key"},
            json={"title": "Dark Matter", "author": "Blake Crouch"},
        )
        self.assertEqual(res_new.status_code, 202)
        body_new = res_new.json()
        self.assertEqual(body_new["shelf"], "to-read")
        self.assertFalse(body_new["already_in_library"])
        self.assertIn("to-read", body_new["message"])
        mock_bg.assert_called_once()
        self.assertEqual(mock_bg.call_args.kwargs["user_id"], "reader-like-1")
        self.assertEqual(mock_bg.call_args.kwargs["api_key"], "user-key")

        # Existing book on 'read' shelf -> preserves 'read'
        mock_bg.reset_mock()
        mock_db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
            shelf="read"
        )
        res_existing = self.client.post(
            "/api/v1/books/like",
            json={"title": "Dune", "author": "Frank Herbert"},
        )
        self.assertEqual(res_existing.status_code, 202)
        body_existing = res_existing.json()
        self.assertEqual(body_existing["shelf"], "read")
        self.assertTrue(body_existing["already_in_library"])
        self.assertIn("read", body_existing["message"])

    @patch("server.agents.librarian._batch_embed_texts", return_value=[[0.4, 0.6]])
    @patch("server.routers.books._resolve_book_description", return_value=("Sci-fi thriller", "https://t", "https://p"))
    @patch("server.routers.books.SessionLocal")
    def test_process_liked_book_in_background_creates_and_embeds(
        self, mock_session_local, _mock_resolve, mock_embed
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        book_query = MagicMock()
        book_query.filter.return_value.first.return_value = None
        cache_query = MagicMock()
        cache_query.filter_by.return_value.first.return_value = None

        mock_db.query.side_effect = lambda model_cls: (
            book_query if model_cls is models.BookRecord else cache_query
        )

        books_router.process_liked_book_in_background(
            title="Dark Matter",
            author="Blake Crouch",
            user_id="reader-like-1",
            api_key="k1",
        )

        # Added both BookRecord and GlobalBookCache
        self.assertEqual(mock_db.add.call_count, 2)
        added_book = mock_db.add.call_args_list[0][0][0]
        self.assertIsInstance(added_book, models.BookRecord)
        self.assertEqual(added_book.shelf, "to-read")
        self.assertEqual(added_book.source, "thumbs_up")
        self.assertEqual(added_book.embedding, [0.4, 0.6])
        mock_embed.assert_called_once()
        mock_db.commit.assert_called_once()
        mock_db.close.assert_called_once()

    @patch("server.agents.librarian._batch_embed_texts", side_effect=RuntimeError("429 quota"))
    @patch("server.routers.books.SessionLocal")
    def test_process_liked_book_commits_even_if_embedding_fails(
        self, mock_session_local, _mock_embed
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        book_query = MagicMock()
        book_query.filter.return_value.first.return_value = None
        cache_query = MagicMock()
        cache_query.filter_by.return_value.first.return_value = None
        mock_db.query.side_effect = lambda model_cls: (
            book_query if model_cls is models.BookRecord else cache_query
        )

        books_router.process_liked_book_in_background(
            title="Gone Girl",
            author="Gillian Flynn",
            user_id="reader-like-1",
            description="Mystery thriller.",
            thumbnail="https://t",
            preview_link="https://p",
        )

        mock_db.commit.assert_called_once()
        mock_db.close.assert_called_once()


class TestDislikeBookEndpointAndBackgroundJob(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        app.dependency_overrides[get_current_user] = lambda: models.UserRecord(
            id="reader-dislike-1",
            email="reader@example.com",
            name="Reader",
            password_hash="scrypt$00$00",
        )

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_dislike_book_requires_non_empty_title(self):
        res = self.client.post("/api/v1/books/dislike", json={"title": "   "})
        self.assertEqual(res.status_code, 400)
        self.assertIn("title is required", res.json()["detail"])

    @patch("server.routers.books.process_disliked_book_in_background")
    @patch("server.routers.books.SessionLocal")
    def test_dislike_book_schedules_background_job_for_new_and_already_disliked(
        self, mock_session_local, mock_bg
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db
        mock_db.query.return_value.filter.return_value.first.side_effect = [
            None,
            SimpleNamespace(id=12, shelf="disliked"),
        ]

        res_new = self.client.post(
            "/api/v1/books/dislike",
            json={
                "title": "Bad Book",
                "author": "Some Author",
                "description": "Not for me",
            },
        )
        self.assertEqual(res_new.status_code, 202)
        self.assertFalse(res_new.json()["already_disliked"])
        self.assertEqual(res_new.json()["shelf"], "disliked")
        self.assertIn("Marking 'Bad Book'", res_new.json()["message"])
        mock_bg.assert_called_once()

        res_existing = self.client.post(
            "/api/v1/books/dislike",
            json={"title": "Bad Book", "author": "Some Author"},
        )
        self.assertEqual(res_existing.status_code, 202)
        self.assertTrue(res_existing.json()["already_disliked"])
        self.assertIn("Updated 'Bad Book'", res_existing.json()["message"])
        self.assertEqual(mock_bg.call_count, 2)

    @patch("server.routers.books.SessionLocal")
    def test_process_disliked_book_in_background_creates_and_updates(
        self, mock_session_local
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db
        mock_db.query.return_value.filter.return_value.first.return_value = None

        books_router.process_disliked_book_in_background(
            title="New Dislike",
            author="  Author X  ",
            user_id="reader-dislike-1",
            description="Too slow",
            thumbnail="https://thumb",
            preview_link="https://preview",
        )

        mock_db.add.assert_called_once()
        added_book = mock_db.add.call_args[0][0]
        self.assertIsInstance(added_book, models.BookRecord)
        self.assertEqual(added_book.shelf, "disliked")
        self.assertEqual(added_book.source, "thumbs_down")
        self.assertEqual(added_book.author, "Author X")
        mock_db.commit.assert_called_once()
        mock_db.close.assert_called_once()

        # Now test updating an existing book record
        mock_db2 = MagicMock()
        mock_session_local.return_value = mock_db2
        existing = models.BookRecord(
            user_id="reader-dislike-1",
            title="Existing Book",
            author="Old Author",
            shelf="to-read",
            source="csv_import",
        )
        mock_db2.query.return_value.filter.return_value.first.return_value = existing

        books_router.process_disliked_book_in_background(
            title="Existing Book",
            author="Updated Author",
            user_id="reader-dislike-1",
            description="Updated desc",
            thumbnail=None,
            preview_link=None,
        )

        mock_db2.add.assert_not_called()
        self.assertEqual(existing.shelf, "disliked")
        self.assertEqual(existing.source, "thumbs_down")
        self.assertEqual(existing.author, "Updated Author")
        self.assertEqual(existing.description, "Updated desc")
        mock_db2.commit.assert_called_once()
        mock_db2.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
