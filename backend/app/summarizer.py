"""
DocSync - Step 6: File Summarizer agent.
For each code file: give the LLM the exact parser facts + the source code,
get back a structured JSON summary. Results are cached by file hash, so
unchanged files are never summarised twice.
"""
import hashlib
import json
import time
from collections import Counter
from pathlib import Path

from app import config, llm

PROMPT_VERSION = "v2"          # change this to force all summaries to be redone
MAX_CODE_CHARS = 4000          # ~1000 tokens of code per file (free-tier friendly)
MAX_FACTS_CHARS = 2500
MIN_LINES = 3                  # skip tiny files like empty __init__.py

ROLES = [
    "entry point", "API/routes", "data model", "business logic", "utility",
    "configuration", "database", "tests", "UI component", "other",
]

SYSTEM_PROMPT = (
    "You are a senior software engineer writing internal documentation. "
    "You are precise, concise and never invent functions, classes or behaviour "
    "that are not in the code."
)


# ---------- building the prompt ----------
def format_facts(info: dict) -> str:
    """Turn parser output for one file into a compact text block."""
    lines = []
    if info.get("docstring"):
        lines.append(f"Module docstring: {info['docstring']}")
    if info.get("imports_internal"):
        lines.append(f"Imports from this repo: {', '.join(info['imports_internal'])}")

    if info.get("functions"):
        lines.append("Functions:")
        for fn in info["functions"][:15]:
            doc = f" - {fn['docstring'][:80]}" if fn["docstring"] else ""
            lines.append(f"  {fn['signature']}{doc}")

    if info.get("classes"):
        lines.append("Classes:")
        for cls in info["classes"][:10]:
            bases = f"({', '.join(cls['bases'])})" if cls["bases"] else ""
            methods = ", ".join(m["name"] for m in cls["methods"][:12])
            doc = f" - {cls['docstring'][:80]}" if cls["docstring"] else ""
            lines.append(f"  class {cls['name']}{bases}{doc}")
            if methods:
                lines.append(f"    methods: {methods}")

    if info.get("routes"):
        lines.append("API routes:")
        for r in info["routes"][:15]:
            lines.append(f"  {r['method']} {r['path']} -> {r['function']}")

    if info.get("constants"):
        lines.append("Constants: " + ", ".join(c["name"] for c in info["constants"][:10]))

    text = "\n".join(lines) or "(no structured facts - parser does not support this language)"
    return text[:MAX_FACTS_CHARS]


def truncate_code(code: str) -> str:
    if len(code) <= MAX_CODE_CHARS:
        return code
    remaining = code[MAX_CODE_CHARS:].count("\n")
    return code[:MAX_CODE_CHARS] + f"\n\n... [truncated - {remaining} more lines not shown] ..."


def build_prompt(repo_name: str, path: str, language: str, lines: int,
                 facts: str, code: str) -> str:
    return f"""Summarise ONE file from a software project.

Project: {repo_name}
File: {path} ({language}, {lines} lines)

FACTS extracted by a code parser (exact - trust these over your own guesses):
{facts}

SOURCE CODE:
----- BEGIN CODE -----
{truncate_code(code)}
----- END CODE -----

Reply in JSON with exactly these keys:
- "purpose": one sentence on what this file is for
- "summary": 2-4 sentences on what it does and how it works
- "role": exactly one of {ROLES}
- "key_components": list (max 6) of objects {{"name": "...", "description": "one short sentence"}} for the most important functions/classes
- "notable": list (max 3) of short notes worth knowing (external services, security, required config). Empty list if none.

Only mention functions and classes that appear in the FACTS or the code."""


# ---------- cleaning the reply ----------
def normalise(raw: dict) -> dict:
    """Make sure the summary always has the right keys and types."""
    role = str(raw.get("role", "other")).strip()
    components = []
    for item in raw.get("key_components") or []:
        if isinstance(item, dict) and item.get("name"):
            components.append({
                "name": str(item["name"]),
                "description": str(item.get("description", "")),
            })
    notable = [str(n) for n in (raw.get("notable") or []) if n]
    return {
        "purpose": str(raw.get("purpose", "")).strip(),
        "summary": str(raw.get("summary", "")).strip(),
        "role": role if role in ROLES else "other",
        "key_components": components[:6],
        "notable": notable[:3],
    }


# ---------- cache ----------
def cache_path(repo_name: str) -> Path:
    folder = config.CACHE_DIR / repo_name
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "file_summaries.json"


def load_cache(repo_name: str) -> dict:
    path = cache_path(repo_name)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_cache(repo_name: str, cache: dict):
    cache_path(repo_name).write_text(json.dumps(cache, indent=2), encoding="utf-8")


def file_hash(code: str, model: str) -> str:
    """Fingerprint of file content + model + prompt version."""
    data = f"{PROMPT_VERSION}|{model}|{code}".encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


# ---------- ordering ----------
def prioritise(scan: dict, parsed: dict) -> list[dict]:
    """Code files ordered by importance: entry points, then most-imported, then size."""
    imported_by = Counter(dep for deps in parsed["dependency_graph"].values() for dep in deps)
    entry_points = set(scan["entry_points"])
    code_files = [f for f in scan["files"] if f["is_code"] and f["lines"] >= MIN_LINES]
    return sorted(
        code_files,
        key=lambda f: (f["path"] in entry_points, imported_by[f["path"]], f["lines"]),
        reverse=True,
    )


# ---------- the agent ----------
def summarize_repo(repo_path: Path, scan: dict, parsed: dict,
                   limit: int | None = None, on_progress=print) -> dict:
    """Summarise every code file (or the top `limit` files). Returns {path: summary}."""
    repo_name = scan["repo_name"]
    provider = config.LLM_PROVIDER
    model = llm.get_model(provider, "fast")
    cache = load_cache(repo_name)

    files = prioritise(scan, parsed)
    if limit:
        files = files[:limit]

    results = {}
    total = len(files)
    on_progress(f"Summarizer: {total} files to process using {provider}/{model}")

    for i, f in enumerate(files, start=1):
        path = f["path"]
        code = (repo_path / path).read_text(encoding="utf-8", errors="ignore")
        key = file_hash(code, model)

        # Cached and unchanged -> reuse
        if path in cache and cache[path].get("hash") == key:
            results[path] = cache[path]["summary"]
            on_progress(f"[{i}/{total}] {path} - cached")
            continue

        info = parsed["files"].get(path, {})
        prompt = build_prompt(repo_name, path, f["language"], f["lines"],
                              format_facts(info), code)
        start = time.time()
        try:
            raw = llm.chat_json(prompt, system=SYSTEM_PROMPT, tier="fast", max_tokens=1500)
            summary = normalise(raw)
            cache[path] = {"hash": key, "summary": summary}
            save_cache(repo_name, cache)          # save after every file: no lost work
            results[path] = summary
            on_progress(f"[{i}/{total}] {path} - done ({time.time() - start:.1f}s)")
        except Exception as e:
            results[path] = {**normalise({}), "error": str(e)[:200]}
            on_progress(f"[{i}/{total}] {path} - FAILED: {str(e)[:100]}")

    save_summaries(repo_name, results)
    return results


def save_summaries(repo_name: str, summaries: dict) -> Path:
    out_dir = config.OUTPUT_DIR / repo_name
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "file_summaries.json"
    path.write_text(json.dumps(summaries, indent=2), encoding="utf-8")
    return path


def load_summaries(repo_name: str) -> dict | None:
    path = config.OUTPUT_DIR / repo_name / "file_summaries.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return None