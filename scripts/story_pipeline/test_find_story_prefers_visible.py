"""Runs the real ORDER BY against temp tables, so nothing in the database is changed."""
from contextlib import contextmanager
from unittest.mock import patch
import uuid

import psycopg
import pytest

from story_db.story_pipeline_db import repository as repo


def test_visible_story_wins_over_richer_hidden_copy():
    try:
        with repo.connect():
            pass
    except psycopg.OperationalError:
        pytest.skip("story database is not running")
    with repo.connect() as conn:
        conn.execute("CREATE TEMP TABLE stories (LIKE public.stories INCLUDING DEFAULTS) ON COMMIT DROP")
        conn.execute("CREATE TEMP TABLE chapters (LIKE public.chapters INCLUDING DEFAULTS) ON COMMIT DROP")
        source, visible, hidden = (str(uuid.uuid4()) for _ in range(3))
        # The visible row carries the old slug-style id, as 101 real Royal Road rows do.
        for sid, story_key, active in ((visible, "sky-pride", True), (hidden, "42", False)):
            url = f"https://www.royalroad.com/fiction/42/{story_key}/"
            conn.execute(
                "INSERT INTO stories (id, source_id, source_story_id, title, source_url, is_active) VALUES (%s,%s,%s,'T',%s,%s)",
                (sid, source, story_key, url, active),
            )
        conn.execute(
            "INSERT INTO chapters (story_id, chapter_number, title, source_url, is_downloaded) VALUES (%s,1,'c','u',TRUE)",
            (hidden,),
        )

        @contextmanager
        def same_connection():
            yield conn

        with patch.object(repo, "connect", same_connection):
            assert str(repo.find_story_by_source_story_id(source, "42")["id"]) == visible
            assert repo.find_story_by_source_story_id(source, "4") is None
            conn.execute(
                "INSERT INTO stories (source_id, source_story_id, title, source_url) VALUES (%s,'x','T','https://other.example/fiction/77/x/')",
                (source,),
            )
            assert repo.find_story_by_source_story_id(source, "77") is None
            conn.execute("DELETE FROM stories WHERE id = %s", (visible,))
            assert str(repo.find_story_by_source_story_id(source, "42")["id"]) == hidden
        conn.rollback()
