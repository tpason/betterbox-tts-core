from scripts.story_pipeline.recompute_unified_rank import (
    blend_score,
    content_points,
    is_junk_title,
    source_percentile,
)


def test_junk_title_detects_rr_captcha():
    assert is_junk_title("One moment — Royal Road is checking your connection")
    assert is_junk_title("here")
    assert not is_junk_title("Voidwalker - A LitRPG Adventure")


def test_source_percentile_best_is_100():
    assert source_percentile(1, 100) == 100.0
    assert source_percentile(51, 100) == 50.0


def test_content_and_blend_prefer_ready_stories():
    empty = content_points(raw=0, polished=0, audio=0)
    ready = content_points(raw=100, polished=100, audio=10)
    assert ready > empty
    hot = blend_score(source_hot=90, content=ready, reader=10, junk=False, raw=100)
    junk = blend_score(source_hot=90, content=ready, reader=10, junk=True, raw=100)
    assert hot > junk
    # Polished book with captcha title should not be buried
    soft = blend_score(
        source_hot=0, content=ready, reader=0, junk=True, raw=200, polished=180
    )
    hard = blend_score(
        source_hot=0, content=0, reader=0, junk=True, raw=5, polished=0
    )
    assert soft > hard
