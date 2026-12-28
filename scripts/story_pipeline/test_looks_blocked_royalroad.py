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


def test_full_chapter_with_game_wording_not_blocked():
  prose = "He walked on through the quiet valley. " * 100
  assert not looks_blocked(prose + "He could earn points and unlock for free. " + "Then he left. " * 30)
  assert not looks_blocked_royalroad(prose + "You have 0 points. " + "Then he left. " * 30)
  assert not looks_blocked(prose + "Hắn dùng linh thạch để tu luyện. " + "Hắn rời đi. " * 30, extra_patterns=("dùng linh thạch",))
  assert looks_blocked("Earn points to continue.")


def test_long_preview_with_chapter_gate_still_blocked():
  prose = "He walked on through the quiet valley. " * 100
  assert looks_blocked(prose + "This chapter is locked.")
  assert looks_blocked_royalroad(prose + "This chapter is locked.")
  assert looks_blocked(prose + "Please log in to continue.")
