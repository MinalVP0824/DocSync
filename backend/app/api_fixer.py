"""
DocSync - Step 13: API fixer agent.
Receives the Verifier's problems for specific endpoints and asks the model to correct
just those endpoints, showing it the code, its previous answer and the problems.
Fixes are saved and applied every time API.md is rebuilt, so they survive future runs.
"""
import json
from pathlib import Path

from app import config, llm
from app import api_writer as aw

FIX_VERSION = "v1"


def entry_key(e: dict) -> str:
    return f"{e['file']}:{e['line']}:{e['handler']}"


def code_hash(e: dict) -> str:
    return aw.make_hash(e["code"])


def context_for(hier: dict, focus: str) -> str:
    # Must match the writer's context exactly, so its cached batches are reused
    return f'the project "{hier["overview"]["project_name"]}" (documentation focus: {focus or "general"})'


# ---------- saved fixes ----------
def store_path(repo_name: str) -> Path:
    folder = config.CACHE_DIR / repo_name
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "api_fixes.json"


def load_store(repo_name: str) -> dict:
    path = store_path(repo_name)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"fixes": {}, "responses": {}}


def save_store(repo_name: str, store: dict):
    store_path(repo_name).write_text(json.dumps(store, indent=2), encoding="utf-8")


# ---------- rebuilding the endpoint list (no LLM calls) ----------
def prefill_batches(items: list, cache: dict, context: str, model: str):
    """If the writer recovered a batch one-by-one, only single-item results are cached.
    Rebuild the batch entry in memory from them so no new LLM call is made."""
    for b in range(0, len(items), aw.ROUTE_BATCH):
        batch = items[b:b + aw.ROUTE_BATCH]
        key = aw.make_hash(aw.PROMPT_VERSION, model, aw.route_prompt(context, batch))
        if key in cache:
            continue
        raws = []
        for i, item in enumerate(batch, start=1):
            single_key = aw.make_hash(aw.PROMPT_VERSION, model, aw.route_prompt(context, [item]))
            for r in cache.get(single_key, []):
                if isinstance(r, dict):
                    raws.append({**r, "index": i})
                    break
        cache[key] = raws


def load_entries(repo_path: Path, scan: dict, parsed: dict, hier: dict, focus: str):
    """Rebuild the endpoints exactly as the API writer did, from its cache."""
    reader = aw.FileReader(repo_path)
    cache_file = config.CACHE_DIR / scan["repo_name"] / "api_batches.json"
    cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}
    model = llm.get_model(config.LLM_PROVIDER, aw.TIER)
    context = context_for(hier, focus)
    stats = {"removed": 0, "added": 0, "missing": 0, "realigned": 0, "rejected": 0}

    prefixes = aw.blueprint_prefixes(scan, reader)
    items = aw.collect_routes(parsed, reader, prefixes)
    prefill_batches(items, cache, context, model)
    entries = aw.run_batches(items, aw.ROUTE_BATCH, aw.route_prompt, "endpoints",
                             aw.normalise_endpoint, context, cache, cache_file, model,
                             stats, lambda message: None)
    return entries, prefixes


def apply_saved_fixes(entries: list[dict], store: dict) -> int:
    """Replace an endpoint's docs with its saved fix (only if its code is unchanged)."""
    applied = 0
    stats = {"removed": 0, "added": 0, "missing": 0}
    for e in entries:
        fix = store["fixes"].get(entry_key(e))
        if fix and fix.get("code_hash") == code_hash(e):
            e["doc"] = aw.normalise_endpoint(fix["raw"], e, stats)   # same validation as before
            e["fixed"] = True
            applied += 1
    return applied


def refresh_api_doc(repo_path: Path, scan: dict, parsed: dict, hier: dict,
                    focus: str = "", on_progress=print) -> list[dict] | None:
    """Apply all saved fixes, rewrite API.md, and return the endpoints (HTTP mode only)."""
    if not parsed["routes"]:
        return None
    entries, prefixes = load_entries(repo_path, scan, parsed, hier, focus)
    applied = apply_saved_fixes(entries, load_store(scan["repo_name"]))
    if applied:
        markdown = aw.http_markdown(hier["overview"]["project_name"], entries, hier,
                                    scan["commit"], prefixes)
        path = config.OUTPUT_DIR / scan["repo_name"] / "docs" / "API.md"
        path.write_text(markdown, encoding="utf-8")
        on_progress(f"API fixer: applied {applied} saved fixes to API.md")
    return entries


# ---------- generating new fixes ----------
def fix_prompt(context: str, entry: dict, problems: list[str]) -> str:
    base = aw.route_prompt(context, [entry])
    previous = json.dumps(entry["doc"], indent=1)[:2500]
    bullets = "\n".join(f"- {p}" for p in problems)
    return (
        base
        + "\n\nA reviewer compared the PREVIOUS documentation of this endpoint with the code "
          "and found these problems:\n" + bullets
        + "\n\nPREVIOUS documentation (JSON):\n" + previous
        + f'\n\nReturn the CORRECTED documentation in the same JSON format (key "endpoints" '
          f'with exactly one object, index 1, handler "{entry["handler"]}"). Keep everything '
          f"that was correct. The example_request must use the URL path {entry['paths'][0]} "
          "(fill in example values for any parameters)."
    )


def fix_api(repo_path: Path, scan: dict, parsed: dict, hier: dict, focus: str,
            issues: list[dict], on_progress=print) -> dict:
    result = {"fixed": 0, "cached": 0, "failed": 0}
    if not parsed["routes"]:
        return result

    feedback = {}
    for issue in issues:
        if issue.get("fixable") and issue.get("key"):
            feedback.setdefault(issue["key"], []).append(issue["detail"])
    if not feedback:
        return result

    repo_name = scan["repo_name"]
    store = load_store(repo_name)
    entries, _ = load_entries(repo_path, scan, parsed, hier, focus)
    apply_saved_fixes(entries, store)            # "previous" = latest version
    context = context_for(hier, focus)

    for e in entries:
        key = entry_key(e)
        problems = feedback.get(key)
        if not problems:
            continue
        label = aw.item_label(e)
        feedback_hash = aw.make_hash(FIX_VERSION, code_hash(e), sorted(problems))
        try:
            if feedback_hash in store["responses"]:
                raw = store["responses"][feedback_hash]
                result["cached"] += 1
            else:
                replies = aw.call_llm(fix_prompt(context, e, problems), "endpoints")
                raw = next((r for r in replies if isinstance(r, dict)), None)
                if raw is None:
                    raise ValueError("model returned no endpoint")
                store["responses"][feedback_hash] = raw
                result["fixed"] += 1
            store["fixes"][key] = {"code_hash": code_hash(e), "raw": raw}
            save_store(repo_name, store)
            on_progress(f"API fixer: {label} - corrected ({len(problems)} problems)")
        except Exception as ex:
            result["failed"] += 1
            on_progress(f"API fixer: {label} - FAILED: {str(ex)[:80]}")
    return result