#!/usr/bin/env python3
"""Contract: crawl_stories_from_db kwargs must match each source parse_catalog()."""
from __future__ import annotations

import ast
import importlib
import inspect
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CALLER = ROOT / "scripts" / "story_pipeline" / "crawl_stories_from_db.py"


def _alias_map(tree: ast.AST) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in tree.body:  # type: ignore[attr-defined]
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        if "crawl_" not in node.module and "catalog" not in node.module:
            continue
        for n in node.names:
            if n.name == "parse_catalog":
                aliases[n.asname or n.name] = node.module
    return aliases


def _calls(tree: ast.AST, aliases: dict[str, str]) -> list[tuple[int, str, str, list[str]]]:
    out: list[tuple[int, str, str, list[str]]] = []

    class V(ast.NodeVisitor):
        def visit_Call(self, node: ast.Call) -> None:
            if isinstance(node.func, ast.Name) and node.func.id in aliases:
                kws = [k.arg for k in node.keywords if k.arg]
                out.append((node.lineno, node.func.id, aliases[node.func.id], kws))
            self.generic_visit(node)

    V().visit(tree)
    return out


def test_parse_catalog_kwargs_match_signatures():
    src = CALLER.read_text(encoding="utf-8")
    tree = ast.parse(src)
    aliases = _alias_map(tree)
    assert aliases, "expected parse_catalog imports in crawl_stories_from_db.py"
    mismatches: list[str] = []
    for lineno, alias, modname, kws in _calls(tree, aliases):
        mod = importlib.import_module(modname)
        sig = inspect.signature(mod.parse_catalog)
        params = set(sig.parameters)
        has_varkw = any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        bad = [k for k in kws if k not in params and not has_varkw]
        if bad:
            mismatches.append(
                f"L{lineno} {alias} -> {modname}.parse_catalog{sig} rejects kwargs={bad}"
            )
    assert not mismatches, "parse_catalog contract broken:\n" + "\n".join(mismatches)


def test_truyenfull_parse_catalog_accepts_min_page():
    """Regression for VPS outage 2026-07: caller passed min_page, callee lacked it."""
    from scripts.story_pipeline.crawl_truyenfull_today_chapters import parse_catalog

    assert "min_page" in inspect.signature(parse_catalog).parameters
