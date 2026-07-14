---
name: awesome-agent-skills
description: Discover and install third-party agent skills from the VoltAgent awesome-agent-skills catalog via npx skills find/add. Use when user asks to find, browse, or add external skills, or when no existing skill matches a specialized task (Postgres, Next.js, Firecrawl, testing, security).
---

# Awesome Agent Skills (catalog)

[VoltAgent/awesome-agent-skills](https://github.com/VoltAgent/awesome-agent-skills) is a **curated index** (~1500 skills) — not an installable skill bundle. The repo has only README + links; `npx skills add` on it returns "No valid skills found".

## Discover

```bash
npx skills find <keyword>              # e.g. postgres, next, pytest, firecrawl
npx skills find <keyword> --owner supabase
```

Browse the catalog: https://github.com/VoltAgent/awesome-agent-skills

## Install one skill

```bash
npx skills add <owner/repo@skill-name> -y
# examples:
npx skills add supabase/agent-skills@supabase-postgres-best-practices -y
npx skills add trailofbits/skills@modern-python -y
npx skills add vercel-labs/openreview@next-best-practices -y
```

Skills land in `.agents/skills/` (gitignored). Project skills stay in `.cursor/skills/` (committed).

## BetterBox-relevant picks (cherry-pick only — do not bulk-install)

| Need | Catalog skill | Install |
|------|---------------|---------|
| PostgreSQL / story_db | supabase-postgres-best-practices | `npx skills add supabase/agent-skills@supabase-postgres-best-practices -y` |
| story_reader Next.js | next-best-practices | `npx skills add vercel-labs/openreview@next-best-practices -y` |
| Pipeline Python tooling | modern-python | `npx skills add trailofbits/skills@modern-python -y` |
| Crawl / scrape integrations | firecrawl-* | `npx skills find firecrawl` then pick one |

**Already installed in this repo:** addyosmani/agent-skills, ponytail, taste-skill, ai-devkit, BetterBox domain skills. Prefer those before adding more.

## Security

Catalog is curated, **not audited**. Review SKILL.md and scripts before install. See catalog [Security Notice](https://github.com/VoltAgent/awesome-agent-skills#-security-notice).

## Workflow for agent

1. Check existing `.agents/skills/` and `skill-auto-routing.mdc` first.
2. If gap remains, run `npx skills find <keyword>`.
3. Propose 1–2 candidates to user; install only after confirmation (unless user said "add it").
4. After install, add routing hint to `.cursor/rules/skill-auto-routing.mdc` if the skill will be used often.
