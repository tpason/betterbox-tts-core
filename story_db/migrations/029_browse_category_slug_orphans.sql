-- Remove legacy source-tag categories whose slug came from ASCII-folded
-- Vietnamese names (e.g. Đô Thị → o-thi) after browse rows use slug-based upsert.

WITH merges(slug_orphan, slug_canonical) AS (
  VALUES
    ('o-thi', 'do-thi'),
    ('am-my', 'dam-my')
),
pairs AS (
  SELECT o.id AS orphan_id, c.id AS canonical_id
  FROM merges m
  JOIN categories o ON o.slug = m.slug_orphan
  JOIN categories c ON c.slug = m.slug_canonical
)
UPDATE story_categories sc
SET category_id = p.canonical_id
FROM pairs p
WHERE sc.category_id = p.orphan_id
  AND NOT EXISTS (
    SELECT 1
    FROM story_categories existing
    WHERE existing.story_id = sc.story_id
      AND existing.category_id = p.canonical_id
  );

WITH merges(slug_orphan, slug_canonical) AS (
  VALUES
    ('o-thi', 'do-thi'),
    ('am-my', 'dam-my')
),
pairs AS (
  SELECT o.id AS orphan_id, c.id AS canonical_id
  FROM merges m
  JOIN categories o ON o.slug = m.slug_orphan
  JOIN categories c ON c.slug = m.slug_canonical
)
DELETE FROM story_categories sc
USING pairs p
WHERE sc.category_id = p.orphan_id;

WITH merges(slug_orphan, slug_canonical) AS (
  VALUES
    ('o-thi', 'do-thi'),
    ('am-my', 'dam-my')
),
pairs AS (
  SELECT o.id AS orphan_id, c.id AS canonical_id
  FROM merges m
  JOIN categories o ON o.slug = m.slug_orphan
  JOIN categories c ON c.slug = m.slug_canonical
)
UPDATE stories s
SET primary_category_id = p.canonical_id
FROM pairs p
WHERE s.primary_category_id = p.orphan_id;

DELETE FROM categories
WHERE slug IN ('o-thi', 'am-my');
