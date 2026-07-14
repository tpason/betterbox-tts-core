-- Seed canonical browse genres and mark junk/source-tag categories excluded.
-- Reader browse should only use categories with metadata.kind = 'browse'
-- and is_excluded = FALSE.

-- 1) Seed browse allowlist
INSERT INTO categories (slug, name, normalized_name, language, is_excluded, metadata)
VALUES
  ('tien-hiep', 'Tiên Hiệp', 'tien hiep', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('huyen-huyen', 'Huyền Huyễn', 'huyen huyen', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('kiem-hiep', 'Kiếm Hiệp', 'kiem hiep', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('he-thong', 'Hệ Thống', 'he thong', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('vong-du', 'Võng Du', 'vong du', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('xuyen-khong', 'Xuyên Không', 'xuyen khong', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('xuyen-nhanh', 'Xuyên Nhanh', 'xuyen nhanh', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('trong-sinh', 'Trọng Sinh', 'trong sinh', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('mat-the', 'Mạt Thế', 'mat the', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('do-thi', 'Đô Thị', 'do thi', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('ngon-tinh', 'Ngôn Tình', 'ngon tinh', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('dam-my', 'Đam Mỹ', 'dam my', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('bach-hop', 'Bách Hợp', 'bach hop', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('khoa-huyen', 'Khoa Huyễn', 'khoa huyen', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('lich-su', 'Lịch Sử', 'lich su', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('quan-truong', 'Quan Trường', 'quan truong', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('light-novel', 'Light Novel', 'light novel', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('phuong-tay', 'Phương Tây', 'phuong tay', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('hai-huoc', 'Hài Hước', 'hai huoc', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('linh-di', 'Linh Dị', 'linh di', 'vi', FALSE, '{"kind":"browse"}'::jsonb),
  ('khac', 'Khác', 'khac', 'vi', FALSE, '{"kind":"browse"}'::jsonb)
ON CONFLICT (normalized_name) DO UPDATE SET
  slug = EXCLUDED.slug,
  name = EXCLUDED.name,
  language = COALESCE(EXCLUDED.language, categories.language),
  is_excluded = FALSE,
  metadata = COALESCE(categories.metadata, '{}'::jsonb) || '{"kind":"browse"}'::jsonb,
  updated_at = now();

-- Also upsert by slug if normalized_name conflict already used a different row
-- (no-op when seed above already matched). Ensure browse kind on known slugs:
UPDATE categories
SET
  is_excluded = FALSE,
  language = COALESCE(language, 'vi'),
  metadata = COALESCE(metadata, '{}'::jsonb) || '{"kind":"browse"}'::jsonb,
  updated_at = now()
WHERE slug IN (
  'tien-hiep', 'huyen-huyen', 'kiem-hiep', 'he-thong', 'vong-du',
  'xuyen-khong', 'xuyen-nhanh', 'trong-sinh', 'mat-the', 'do-thi',
  'ngon-tinh', 'dam-my', 'bach-hop', 'khoa-huyen', 'lich-su',
  'quan-truong', 'light-novel', 'phuong-tay', 'hai-huoc', 'linh-di', 'khac'
);

-- 2) Mark non-browse categories as excluded source tags
UPDATE categories
SET
  is_excluded = TRUE,
  metadata = COALESCE(metadata, '{}'::jsonb) || '{"kind":"source_tag"}'::jsonb,
  updated_at = now()
WHERE COALESCE(metadata->>'kind', '') IS DISTINCT FROM 'browse'
  AND slug NOT IN (
    'tien-hiep', 'huyen-huyen', 'kiem-hiep', 'he-thong', 'vong-du',
    'xuyen-khong', 'xuyen-nhanh', 'trong-sinh', 'mat-the', 'do-thi',
    'ngon-tinh', 'dam-my', 'bach-hop', 'khoa-huyen', 'lich-su',
    'quan-truong', 'light-novel', 'phuong-tay', 'hai-huoc', 'linh-di', 'khac'
  );

-- 3) Explicit junk patterns (N Chapters, meta tags)
UPDATE categories
SET
  is_excluded = TRUE,
  metadata = COALESCE(metadata, '{}'::jsonb) || '{"kind":"source_tag","junk":true}'::jsonb,
  updated_at = now()
WHERE slug ~ '^[0-9]+-chapters$'
   OR normalized_name IN (
     'original', 'english', 'royal road', 'ongoing', 'completed', 'complete',
     'fan fiction', 'fanfiction', 'hiatus', 'dropped'
   );
