from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "scripts" / "story_pipeline"
for path in (ROOT, SCRIPT_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from auto_crawl_alternate_sources import (  # noqa: E402
    IDENTITY_THRESHOLD,
    StoryIdentity,
    build_metadata_slug_candidates,
    build_story_identity,
    extract_plot_phrases,
    has_new_chapters,
    identity_score,
    pick_best_candidate,
    slugify_ascii,
)

REGRESSOR_STORY = {
    "id": "1a1af87a-e85e-476f-87b7-1aeac2dadb1d",
    "title": "Truyện Người Hồi Quy Tu Chân",
    "display_title": "Truyện Người Hồi Quy Tu Chân",
    "title_en": "A Regressor's Tale of Cultivation",
    "title_ko": "회귀수선전",
    "title_zh": "回歸修仙傳",
    "author": "Tremendous",
    "description": (
        "Deputy Manager Seo Eun-hyun survives a deadly company workshop and a car crash, "
        "then wakes in a cultivation world with no spiritual roots. After 50 years as a mortal, "
        "he finally regresses and begins cultivation again."
    ),
    "metadata": {
        "slug": "a-regressors-tale-of-cultivation",
        "char_map_content": (
            "### Seo Eun-hyun\n"
            "- nam, anh ta\n"
            "### Tremendous\n"
            "- tác giả\n"
        ),
    },
}

LNPUB_REGRESSOR_CATALOG = {
    "title": "A Regressor's Tale of Cultivation",
    "description": (
        "Seo Eun-hyun, a deputy manager, dies in a company workshop car accident and isekais "
        "into a cultivation world without spiritual roots. Fifty years later as a mortal, he regresses."
    ),
    "url": "https://lightnovelpub.org/novel/a-regressors-tale-of-cultivation/",
}

FALSE_POSITIVE_CATALOG = {
    "title": "Regression Is Too Much",
    "description": (
        "A knight tires of endless regression loops in a dark fantasy dungeon. "
        "No office life, no cultivation sects, no spiritual roots."
    ),
    "url": "https://lightnovelpub.org/novel/regression-is-too-much/",
}


class AutoCrawlAlternateSourcesTest(unittest.TestCase):
    def test_build_metadata_slug_candidates_respects_active_providers(self) -> None:
        args = argparse.Namespace(
            direct_slug_candidates=True,
            providers=["royalroad"],
            _disabled_search_providers=set(),
        )
        self.assertEqual(build_metadata_slug_candidates(REGRESSOR_STORY, args), [])

        args_ln = argparse.Namespace(
            direct_slug_candidates=True,
            providers=["lightnovelpub"],
            _disabled_search_providers=set(),
        )
        out = build_metadata_slug_candidates(REGRESSOR_STORY, args_ln)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["source_code"], "lightnovelpub")
        self.assertIn("a-regressors-tale-of-cultivation", out[0]["url"])

    def test_slugify_strips_possessive_apostrophe(self) -> None:
        self.assertEqual(
            slugify_ascii("A Regressor's Tale of Cultivation"),
            "a-regressors-tale-of-cultivation",
        )
        self.assertNotEqual(
            slugify_ascii("A Regressor's Tale of Cultivation"),
            "a-regressor-s-tale-of-cultivation",
        )

    def test_build_story_identity_collects_multilang_titles_and_slug(self) -> None:
        identity = build_story_identity(REGRESSOR_STORY)
        self.assertIn("A Regressor's Tale of Cultivation", identity.titles)
        self.assertEqual(identity.slug, "a-regressors-tale-of-cultivation")
        self.assertIn("Seo Eun-hyun", identity.character_names)
        self.assertTrue(identity.plot_phrases)

    def test_extract_plot_phrases_from_synopsis(self) -> None:
        phrases = extract_plot_phrases(REGRESSOR_STORY["description"])
        joined = " ".join(phrases)
        self.assertIn("spiritual", joined)
        self.assertIn("regress", joined)

    def test_identity_score_regressor_lnpub_at_least_threshold(self) -> None:
        identity = build_story_identity(REGRESSOR_STORY)
        score = identity_score(
            catalog_title=LNPUB_REGRESSOR_CATALOG["title"],
            catalog_description=LNPUB_REGRESSOR_CATALOG["description"],
            catalog_url=LNPUB_REGRESSOR_CATALOG["url"],
            identity=identity,
        )
        self.assertGreaterEqual(score, IDENTITY_THRESHOLD)

    def test_identity_score_false_positive_below_threshold(self) -> None:
        identity = build_story_identity(REGRESSOR_STORY)
        score = identity_score(
            catalog_title=FALSE_POSITIVE_CATALOG["title"],
            catalog_description=FALSE_POSITIVE_CATALOG["description"],
            catalog_url=FALSE_POSITIVE_CATALOG["url"],
            identity=identity,
        )
        self.assertLess(score, IDENTITY_THRESHOLD)

    def test_pick_best_candidate_prefers_higher_chapter_count(self) -> None:
        inspected = [
            {
                "url": "https://freewebnovel.com/novel/a-regressors-tale-of-cultivation/",
                "identity_score": 0.82,
                "catalog_total_chapters": 782,
                "has_new_chapters": False,
            },
            {
                "url": "https://lightnovelpub.org/novel/a-regressors-tale-of-cultivation/",
                "identity_score": 0.78,
                "catalog_total_chapters": 862,
                "has_new_chapters": True,
            },
        ]
        best = pick_best_candidate(inspected, db_max_chapter=848)
        self.assertIsNotNone(best)
        assert best is not None
        self.assertEqual(best["catalog_total_chapters"], 862)
        self.assertIn("lightnovelpub", best["url"])

    def test_pick_best_candidate_returns_none_when_no_new_chapters(self) -> None:
        inspected = [
            {
                "url": "https://lightnovelpub.org/novel/a-regressors-tale-of-cultivation/",
                "identity_score": 0.80,
                "catalog_total_chapters": 848,
                "has_new_chapters": False,
            }
        ]
        self.assertIsNone(pick_best_candidate(inspected, db_max_chapter=848))

    def test_pick_best_candidate_selects_tail_unpolished_same_catalog_count(self) -> None:
        inspected = [
            {
                "url": "https://lightnovelpub.org/novel/a-regressors-tale-of-cultivation/",
                "identity_score": 0.80,
                "catalog_total_chapters": 848,
                "has_new_chapters": True,
            }
        ]
        best = pick_best_candidate(inspected, db_max_chapter=848)
        self.assertIsNotNone(best)
        assert best is not None
        self.assertEqual(best["catalog_total_chapters"], 848)
        self.assertTrue(best["has_new_chapters"])

    def test_has_new_chapters_when_catalog_exceeds_db_max(self) -> None:
        self.assertTrue(has_new_chapters(862, 848))
        self.assertFalse(has_new_chapters(848, 848))
        self.assertTrue(has_new_chapters(848, 848, tail_unpolished=840))


if __name__ == "__main__":
    unittest.main()
