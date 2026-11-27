"""
DocSync - Step 7: layered (hierarchical) summaries.
Files -> modules (folders) -> one overview of the whole project.

A small model never sees the whole repo at once - only summaries of summaries -
yet the final overview reflects every file.
"""
import hashlib
import json
import posixpath
from collections import defaultdict
from pathlib import Path

from app import config, llm

PROMPT_VERSION = "v1"
MAX_FILES_PER_MODULE_PROMPT = 25
MAX_MODULES_IN_OVERVIEW = 30
README_EXCERPT_CHARS = 1500

PROJECT_TYPES = [
    "web app", "REST API", "library", "CLI tool", "ML/data project",
    "mobile app", "desktop app", "other",
]

SYSTEM_PROMPT = (
    "You are a senior software engineer writing internal documentation. "
    "You are precise, concise and never invent components or behaviour "
    "that are not supported by the information given."
)


# ---------- helpers ----------
def module_of(path: str) -> str:
    """'app/main/routes.py' -> 'app/main'. Files in the repo root -> '(root)'."""
    return posixpath.dirname(path) or "(root)"


def make_hash(*parts) -> str:
    data = json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


def group_by_module(file_summaries: dict) -> dict:
    """{module: {path: summary}} - skips files whose summary failed."""
    modules = defaultdict(dict)
    for path, summary in sorted(file_summaries.items()):
        if summary.get("error") or not summary.get("purpose"):
            continue
        modules[module_of(path)][path] = summary
    return dict(modules)


def build_module_graph(dependency_graph: dict) -> dict:
    """Module A depends on module B if any file in A imports a file in B."""
    graph = defaultdict(set)
    for source, deps in dependency_graph.items():
        a = module_of(source)
        for dep in deps:
            b = module_of(dep)
            if a != b:
                graph[a].add(b)
    return {module: sorted(deps) for module, deps in sorted(graph.items())}


def read_readme(repo_path: Path, scan: dict) -> str:
    paths = scan["special_files"].get("readme", [])
    if not paths:
        return ""
    text = (repo_path / paths[0]).read_text(encoding="utf-8", errors="ignore")
    return text[:README_EXCERPT_CHARS]


# ---------- cache ----------
def cache_path(repo_name: str) -> Path:
    folder = config.CACHE_DIR / repo_name
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "hierarchy.json"


def load_cache(repo_name: str) -> dict:
    path = cache_path(repo_name)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"modules": {}, "overview": {}}


def save_cache(repo_name: str, cache: dict):
    cache_path(repo_name).write_text(json.dumps(cache, indent=2), encoding="utf-8")


# ---------- module level ----------
def build_module_prompt(repo_name: str, module: str, files: dict,
                        depends_on: list, routes: list) -> str:
    file_lines = []
    for path, s in list(files.items())[:MAX_FILES_PER_MODULE_PROMPT]:
        parts = ", ".join(c["name"] for c in s["key_components"][:5])
        line = f"- {path} [{s['role']}]: {s['purpose']}"
        if parts:
            line += f" (key parts: {parts})"
        file_lines.append(line)
    file_text = "\n".join(file_lines)
    route_text = "\n".join(f"  {r['method']} {r['path']}" for r in routes[:15]) or "  none"

    return f"""Summarise ONE module (folder) of a software project, using the summaries of its files.

Project: {repo_name}
Module: {module}
Depends on modules: {', '.join(depends_on) or 'none'}
API routes in this module:
{route_text}

Files in this module:
{file_text}

Reply in JSON with exactly these keys:
- "name": short human-friendly name for this module (2-4 words)
- "purpose": one sentence on what this module is responsible for
- "summary": 2-4 sentences on how its files work together
- "responsibilities": list (max 5) of short phrases
- "key_files": list (max 4) of objects {{"path": "...", "why": "one short sentence"}}

Only use file paths listed above."""


def normalise_module(raw: dict, module: str, file_paths: list) -> dict:
    key_files = []
    for item in raw.get("key_files") or []:
        if isinstance(item, dict) and item.get("path") in file_paths:
            key_files.append({"path": item["path"], "why": str(item.get("why", ""))})
    default_name = "Project root" if module == "(root)" else posixpath.basename(module)
    return {
        "name": str(raw.get("name") or default_name).strip(),
        "purpose": str(raw.get("purpose", "")).strip(),
        "summary": str(raw.get("summary", "")).strip(),
        "responsibilities": [str(r) for r in (raw.get("responsibilities") or [])][:5],
        "key_files": key_files[:4],
        "files": file_paths,
    }


def module_from_single_file(module: str, path: str, s: dict) -> dict:
    """A folder with one file: reuse the file summary (no LLM call needed)."""
    return normalise_module({
        "purpose": s["purpose"],
        "summary": s["summary"],
        "responsibilities": [c["description"] for c in s["key_components"][:3]],
        "key_files": [{"path": path, "why": s["purpose"]}],
    }, module, [path])


# ---------- project level ----------
def build_overview_prompt(scan: dict, parsed: dict, modules: dict,
                          module_graph: dict, readme_excerpt: str) -> str:
    module_lines = []
    for module, info in list(modules.items())[:MAX_MODULES_IN_OVERVIEW]:
        deps = module_graph.get(module, [])
        line = f"- {module} ({info['name']}): {info['purpose']}"
        if deps:
            line += f" | uses: {', '.join(deps)}"
        module_lines.append(line)
    module_text = "\n".join(module_lines)

    languages = ", ".join(f"{k} ({v} lines)" for k, v in list(scan["languages"].items())[:5])
    special = "; ".join(f"{k}: {', '.join(v)}" for k, v in scan["special_files"].items()) or "none"
    routes = ", ".join(f"{r['method']} {r['path']}" for r in parsed["routes"][:20]) or "none"
    packages = ", ".join(parsed["external_packages"][:40]) or "none"
    entry_points = ", ".join(scan["entry_points"]) or "none found"

    readme_part = ""
    if readme_excerpt:
        readme_part = (
            "\nEXISTING README (may be outdated - use only as a hint, the code is the truth):\n"
            f"{readme_excerpt}\n"
        )

    return f"""Write a high-level overview of a software project from the summaries of its modules.

Project: {scan['repo_name']}
Languages: {languages}
Size: {scan['code_files']} code files, {scan['total_code_lines']} lines of code
Entry points: {entry_points}
Special files: {special}
External packages used: {packages}
API routes ({len(parsed['routes'])} total): {routes}

MODULES:
{module_text}
{readme_part}
Reply in JSON with exactly these keys:
- "project_name": a clean display name for the project
- "one_liner": one sentence describing what the project is
- "description": one paragraph (3-5 sentences) for a newcomer
- "project_type": exactly one of {PROJECT_TYPES}
- "main_features": list (max 8) of short feature descriptions
- "tech_stack": list of main technologies/frameworks (only ones evidenced above)
- "architecture_overview": one paragraph on how the modules fit together
- "how_it_works": list (max 6) of steps describing the main flow (e.g. a request or a run)
- "setup_hints": list (max 5) of setup facts implied by special files and packages
- "audience": one sentence on who would use this project"""


def normalise_overview(raw: dict, repo_name: str) -> dict:
    project_type = str(raw.get("project_type", "other")).strip()

    def as_list(key, limit):
        return [str(x) for x in (raw.get(key) or []) if x][:limit]

    return {
        "project_name": str(raw.get("project_name") or repo_name).strip(),
        "one_liner": str(raw.get("one_liner", "")).strip(),
        "description": str(raw.get("description", "")).strip(),
        "project_type": project_type if project_type in PROJECT_TYPES else "other",
        "main_features": as_list("main_features", 8),
        "tech_stack": as_list("tech_stack", 12),
        "architecture_overview": str(raw.get("architecture_overview", "")).strip(),
        "how_it_works": as_list("how_it_works", 6),
        "setup_hints": as_list("setup_hints", 5),
        "audience": str(raw.get("audience", "")).strip(),
    }


# ---------- the agent ----------
def build_hierarchy(repo_path: Path, scan: dict, parsed: dict,
                    file_summaries: dict, on_progress=print) -> dict:
    repo_name = scan["repo_name"]
    provider = config.LLM_PROVIDER
    fast_model = llm.get_model(provider, "fast")
    smart_model = llm.get_model(provider, "smart")
    cache = load_cache(repo_name)

    grouped = group_by_module(file_summaries)
    module_graph = build_module_graph(parsed["dependency_graph"])
    modules = {}

    # ---- Layer 2: modules ----
    on_progress(f"Hierarchy: summarising {len(grouped)} modules")
    for i, (module, files) in enumerate(grouped.items(), start=1):
        paths = list(files.keys())

        if len(files) == 1:
            modules[module] = module_from_single_file(module, paths[0], files[paths[0]])
            on_progress(f"[{i}/{len(grouped)}] {module} - single file, reused summary")
            continue

        depends_on = module_graph.get(module, [])
        routes = [r for r in parsed["routes"] if module_of(r["file"]) == module]
        key = make_hash(PROMPT_VERSION, fast_model, files, depends_on, routes)

        cached = cache["modules"].get(module)
        if cached and cached.get("hash") == key:
            modules[module] = cached["summary"]
            on_progress(f"[{i}/{len(grouped)}] {module} - cached")
            continue

        try:
            prompt = build_module_prompt(repo_name, module, files, depends_on, routes)
            raw = llm.chat_json(prompt, system=SYSTEM_PROMPT, tier="fast", max_tokens=1200)
            modules[module] = normalise_module(raw, module, paths)
            cache["modules"][module] = {"hash": key, "summary": modules[module]}
            save_cache(repo_name, cache)
            on_progress(f"[{i}/{len(grouped)}] {module} - done")
        except Exception as e:
            modules[module] = module_from_single_file(module, paths[0], files[paths[0]])
            modules[module]["files"] = paths
            on_progress(f"[{i}/{len(grouped)}] {module} - FAILED, using fallback: {str(e)[:80]}")

    # ---- Layer 3: whole project ----
    readme_excerpt = read_readme(repo_path, scan)
    key = make_hash(PROMPT_VERSION, smart_model, modules, module_graph,
                    scan["languages"], scan["special_files"], parsed["external_packages"],
                    parsed["routes"], readme_excerpt)

    if cache["overview"].get("hash") == key:
        overview = cache["overview"]["summary"]
        on_progress("Project overview - cached")
    else:
        on_progress(f"Project overview - writing with {smart_model}...")
        prompt = build_overview_prompt(scan, parsed, modules, module_graph, readme_excerpt)
        raw = llm.chat_json(prompt, system=SYSTEM_PROMPT, tier="smart", max_tokens=2500)
        overview = normalise_overview(raw, repo_name)
        cache["overview"] = {"hash": key, "summary": overview}
        save_cache(repo_name, cache)
        on_progress("Project overview - done")

    result = {
        "repo_name": repo_name,
        "commit": scan["commit"],
        "overview": overview,
        "modules": modules,
        "module_graph": module_graph,
    }
    save_hierarchy(result)
    return result


def save_hierarchy(result: dict) -> Path:
    out_dir = config.OUTPUT_DIR / result["repo_name"]
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "hierarchy.json"
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return path


def load_hierarchy(repo_name: str) -> dict | None:
    path = config.OUTPUT_DIR / repo_name / "hierarchy.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return None