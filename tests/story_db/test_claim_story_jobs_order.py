from story_db.story_pipeline_db.repository import (
    RANK_TIER_SIZE,
    STORY_PRIORITY_ORDER_SQL,
    _CLAIM_ORDER_SQL,
    effective_story_rank,
    rank_tier,
    story_priority_order_sql,
    story_priority_sort_key,
)


def test_claim_order_sql_newest_story_prefers_recent_stories():
    sql = _CLAIM_ORDER_SQL["newest_story"]
    assert "s.created_at DESC" in sql
    assert "j.created_at ASC" in sql


def test_claim_order_sql_fifo_is_legacy_oldest_first():
    sql = _CLAIM_ORDER_SQL["fifo"]
    assert sql == "j.priority, j.created_at ASC"


def test_claim_order_sql_non_vi_first_prioritizes_foreign_sources():
    sql = _CLAIM_ORDER_SQL["non_vi_first"]
    assert "royalroad" in sql
    assert "wattpad_vn" not in sql  # VI sources defer via ELSE branch
    assert "s.created_at DESC" in sql
    assert "'en'" in sql or "'zh'" in sql


def test_claim_order_sql_non_vi_rank_tier_buckets_by_rank():
    sql = _CLAIM_ORDER_SQL["non_vi_rank_tier"]
    assert "royalroad" in sql
    assert f"/ {RANK_TIER_SIZE}" in sql
    assert "reader_rank" in sql
    assert "rank_position" in sql
    assert "reader_score" in sql
    assert "j.source_code ASC" in sql
    assert "chapter_number" in sql


def test_story_priority_order_sql_prefers_non_vi_and_rank_tiers():
    assert "src.code" in STORY_PRIORITY_ORDER_SQL
    assert f"/ {RANK_TIER_SIZE}" in STORY_PRIORITY_ORDER_SQL
    assert "reader_rank" in STORY_PRIORITY_ORDER_SQL
    assert "rank_position" in STORY_PRIORITY_ORDER_SQL
    assert "reader_score" in STORY_PRIORITY_ORDER_SQL


def test_effective_story_rank_prefers_reader_rank():
    assert effective_story_rank(rank_position=2, reader_rank=15) == 15
    assert effective_story_rank(rank_position=2, reader_rank=None) == 2
    assert effective_story_rank(rank_position=None, reader_rank=5) == 5
    assert effective_story_rank(rank_position=0, reader_rank=0) is None


def test_rank_tier_groups_top_three():
    assert rank_tier(1) == 0
    assert rank_tier(3) == 0
    assert rank_tier(4) == 1
    assert rank_tier(6) == 1
    assert rank_tier(None) > rank_tier(100)


def test_story_priority_sort_key_orders_non_vi_before_vi_at_same_rank():
    non_vi = story_priority_sort_key(source_code="royalroad", rank_position=2)
    vi = story_priority_sort_key(source_code="truyenfull_today", rank_position=2)
    assert non_vi < vi


def test_story_priority_sort_key_prefer_vi_orders_vi_before_non_vi():
    non_vi = story_priority_sort_key(source_code="royalroad", rank_position=2, prefer_vi=True)
    vi = story_priority_sort_key(source_code="truyenfull_today", rank_position=2, prefer_vi=True)
    assert vi < non_vi


def test_story_priority_order_sql_prefer_vi_inverts_language_bucket():
    non_vi_sql = story_priority_order_sql(prefer_vi=False)
    vi_sql = story_priority_order_sql(prefer_vi=True)
    assert non_vi_sql != vi_sql
    assert non_vi_sql == STORY_PRIORITY_ORDER_SQL
    # Non-VI source codes get bucket 0 (first) by default, bucket 1 when prefer_vi.
    assert "THEN 0" in non_vi_sql.split("ELSE", 1)[0]
    assert "THEN 1" in vi_sql.split("ELSE", 1)[0]
    assert "royalroad" in vi_sql
    assert "truyenfull_today" not in vi_sql  # VI via ELSE branch


def test_story_priority_sort_key_prefers_reader_rank_over_crawl_rank():
    crawl_first = story_priority_sort_key(source_code="royalroad", rank_position=2, reader_rank=20)
    reader_first = story_priority_sort_key(source_code="royalroad", rank_position=20, reader_rank=2)
    assert reader_first < crawl_first


def test_claim_active_stories_sql_interpolates_priority_order():
    """Regression: ORDER BY must not pass literal {STORY_PRIORITY_ORDER_SQL} to Postgres."""
    from story_db.story_pipeline_db import repository as repo

    rows = repo.claim_active_stories(
        worker_id="pytest-claim-active-stories",
        limit=1,
        claim_ttl_minutes=1,
        finished_cooldown_minutes=0,
        host_unavailable_reprobe_hours=12,
    )
    assert isinstance(rows, list)
    for row in rows:
        repo.release_story_claim(row["id"], worker_id="pytest-claim-active-stories", status="test")


def test_claim_active_stories_reprobe_zero_does_not_exclude_unavailable():
    """reprobe_hours=0 must keep source_host_unavailable stories claimable."""
    import inspect

    from story_db.story_pipeline_db import repository as repo

    source = inspect.getsource(repo.claim_active_stories)
    assert "source_host_unavailable_at" in source
    assert "host_unavailable_reprobe_hours" in source
    # 0 disables exclusion via first OR branch (%s = 0)
    rows = repo.claim_active_stories(
        worker_id="pytest-claim-reprobe-zero",
        source_codes=["truyenfull_today"],
        only_incomplete=True,
        limit=1,
        claim_ttl_minutes=1,
        finished_cooldown_minutes=0,
        host_unavailable_reprobe_hours=0,
    )
    assert isinstance(rows, list)
    for row in rows:
        repo.release_story_claim(row["id"], worker_id="pytest-claim-reprobe-zero", status="test")
