"""Step 2 — Pronoun / Context Resolution Pass.

Runs only for medium/high-risk chunks. Returns structured JSON with:
  - scene_pov
  - dialogue_turns[speaker, addressee, self_pronoun_vi, you_pronoun_vi, tone, confidence]
  - third_person_refs[source_ref → referent → vi_pronoun, confidence]
  - ambiguous_refs[candidates, chosen, confidence, needs_review]

Low-confidence refs (< CONFIDENCE_REVIEW_THRESHOLD) are flagged needs_review=True
and should not be silently applied without QA approval.
"""
from __future__ import annotations

from typing import Any

from .context import StoryContext, build_recap_context
from .llm_json import extract_json_object
from .segmenter import Chunk, segments_to_source_block

CONFIDENCE_REVIEW_THRESHOLD = 0.70

# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

_SYSTEM_RESOLVER = """\
/think

You are a Vietnamese fiction pronoun and dialogue resolver.

Your job is to analyze the SOURCE_CHUNK and produce ONLY a JSON object.
Do not translate. Do not write prose. Output strict JSON only.

Use STORY_CONTEXT, CHARACTER_RULES, RELATIONSHIP_RULES, and RECAP to resolve:
1. Scene POV (whose perspective narrates)
2. Speaker and addressee for every dialogue line
3. Correct Vietnamese pronoun for each third-person reference
4. Flag ambiguous cases with confidence < {threshold}

Pronoun defaults when no relationship rule applies:
- Male character, narration: hắn (neutral), chàng (respectful), gã (derogatory)
- Female character, narration: nàng (neutral), cô (modern/neutral), ả (derogatory)
- Self (cổ phong/xianxia): ta | tôi | tại hạ depending on genre
- You (cổ phong/xianxia): ngươi (equal/hostile) | người (respectful) | nàng/chàng (intimate)

For genre=western_fantasy (Korean LN): avoid hắn/nàng/lão/y; use anh ta/cô ta/anh ấy/cô ấy.
For genre=korean_cultivation: narration anh ta/cô ta/cậu; dialogue default cậu/anh/em/tôi/ta among friends/hyung/mentor-disciple; reserve mày/tao for genuine hostility/insults only (never apology or teaching).
Set scene_register on each dialogue_turn: hostile | neutral | formal | intimate — hostile when shouting, slapping, insults (mày/tao/thằng OK).

CONFIDENCE GUIDE:
  0.90+ = explicit dialogue tag or relationship rule
  0.75  = strong contextual inference
  0.60  = plausible guess, multiple candidates possible
  <0.60 = mark needs_review=true

OUTPUT FORMAT (strict JSON, no other text):
{{
  "chunk_id": "...",
  "scene_pov": "...",
  "active_characters": ["..."],
  "dialogue_turns": [
    {{
      "line_id": "...",
      "speaker": "...",
      "addressee": "...",
      "self_pronoun_vi": "...",
      "you_pronoun_vi": "...",
      "scene_register": "hostile|neutral|formal|intimate",
      "tone": "...",
      "confidence": 0.0,
      "evidence_line_ids": ["..."],
      "needs_review": false
    }}
  ],
  "third_person_refs": [
    {{
      "line_id": "...",
      "source_ref": "...",
      "referent": "...",
      "vi_pronoun": "...",
      "confidence": 0.0,
      "needs_review": false
    }}
  ],
  "ambiguous_refs": [
    {{
      "line_id": "...",
      "source_text": "...",
      "candidates": ["..."],
      "chosen": "...",
      "confidence": 0.0,
      "needs_review": true
    }}
  ]
}}
""".format(threshold=CONFIDENCE_REVIEW_THRESHOLD)


def _build_resolver_prompt(
    chunk: Chunk,
    ctx: StoryContext,
    current_chapter: int = 0,
) -> list[dict[str, str]]:
    active_chars = chunk.active_characters or [c.name_vi for c in ctx.characters[:8]]
    relevant_chars = ctx.relevant_characters(chunk.source_text)
    relevant_rels = ctx.relevant_relationships(active_chars)
    recap = build_recap_context(ctx, current_chapter)

    char_block = ctx.format_characters_for_prompt(relevant_chars) or "(no character data)"
    rel_block = ctx.format_relationships_for_prompt(relevant_rels) or "(no relationship rules)"

    # GalTransl presence-filtered GPT dict + matrix for this chunk (may add pairs not in char keys)
    gal_block = ""
    frozen_gal = str(getattr(ctx, "frozen_relation_prompt_block", "") or "")
    if frozen_gal or getattr(ctx, "snapshot_mode", False):
        gal_block = frozen_gal
    else:
        try:
            from relation_pronoun_matrix import build_relation_prompt_block

            gal_block = build_relation_prompt_block(
                text=chunk.source_text,
                genre=ctx.genre,
                story_id=ctx.story_id,
            )
        except ImportError:
            gal_block = ""

    contract_block = ""
    frozen_contract = str(getattr(ctx, "frozen_contract_prompt_block", "") or "")
    if frozen_contract and getattr(ctx, "snapshot_mode", False):
        contract_block = frozen_contract
    else:
        try:
            from .story_contract import build_story_contract_from_context

            contract_block = build_story_contract_from_context(ctx).prompt_block()
        except Exception:
            contract_block = ""

    user_parts = [
        f"STORY_CONTEXT:\n  genre={ctx.genre}, story_id={ctx.story_id}",
        f"  style: {ctx.style_profile[:300]}" if ctx.style_profile else "",
        f"\nRECAP (recent chapters):\n{recap}" if recap else "",
        f"\nCHARACTER_RULES:\n{char_block}",
        f"\nRELATIONSHIP_RULES:\n{rel_block}",
        f"\n{contract_block}" if contract_block else "",
        f"\n{gal_block}" if gal_block else "",
        f"\nSOURCE_CHUNK (chunk_id={chunk.chunk_id}):\n{segments_to_source_block(chunk.segments)}",
        "\nPrevious context tail:\n" + chunk.context_tail if chunk.context_tail else "",
    ]
    learning = ctx.learning_prompt_block()
    if learning:
        user_parts.insert(1, f"\n{learning}")
    user_content = "\n".join(p for p in user_parts if p)

    return [
        {"role": "system", "content": _SYSTEM_RESOLVER},
        {"role": "user", "content": user_content},
    ]


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def _extract_json(text: str) -> dict[str, Any]:
    return extract_json_object(text)


def run_resolver(
    chunk: Chunk,
    ctx: StoryContext,
    ollama_url: str,
    model: str = "qwen3:14b",
    current_chapter: int = 0,
    timeout: int = 120,
    num_ctx: int = 8192,
    keep_alive: str = "10m",
    ctx_tracker: Any | None = None,
) -> dict[str, Any]:
    """Run pronoun/context resolution for one chunk.

    Returns the parsed resolution JSON. On failure returns a minimal safe dict
    (all lists empty, scene_pov="unknown") so downstream passes still run.
    """
    import requests  # lazy import — not always needed

    messages = _build_resolver_prompt(chunk, ctx, current_chapter)

    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": 0.1,
            "top_p": 0.85,
            "num_ctx": num_ctx,
        },
        "keep_alive": keep_alive,
    }
    try:
        from ollama_context import with_think

        payload = with_think(payload, True)
    except ImportError:
        pass

    try:
        resp = requests.post(
            f"{ollama_url.rstrip('/')}/api/chat",
            json=payload,
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        try:
            from ollama_context import record_chat_response

            est = sum(len(str(m.get("content") or "")) for m in messages)
            record_chat_response(
                data,
                num_ctx,
                f"novel-resolver {chunk.chunk_id}",
                ctx_tracker,
                estimated_chars=est,
            )
        except ImportError:
            pass
        raw = data.get("message", {}).get("content", "")
        result = _extract_json(raw)
        result.setdefault("chunk_id", chunk.chunk_id)
        # flag all low-confidence refs
        for turn in result.get("dialogue_turns", []):
            if turn.get("confidence", 1.0) < CONFIDENCE_REVIEW_THRESHOLD:
                turn["needs_review"] = True
        for ref in result.get("third_person_refs", []):
            if ref.get("confidence", 1.0) < CONFIDENCE_REVIEW_THRESHOLD:
                ref["needs_review"] = True
        # Matrix-first lock: override self/you when pair is in seed/override matrix
        try:
            if getattr(ctx, "snapshot_mode", False) or (
                __import__("os").environ.get("FLEET_SNAPSHOT_MODE") or ""
            ).strip() == "1":
                # Snapshot: skip live matrix file; contract lock below uses frozen ctx.
                result["_matrix_lock"] = {"snapshot_skipped_live_matrix": True}
            else:
                try:
                    from relation_pronoun_matrix import apply_matrix_lock_to_turns
                except ImportError:
                    from scripts.story_pipeline.relation_pronoun_matrix import (  # type: ignore
                        apply_matrix_lock_to_turns,
                    )

                locked_turns, lock_stats = apply_matrix_lock_to_turns(
                    result.get("dialogue_turns") or [],
                    genre=getattr(ctx, "genre", "") or "",
                    story_id=getattr(ctx, "story_id", "") or "",
                    memory_dir=getattr(ctx, "memory_dir", None),
                )
                result["dialogue_turns"] = locked_turns
                result["_matrix_lock"] = lock_stats
                if lock_stats.get("hits") or lock_stats.get("misses"):
                    import logging

                    logging.getLogger(__name__).info(
                        "[MATRIX_LOCK] chunk=%s hits=%s misses=%s",
                        chunk.chunk_id,
                        lock_stats.get("hits"),
                        lock_stats.get("misses"),
                    )
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).warning(
                "[MATRIX_LOCK] failed chunk=%s: %s", chunk.chunk_id, exc
            )
            result["_matrix_lock_error"] = str(exc)
        # Slice 2: story-contract pairs (char-map / tracked contract) override when known
        try:
            from .story_contract import (
                apply_contract_lock_to_turns,
                build_story_contract_from_context,
            )

            contract = build_story_contract_from_context(ctx)
            if contract.pairs:
                c_turns, c_stats = apply_contract_lock_to_turns(
                    result.get("dialogue_turns") or [],
                    contract,
                )
                result["dialogue_turns"] = c_turns
                result["_contract_lock"] = c_stats
                if c_stats.get("hits"):
                    import logging

                    logging.getLogger(__name__).info(
                        "[CONTRACT_LOCK] chunk=%s hits=%s pairs=%s",
                        chunk.chunk_id,
                        c_stats.get("hits"),
                        len(contract.pairs),
                    )
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).warning(
                "[CONTRACT_LOCK] failed chunk=%s: %s", chunk.chunk_id, exc
            )
            result["_contract_lock_error"] = str(exc)
        return result

    except Exception as exc:
        return {
            "chunk_id": chunk.chunk_id,
            "scene_pov": "unknown",
            "active_characters": chunk.active_characters,
            "dialogue_turns": [],
            "third_person_refs": [],
            "ambiguous_refs": [],
            "_resolver_error": str(exc),
        }


def apply_resolution_to_chunk(chunk: Chunk, resolution: dict[str, Any]) -> Chunk:
    """Back-fill resolver decisions onto Segment objects in-place."""
    turn_map = {t["line_id"]: t for t in resolution.get("dialogue_turns", [])}
    ref_map = {r["line_id"]: r for r in resolution.get("third_person_refs", [])}

    for seg in chunk.segments:
        if seg.line_id in turn_map:
            t = turn_map[seg.line_id]
            seg.speaker = t.get("speaker") or ""
            seg.addressee = t.get("addressee") or ""
            seg.self_pronoun_vi = t.get("self_pronoun_vi") or ""
            seg.you_pronoun_vi = t.get("you_pronoun_vi") or ""
            seg.scene_register = t.get("scene_register") or ""
            seg.matrix_locked = bool(t.get("matrix_locked"))
        if seg.line_id in ref_map:
            seg.third_person_refs = [ref_map[seg.line_id]]

    return chunk
