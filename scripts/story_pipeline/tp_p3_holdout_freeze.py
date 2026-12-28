#!/usr/bin/env python3
"""TP P1-Beta.3 (post-review) — freeze INDEPENDENT holdout gold labels (CPU-only, pre-inference).

GPT P1-Beta.3 adjustment C: an independent holdout from chapters OUTSIDE the existing benchmark, with
source-based labels frozen BEFORE any resolver inference, covering the required phenomena. Chapters:
Soldier ch2 + Regressor ch2 (benchmark used Soldier ch3 / Regressor ch1). The gold below was written by
reading the EN source directly — NO resolver output was consulted (it does not exist yet for these).

A sha256 of the gold is recorded so the labels are provably fixed before the GPU holdout runs. Gold
speaker/addressee are source-context identities; UNKNOWN = genuinely unidentifiable (unnamed/ambiguous),
NOT_APPLICABLE = inner thought with no addressee, SELF = explicit self-address only. kind overrides the
segmenter where the source marks an unquoted first-person inner thought.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, "scripts/story_pipeline")
sys.path.insert(0, "scripts/story_pipeline/novel_translation")
sys.path.insert(0, "story_db")

RD = Path(".agent/pilot_realdata")
HOLD_SRC = {"soldier": ("0f3e3695-cb82-4e51-bc60-9d766c206f4e", 2, 2600),
            "regressor": ("1a1af87a-e85e-476f-87b7-1aeac2dadb1d", 2, 2300)}

# Independent gold, keyed by line_id. kind/speaker/addressee + the phenomenon each line exercises.
GOLD = {
    "soldier": {
        "p001_n07": {"kind": "inner_thought", "speaker": "Edward", "addressee": "NOT_APPLICABLE",
                     "register": "neutral", "phenomenon": "pov_inner_thought_unmarked"},
        "p001_d01": {"kind": "dialogue", "speaker": "UNKNOWN", "addressee": "Edward",
                     "register": "neutral", "phenomenon": "explicit_attribution+ambiguous_unnamed_speaker"},
        "p001_n12": {"kind": "inner_thought", "speaker": "Edward", "addressee": "NOT_APPLICABLE",
                     "register": "neutral", "phenomenon": "pov_inner_thought_unmarked+explicit_firstperson"},
    },
    "regressor": {
        "p001_d01": {"kind": "dialogue", "speaker": "UNKNOWN", "addressee": "Seo",
                     "register": "neutral", "phenomenon": "vocative_attribution+ambiguous_speaker"},
        "p001_d02": {"kind": "dialogue", "speaker": "UNKNOWN", "addressee": "UNKNOWN",
                     "register": "neutral", "phenomenon": "alternating_dialogue+ambiguous_speaker"},
        "p001_d03": {"kind": "dialogue", "speaker": "Seo", "addressee": "UNKNOWN",
                     "register": "neutral", "phenomenon": "pov_speaks_aloud+explicit_speaker_change"},
        "p001_d04": {"kind": "dialogue", "speaker": "Seo", "addressee": "NOT_APPLICABLE",
                     "register": "neutral", "phenomenon": "non_lexical_exclamation"},
        "p001_d05": {"kind": "dialogue", "speaker": "Seo", "addressee": "NOT_APPLICABLE",
                     "register": "neutral", "phenomenon": "same_speaker_run"},
        "p001_d06": {"kind": "dialogue", "speaker": "Seo", "addressee": "UNKNOWN",
                     "register": "neutral", "phenomenon": "same_speaker_run+pov_speaks_aloud"},
    },
}

_PHENOMENA = {"pov_inner_thought", "vocative_attribution", "explicit_speaker_change",
              "same_speaker_run", "alternating_dialogue", "narration_boundary", "ambiguous_speaker"}


def _segment():
    from novel_translation.segmenter import segment_text
    from story_db.story_pipeline_db.db import connect
    segs_by = {}
    with connect() as c, c.cursor() as cur:
        for k, (sid, ch, sl) in HOLD_SRC.items():
            cur.execute("select raw_text_content from chapters where story_id=%s and chapter_number=%s", (sid, ch))
            txt = (cur.fetchone()["raw_text_content"] or "")[:sl]
            chunks = segment_text(text=txt, chapter_id=f"hold_{k}_ch{ch:04d}",
                                  character_surface_to_key={}, max_chars=3000)
            segs_by[k] = [{"line_id": s.line_id, "kind": s.kind, "text": s.text}
                          for c_ in chunks for s in c_.segments]
    return segs_by


def freeze():
    segs = _segment()
    manifest = {"_note": "INDEPENDENT holdout gold, source-labeled BEFORE any resolver inference "
                "(no resolver output consulted). Chapters outside the C0/C1 benchmark. Frozen via sha256.",
                "source": {k: {"story_id": v[0], "chapter": v[1], "chars": v[2]} for k, v in HOLD_SRC.items()},
                "phenomena_required": sorted(_PHENOMENA), "stories": {}}
    for k, slist in segs.items():
        by = {s["line_id"]: s for s in slist}
        gold_rows = {}
        for lid, g in GOLD[k].items():
            src = by.get(lid)
            if not src:
                raise SystemExit(f"[ERR] {k}:{lid} not found in segmentation — holdout source drifted")
            gold_rows[lid] = {**g, "text": src["text"], "segmenter_kind": src["kind"]}
        manifest["stories"][k] = {"segments_total": len(slist), "labeled": gold_rows}
    # content hash over the gold labels only (text + attribution), excluding volatile notes
    gold_blob = json.dumps({k: {lid: {kk: r[kk] for kk in ("kind", "speaker", "addressee", "register")}
                                for lid, r in v["labeled"].items()}
                            for k, v in manifest["stories"].items()}, sort_keys=True, ensure_ascii=False)
    manifest["gold_sha256"] = hashlib.sha256(gold_blob.encode("utf-8")).hexdigest()
    manifest["frozen_before_inference"] = True
    (RD / "holdout_gold.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    det_spk = sum(1 for v in manifest["stories"].values() for r in v["labeled"].values()
                  if r["speaker"] not in {"UNKNOWN", "GROUP"})
    det_adr = sum(1 for v in manifest["stories"].values() for r in v["labeled"].values()
                  if r["addressee"] not in {"UNKNOWN", "GROUP", "SELF", "NOT_APPLICABLE"})
    labeled = sum(len(v["labeled"]) for v in manifest["stories"].values())
    print(f"[FROZEN] holdout_gold.json — {labeled} labeled segments "
          f"({det_spk} determinable-speaker, {det_adr} determinable-addressee)")
    print(f"  gold_sha256 = {manifest['gold_sha256']}")
    for k, v in manifest["stories"].items():
        print(f"  [{k}] {len(v['labeled'])} labeled / {v['segments_total']} segs")
        for lid, r in v["labeled"].items():
            print(f"     {lid} [{r['kind']}] spk={r['speaker']} adr={r['addressee']} ← {r['phenomenon']}")


if __name__ == "__main__":
    freeze()
