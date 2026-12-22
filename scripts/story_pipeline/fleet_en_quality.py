"""Fleet EN→VI quality gates — pure helpers for deep-read v2, snapshot, canary.

Session-locked plan (Codex approved 2026-09-23). Latency is informational only.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

# --- Floors (provisional until calibration freezes) ---

SCORE_KEYS_V1: tuple[str, ...] = ("naturalness", "fidelity", "register")
SCORE_KEYS_V2: tuple[str, ...] = (
    "naturalness",
    "fidelity",
    "register",
    "author_voice",
    "anti_literal",
)

DEFAULT_FLOORS: dict[str, float] = {
    "fidelity": 8.0,
    "naturalness": 7.5,
    "register": 7.5,
    "author_voice": 7.0,
    "anti_literal": 7.0,
}

DISAGREE_DELTA = 1.0
PROFILES_FAST_SPINE = ("fast", "spine")
BLIND_LABELS = ("A", "B")

# Idiom / literal-risk cues (EN raw)
_IDIOM_CUES = re.compile(
    r"\b(piece of cake|break the ice|hit the ground running|spill the beans|"
    r"bite the bullet|under the weather|cost an arm and a leg|"
    r"once in a blue moon|the ball is in your court|kill two birds|"
    r"out of the blue|keep an eye on|get the hang of|figure(?:d)? it out|"
    r"no big deal|hang in there|cut to the chase|make sense|sort of|"
    r"kind of|as if|for good|in the first place|on the other hand|"
    r"at the end of the day|give me a break|come on)\b",
    re.I,
)
_DIALOGUE_QUOTE = re.compile(r'[“"][^”"]{8,}[”"]')
_ACTION_CUES = re.compile(
    r"\b(slash|strike|punch|explosion|gunfire|dodge|blade|blood|"
    r"screamed|charged|collapsed|blast|sword|rifle)\b",
    re.I,
)


def sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def context_bundle_sha256(bundle: Mapping[str, Any]) -> str:
    return sha256_bytes(canonical_json_bytes(dict(bundle)))


def validate_score_block(
    block: Any,
    *,
    score_keys: Sequence[str] = SCORE_KEYS_V2,
) -> tuple[bool, str]:
    if not isinstance(block, dict):
        return False, "missing_block"
    for key in score_keys:
        val = block.get(key)
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return False, f"bad_{key}"
        fval = float(val)
        if not math.isfinite(fval) or fval < 1 or fval > 10:
            return False, f"range_{key}"
    return True, ""


def validate_judge_payload_v2(
    judge: Any,
    *,
    profiles: Sequence[str] = PROFILES_FAST_SPINE,
    score_keys: Sequence[str] = SCORE_KEYS_V2,
    allow_blind_labels: bool = False,
) -> tuple[bool, str]:
    """Validate deep-read v2 payload (profiles or blind A/B)."""
    if not isinstance(judge, dict):
        return False, "not_object"
    if judge.get("error"):
        return False, str(judge.get("error") or "error")
    allowed = {p.lower() for p in profiles} | {"tie"}
    if allow_blind_labels:
        allowed |= {x.lower() for x in BLIND_LABELS}
    winner = str(judge.get("winner") or "").strip().lower()
    if winner not in allowed:
        return False, "bad_winner"
    for prof in profiles:
        ok, reason = validate_score_block(judge.get(prof), score_keys=score_keys)
        if not ok:
            return False, f"{prof}:{reason}"
    return True, ""


def blind_label_mapping(
    profile_left: str,
    profile_right: str,
    *,
    swap: bool = False,
) -> dict[str, str]:
    """Map blind labels A/B → real profile names."""
    left, right = profile_left, profile_right
    if swap:
        left, right = right, left
    return {"A": left, "B": right}


def unblind_winner(winner: str, mapping: Mapping[str, str]) -> str:
    w = str(winner or "").strip()
    if w.lower() == "tie":
        return "tie"
    return mapping.get(w) or mapping.get(w.upper()) or mapping.get(w.lower()) or w


def unblind_judge(
    judge: Mapping[str, Any],
    mapping: Mapping[str, str],
    *,
    score_keys: Sequence[str] = SCORE_KEYS_V2,
) -> dict[str, Any]:
    """Rewrite a blind A/B judge into profile-keyed scores + unblinded winner."""
    out: dict[str, Any] = {
        "winner": unblind_winner(str(judge.get("winner") or ""), mapping),
        "why": judge.get("why"),
        "notes": judge.get("notes"),
    }
    for label, prof in mapping.items():
        block = judge.get(label) or judge.get(label.upper()) or judge.get(label.lower())
        if isinstance(block, dict):
            out[prof] = {k: block.get(k) for k in score_keys if k in block}
            # keep full numeric scores if present
            for k in score_keys:
                if k in block:
                    out[prof][k] = block[k]
    return out


def _num(block: Mapping[str, Any] | None, key: str) -> float | None:
    if not isinstance(block, dict):
        return None
    val = block.get(key)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    fval = float(val)
    if not math.isfinite(fval):
        return None
    return fval


def score_minima(
    judges: Sequence[Mapping[str, Any]],
    *,
    profiles: Sequence[str],
    score_keys: Sequence[str] = SCORE_KEYS_V2,
) -> dict[str, dict[str, float | None]]:
    """Per-profile per-dimension minimum across judgements (dual-order)."""
    result: dict[str, dict[str, float | None]] = {
        p: {k: None for k in score_keys} for p in profiles
    }
    for j in judges:
        for p in profiles:
            block = j.get(p) if isinstance(j, Mapping) else None
            for k in score_keys:
                v = _num(block if isinstance(block, Mapping) else None, k)
                if v is None:
                    continue
                cur = result[p][k]
                result[p][k] = v if cur is None else min(cur, v)
    return result


def material_disagreement(
    j1: Mapping[str, Any],
    j2: Mapping[str, Any],
    *,
    profiles: Sequence[str],
    score_keys: Sequence[str] = SCORE_KEYS_V2,
    delta: float = DISAGREE_DELTA,
) -> dict[str, Any]:
    """Detect winner flip or ≥delta on any dimension."""
    w1 = str(j1.get("winner") or "").strip().lower()
    w2 = str(j2.get("winner") or "").strip().lower()
    winner_flip = bool(w1 and w2 and w1 != w2 and "tie" not in (w1, w2))
    # tie vs decisive counts as flip for fail-closed promote
    if w1 and w2 and w1 != w2 and (w1 == "tie" or w2 == "tie"):
        winner_flip = True
    dims: list[dict[str, Any]] = []
    for p in profiles:
        b1 = j1.get(p) if isinstance(j1.get(p), dict) else {}
        b2 = j2.get(p) if isinstance(j2.get(p), dict) else {}
        for k in score_keys:
            v1, v2 = _num(b1, k), _num(b2, k)
            if v1 is None or v2 is None:
                dims.append({"profile": p, "key": k, "delta": None, "missing": True})
                continue
            d = abs(v1 - v2)
            if d >= delta:
                dims.append({"profile": p, "key": k, "delta": d, "missing": False})
    return {
        "winner_flip": winner_flip,
        "dim_disagreements": dims,
        "disagrees": winner_flip or bool(dims),
    }


@dataclass
class CellJudgeResult:
    pass_floors: bool
    fails: list[str] = field(default_factory=list)
    minima: dict[str, dict[str, float | None]] = field(default_factory=dict)
    disagreement: dict[str, Any] = field(default_factory=dict)
    unblinded: list[dict[str, Any]] = field(default_factory=list)
    mappings: list[dict[str, str]] = field(default_factory=list)


def evaluate_dual_order_cell(
    order_judges: Sequence[Mapping[str, Any]],
    mappings: Sequence[Mapping[str, str]],
    *,
    profiles: Sequence[str] = PROFILES_FAST_SPINE,
    floors: Mapping[str, float] = DEFAULT_FLOORS,
    score_keys: Sequence[str] = SCORE_KEYS_V2,
) -> CellJudgeResult:
    """Aggregate dual-order blind judgements into one cell promote decision."""
    fails: list[str] = []
    if len(order_judges) != 2 or len(mappings) != 2:
        return CellJudgeResult(
            pass_floors=False,
            fails=["need_exactly_two_orders"],
        )

    unblinded: list[dict[str, Any]] = []
    for i, (raw, mapping) in enumerate(zip(order_judges, mappings)):
        # Accept either already-unblinded profile keys or blind A/B
        if any(p in raw for p in profiles):
            j = dict(raw)
            j["winner"] = str(j.get("winner") or "")
        else:
            ok, reason = validate_judge_payload_v2(
                raw,
                profiles=BLIND_LABELS,
                score_keys=score_keys,
                allow_blind_labels=True,
            )
            if not ok:
                fails.append(f"order{i}_schema:{reason}")
                continue
            j = unblind_judge(raw, mapping, score_keys=score_keys)
        ok2, reason2 = validate_judge_payload_v2(
            j, profiles=profiles, score_keys=score_keys
        )
        if not ok2:
            fails.append(f"order{i}_unblind_schema:{reason2}")
            continue
        unblinded.append(j)

    if len(unblinded) != 2:
        return CellJudgeResult(
            pass_floors=False,
            fails=fails or ["invalid_orders"],
            mappings=[dict(m) for m in mappings],
        )

    disagree = material_disagreement(
        unblinded[0], unblinded[1], profiles=profiles, score_keys=score_keys
    )
    if disagree["disagrees"]:
        fails.append("material_disagreement")

    minima = score_minima(unblinded, profiles=profiles, score_keys=score_keys)
    for p in profiles:
        for k, floor in floors.items():
            if k not in score_keys:
                continue
            v = minima[p].get(k)
            if v is None:
                fails.append(f"missing_{p}_{k}")
            elif float(v) < float(floor):
                fails.append(f"floor_{p}_{k}:{v}<{floor}")

    return CellJudgeResult(
        pass_floors=not fails,
        fails=fails,
        minima=minima,
        disagreement=disagree,
        unblinded=unblinded,
        mappings=[dict(m) for m in mappings],
    )


def counterbalance_generate_order(
    cell_index: int,
    profiles: Sequence[str] = PROFILES_FAST_SPINE,
) -> list[str]:
    """Alternate profile generate order by cell index (even: as-is, odd: swapped)."""
    order = list(profiles)
    if cell_index % 2 == 1:
        order = list(reversed(order))
    return order


def dual_presentation_orders(
    profiles: Sequence[str] = PROFILES_FAST_SPINE,
) -> list[tuple[dict[str, str], bool]]:
    """Return [(mapping, swap_flag), ...] for both presentation orders."""
    p0, p1 = profiles[0], profiles[1]
    return [
        (blind_label_mapping(p0, p1, swap=False), False),
        (blind_label_mapping(p0, p1, swap=True), True),
    ]


# --- Snapshot ---


@dataclass
class SnapshotPaths:
    cell_dir: Path
    raw_path: Path
    bundle_path: Path
    hashes_path: Path

    @property
    def raw_sha_path(self) -> Path:
        return self.cell_dir / "raw_en.sha256"


def snapshot_cell_dir(run_dir: Path, story_id: str, chapter: int) -> SnapshotPaths:
    cell = run_dir / "snapshot" / story_id / f"ch{chapter:04d}"
    return SnapshotPaths(
        cell_dir=cell,
        raw_path=cell / "raw_en.txt",
        bundle_path=cell / "context_bundle.json",
        hashes_path=cell / "hashes.json",
    )


def write_context_snapshot(
    run_dir: Path,
    *,
    story_id: str,
    chapter: int,
    raw_text: str,
    context_bundle: Mapping[str, Any],
) -> dict[str, Any]:
    """Persist exact generation inputs; return hashes manifest."""
    paths = snapshot_cell_dir(run_dir, story_id, chapter)
    paths.cell_dir.mkdir(parents=True, exist_ok=True)
    raw_bytes = (raw_text or "").encode("utf-8")
    paths.raw_path.write_bytes(raw_bytes)
    bundle_bytes = canonical_json_bytes(dict(context_bundle))
    paths.bundle_path.write_bytes(bundle_bytes)
    manifest = {
        "story_id": story_id,
        "chapter": chapter,
        "raw_sha256": sha256_bytes(raw_bytes),
        "context_bundle_sha256": sha256_bytes(bundle_bytes),
    }
    paths.hashes_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    paths.raw_sha_path.write_text(manifest["raw_sha256"] + "\n", encoding="utf-8")
    return manifest


def load_context_snapshot(
    run_dir: Path,
    *,
    story_id: str,
    chapter: int,
    expect_bundle_sha: str | None = None,
    allow_live_fallback: bool = False,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Load snapshot; fail closed on missing/tamper/live-fallback."""
    if allow_live_fallback:
        raise ValueError("snapshot_mode_forbids_live_fallback")
    paths = snapshot_cell_dir(run_dir, story_id, chapter)
    return load_context_snapshot_cell(
        paths.cell_dir,
        expect_bundle_sha=expect_bundle_sha,
    )


def load_context_snapshot_cell(
    cell_dir: Path,
    *,
    expect_bundle_sha: str | None = None,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Load one snapshot cell; require hashes.json (fail closed)."""
    cell_dir = Path(cell_dir)
    raw_path = cell_dir / "raw_en.txt"
    bundle_path = cell_dir / "context_bundle.json"
    hashes_path = cell_dir / "hashes.json"
    if not raw_path.is_file() or not bundle_path.is_file():
        raise FileNotFoundError(f"snapshot_missing:{cell_dir}")
    if not hashes_path.is_file():
        raise FileNotFoundError(f"hashes_missing:{cell_dir}")
    raw = raw_path.read_text(encoding="utf-8")
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    if not isinstance(bundle, dict):
        raise ValueError("bundle_not_object")
    stored = json.loads(hashes_path.read_text(encoding="utf-8"))
    if not isinstance(stored, dict):
        raise ValueError("hashes_not_object")
    raw_sha = sha256_text(raw)
    bundle_sha = context_bundle_sha256(bundle)
    if stored.get("raw_sha256") != raw_sha:
        raise ValueError("raw_hash_mismatch")
    if stored.get("context_bundle_sha256") != bundle_sha:
        raise ValueError("bundle_hash_mismatch")
    if expect_bundle_sha and expect_bundle_sha != bundle_sha:
        raise ValueError("expect_bundle_sha_mismatch")
    return raw, bundle, {
        "raw_sha256": raw_sha,
        "context_bundle_sha256": bundle_sha,
    }


def resolve_vi_artifact_path(gen_cell_dir: Path, profile: str, chapter: int) -> Path:
    """Exact path to polished VI; reject .en.txt / ambiguous matches."""
    expected = Path(gen_cell_dir) / profile / f"ch{chapter:04d}.vi.txt"
    if not expected.is_file():
        raise FileNotFoundError(f"vi_missing:{expected}")
    if expected.name.endswith(".en.txt"):
        raise ValueError("en_artifact_rejected")
    text = expected.read_text(encoding="utf-8")
    if not text.strip():
        raise ValueError(f"vi_empty:{expected}")
    return expected


def worktree_fingerprint(repo_root: Path) -> dict[str, str]:
    """HEAD + content hash of dirty/untracked files (not just path list)."""
    import subprocess

    root = Path(repo_root)
    try:
        head = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(root), text=True
        ).strip()
    except Exception:
        head = ""
    try:
        status = subprocess.check_output(
            ["git", "status", "--porcelain", "-uall"], cwd=str(root), text=True
        )
    except Exception:
        status = ""
    dirty = bool(status.strip())
    parts: list[str] = [f"HEAD:{head}", f"STATUS:\n{status}"]
    for line in status.splitlines():
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[-1].strip()
        if not path.startswith("scripts/story_pipeline/") and not path.startswith(
            "story_data/seed_glossaries/"
        ):
            continue
        fp = root / path
        if fp.is_file():
            try:
                parts.append(f"{path}:{sha256_bytes(fp.read_bytes())}")
            except OSError:
                parts.append(f"{path}:UNREADABLE")
    return {
        "git_commit": head,
        "dirty": "1" if dirty else "0",
        "worktree_manifest_sha256": sha256_text("\n".join(parts)),
    }


def ollama_model_identity(ollama_url: str, model: str) -> dict[str, str]:
    """Record immutable digest from /api/tags when available."""
    import requests

    identity = {
        "model": model,
        "blob_digest": "",
        "modelfile_sha256": "",
        "details_sha256": "",
    }
    try:
        tags = requests.get(f"{ollama_url.rstrip('/')}/api/tags", timeout=30)
        tags.raise_for_status()
        for m in tags.json().get("models") or []:
            if str(m.get("name") or "") == model or str(m.get("model") or "") == model:
                identity["blob_digest"] = str(m.get("digest") or "")
                break
    except Exception:
        pass
    try:
        r = requests.post(
            f"{ollama_url.rstrip('/')}/api/show",
            json={"name": model},
            timeout=30,
        )
        r.raise_for_status()
        data = r.json()
    except Exception:
        return identity
    if not identity["blob_digest"]:
        identity["blob_digest"] = str(data.get("digest") or "")
    mf = data.get("modelfile") or ""
    if mf:
        identity["modelfile_sha256"] = sha256_text(mf)
    identity["details_sha256"] = sha256_text(
        json.dumps(
            {
                "details": data.get("details"),
                "parameters": data.get("parameters"),
                "template": data.get("template"),
            },
            sort_keys=True,
            default=str,
        )
    )
    return identity


# --- Calibration ---

JUDGE_PROMPT_HASH_SEED = (
    "fleet_en_deepread_v2|"
    + "|".join(SCORE_KEYS_V2)
    + "|blind_AB|temp0|seed7|excerpt_bme"
)


def calibration_stamp_payload(
    *,
    judge_identity: Mapping[str, str],
    floors: Mapping[str, float],
    prompt_hash: str,
) -> dict[str, Any]:
    return {
        "schema": "fleet_en_calibration_v1",
        "judge": dict(judge_identity),
        "floors": dict(floors),
        "score_keys": list(SCORE_KEYS_V2),
        "prompt_hash": prompt_hash,
        "excerpt_policy": "bme_or_full",
        "dual_order": True,
    }


def validate_calibration_stamp(
    stamp: Mapping[str, Any],
    *,
    judge_identity: Mapping[str, str],
    floors: Mapping[str, float],
    prompt_hash: str,
) -> tuple[bool, str]:
    if not isinstance(stamp, Mapping):
        return False, "not_object"
    if stamp.get("schema") != "fleet_en_calibration_v1":
        return False, "bad_schema"
    if not stamp.get("passed"):
        return False, "not_passed"
    if stamp.get("prompt_hash") != prompt_hash:
        return False, "prompt_hash_mismatch"
    j = stamp.get("judge") or {}
    got_blob = str(j.get("blob_digest") or "")
    want_blob = str(judge_identity.get("blob_digest") or "")
    if not got_blob or not want_blob:
        return False, "judge_blob_digest_required"
    if got_blob != want_blob:
        return False, "judge_digest_mismatch"
    if dict(stamp.get("floors") or {}) != dict(floors):
        return False, "floors_mismatch"
    if not stamp.get("live_anchor_ok"):
        return False, "live_anchor_required"
    return True, ""


def assert_no_live_fallback(*, snapshot_mode: bool, used_live: bool) -> None:
    if snapshot_mode and used_live:
        raise RuntimeError("snapshot_mode_live_fallback_forbidden")


# --- Strata ---

REQUIRED_STRATA: tuple[str, ...] = (
    "dialogue_known_pairs",
    "dialogue_unknown_pairs",
    "narration_heavy",
    "action",
    "idiom_literal_risk",
    "length_short",
    "length_long",
    "contract_rich",
    "contract_sparse",
)


def classify_cell_strata(
    *,
    raw_text: str,
    known_pair_count: int,
    contract_pair_count: int,
    short_chars: int = 2500,
    long_chars: int = 12000,
) -> set[str]:
    text = raw_text or ""
    n = len(text)
    quotes = _DIALOGUE_QUOTE.findall(text)
    dialogue_chars = sum(len(q) for q in quotes)
    dialogue_density = (dialogue_chars / n) if n else 0.0
    tags: set[str] = set()
    if quotes and known_pair_count > 0:
        tags.add("dialogue_known_pairs")
    if quotes and known_pair_count == 0:
        tags.add("dialogue_unknown_pairs")
    if dialogue_density < 0.08 and n > 800:
        tags.add("narration_heavy")
    if _ACTION_CUES.search(text):
        tags.add("action")
    if _IDIOM_CUES.search(text):
        tags.add("idiom_literal_risk")
    if n and n <= short_chars:
        tags.add("length_short")
    if n >= long_chars:
        tags.add("length_long")
    if contract_pair_count >= 2:
        tags.add("contract_rich")
    if contract_pair_count == 0:
        tags.add("contract_sparse")
    return tags


def strata_preflight(
    cell_tags: Iterable[set[str]],
    *,
    required: Sequence[str] = REQUIRED_STRATA,
) -> dict[str, Any]:
    covered: set[str] = set()
    for tags in cell_tags:
        covered |= set(tags)
    missing = [s for s in required if s not in covered]
    return {
        "ok": not missing,
        "covered": sorted(covered),
        "missing": missing,
        "required": list(required),
    }


# --- Matrix completeness ---


def matrix_cells_complete(
    present: Iterable[tuple[str, int, str]],
    *,
    stories: Sequence[str],
    chapters_by_story: Mapping[str, Sequence[int]],
    profiles: Sequence[str] = PROFILES_FAST_SPINE,
) -> bool:
    expected = {
        (sid, int(ch), prof)
        for sid in stories
        for ch in chapters_by_story.get(sid, ())
        for prof in profiles
    }
    seen = set(present)
    return bool(expected) and seen == expected


# --- Canary two-phase ---


@dataclass
class CanaryCommitGate:
    allowed: bool
    reason: str = ""


def canary_phase1_passed(
    *,
    det_blockers: int,
    deepread_cell_pass: bool,
    completeness: bool,
) -> bool:
    return det_blockers == 0 and deepread_cell_pass and completeness


def canary_allow_commit(
    *,
    phase1_ok: bool,
    source_sha_expected: str,
    source_sha_now: str,
    context_sha_expected: str,
    context_sha_now: str,
    already_wrote: bool = False,
) -> CanaryCommitGate:
    """Phase 2 gate: no write unless phase1 + source + context hashes match."""
    if already_wrote:
        return CanaryCommitGate(False, "already_wrote")
    if not phase1_ok:
        return CanaryCommitGate(False, "phase1_not_passed")
    if source_sha_expected != source_sha_now:
        return CanaryCommitGate(False, "source_hash_mismatch")
    if context_sha_expected != context_sha_now:
        return CanaryCommitGate(False, "context_bundle_hash_mismatch")
    return CanaryCommitGate(True, "ok")


def excerpt_bme(text: str, *, max_chars: int = 6000) -> str:
    """Full text if short; else beginning/middle/end spans."""
    t = text or ""
    if len(t) <= max_chars:
        return t
    third = max_chars // 3
    mid_start = max(0, (len(t) - third) // 2)
    parts = [
        t[:third],
        t[mid_start : mid_start + third],
        t[-third:],
    ]
    return "\n\n---\n\n".join(parts)


def floors_pass_minima(
    minima: Mapping[str, Mapping[str, float | None]],
    *,
    profiles: Sequence[str],
    floors: Mapping[str, float] = DEFAULT_FLOORS,
) -> list[str]:
    fails: list[str] = []
    for p in profiles:
        block = minima.get(p) or {}
        for k, floor in floors.items():
            v = block.get(k)
            if v is None:
                fails.append(f"missing_{p}_{k}")
            elif float(v) < float(floor):
                fails.append(f"floor_{p}_{k}:{v}<{floor}")
    return fails


def median(xs: Sequence[float]) -> float | None:
    if not xs:
        return None
    s = sorted(float(x) for x in xs)
    n = len(s)
    mid = n // 2
    if n % 2:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2.0
