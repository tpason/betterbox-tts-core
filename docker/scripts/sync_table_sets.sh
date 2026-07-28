# Shared table sets for sync_public_stack.sh (sourced, not executed).
# CONTENT = local authority (push → VPS). READER = VPS authority (pull → local).
# SKIP: story_jobs, admin_*, pipeline_runs (never synced).

CONTENT_TABLES="
sources
categories
stories
story_categories
chapters
chapter_audio_segments
chapter_quality_reports
story_source_rank_snapshots
"

READER_TABLES="
reader_users
reader_sessions
reader_preferences
reader_bookmarks
reader_paragraph_bookmarks
reader_reading_progress
reader_reading_sessions
reader_story_follows
reader_user_blocks
reader_skill_casts
reader_push_subscriptions
reader_email_tokens
reader_email_preferences
reader_email_throttle
reader_site_announcements
chapter_comments
comment_reports
story_ratings
story_reading_daily
"
