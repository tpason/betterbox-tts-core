#!/usr/bin/env bash
# Bootstrap ai-devkit + third-party skills for BetterBox-TTS Cursor workflow.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

echo "[1/4] ai-devkit install from .ai-devkit.json..."
npx ai-devkit@latest install --overwrite

echo "[2/4] taste-skill..."
npx skills add https://github.com/Leonxlnx/taste-skill

echo "[3/4] addyosmani/agent-skills + ponytail..."
npx skills add https://github.com/addyosmani/agent-skills
npx skills add https://github.com/DietrichGebert/ponytail

echo "[4/4] link BetterBox project skills (.cursor/skills → .agents/skills)..."
mkdir -p .agents/skills

# All project skills referenced by skill-auto-routing.mdc
BETTERBOX_SKILLS=(
  betterbox-implementation
  betterbox-pipeline-ops
  betterbox-code-review
  betterbox-regressor
  betterbox-translate-qa
  betterbox-agency-orchestrator
  betterbox-devops
  betterbox-audio-ops
  pipeline-gotchas
  multi-agent-handoff
  awesome-agent-skills
)

link_project_skill() {
  local skill="$1"
  local src="$REPO_ROOT/.cursor/skills/$skill"
  local dst="$REPO_ROOT/.agents/skills/$skill"
  if [[ ! -d "$src" ]]; then
    echo "  skip $skill (no .cursor/skills/$skill)"
    return 0
  fi
  if [[ -L "$dst" && "$(readlink -f "$dst")" == "$(readlink -f "$src")" ]]; then
    echo "  ok $skill (already linked)"
    return 0
  fi
  rm -rf "$dst"
  ln -s "$src" "$dst"
  echo "  linked $skill"
}

for skill in "${BETTERBOX_SKILLS[@]}"; do
  link_project_skill "$skill"
done

chmod +x "$REPO_ROOT/scripts/request_codex_review.sh"

echo ""
echo "Done."
echo "  ai-devkit: .ai-devkit.json + docs/ai/"
echo "  Codex review: bash scripts/request_codex_review.sh [--plan]"
echo "  Verify Codex: ai-devkit agent list --json"
