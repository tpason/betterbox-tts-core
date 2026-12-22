"""Ollama context budget helpers — estimate, warn, and log truncation risk."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable

# Vietnamese/CJK-heavy text: ~3 chars/token is a conservative heuristic.
CHARS_PER_TOKEN_ESTIMATE = 3
CTX_WARN_PRE_CALL_RATIO = 0.75
CTX_WARN_POST_CALL_RATIO = 0.80
CTX_ALERT_RATIO = float(os.environ.get("CTX_ALERT_RATIO", "0.70") or "0.70")
CTX_TRUNCATE_RETRY_RATIO = 0.85
REPAIR_HINTS_MAX_CHARS = int(os.environ.get("REPAIR_HINTS_MAX_CHARS", "800") or "800")

LogFn = Callable[[str], None]


def with_think(payload: dict[str, Any], think: bool) -> dict[str, Any]:
    """Set Ollama ``think`` flag on a chat payload.

    qwen3.5 ignores ``/no_think`` in the prompt and will burn the whole
    ``num_predict`` budget into ``message.thinking`` with empty ``content``.
    Callers that want direct prose must pass ``think=False``; QA/resolver
    paths that want reasoning should pass ``think=True``.
    """
    out = dict(payload)
    out["think"] = bool(think)
    return out


def model_wants_think_false(model: str) -> bool:
    """Prose paths for qwen3.5 must force think:false (gotcha 2026-07-13)."""
    name = (model or "").strip().lower()
    return name.startswith("qwen3.5") or "qwen3.5:" in name


def unload_ollama_model(
    ollama_url: str,
    model: str,
    *,
    timeout: int = 60,
) -> None:
    """Ask Ollama to drop a model from VRAM (keep_alive=0).

    Codex: on 16 GB GPUs, do not coreside 14B + 9B — unload between stages.
    """
    import requests

    name = (model or "").strip()
    if not name:
        return
    base = (ollama_url or "http://127.0.0.1:11434").rstrip("/")
    try:
        requests.post(
            f"{base}/api/generate",
            json={"model": name, "keep_alive": 0, "prompt": ""},
            timeout=timeout,
        )
    except Exception:  # noqa: BLE001
        pass


@dataclass(frozen=True)
class OllamaContextMetrics:
    prompt_eval_count: int
    num_ctx: int
    estimated_chars: int

    @property
    def estimated_tokens(self) -> int:
        return max(1, self.estimated_chars // CHARS_PER_TOKEN_ESTIMATE)

    @property
    def eval_pct(self) -> int:
        if not self.num_ctx:
            return 0
        return int(self.prompt_eval_count / self.num_ctx * 100)

    @property
    def est_pct(self) -> int:
        if not self.num_ctx:
            return 0
        return int(self.estimated_tokens / self.num_ctx * 100)


def resolve_num_ctx(cli_value: int | None = None, *, default: int = 16384) -> int:
    """Use max(CLI, OLLAMA_CONTEXT_LENGTH) so serve env and worker stay aligned."""
    env_raw = os.environ.get("OLLAMA_CONTEXT_LENGTH", "").strip()
    env_val = int(env_raw) if env_raw.isdigit() else 0
    cli = int(cli_value or 0)
    base = cli if cli > 0 else default
    if env_val > 0:
        return max(base, env_val)
    return base


def estimate_chars_from_messages(messages: list[dict[str, str]]) -> int:
    return sum(len(str(m.get("content") or "")) for m in messages)


def warn_pre_call_budget(
    messages: list[dict[str, str]],
    num_ctx: int,
    label: str,
    *,
    log: LogFn = print,
) -> int:
    """Log [CTX_WARN] before call when estimate exceeds budget. Returns estimated tokens."""
    chars = estimate_chars_from_messages(messages)
    est = max(1, chars // CHARS_PER_TOKEN_ESTIMATE)
    if num_ctx <= 0:
        return est
    pct = int(est / num_ctx * 100)
    if pct >= int(CTX_WARN_PRE_CALL_RATIO * 100):
        log(
            f"[CTX_WARN] {label}: estimated ~{est}/{num_ctx} tokens ({pct}%) — "
            "may truncate; use --prompt-profile fast or raise --num-ctx / OLLAMA_CONTEXT_LENGTH"
        )
    return est


def ctx_alert_threshold_pct() -> int:
    return int(CTX_ALERT_RATIO * 100)


def log_prompt_eval(
    data: dict[str, Any],
    num_ctx: int,
    label: str,
    *,
    estimated_chars: int = 0,
    log: LogFn = print,
) -> OllamaContextMetrics:
    prompt_eval = int(data.get("prompt_eval_count") or 0)
    metrics = OllamaContextMetrics(
        prompt_eval_count=prompt_eval,
        num_ctx=num_ctx,
        estimated_chars=estimated_chars,
    )
    if prompt_eval > 0:
        log(f"[CTX] {label}: prompt_eval={prompt_eval}/{num_ctx} ({metrics.eval_pct}%)")
        if metrics.eval_pct >= int(CTX_WARN_POST_CALL_RATIO * 100):
            log(
                f"[CTX_WARN] {label}: prompt_eval >= {int(CTX_WARN_POST_CALL_RATIO * 100)}% "
                f"of num_ctx={num_ctx} — truncation likely"
            )
        elif metrics.eval_pct >= ctx_alert_threshold_pct():
            log(
                f"[CTX_ALERT] {label}: prompt_eval={prompt_eval}/{num_ctx} ({metrics.eval_pct}%) "
                f"— approaching context budget (alert>={ctx_alert_threshold_pct()}%)"
            )
    elif estimated_chars > 0:
        log(
            f"[CTX] {label}: estimate ~{metrics.estimated_tokens}/{num_ctx} tokens "
            f"({metrics.est_pct}%) — prompt_eval_count not in response"
        )
    return metrics


def should_retry_compact_context(metrics: OllamaContextMetrics) -> bool:
    return metrics.prompt_eval_count > 0 and metrics.eval_pct >= int(CTX_TRUNCATE_RETRY_RATIO * 100)


def pre_call_over_budget(messages: list[dict[str, str]], num_ctx: int) -> bool:
    if num_ctx <= 0:
        return False
    est = estimate_chars_from_messages(messages)
    return (est // CHARS_PER_TOKEN_ESTIMATE) >= int(num_ctx * CTX_WARN_PRE_CALL_RATIO)


def cap_repair_hints(text: str, *, max_chars: int | None = None) -> str:
    """Trim repair hints so quality retries do not blow the Ollama context budget."""
    raw = (text or "").strip()
    if not raw:
        return ""
    limit = max_chars if max_chars is not None else REPAIR_HINTS_MAX_CHARS
    if limit <= 0 or len(raw) <= limit:
        return raw
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    kept: list[str] = []
    used = 0
    for line in reversed(lines):
        extra = len(line) + (1 if kept else 0)
        if used + extra > limit:
            break
        kept.insert(0, line)
        used += extra
    if not kept:
        return raw[:limit].rstrip() + "..."
    if len(kept) < len(lines):
        kept.insert(0, f"[... {len(lines) - len(kept)} older hint(s) omitted ...]")
    return "\n".join(kept)


def scale_novel_num_ctx(base: int) -> dict[str, int]:
    """Map worker num_ctx to per-pass novel pipeline budgets (never exceed base)."""
    base = max(4096, int(base or 16384))
    return {
        "resolver": min(8192, base),
        "translator": base,
        "qa": min(16384, base),
        "polisher": base,
        "final_qa": base,
    }


def record_chat_response(
    data: dict[str, Any],
    num_ctx: int,
    label: str,
    tracker: OllamaContextTracker | None,
    *,
    estimated_chars: int = 0,
    log: LogFn = print,
) -> OllamaContextMetrics:
    metrics = log_prompt_eval(data, num_ctx, label, estimated_chars=estimated_chars, log=log)
    if tracker is not None:
        tracker.record(metrics)
    return metrics


@dataclass
class OllamaContextTracker:
    """Accumulates per-chapter Ollama context stats for story_jobs.result_payload."""

    num_ctx: int = 16384
    prompt_eval_max: int = 0
    ctx_pct_max: int = 0
    compact_retries: int = 0
    ollama_calls: int = 0
    term_fix_calls: int = 0

    def record(self, metrics: OllamaContextMetrics) -> None:
        self.ollama_calls += 1
        if metrics.prompt_eval_count > self.prompt_eval_max:
            self.prompt_eval_max = metrics.prompt_eval_count
        if metrics.eval_pct > self.ctx_pct_max:
            self.ctx_pct_max = metrics.eval_pct

    def record_compact(self) -> None:
        self.compact_retries += 1

    def record_term_fix(self, metrics: OllamaContextMetrics) -> None:
        self.term_fix_calls += 1
        self.record(metrics)

    def to_payload(self) -> dict[str, int]:
        alert = ctx_alert_threshold_pct()
        return {
            "num_ctx": self.num_ctx,
            "prompt_eval_max": self.prompt_eval_max,
            "ctx_pct_max": self.ctx_pct_max,
            "ctx_alert_threshold": alert,
            "ctx_alert": int(self.ctx_pct_max >= alert),
            "compact_retries": self.compact_retries,
            "ollama_calls": self.ollama_calls,
            "term_fix_calls": self.term_fix_calls,
        }


def ollama_chat_with_retry(
    url: str,
    payload: dict[str, Any],
    *,
    timeout: int | float = 300,
    retries: int | None = None,
    backoff_s: float | None = None,
    label: str = "ollama",
) -> Any:
    """POST /api/chat with retries on transient HTTP / connection errors.

    Bulk translate/polish must not die on a single Ollama 500. Retries are
    opt-in via count; default from env ``OLLAMA_HTTP_RETRIES`` (3) and
    ``OLLAMA_HTTP_BACKOFF_S`` (2.0).

    Retries: connection/timeouts and HTTP 408/429/5xx only. Other 4xx raise
    immediately (bad request / auth — not transient).
    """
    import logging
    import time

    import requests

    log = logging.getLogger(__name__)
    if retries is None:
        raw = os.environ.get("OLLAMA_HTTP_RETRIES", "3").strip()
        retries = int(raw) if raw.isdigit() else 3
    if backoff_s is None:
        try:
            backoff_s = float(os.environ.get("OLLAMA_HTTP_BACKOFF_S", "2") or "2")
        except ValueError:
            backoff_s = 2.0
    retries = max(1, int(retries))
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            resp = requests.post(url, json=payload, timeout=timeout)
            status = int(getattr(resp, "status_code", 0) or 0)
            if status >= 400:
                retryable = status in {408, 429} or status >= 500
                if retryable and attempt < retries - 1:
                    sleep_for = float(backoff_s) * (2**attempt)
                    log.warning(
                        "[OLLAMA_RETRY] %s attempt=%d/%d status=%d sleep=%.1fs",
                        label,
                        attempt + 1,
                        retries,
                        status,
                        sleep_for,
                    )
                    time.sleep(sleep_for)
                    continue
                resp.raise_for_status()
            return resp
        except (requests.Timeout, requests.ConnectionError, OSError) as exc:
            last_exc = exc
            if attempt >= retries - 1:
                break
            sleep_for = float(backoff_s) * (2**attempt)
            log.warning(
                "[OLLAMA_RETRY] %s attempt=%d/%d err=%s sleep=%.1fs",
                label,
                attempt + 1,
                retries,
                exc,
                sleep_for,
            )
            time.sleep(sleep_for)
        except requests.RequestException as exc:
            # Non-retryable HTTP already raised via raise_for_status above.
            last_exc = exc
            break
    assert last_exc is not None
    raise last_exc
