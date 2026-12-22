#!/usr/bin/env bash
# Sourceable: apply or clear Latency E1 `fast` env pack (Codex opt-in).
# Usage:
#   NOVEL_FAST_PROFILE=1 source scripts/story_pipeline/apply_novel_fast_env.sh
#   NOVEL_FAST_PROFILE=0 source ...   # restore prior values if pack was applied
#   APPLY_NOVEL_FAST_PRINT=1 source ...  # print key=value
#
# Does not start workers. Safe for tests.

_apply_novel_fast_keys=(
  NOVEL_VOICE_REWRITE
  NOVEL_VOICE_REWRITE_MODE
  NOVEL_TRANSLATE_MODE
  NOVEL_SPINE_PROFILE
  NOVEL_SKIP_POLISH
  NOVEL_SKIP_FINAL_QA
  NOVEL_SKIP_LLM_QA
  NOVEL_SKIP_TAR
  NOVEL_TAR_MAX_ITER
  NOVEL_RESOLVER_RISKS
  QUALITY_BLOCK_RELATION_REGISTER
  NOVEL_RELATION_FORBIDDEN_MOP
  NUM_CTX
)

_fast_on=0
case "${NOVEL_FAST_PROFILE:-0}" in
  1|true|yes|on|TRUE|YES|ON) _fast_on=1 ;;
esac

_save_fast_prev() {
  local k v
  for k in "${_apply_novel_fast_keys[@]}"; do
    eval "v=\${$k-__UNSET__}"
    eval "export _NOVEL_FAST_SAVE_$k=\"\$v\""
  done
}

_restore_fast_prev() {
  local k v
  for k in "${_apply_novel_fast_keys[@]}"; do
    eval "v=\${_NOVEL_FAST_SAVE_$k-__MISSING__}"
    if [[ "$v" == "__MISSING__" || "$v" == "__UNSET__" ]]; then
      unset "$k" 2>/dev/null || true
    else
      export "$k=$v"
    fi
    unset "_NOVEL_FAST_SAVE_$k" 2>/dev/null || true
  done
}

if [[ "$_fast_on" == "1" ]]; then
  if [[ "${_NOVEL_FAST_APPLIED:-0}" != "1" ]]; then
    _save_fast_prev
  fi
  export NOVEL_FAST_PROFILE=1
  export NOVEL_VOICE_REWRITE=1
  export NOVEL_VOICE_REWRITE_MODE=stiff_only
  export NOVEL_TRANSLATE_MODE=voice_draft
  export NOVEL_SPINE_PROFILE=1
  export NOVEL_SKIP_POLISH=1
  export NOVEL_SKIP_FINAL_QA=1
  export NOVEL_SKIP_LLM_QA=1
  # Keep det TAR fixes; LLM revise capped (SKIP_TAR=1 would drop det scan too).
  export NOVEL_SKIP_TAR=0
  export NOVEL_TAR_MAX_ITER=1
  export NOVEL_RESOLVER_RISKS=medium,high
  export QUALITY_BLOCK_RELATION_REGISTER=1
  export NOVEL_RELATION_FORBIDDEN_MOP=1
  export NUM_CTX=16384
  export _NOVEL_FAST_APPLIED=1
else
  export NOVEL_FAST_PROFILE=0
  if [[ "${_NOVEL_FAST_APPLIED:-0}" == "1" ]]; then
    _restore_fast_prev
    export _NOVEL_FAST_APPLIED=0
  fi
fi
unset _fast_on

if [[ "${APPLY_NOVEL_FAST_PRINT:-0}" == "1" ]]; then
  for k in NOVEL_FAST_PROFILE "${_apply_novel_fast_keys[@]}"; do
    eval "v=\${$k-__UNSET__}"
    printf '%s=%s\n' "$k" "$v"
  done
fi
