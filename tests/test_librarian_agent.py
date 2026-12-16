import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from server import models
from server.agents import librarian


class TestLibrarianModelAndStateHelpers(unittest.TestCase):
    def test_parse_fallback_models_deduplicates_and_preserves_order(self):
        with patch.dict(
            os.environ,
            {
                "GEMINI_CHAT_MODEL": "gemini-3.5-flash-lite",
                "GEMINI_FALLBACK_MODELS": "gemini-3.5-flash, gemini-3.5-flash-lite, gemini-3.6-flash",
            },
            clear=False,
        ):
            self.assertEqual(
                librarian._parse_fallback_models(),
                ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.6-flash"],
            )

    def test_is_retryable_model_error(self):
        self.assertTrue(librarian._is_retryable_model_error(RuntimeError("HTTP 429 RESOURCE_EXHAUSTED")))
        self.assertTrue(librarian._is_retryable_model_error(RuntimeError("503 Service Unavailable")))
        self.assertTrue(librarian._is_retryable_model_error(RuntimeError("deadline_exceeded")))
        self.assertFalse(librarian._is_retryable_model_error(ValueError("400 Invalid argument")))

    def test_shown_titles_state_helpers(self):
        self.assertEqual(librarian._get_shown_titles(None), set())

        ctx = SimpleNamespace(state={"shown_titles": ["Dune", ""]})
        self.assertEqual(librarian._get_shown_titles(ctx), {"dune"})

        librarian._record_shown_titles(
            ctx,
            [
                {"title": " dune "},
                {"title": "Piranesi"},
                {"title": "PIRANESI"},
                {"title": ""},
            ],
        )
        self.assertEqual(ctx.state["shown_titles"], ["Dune", "", "Piranesi"])

    def test_url_id_and_cosine_similarity_helpers(self):
        self.assertEqual(librarian._to_https("http://example.com/a"), "https://example.com/a")
        self.assertEqual(librarian._to_https("https://example.com/a"), "https://example.com/a")
        self.assertIsNone(librarian._to_https(None))

        self.assertEqual(
            librarian._get_book_id("Dune", "Frank Herbert"),
            librarian._get_book_id(" dune ", " frank herbert "),
        )

        self.assertAlmostEqual(librarian._cosine_similarity([1.0, 0.0], [1.0, 0.0]), 1.0)
        self.assertAlmostEqual(librarian._cosine_similarity([1.0, 0.0], [0.0, 1.0]), 0.0)
        self.assertEqual(librarian._cosine_similarity([0.0, 0.0], [1.0, 0.0]), 0.0)
        self.assertEqual(librarian._cosine_similarity([1.0], [1.0, 2.0]), 0.0)

    def test_shelf_normalization_and_exclusion_rules(self):
        self.assertEqual(librarian._normalize_shelf("in currently_reading"), "currently-reading")
        self.assertTrue(librarian._should_exclude_shelf("read", "sci-fi recommendations"))
        self.assertTrue(librarian._should_exclude_shelf("in currently-reading", "thrillers"))
        self.assertFalse(librarian._should_exclude_shelf("to-read", "thrillers"))
        self.assertFalse(librarian._should_exclude_shelf("read", "books I already read"))
        self.assertFalse(librarian._should_exclude_shelf("currently-reading", "what am I currently reading"))
        self.assertIn("in did not finish", librarian._sql_excluded_shelves())


class TestRunAgentWithFallback(unittest.IsolatedAsyncioTestCase):
    async def test_falls_back_on_retryable_error_and_restores_agent_model(self):
        original_model = object()
        fake_agent = SimpleNamespace(model=original_model)

        class FakeRunner:
            def __init__(self):
                self.calls = 0

            async def run_async(self, **_kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("429 RESOURCE_EXHAUSTED")
                yield "event-1"
                yield "event-2"

        runner = FakeRunner()
        with patch.object(librarian, "MODEL_FALLBACKS", ["m1", "m2"]), patch.object(
            librarian, "build_gemini_model", side_effect=lambda name: f"model:{name}"
        ):
            events, used_model = await librarian.run_agent_with_fallback(
                runner=runner,
                user_id="u1",
                session_id="s1",
                new_message="hi",
                agent=fake_agent,
            )

        self.assertEqual(events, ["event-1", "event-2"])
        self.assertEqual(used_model, "m2")
        self.assertIs(fake_agent.model, original_model)

    async def test_raises_immediately_on_non_retryable_error(self):
        original_model = object()
        fake_agent = SimpleNamespace(model=original_model)

        class FakeRunner:
            def __init__(self):
                self.calls = 0

            async def run_async(self, **_kwargs):
                self.calls += 1
                if self.calls >= 1:
                    raise ValueError("bad request payload")
                yield "never"

        runner = FakeRunner()
        with patch.object(librarian, "MODEL_FALLBACKS", ["m1", "m2"]), patch.object(
            librarian, "build_gemini_model", side_effect=lambda name: f"model:{name}"
        ):
            with self.assertRaises(ValueError):
                await librarian.run_agent_with_fallback(
                    runner=runner,
                    user_id="u1",
                    session_id="s1",
                    new_message="hi",
                    agent=fake_agent,
                )

        self.assertEqual(runner.calls, 1)
        self.assertIs(fake_agent.model, original_model)


class TestCandidateGenerationAndEnrichment(unittest.TestCase):
    @patch("server.agents.librarian.get_gemini_client")
    def test_generate_candidate_books_retries_on_quota_and_parses_json(self, mock_get_client):
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [
            RuntimeError("503 unavailable"),
            SimpleNamespace(
                text='{"books": [{"title": "Recursion", "author": "Blake Crouch", "description": "Memory thriller."}]}'
            ),
        ]
        mock_get_client.return_value = mock_client

        with patch.object(librarian, "MODEL_FALLBACKS", ["m1", "m2"]):
            books = librarian._generate_candidate_books("time travel", limit=1, api_key="k")

        self.assertEqual(len(books), 1)
        self.assertEqual(books[0]["title"], "Recursion")
        self.assertEqual(books[0]["source"], "curated_catalog")
        self.assertIn("Memory thriller.", books[0]["embedding_text"])

    def test_enrich_library_book_uses_cache_fallback_and_https(self):
        book = SimpleNamespace(title="Dune", thumbnail="http://book/thumb.jpg", preview_link=None)
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
            thumbnail="http://cache/thumb.jpg",
            preview_link="http://cache/preview",
        )

        media = librarian._enrich_library_book(mock_db, book)
        self.assertEqual(media["thumbnail"], "https://book/thumb.jpg")
        self.assertEqual(media["preview_link"], "https://cache/preview")


class TestSearchMyLibraryTool(unittest.TestCase):
    def test_empty_query_returns_error(self):
        res = librarian.search_my_library("   ")
        self.assertEqual(res["matches"], [])
        self.assertIn("cannot be empty", res["error"])

    @patch("server.agents.librarian.SessionLocal")
    def test_rating_query_filters_excluded_shelves_and_shown_titles(self, mock_session_local):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        books = [
            SimpleNamespace(
                id=1,
                title="Currently Reading Book",
                author="Author 1",
                shelf="currently-reading",
                rating=5,
                thumbnail="https://t1",
                preview_link="https://p1",
            ),
            SimpleNamespace(
                id=2,
                title="Already Shown",
                author="Author 2",
                shelf="to-read",
                rating=5,
                thumbnail="https://t2",
                preview_link="https://p2",
            ),
            SimpleNamespace(
                id=3,
                title="Piranesi",
                author="Susanna Clarke",
                shelf="read",
                rating=5,
                thumbnail="http://t3",
                preview_link="http://p3",
            ),
        ]

        query_chain = mock_db.query.return_value.filter.return_value
        query_chain.filter.return_value = query_chain
        query_chain.order_by.return_value.limit.return_value.all.return_value = books

        ctx = SimpleNamespace(state={"shown_titles": ["Already Shown"]})
        res = librarian.search_my_library("my highest-rated books", limit=5, tool_context=ctx)

        self.assertEqual(len(res["matches"]), 1)
        match = res["matches"][0]
        self.assertEqual(match["title"], "Piranesi")
        self.assertEqual(match["similarity_score"], 1.0)
        self.assertEqual(match["thumbnail"], "https://t3")
        self.assertEqual(match["source"], "library")
        self.assertIn("Piranesi", ctx.state["shown_titles"])
        mock_db.close.assert_called_once()

    @patch("server.agents.librarian._embed_text", return_value=[0.1, 0.9])
    @patch("server.agents.librarian.SessionLocal")
    def test_vector_query_falls_back_to_all_shelves_and_returns_matches(
        self, mock_session_local, _mock_embed
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        book = SimpleNamespace(
            id=10,
            title="The Martian",
            author="Andy Weir",
            shelf="to-read",
            rating=None,
            thumbnail="https://t10",
            preview_link="https://p10",
        )
        # First query (shelf="favorites") returns [], fallback query (shelf="all") returns [(book, 0.8765)]
        query_chain = mock_db.query.return_value.filter.return_value
        query_chain.filter.return_value = query_chain
        query_chain.order_by.return_value.limit.return_value.all.side_effect = [
            [],
            [(book, 0.8765)],
        ]

        ctx = SimpleNamespace(state={})
        res = librarian.search_my_library("mars survival", shelf="favorites", limit=3, tool_context=ctx)

        self.assertEqual(len(res["matches"]), 1)
        self.assertEqual(res["matches"][0]["title"], "The Martian")
        self.assertEqual(res["matches"][0]["similarity_score"], 0.876)
        self.assertEqual(ctx.state["shown_titles"], ["The Martian"])
        mock_db.close.assert_called_once()

    @patch("server.agents.librarian._embed_text", side_effect=RuntimeError("429 RESOURCE_EXHAUSTED"))
    @patch("server.agents.librarian.SessionLocal")
    def test_vector_query_falls_back_to_keyword_search_on_embedding_quota_error(
        self, mock_session_local, _mock_embed
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        thriller = SimpleNamespace(
            id=11,
            title="Fast Thriller",
            author="Jane Doe",
            shelf="to-read",
            rating=5,
            description="A fast-paced psychological thriller.",
            thumbnail="https://t11",
            preview_link="https://p11",
        )
        other = SimpleNamespace(
            id=12,
            title="Gardening Guide",
            author="Bob Smith",
            shelf="to-read",
            rating=3,
            description="Growing tomatoes.",
            thumbnail="https://t12",
            preview_link="https://p12",
        )
        query_chain = mock_db.query.return_value.filter.return_value
        query_chain.filter.return_value = query_chain
        query_chain.order_by.return_value.limit.return_value.all.return_value = [other, thriller]

        res = librarian.search_my_library("fast thriller", limit=2)
        self.assertNotIn("error", res)
        self.assertEqual([m["title"] for m in res["matches"]], ["Fast Thriller", "Gardening Guide"])
        self.assertEqual(res["matches"][0]["similarity_score"], 0.7)


class TestFindSimilarGlobalBooksTool(unittest.TestCase):
    def test_empty_query_returns_error(self):
        res = librarian.find_similar_global_books("")
        self.assertEqual(res["candidates"], [])
        self.assertIn("cannot be empty", res["error"])

    @patch("server.agents.librarian._async_persist_cache")
    @patch("server.agents.librarian._batch_embed_texts")
    @patch("server.agents.librarian._embed_text", return_value=[1.0, 0.0])
    @patch("server.agents.librarian._generate_candidate_books")
    @patch("server.agents.librarian.search_google_books", return_value=[])
    @patch("server.agents.librarian.SessionLocal")
    def test_uses_gemini_fallback_filters_library_ranks_and_persists_uncached(
        self,
        mock_session_local,
        _mock_gb,
        mock_gen,
        _mock_embed,
        mock_batch_embed,
        mock_persist,
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        # User already owns "Dune"
        book_query = MagicMock()
        book_query.filter.return_value.all.return_value = [("Dune", "Frank Herbert")]

        disliked_query = MagicMock()
        disliked_query.filter.return_value.all.return_value = []

        long_desc = "A" * 250
        cached_id = librarian._get_book_id("Cached Pick", "Author Two")
        cache_query = MagicMock()
        cache_query.filter.return_value.all.return_value = [SimpleNamespace(id=cached_id)]

        def query_side_effect(*entities):
            if entities[0] is models.GlobalBookCache:
                return cache_query
            if len(entities) == 1 and entities[0] is models.BookRecord.title:
                return disliked_query
            return book_query

        mock_db.query.side_effect = query_side_effect

        mock_gen.return_value = [
            {"title": "Dune", "author": "Frank Herbert", "description": "Owned"},
            {"title": "Shown Before", "author": "Someone", "description": "Shown"},
            {"title": "Fresh Pick", "author": "Author One", "description": long_desc},
            {"title": "Cached Pick", "author": "Author Two", "description": "Short desc"},
        ]
        # Fresh Pick has higher cosine similarity to [1.0, 0.0]
        mock_batch_embed.return_value = [[1.0, 0.0], [0.6, 0.8]]

        ctx = SimpleNamespace(state={"shown_titles": ["Shown Before"]})
        res = librarian.find_similar_global_books("desert world", limit=2, tool_context=ctx)

        candidates = res["candidates"]
        self.assertEqual([c["title"] for c in candidates], ["Fresh Pick", "Cached Pick"])
        self.assertEqual(len(candidates[0]["description"]), 223)
        self.assertTrue(candidates[0]["description"].endswith("..."))
        self.assertEqual(candidates[0]["similarity_score"], 1.0)
        self.assertEqual(candidates[1]["similarity_score"], 0.6)

        # Only Fresh Pick is uncached and should be persisted asynchronously
        mock_persist.assert_called_once()
        persisted = mock_persist.call_args[0][0]
        self.assertEqual(len(persisted), 1)
        self.assertEqual(persisted[0]["title"], "Fresh Pick")

        self.assertIn("Fresh Pick", ctx.state["shown_titles"])
        self.assertIn("Cached Pick", ctx.state["shown_titles"])
        mock_db.close.assert_called_once()

    @patch("server.agents.librarian._async_persist_cache")
    @patch("server.agents.librarian._embed_text", side_effect=RuntimeError("429 RESOURCE_EXHAUSTED"))
    @patch(
        "server.agents.librarian.search_google_books",
        return_value=[
            {"title": "The Silent Patient", "author": "Alex Michaelides", "description": "Psychological thriller."},
            {"title": "Gone Girl", "author": "Gillian Flynn", "description": "Fast-paced mystery."},
        ],
    )
    @patch("server.agents.librarian.SessionLocal")
    def test_global_search_falls_back_to_unranked_pool_on_embedding_quota_error(
        self, mock_session_local, _mock_gb, _mock_embed, _mock_persist
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        book_query = MagicMock()
        book_query.filter.return_value.all.return_value = []
        cache_query = MagicMock()
        cache_query.filter.return_value.all.return_value = []

        def query_side_effect(*entities):
            if entities[0] is models.GlobalBookCache:
                return cache_query
            return book_query

        mock_db.query.side_effect = query_side_effect

        res = librarian.find_similar_global_books("fast-paced thriller", limit=2)
        self.assertNotIn("error", res)
        self.assertEqual(len(res["candidates"]), 2)
        self.assertEqual({c["title"] for c in res["candidates"]}, {"The Silent Patient", "Gone Girl"})


class TestUpdateBookStatusTool(unittest.TestCase):
    @patch("server.agents.librarian.SessionLocal")
    def test_updates_existing_book_shelf_and_rating(self, mock_session_local):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        existing = models.BookRecord(
            id=7,
            user_id="default_user",
            title="Dune",
            author="Frank Herbert",
            shelf="to-read",
            rating=None,
            thumbnail="http://thumb",
            preview_link="http://prev",
        )
        mock_db.query.return_value.filter.return_value.first.return_value = existing

        res = librarian.update_book_status(
            title="Dune",
            shelf="read",
            rating=5,
            feedback_note="Loved the worldbuilding",
        )

        self.assertTrue(res["updated"])
        self.assertEqual(res["action"], "updated_existing_book")
        self.assertEqual(res["changes"], {"shelf": "read", "rating": 5})
        self.assertEqual(res["book"]["thumbnail"], "https://thumb")
        mock_db.commit.assert_called_once()
        mock_db.refresh.assert_called_once_with(existing)
        mock_db.close.assert_called_once()

    @patch("server.agents.librarian.SessionLocal")
    def test_creates_new_library_record_reusing_cached_metadata(self, mock_session_local):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        # No BookRecord found on exact or fuzzy query
        book_query = MagicMock()
        book_query.filter.return_value.first.return_value = None

        cached = SimpleNamespace(
            title="Project Hail Mary",
            author="Andy Weir",
            embedding=[0.1, 0.2],
            thumbnail="https://thumb",
            preview_link="https://prev",
        )
        cache_query = MagicMock()
        cache_query.filter.return_value.first.return_value = cached

        def query_side_effect(model_cls):
            if model_cls is models.GlobalBookCache:
                return cache_query
            return book_query

        mock_db.query.side_effect = query_side_effect

        res = librarian.update_book_status(title="Project Hail Mary", shelf="read", rating=5)

        self.assertTrue(res["updated"])
        self.assertEqual(res["action"], "created_library_record")
        self.assertTrue(res["reused_cached_embedding"])
        self.assertEqual(res["book"]["author"], "Andy Weir")
        mock_db.add.assert_called_once()
        mock_db.commit.assert_called_once()

    @patch("server.agents.librarian.SessionLocal")
    def test_records_taste_feedback_when_book_missing_and_no_shelf_or_rating(
        self, mock_session_local
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db
        mock_db.query.return_value.filter.return_value.first.return_value = None

        res = librarian.update_book_status(
            title="Slow-burn sci-fi",
            feedback_note="Prefer faster pacing",
        )
        self.assertTrue(res["updated"])
        self.assertEqual(res["action"], "recorded_taste_feedback")
        self.assertEqual(res["subject"], "Slow-burn sci-fi")

    @patch("server.agents.librarian.SessionLocal")
    def test_rolls_back_on_db_error(self, mock_session_local):
        mock_db = MagicMock()
        mock_db.query.side_effect = RuntimeError("connection lost")
        mock_session_local.return_value = mock_db

        res = librarian.update_book_status(title="Dune", shelf="read")
        self.assertFalse(res["updated"])
        self.assertIn("Failed to update book status", res["error"])
        mock_db.rollback.assert_called_once()
        mock_db.close.assert_called_once()


class TestDislikedTitlesAndFallbacks(unittest.TestCase):
    def test_get_disliked_titles_normalizes_and_skips_empty(self):
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.all.return_value = [
            ("  Dune  ",),
            ("",),
            (None,),
            ("Project Hail Mary",),
        ]
        res = librarian.get_disliked_titles(mock_db, "user-1")
        self.assertEqual(res, {"dune", "project hail mary"})

    @patch("server.agents.librarian.SessionLocal")
    def test_rating_query_falls_back_to_read_books_when_no_rated_books(self, mock_session_local):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db

        read_book = SimpleNamespace(
            id=10,
            title="Unrated Read",
            author="Author A",
            shelf="read",
            rating=None,
            thumbnail="https://t",
            preview_link="https://p",
        )

        rating_chain = MagicMock()
        rating_chain.filter.return_value = rating_chain
        rating_chain.order_by.return_value.limit.return_value.all.side_effect = [
            [],  # initial rated >= 4
            [],  # all rated fallback
            [read_book],  # unrated read fallback
        ]
        mock_db.query.return_value.filter.return_value = rating_chain

        res = librarian.search_my_library("my 5-star reads", limit=3)
        self.assertEqual(len(res["matches"]), 1)
        self.assertEqual(res["matches"][0]["title"], "Unrated Read")
        mock_db.close.assert_called_once()

    @patch("server.agents.librarian.get_gemini_client")
    @patch("server.agents.librarian.MODEL_FALLBACKS", ["m1", "m2"])
    def test_generate_candidate_books_returns_empty_when_all_models_fail(self, mock_get_client):
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = RuntimeError("quota exceeded")
        mock_get_client.return_value = mock_client

        res = librarian._generate_candidate_books("cozy fantasy", limit=3, api_key="k")
        self.assertEqual(res, [])
        self.assertEqual(mock_client.models.generate_content.call_count, 2)

    @patch("server.agents.librarian.threading.Thread")
    @patch("server.agents.librarian.SessionLocal")
    def test_async_persist_cache_inserts_uncached_and_skips_existing(
        self, mock_session_local, mock_thread_cls
    ):
        mock_db = MagicMock()
        mock_session_local.return_value = mock_db
        mock_db.query.return_value.filter_by.return_value.first.side_effect = [
            SimpleNamespace(id="existing-id"),
            None,
        ]

        # Execute the target function synchronously when Thread(...) is instantiated
        def run_sync(*, target, daemon):
            t = MagicMock()
            t.start.side_effect = target
            return t

        mock_thread_cls.side_effect = run_sync

        librarian._async_persist_cache(
            [
                {
                    "id": "existing-id",
                    "title": "Already Cached",
                    "author": "Author 1",
                    "description": "D1",
                    "thumbnail": "T1",
                    "preview_link": "P1",
                    "embedding": [0.1],
                },
                {
                    "id": "new-id",
                    "title": "Brand New",
                    "author": "Author 2",
                    "description": "D2",
                    "thumbnail": "T2",
                    "preview_link": "P2",
                    "embedding": [0.2],
                },
            ]
        )

        mock_db.add.assert_called_once()
        added = mock_db.add.call_args[0][0]
        self.assertIsInstance(added, models.GlobalBookCache)
        self.assertEqual(added.id, "new-id")
        mock_db.commit.assert_called_once()
        mock_db.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
