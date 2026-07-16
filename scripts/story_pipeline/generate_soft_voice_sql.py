#!/usr/bin/env python3
"""Generate PostgreSQL bulk REPLACE for Regressor soft-voice surfaces.

Faster than per-chapter Python mop when applying many calque fixes.

Default preset ``calques`` = hotspot word-by-word terms only (safe/fast).
Use ``--preset pack`` for full soft_voice_surfaces.json (heavier).

  # Generate + apply (wrapper):
  bash scripts/run_regressor_soft_voice_sql.sh
  PRESET=pack FROM_CH=1 TO_CH=80 bash scripts/run_regressor_soft_voice_sql.sh
  DRY=1 bash scripts/run_regressor_soft_voice_sql.sh

  # Or manually:
  PYTHONPATH=. viterbox/venv/bin/python scripts/story_pipeline/generate_soft_voice_sql.py \\
    --preset calques > scripts/story_pipeline/sql/regressor_soft_voice_calques.sql
  PGPASSWORD=betterbox psql -h 127.0.0.1 -p 54329 -U betterbox -d betterbox_story \\
    -f scripts/story_pipeline/sql/regressor_soft_voice_calques.sql
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "story_data" / "seed_glossaries" / "soft_voice_surfaces.json"
DEFAULT_STORY = "1a1af87a-e85e-476f-87b7-1aeac2dadb1d"

# High-impact word-by-word calques (prefer over full pack when mopping hotspots).
CALQUE_PRESET: list[tuple[str, str]] = [
    ("đẳng cấp nhất cấp thấp", "nhất phẩm hạ"),
    ("đẳng cấp nhất phẩm", "nhất phẩm"),
    ("đẳng cấp nhất", "nhất phẩm"),
    ("người thiên hạ đệ nhất nhân", "thiên hạ đệ nhất nhân"),
    ("mạnh nhất dưới trời", "thiên hạ đệ nhất nhân"),
    ("đạo nhân luyện hạch", "tu sĩ Kim Đan"),
    ("Hình Thành Hồn Cốt Tu Sĩ", "tu sĩ Kim Đan"),
    ("Hình Thành Hạch", "Kim Đan"),
    ("Hạch Hành Tu Sĩ", "tu sĩ Kim Đan"),
    ("luyện hạch", "Kim Đan"),
    ("Thế Giới Tối Cao", "Cực Cảnh"),
    ("thế giới tối cao", "Cực Cảnh"),
    ("Pinnacle Realm", "Cực Cảnh"),
    ("mỉm cười đắng đót", "mỉm cười đắng"),
    ("nụ cười đắng đót", "nụ cười đắng"),
    ("đắng đót", "đắng"),
    ("ý thức không gian", "thần thức không gian"),
    ("năng lượng kiếm", "kiếm khí"),
    ("năng lượng tinh thần", "tinh thần lực"),
    ("năng lượng linh", "linh khí"),
    ("nhiều kiếp đầu thai", "nhiều lần hồi quy"),
    ("kiếp đầu thai", "lần hồi quy"),
    ("Võ Lâm Yanguo", "Võ Lâm nước Yan"),
    ("Thiên Chiến Sĩ", "Thiên Võ Giả"),
    # Prefer-tier (safe only — do NOT map "thế giới của kiếm", breaks "Thế giới của Kiếm Ty")
    ("tu sĩ cấp thấp", "tu sĩ tầng thấp"),
    ("Thuật Phá Sơn. Động 19. Vang Sơn, Đáp Thung.", "Đoạn Sơn Kiếm Pháp. Thức thứ mười chín: Sơn Minh Cốc Ứng."),
    ("Vang Sơn, Đáp Thung", "Sơn Minh Cốc Ứng"),
    ("Núi vang, thung lũng đáp lại", "Sơn Minh Cốc Ứng"),
    ("Thuật Phá Sơn", "Đoạn Sơn Kiếm Pháp"),
    ("Phương Pháp Dao Mạch, Động 9, Núi Rồng.", "Đoạn Mạch Đao Pháp, Thức thứ chín: Long Khâu."),
    ("Phương Pháp Dao Mạch, Động 9, Núi Rồng", "Đoạn Mạch Đao Pháp, Thức thứ chín: Long Khâu"),
    ("Phương Pháp Dao Mạch", "Đoạn Mạch Đao Pháp"),
    ("Công Pháp Dao Mạch Hủy", "Đoạn Mạch Đao Pháp"),
    ("Công Pháp Dao Mạch", "Đoạn Mạch Đao Pháp"),
    ("Phá Mạch Kiếm Pháp", "Đoạn Mạch Đao Pháp"),
    ("Thuật Kiếm Phá Mạch", "Đoạn Mạch Đao Pháp"),
    ("Phá Mạch, Bước Thứ Tư, Gió Núi.", "Đoạn Mạch Đao Pháp, Thức thứ tư: Sơn Phong."),
    ("Phá Mạch, Bước Thứ Tư, Gió Núi", "Đoạn Mạch Đao Pháp, Thức thứ tư: Sơn Phong"),
    ("Lưỡi Dao Cắt Mạch, Gió Núi", "Đoạn Mạch Đao Pháp, Sơn Phong"),
    ("Lưỡi Dao Đoạn Mạch, Long Khâu", "Đoạn Mạch Đao Pháp, Long Khâu"),
    ("Đoạn Mạch Đao Pháp. Gió Núi.", "Đoạn Mạch Đao Pháp. Sơn Phong."),
    ('với "Gió Núi."', 'với "Sơn Phong."'),
    ("Đòn đâm của Gió Núi", "Đòn đâm của Sơn Phong"),
    ("Thuật Đoạn Sơn. Động 20. Chín Núi Tám Biển.", "Đoạn Sơn Kiếm Pháp. Thức thứ hai mươi: Cửu Sơn Bát Hải."),
    ("Thuật Đoạn Sơn. Động 20. Chín Núi Tám Biển", "Đoạn Sơn Kiếm Pháp. Thức thứ hai mươi: Cửu Sơn Bát Hải"),
    ("Chín Núi Tám Biển", "Cửu Sơn Bát Hải"),
    ("Chín Núi, Tám Biển", "Cửu Sơn Bát Hải"),
    ("Thuật Đoạn Sơn", "Đoạn Sơn Kiếm Pháp"),
    ("vươn lên đến thế giới tiếp theo", "vươn lên đến cảnh giới tiếp theo"),
    ("bước vào thế giới tiếp theo", "bước vào cảnh giới tiếp theo"),
    ("dẫn đến thế giới tiếp theo", "dẫn đến cảnh giới tiếp theo"),
    ("thế giới tiếp theo", "cảnh giới tiếp theo"),
    ("thoát khỏi vị trí hàng đầu", "thoát khỏi bậc nhất lưu"),
    ("võ giả hàng đầu", "võ giả nhất lưu"),
    ("võ sĩ hàng đầu", "võ sĩ nhất lưu"),
    ("đỉnh cao và hàng đầu", "đỉnh phong và nhất lưu"),
    ("hàng đầu và đỉnh cao", "nhất lưu và đỉnh phong"),
    ("môn võ thân thể", "môn võ luyện thể"),
    ("võ thân thể", "võ luyện thể"),
    ("Bước Mạo Núi", "Việt Nhạc Bộ"),
    ("bước mạo núi", "Việt Nhạc Bộ"),
    ("Bước Qua Đỉnh", "Việt Nhạc Bộ"),
    ("Bước Qua Núi Thật", "Việt Nhạc Bộ"),
    ("Bước Núi Thần", "Việt Nhạc Bộ"),
    ("tu sĩ luyện khôi hình", "tu sĩ Kim Đan"),
    ("luyện khôi hình", "Kim Đan"),
    ("khôi hình", "Kim Đan"),
    ("đạt được chất thần", "đạt được linh tính"),
    ("chất thần linh", "linh tính"),
    ("chất thần", "linh tính"),
    ("thoát khỏi mệnh số trời định", "thoát khỏi thiên mệnh"),
    ("mệnh số trời định", "thiên mệnh"),
    ("lấy dụng cụ anh ta tế", "lấy dụng cụ y tế"),
    ("đạo sĩ luyện hình cốt", "đạo sĩ Kim Đan"),
    ("luyện hình cốt", "Kim Đan"),
    ("tu sĩ hóa cốt", "tu sĩ Kim Đan"),
    ("hóa cốt", "Kim Đan"),
    ("tu sĩ Cốt Hành", "tu sĩ Kim Đan"),
    ("Cốt Hành", "Kim Đan"),
    ("tu sĩ Khí Xưởng", "tu sĩ Trúc Cơ"),
    ("Khí Xưởng", "Trúc Cơ"),
    ("giai đoạn Cốt Khí", "cảnh giới Kim Đan"),
    ("Cốt Khí", "Kim Đan"),
    ("Giai Đoạn Tinh Khí", "cảnh giới Luyện Khí"),
    ("giai đoạn Tinh Khí", "cảnh giới Luyện Khí"),
    ("đạo sĩ Tinh Khí", "đạo sĩ Luyện Khí"),
    ("tu sĩ Giai Đoạn Tinh Khí", "tu sĩ Luyện Khí"),
    ("tu sĩ luyện hóa tinh khí", "tu sĩ Luyện Khí"),
    ("Tinh Khí Tinh luyện", "Luyện Khí"),
    ("Tinh Khí cấp", "Luyện Khí Tầng"),
    ("của Tinh Khí", "của Luyện Khí"),
    ("là Tinh Khí", "là Luyện Khí"),
    ("gọi là Tinh Khí", "gọi là Luyện Khí"),
    ("Tinh Khí.", "Luyện Khí."),
    ("Tinh Khí!", "Luyện Khí!"),
    ("công pháp Tinh Khí", "công pháp Luyện Khí"),
    ("tinh khí 4 sao", "Luyện Khí 4 sao"),
    ("tinh khí 1, 2, 3 sao", "Luyện Khí 1, 2, 3 sao"),
    ("chữ 'tinh khí'", "chữ 'Luyện Khí'"),
    ("Gang linh khí", "Cương Khí"),
    ("Gang Linh Khí", "Cương Khí"),
    ("Gang Khí", "Cương Khí"),
    ("kiếm Gang Tiếu", "Kiếm Cương"),
    ("Kiếm Gang Tiếu", "Kiếm Cương"),
    ("Gang Tiếu", "Kiếm Cương"),
    ("việc vượt qua võ công mà tôi theo đuổi suốt đời trong thế Võ Lâm", "việc siêu việt võ đạo Võ Lâm mà tôi theo đuổi suốt đời"),
    ("kết quả của việc vượt qua võ công", "kết quả của việc siêu việt võ đạo"),
    ("vượt qua võ công", "siêu việt võ đạo"),
    ("thế giới Ngũ Năng Hợp Nguyên", "cảnh giới Ngũ Khí Hướng Nguyên"),
    ("thế giới Ngũ Năng", "cảnh giới Ngũ Khí Hướng Nguyên"),
    ("thế giới Ngũ Khí Triều Nguyên", "cảnh giới Ngũ Khí Hướng Nguyên"),
    ("thế giới Ngũ Khí Hướng Nguyên", "cảnh giới Ngũ Khí Hướng Nguyên"),
    ("thế giới Tam Hoa Tụ Đỉnh", "cảnh giới Tam Hoa Tụ Đỉnh"),
    ("thế giới Tam Hoa tụ hội", "cảnh giới Tam Hoa Tụ Đỉnh"),
    ("thế giới Tam Hoa Tụ đỉnh", "cảnh giới Tam Hoa Tụ Đỉnh"),
    ("thế giới vượt qua Ngũ Khí Hướng Nguyên", "cảnh giới vượt qua Ngũ Khí Hướng Nguyên"),
    ("thế giới của đỉnh cao", "cảnh giới đỉnh cao"),
    ("Thế giới sử dụng Cương Khí Nén Cầu", "Cảnh giới dùng Cương Khí Nén Cầu"),
    ("Ký Ức Tu Tiên và Hết Sức Võ Công", "Việt Tu Cùng Võ Lục"),
    ("Ký ức tu tiên và hết sức võ công", "Việt Tu Cùng Võ Lục"),
    ("Ký Ức Tu Tiên và Hết Sức Võ Thuật", "Việt Tu Cùng Võ Lục"),
    ("Ký Ức Tu Tiên và Hết Hồn Võ Pháp", "Việt Tu Cùng Võ Lục"),
    ("Ký Ức Tu Tiên và Hết Môn Võ Thuật", "Việt Tu Cùng Võ Lục"),
    ("'Ký Ức Tu Tiên' và 'Hết Sức Võ Công'", "Việt Tu Cùng Võ Lục"),
    ("Ký Ức Tu Tiên", "Việt Tu Cùng Võ Lục"),
    ("Hết Sức Võ Công", "Cùng Võ"),
    ("Hết Sức Võ Thuật", "Cùng Võ"),
    ("Hết Hồn Võ Pháp", "Cùng Võ"),
    ("Hết Môn Võ Thuật", "Cùng Võ"),
    ("Kỷ Lục Nhìn Thấy Tu Đạo và Vượt Qua Võ Thuật", "Điều Tu Việt Võ Lục"),
    ("quái vật cực hạn", "Cực Hạn Quái"),
    ("Quái vật cực hạn", "Cực Hạn Quái"),
    ("gia tộc thiên sứ của các tu sĩ", "tiên tộc của các tu sĩ"),
    ("gia tộc thiên sứ", "tiên tộc"),
    ("Phương Pháp Dao Mổ Núi Nhập Sơn", "Đoạn Sơn Kiếm Pháp, Nhập Sơn"),
    ("Phương Pháp Dao Mổ Xuyên Mạch Gió Núi", "Đoạn Mạch Đao Pháp, Sơn Phong"),
    ("Phương Pháp Kiếm Mạch Cắt Mở Núi", "Đoạn Sơn Kiếm Pháp"),
    ("Cắt Mạch, Núi Rồng", "Đoạn Mạch, Long Khâu"),
    ("Núi Rồng", "Long Khâu"),
    ("Thứ mười tám Hưởng Cốc Vù!", "Thức thứ mười tám: Hưởng Cốc!"),
    ("Hưởng Cốc Vù!", "Hưởng Cốc!"),
    ("Hưởng Cốc Vù", "Hưởng Cốc"),
    ("Hưởng Cố", "Hưởng Cốc"),
    ("Thung Lũng Vang Dội!", "Hưởng Cốc!"),
    ("Thung Lũng Vang Dội", "Hưởng Cốc"),
    ("Bước thứ tám, Tiếng Gào Thanh Sơn", "Thức thứ tám: Sơn Khiếu"),
    ("Tiếng Gào Thanh Sơn", "Sơn Khiếu"),
    ("Văn cảnh xung quanh", "Địa thế xung quanh"),
    ("văn cảnh xung quanh", "địa thế xung quanh"),
    ("Thứ mười bảy Biến Hóa Núi Rừng Bùng, Đùng Đùng!", "Thức thứ chín: Sơn Thủy Họa!"),
    ("Biến Hóa Núi Rừng Bùng", "Sơn Thủy Họa"),
    ("Biến Hóa Núi Rừng", "Sơn Thủy Họa"),
    ("Biến Hóa Núi Thung", "Sơn Thủy Họa"),
    ("Tranh Sơn Thủy", "Sơn Thủy Họa"),
    ("Thứ mười hai Chín Ánh Sáng Nổi Lên Núi", "Thức thứ mười hai: Thập Nhị Quang Nhật Xuất Phong"),
    ("Chín Ánh Sáng Nổi Lên Núi", "Thập Nhị Quang Nhật Xuất Phong"),
    ("Mười Hai Ánh Sáng Mọc Núi", "Thập Nhị Quang Nhật Xuất Phong"),
    ("Mười Hai Ánh Sáng Nổi Lên Núi", "Thập Nhị Quang Nhật Xuất Phong"),
    # --- technique mop wave ---
    ('Động Tác Đầu Tiên', 'Thức thứ nhất'),
    ('Động tác đầu tiên', 'Thức thứ nhất'),
    ('Động Tác Thứ', 'Thức thứ'),
    ('Động tác thứ', 'Thức thứ'),
    ('Động thứ', 'Thức thứ'),
    ('Bước Thứ', 'Thức thứ'),
    ('Công pháp Phá Sơn', 'Đoạn Sơn Kiếm Pháp'),
    ('Công Pháp Phá Sơn', 'Đoạn Sơn Kiếm Pháp'),
    ('hai mươi động tác Đoạn Sơn Kiếm Pháp', 'hai mươi thức Đoạn Sơn Kiếm Pháp'),
    ('hai mươi động tác Công pháp Phá Sơn', 'hai mươi thức Đoạn Sơn Kiếm Pháp'),
    ('Bước Qua Núi', 'Việt Nhạc'),
    ('Dòng Núi', 'Lưu Lăng'),
    ('Hư Cốc', 'U Cốc'),
    ('Thung lũng hẻo lánh', 'U Cốc'),
    ('Thung Lũng Hẻo Lánh', 'U Cốc'),
    ('Sâu Núi', 'Thâm Sơn'),
    ('Tranh Phong Cảnh', 'Sơn Thủy Họa'),
    ('động thứ chín, Phong Cảnh', 'Thức thứ chín: Sơn Thủy Họa'),
    ('Phong Cảnh', 'Sơn Thủy Họa'),
    ('Chín Ánh Sáng Nổi Trên Núi', 'Thập Nhị Quang Nhật Xuất Phong'),
    ('Vui Sướng Cùng Núi Non', 'Sơn Nhạc Chi Hỷ'),
    ('Vui Sướng Núi', 'Sơn Nhạc Chi Hỷ'),
    ('Tâm Thiên Khí Sơn', 'Khí Sơn Tâm Thiên'),
    ('Núi Mênh Mông', 'Trùng Sơn'),
    ('Núi vọng âm, Thung lũng đáp lại', 'Sơn Minh Cốc Ứng'),
    ('Núi vọng âm', 'Sơn Minh Cốc Ứng'),
    ('Thiên Hồ Sư', 'Thiên Hồ'),
    ('Khí Pháp Mạch Rồng', 'Long Mạch Khí Công'),
    ('Phương Pháp Khí Mạch Rồng', 'Long Mạch Khí Công'),
    ('Công Pháp Khí Mạch Rồng', 'Long Mạch Khí Công'),
    ('Vương Quốc Ngũ Năng', 'cảnh giới Ngũ Khí Hướng Nguyên'),
    ('Kỹ Thuật Tu Luyện Vượt Trội và Tiêu Hết Võ Thuật', 'Việt Tu Cùng Võ Lục'),
    ('Văn Bước Qua Tu Chân và Hết Hồn Võ Thuật', 'Việt Tu Cùng Võ Lục'),
    ('Kinh Văn Nhìn Thấu Tu Chân và Vượt Qua Võ Thuật', 'Điều Tu Việt Võ Lục'),
    ('Nhìn Thấu Tu Chân và vượt qua võ thuật', 'Điều Tu Việt Võ Lục'),
    ('Công pháp Nhìn Thấu Tu Chân và vượt qua võ thuật', 'Điều Tu Việt Võ Lục'),
    ('Bát Thức, Hư Cốc', 'Thức thứ tám: U Cốc'),
    ('Tứ Thức, Lưu Lăng', 'Thức thứ tư: Lưu Lăng'),
    ('Tứ Thức, Dòng Núi', 'Thức thứ tư: Lưu Lăng'),
    ('Lưỡi Dao Đoạn Mạch', 'Đoạn Mạch Đao Pháp'),
    ('Lưỡi Dao Cắt Mạch', 'Đoạn Mạch Đao Pháp'),
    ('Võ thuật Sơn Vương', 'Sơn Quân Võ'),
    ('Thăng Tĩnh Mạch', 'Đăng Mạch'),

    ('Bạch Đại', 'Thái Bạch'),
    ('Đoạn Sơn Ma Đao Lối', 'Đoạn Sơn Kiếm Pháp'),
    ('Dãy Núi Lững Lờ', 'Lưu Lăng'),
    ('Dãy Núi Thoát Lũ', 'Lưu Lăng'),
    ('Thức thứ sáu. Sơn Hổ', 'Thức thứ sáu: Kỳ Thạch'),
    ('Thức thứ sáu. Sơn Hổ.', 'Thức thứ sáu: Kỳ Thạch.'),

]


def _sql_str(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _sql_regex(s: str) -> str:
    # Case-insensitive literal match (pack already stores exact VI forms).
    return _sql_str(re.escape(s))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--story-id", default=DEFAULT_STORY)
    ap.add_argument("--from-chapter", type=int, default=1)
    ap.add_argument("--to-chapter", type=int, default=9999)
    ap.add_argument(
        "--preset",
        choices=("calques", "pack"),
        default="calques",
        help="calques=hotspot EN calques only (default, safe/fast); pack=all soft_voice surfaces",
    )
    ap.add_argument(
        "--min-len",
        type=int,
        default=4,
        help="Skip very short surfaces when --preset pack (avoid Manager/Chief hazards)",
    )
    ap.add_argument("--include-en-titles", action="store_true")
    ap.add_argument(
        "--verify-only",
        action="store_true",
        help="Emit SELECT preview (hits + sample snippets) instead of UPDATE",
    )
    args = ap.parse_args()

    pack = json.loads(PACK.read_text(encoding="utf-8"))
    pairs: list[tuple[str, str]] = []

    if args.preset == "calques":
        pairs = list(CALQUE_PRESET)
    else:
        sources = list(pack.get("surface_fixes") or [])
        if args.include_en_titles:
            sources = list(pack.get("title_fixes") or []) + sources

        seen_from: set[str] = set()
        for item in sources:
            frm = str(item.get("from") or "").strip()
            to = str(item.get("to") or "").strip()
            if not frm or not to or frm == to:
                continue
            if len(frm) < args.min_len:
                continue
            # Prefer Vietnamese / multi-word calques; skip bare ASCII office titles unless opted in
            if not args.include_en_titles and frm.isascii() and " " not in frm and len(frm) < 12:
                continue
            # Bare "đầu thai" is too broad — keep only longer collocations unless pack skip
            if frm.casefold() == "đầu thai":
                continue
            key = frm.casefold()
            if key in seen_from:
                continue
            seen_from.add(key)
            pairs.append((frm, to))

    # Longest-first so "đẳng cấp nhất cấp thấp" wins over "đẳng cấp nhất"
    pairs.sort(key=lambda x: len(x[0]), reverse=True)

    # Safety: never emit global Thượng Giới → Cực Cảnh (Upper Realm chapters would break)
    banned = [(a, b) for a, b in pairs if a.casefold() == "thượng giới" and "cực cảnh" in b.casefold()]
    if banned:
        print("-- REFUSING: Thượng Giới→Cực Cảnh global replace is unsafe", file=sys.stderr)
        return 2
    pairs = [(a, b) for a, b in pairs if not (a.casefold() == "thượng giới")]

    print(f"-- Generated from {PACK.relative_to(ROOT)} v{pack.get('version')}")
    print(f"-- Soft-voice bulk mop for story {args.story_id} ch{args.from_chapter}-{args.to_chapter}")
    print(f"-- Surfaces: {len(pairs)} (longest-first, case-insensitive) preset={args.preset}")
    print(f"-- Mode: {'VERIFY' if args.verify_only else 'UPDATE'}")
    print()

    if args.verify_only:
        print("-- Preview: hit counts + up to 3 samples per term (ROLLBACK at end)")
        print("BEGIN;")
        for frm, to in pairs:
            print(
                f"""
SELECT {_sql_str(frm)} AS from_term, {_sql_str(to)} AS to_term,
       count(*) AS chapter_hits,
       coalesce(string_agg(chapter_number::text, ',' ORDER BY chapter_number), '') AS chapters
FROM chapters
WHERE story_id = {_sql_str(args.story_id)}::uuid
  AND is_polished = TRUE
  AND polished_text_content IS NOT NULL
  AND chapter_number BETWEEN {args.from_chapter} AND {args.to_chapter}
  AND polished_text_content ~* {_sql_regex(frm)};

SELECT chapter_number,
       substr(
         polished_text_content,
         greatest(1, position(lower({_sql_str(frm)}) in lower(polished_text_content)) - 40),
         120
       ) AS sample
FROM chapters
WHERE story_id = {_sql_str(args.story_id)}::uuid
  AND is_polished = TRUE
  AND polished_text_content ~* {_sql_regex(frm)}
  AND chapter_number BETWEEN {args.from_chapter} AND {args.to_chapter}
ORDER BY chapter_number
LIMIT 3;
"""
            )
        print("ROLLBACK;")
        return 0

    expr = "polished_text_content"
    ors: list[str] = []
    for frm, to in pairs:
        expr = f"regexp_replace({expr}, {_sql_regex(frm)}, {_sql_str(to)}, 'gi')"
        ors.append(f"polished_text_content ~* {_sql_regex(frm)}")

    where_hits = " OR\n    ".join(ors) if ors else "FALSE"

    print("BEGIN;")
    print()
    print("WITH updated AS (")
    print("  UPDATE chapters")
    print(f"  SET polished_text_content = {expr},")
    print("      quality_status = 'pending_audit',")
    print("      is_audio_generated = FALSE,")
    print("      audio_path = NULL,")
    print("      audio_generated_at = NULL,")
    print("      updated_at = now()")
    print(f"  WHERE story_id = {_sql_str(args.story_id)}::uuid")
    print("    AND is_polished = TRUE")
    print("    AND polished_text_content IS NOT NULL")
    print(f"    AND chapter_number BETWEEN {args.from_chapter} AND {args.to_chapter}")
    print("    AND (")
    print(f"    {where_hits}")
    print("    )")
    print("  RETURNING chapter_number")
    print(")")
    print("SELECT count(*) AS chapters_touched,")
    print("       coalesce(string_agg(chapter_number::text, ',' ORDER BY chapter_number), '') AS chapters")
    print("FROM updated;")
    print()
    print("COMMIT;")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
