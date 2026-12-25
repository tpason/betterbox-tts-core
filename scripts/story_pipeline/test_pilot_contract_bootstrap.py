#!/usr/bin/env python3
"""TP P1-Beta.1 — contract bootstrap unit tests (CPU-only, deterministic, no DB).

Tests the prose char-map parser and seed-contract parser on inline fixtures:
  - typed fields carry state + confidence + provenance;
  - UNKNOWN stays explicit (partial-valid);
  - human seed = verified, auto char-map = stated (no speculative high-confidence);
  - directional register (speaker→addressee) is distinct per direction;
  - aliases + hostile relationships extracted.
"""
from tp_pilot_contract_bootstrap import (
    Field,
    parse_charmap_prose,
    parse_seed_contract,
    _parse_directional_pron,
)

_CHARMAP = """## Truyện: Test
[ALIASES]
# wrong = correct
Ông Kim = Giám đốc Kim
Bà Lee = Lee Soo

---

### Deputy Manager Seo
- Giới tính: nam
- Ngôi thứ ba: anh ta
- Tự xưng: tôi
- Quan hệ: Deputy Manager Seo -> Section Chief Jeon: thù địch, không dùng anh/bạn
- Xưng hô theo đối tượng: Deputy Manager Seo -> Section Chief Jeon: mày/tên kia
- Xưng hô cấm: hắn
- Vai trò: nhân vật chính
- Lần đầu xuất hiện: chapter 1
- Lần cuối xuất hiện: chapter 3

### Chief Oh
- Giới tính: không rõ
- Tự xưng: không rõ
- Vai trò: phụ
"""

_SEED = {
    "pairs": [
        {"speaker": "Edward", "addressee": "Cole", "self": "tôi", "you": "trung sĩ",
         "forbidden_you": ["mày"], "note": "Tân binh → Trung sĩ: kính ngữ"},
        {"speaker": "Cole", "addressee": "Edward", "self": "tao", "you": "mày",
         "forbidden_you": ["cậu"], "note": "Sĩ quan thô với tân binh"},
    ],
    "forbidden_narrator": ["hắn", "nàng", "lão"],
}


def test_charmap_characters_and_fields():
    p = parse_charmap_prose(_CHARMAP)
    chars = p["characters"]
    assert "Deputy Manager Seo" in chars
    seo = chars["Deputy Manager Seo"]
    assert seo.gender.value == "male" and seo.gender.state == "stated"
    assert seo.gender.provenance.startswith("charmap:")
    assert seo.self_pronoun.value == "tôi"
    assert seo.first_chapter == 1 and seo.last_chapter == 3
    assert "hắn" in seo.forbidden_you


def test_charmap_unknown_is_explicit_partial_valid():
    p = parse_charmap_prose(_CHARMAP)
    oh = p["characters"]["Chief Oh"]
    # gender unknown kept explicit; self_pronoun dropped (không rõ) but char still valid
    assert oh.gender.value == "unknown" and oh.gender.state == "unknown"
    assert oh.self_pronoun is None
    assert oh.role.value == "phụ"  # usable field retained despite unknown gender


def test_charmap_directional_hostile():
    p = parse_charmap_prose(_CHARMAP)
    rels = p["relationships"]
    seo_jeon = [r for r in rels if r.speaker.startswith("Deputy Manager Seo")]
    assert seo_jeon, "directional relationship extracted"
    assert seo_jeon[0].register.value == "hostile"
    assert seo_jeon[0].register.state == "stated"  # auto char-map → NOT verified


def test_charmap_aliases():
    p = parse_charmap_prose(_CHARMAP)
    al = {a["alias"]: a["canonical"] for a in p["aliases"]}
    assert al["Ông Kim"] == "Giám đốc Kim"
    assert al["Bà Lee"] == "Lee Soo"


def test_seed_verified_and_directional():
    sp = parse_seed_contract(_SEED)
    rels = {(r.speaker, r.addressee): r for r in sp["relationships"]}
    cole = rels[("Cole", "Edward")]
    assert cole.you_pronoun.value == "mày"
    assert cole.register.value == "hostile" and cole.register.state == "verified"  # human seed
    assert cole.self_pronoun.state == "verified"
    edward = rels[("Edward", "Cole")]
    assert edward.register.value == "formal"  # direction matters
    assert edward.register.value != cole.register.value
    assert sp["forbidden_narrator"] == ["hắn", "nàng", "lão"]


def test_no_speculative_high_confidence_from_charmap():
    # every char-map-derived register must be 'stated' or 'unknown', never 'verified'
    p = parse_charmap_prose(_CHARMAP)
    assert all(r.register.state in {"stated", "unknown"} for r in p["relationships"])


# --- TP P1-Beta.3 Track A: format-aware directional-pronoun regression fixtures -------------
def test_charmap_hostile_self_is_not_coarse_you_form():
    """Bug fix: 'A -> B: mày/tên kia' must NOT put the you-form 'mày' into self_pronoun."""
    p = parse_charmap_prose(_CHARMAP)
    sj = [r for r in p["relationships"] if r.speaker.startswith("Deputy Manager Seo")][0]
    assert sj.you_pronoun.value == "mày"                 # 'mày' is a you-address, not self
    assert sj.self_pronoun.value == "tôi"                # self comes from the char's own "Tự xưng"
    assert "tên kia" in sj.you_candidates                # alt address kept as a candidate
    assert sj.addressing_format == "address_candidates"
    assert "general-self" in sj.self_pronoun.provenance  # flagged not pair-specific
    assert sj.self_pronoun.state == "stated"             # never promoted to verified


def test_directional_self_you_template_preserved():
    sf, yf, cand, fmt = _parse_directional_pron(
        "tôi/cô", Field("tôi", "stated", 0.6, "x"), "Enkrid -> Luagarne: tôi/cô")
    assert fmt == "self_you" and sf.value == "tôi" and yf.value == "cô" and cand == []


def test_directional_ambiguous_is_unknown():
    sf, yf, cand, fmt = _parse_directional_pron("xyz/abc", None, "A -> B: xyz/abc")
    assert fmt == "ambiguous" and sf is None and yf.state == "unknown"


def test_directional_you_only_without_self_evidence_is_none():
    sf, yf, cand, fmt = _parse_directional_pron("ngươi", None, "A -> B: ngươi")
    assert fmt == "address_candidates" and sf is None and yf.value == "ngươi"


def test_directional_never_rewrites_or_promotes():
    """No speculative correction (mày stays mày) and no verified promotion from char-map."""
    p = parse_charmap_prose(_CHARMAP)
    for r in p["relationships"]:
        if r.self_pronoun:
            assert r.self_pronoun.state in {"stated", "unknown"}
        if r.you_pronoun:
            assert r.you_pronoun.state in {"stated", "unknown"}
            assert r.you_pronoun.value != "tao"          # 'mày' not auto-rewritten to 'tao'
