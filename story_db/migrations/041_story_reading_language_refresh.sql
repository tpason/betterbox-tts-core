-- Classify stories by the language readers see, and count Vietnamese chapters running on from chapter 1.
-- Safe to re-run: only changed rows are written. The hourly analytics job executes this same file.
-- octet_length reads the stored size without decompressing chapter text, so a full pass stays cheap.
-- Translated and polished text is always Vietnamese. Raw text is in raw_language.
WITH readable AS (
    SELECT
        c.story_id,
        c.chapter_number,
        CASE
            WHEN octet_length(c.polished_text_content) > 0
              OR octet_length(c.translated_text_content) > 0 THEN 'vi'
            ELSE c.raw_language
        END AS shown_language
    FROM chapters c
    WHERE c.publish_status = 'published'
      AND (
        octet_length(c.polished_text_content) > 0
        OR octet_length(c.translated_text_content) > 0
        OR octet_length(c.raw_text_content) > 0
      )
),
numbered AS (
    SELECT
        story_id,
        chapter_number,
        shown_language,
        ROW_NUMBER() OVER (PARTITION BY story_id ORDER BY chapter_number) AS position,
        COUNT(*) FILTER (WHERE shown_language <> 'vi') OVER (
            PARTITION BY story_id ORDER BY chapter_number
        ) AS foreign_so_far
    FROM readable
    WHERE chapter_number >= 1
),
per_story AS (
    SELECT
        story_id,
        MAX(shown_language) FILTER (WHERE position = 1) AS reading_language,
        COUNT(*) FILTER (WHERE chapter_number = position AND foreign_so_far = 0)::int AS vi_contiguous
    FROM numbered
    GROUP BY story_id
)
UPDATE stories s
SET reading_language = p.reading_language,
    vi_contiguous_chapters = COALESCE(p.vi_contiguous, 0)
FROM stories base
LEFT JOIN per_story p ON p.story_id = base.id
WHERE s.id = base.id
  AND (
    s.reading_language IS DISTINCT FROM p.reading_language
    OR s.vi_contiguous_chapters <> COALESCE(p.vi_contiguous, 0)
  );
