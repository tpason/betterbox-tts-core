#!/usr/bin/env bash
# Crawl health for public VPS. Exit 0 = healthy enough, 1 = critical.
#
# Catches the class of bugs that leave containers "Up" while producing no
# chapters: TypeError API skew, mass fail+backoff, empty claim loops.
#
# Usage (on VPS or via ssh):
#   bash docker/scripts/check_public_crawl_health.sh
# Env:
#   DEPLOY_DIR COMPOSE_FILE ENV_FILE
#   CRAWL_MAX_FAIL_RATIO (default 0.25 of stories with last_crawl_status=failed)
#   CRAWL_MIN_CHAPTERS_7D (default 1 — soft; set higher in prod alert)
set -euo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-/opt/linhquyen}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.public.yml}"
ENV_FILE="${ENV_FILE:-.env.public}"
CRAWL_MAX_FAIL_RATIO="${CRAWL_MAX_FAIL_RATIO:-0.25}"
CRAWL_MIN_CHAPTERS_7D="${CRAWL_MIN_CHAPTERS_7D:-1}"

cd "$DEPLOY_DIR"

fail() { echo "[crawl-health] FAIL: $*" >&2; exit 1; }
ok() { echo "[crawl-health] $*"; }

compose() {
  docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@"
}

# 1) containers up
status="$(compose --profile crawl ps --format '{{.Name}} {{.Status}}' 2>/dev/null || true)"
echo "$status" | grep -q 'story-crawler' || fail "story-crawler not running"
echo "$status" | grep -qi 'story-crawler.*Up' || fail "story-crawler not Up ($status)"
ok "containers: $(echo "$status" | tr '\n' '; ')"

# 2) parse_catalog contract via AST only (no heavy imports / optional deps).
compose exec -T story-crawler python - <<'PY' || fail "parse_catalog contract broken inside crawler container"
import ast
from pathlib import Path

def catalog_params(path: Path) -> set[str] | None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "parse_catalog":
            names = {a.arg for a in node.args.args} | {a.arg for a in node.args.kwonlyargs}
            if node.args.kwarg is not None:
                names.add("**")
            return names
    return None

def module_to_path(mod: str) -> Path:
    # scripts.story_pipeline.foo -> scripts/story_pipeline/foo.py
    return Path(*mod.split(".")).with_suffix(".py")

caller = Path("scripts/story_pipeline/crawl_stories_from_db.py")
tree = ast.parse(caller.read_text(encoding="utf-8"))
modmap: dict[str, str] = {}
for node in tree.body:
    if isinstance(node, ast.ImportFrom) and node.module:
        for n in node.names:
            if n.name == "parse_catalog":
                modmap[n.asname or n.name] = node.module

calls: list[tuple[int, str, str, list[str]]] = []
class V(ast.NodeVisitor):
    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id in modmap:
            calls.append(
                (
                    node.lineno,
                    node.func.id,
                    modmap[node.func.id],
                    [k.arg for k in node.keywords if k.arg],
                )
            )
        self.generic_visit(node)
V().visit(tree)

bad: list[str] = []
for lineno, alias, mod, kws in calls:
    path = module_to_path(mod)
    params = catalog_params(path)
    if params is None:
        bad.append(f"L{lineno} {alias}: parse_catalog missing in {path}")
        continue
    if "**" in params:
        continue
    miss = [k for k in kws if k not in params]
    if miss:
        bad.append(f"L{lineno} {alias} ({path.name}) rejects {miss}")

tf_params = catalog_params(Path("scripts/story_pipeline/crawl_truyenfull_today_chapters.py")) or set()
if "min_page" not in tf_params:
    bad.append("truyenfull parse_catalog missing min_page")

if bad:
    raise SystemExit("contract: " + "; ".join(bad))
print(f"contract ok calls={len(calls)}")
PY

# 3) DB signals
stats="$(compose exec -T postgres psql -U betterbox -d betterbox_story -v ON_ERROR_STOP=1 -At -F '|' -c \
  "SELECT
     (SELECT count(*) FROM chapters WHERE created_at >= now() - interval '7 days'),
     (SELECT count(*) FROM stories WHERE metadata->>'last_crawl_status' = 'failed'),
     (SELECT count(*) FROM stories WHERE is_active),
     (SELECT count(*) FROM stories WHERE COALESCE((metadata->>'next_catalog_check_at')::timestamptz, '-infinity') > now()),
     (SELECT COALESCE(
        (count(*) FILTER (WHERE metadata->>'last_crawl_status'='failed'))::float
        / NULLIF(count(*) FILTER (WHERE metadata ? 'last_crawl_status'), 0), 0)
      FROM stories);")"
chapters_7d="$(echo "$stats" | cut -d'|' -f1)"
failed_n="$(echo "$stats" | cut -d'|' -f2)"
total_n="$(echo "$stats" | cut -d'|' -f3)"
blocked_n="$(echo "$stats" | cut -d'|' -f4)"
rated="$(echo "$stats" | cut -d'|' -f5)"

ok "db chapters_7d=$chapters_7d failed=$failed_n active=$total_n blocked_next_check=$blocked_n fail_ratio=$rated"

if [ "${chapters_7d:-0}" -lt "$CRAWL_MIN_CHAPTERS_7D" ]; then
  fail "chapters created in 7d=$chapters_7d < min=$CRAWL_MIN_CHAPTERS_7D (crawler likely stuck)"
fi

ok "fail_ratio_among_status=$rated (max=$CRAWL_MAX_FAIL_RATIO)"
python3 - "$rated" "$CRAWL_MAX_FAIL_RATIO" <<'PY' || fail "fail ratio too high"
import sys
r, m = float(sys.argv[1]), float(sys.argv[2])
raise SystemExit(0 if r <= m else 1)
PY

# 4) recent logs: TypeError keyword = instant critical
if compose logs --since=2h story-crawler 2>/dev/null | grep -q "unexpected keyword argument"; then
  fail "crawler logs show TypeError unexpected keyword (API skew) in last 2h"
fi

ok "pass"
