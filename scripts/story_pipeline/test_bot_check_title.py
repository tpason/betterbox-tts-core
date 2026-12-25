from unittest.mock import patch

import pytest

from scripts.story_pipeline import crawl_royalroad_chapters as rr
from story_db.story_pipeline_db import repository as repo

BOT_TITLE = "One moment — Royal Road is checking your connection"


@pytest.mark.parametrize("title", [BOT_TITLE, "Just a moment...", "Attention Required! | Cloudflare"])
def test_bot_check_titles_are_recognised(title):
    assert repo.is_bot_check_title(title)


@pytest.mark.parametrize("title", ["Just a Moment", "One Moment, Please", "Conduits", "", None])
def test_real_titles_pass(title):
    assert not repo.is_bot_check_title(title)


def test_upsert_refuses_before_touching_the_database():
    with patch.object(repo, "connect", side_effect=AssertionError("database used")):
        with pytest.raises(ValueError, match="Bot-check"):
            repo.upsert_story("royalroad", {"title": BOT_TITLE, "language": "en"})


@pytest.mark.parametrize("page", [f"<h1>{BOT_TITLE}</h1>", "<title>Just a moment...</title>"])
def test_royalroad_catalog_refuses_bot_check_page(page):
    with patch.object(rr, "fetch_html", return_value=page):
        with pytest.raises(RuntimeError, match="Cloudflare"):
            rr.parse_catalog("https://www.royalroad.com/fiction/1/some-story/")
