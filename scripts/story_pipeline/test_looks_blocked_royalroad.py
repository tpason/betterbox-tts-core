from scripts.story_pipeline.crawl_utils import looks_blocked, looks_blocked_royalroad


def test_royalroad_classes_locked_in_not_blocked():
  text = "Phase Two complete. All transformations stabilized. Classes locked in."
  assert not looks_blocked_royalroad(text)
  assert not looks_blocked(text)


def test_unlocked_and_locked_on_not_blocked():
  assert not looks_blocked("Luoyang was as empty as an unlocked house.")
  assert not looks_blocked("Soon, he locked on one of the treasures.")


def test_chapter_locked_still_blocked():
  text = "This chapter is locked. Please log in to continue reading."
  assert looks_blocked(text)
  assert looks_blocked_royalroad(text)


def test_royalroad_real_paywall_still_blocked():
  text = "This chapter is locked. Please log in to continue reading."
  assert looks_blocked_royalroad(text)
