"""
DocSync - Step 8 (+12b): README writer.

Hybrid approach:
  - FACT sections (structure, API routes, dependencies, env variables) are built
    directly from parser data, so they are always accurate.
  - PROSE sections (intro, features, install/usage steps) are written by the SMART
    model, grounded in the project overview and real setup files.
The README is written LAST, so it links to the other documents that were produced.
"""
import hashlib
import json
import re
from datetime import date
from pathlib import Path

from app import config, llm

PROMPT_VERSION = "v1"
FENCE = "`" * 3            # markdown code fence (built this way so it copies safely)

# Other documents the README can link to: doc type -> (title, file name, description)
DOC_LINKS = {
    "architecture": ("Architecture", "ARCHITECTURE.md",
                     "Layers, module dependencies, data-flow diagrams and design decisions"),
    "api_reference": ("API Reference", "API.md",
                      "Every endpoint or public function with parameters and examples"),
}

# Environment variables read by the code
PY_ENV_RE = re.compile(
    r"""os\.(?:environ\.get|getenv)\(\s*['"]([A-Z0-9_]+)['"]|os\.environ\[\s*['"]([A-Z0-9_]+)['"]\s*\]"""
)
JS_ENV_RE = re.compile(r"process\.env\.([A-Z0-9_]+)")

# Extra files that often explain how to run a project (not in the scanner's special list)
EXTRA_SETUP_FILES = [".flaskenv", "boot.sh", "Procfile", "run.sh", "start.sh"]

SYSTEM_PROMPT = (
    "You are a technical writer creating a README for a GitHub project. "
    "You write clearly for newcomers and never invent commands, files or settings "
    "that the facts do not support."
)


# ---------- gathering setup facts ----------
def read_text(repo_path: Path, rel: str, limit: int) -> str:
    try:
        return (repo_path / rel).read_text(encoding="utf-8", errors="ignore")[:limit]
    except OSError:
        return ""


def find_env_vars(repo_path: Path, scan: dict) -> dict:
    """{VARIABLE_NAME: first file that uses it}"""
    found = {}
    for f in scan["files"]:
        if not f["is_code"]:
            continue
        text = read_text(repo_path, f["path"], 200_000)
        for m in PY_ENV_RE.finditer(text):
            found.setdefault(m.group(1) or m.group(2), f["path"])
        for m in JS_ENV_RE.finditer(text):
            found.setdefault(m.group(1), f["path"])
    return dict(sorted(found.items()))


def collect_setup_facts(repo_path: Path, scan: dict) -> dict:
    special = scan["special_files"]
    excerpts = {}
    for kind in ("python_dependencies", "python_project", "node_dependencies",
                 "docker", "env_example", "build"):
        for rel in special.get(kind, [])[:2]:
            excerpts[rel] = read_text(repo_path, rel, 800)
    for rel in EXTRA_SETUP_FILES:
        if (repo_path / rel).exists():
            excerpts[rel] = read_text(repo_path, rel, 500)

    return {
        "entry_points": scan["entry_points"],
        "env_vars": find_env_vars(repo_path, scan),
        "file_excerpts": excerpts,
    }


# ---------- prose (LLM) ----------
def build_prompt(overview: dict, setup: dict, scan: dict, parsed: dict) -> str:
    env_text = "\n".join(
        f"  {name} (used in {path})" for name, path in list(setup["env_vars"].items())[:30]
    ) or "  none found"
    excerpt_text = "\n\n".join(
        f"--- {path} ---\n{text}" for path, text in setup["file_excerpts"].items()
    ) or "none"
    features = "\n".join(f"  - {f}" for f in overview["main_features"])
    flow = "\n".join(f"  {n}. {s}" for n, s in enumerate(overview["how_it_works"], start=1))

    return f"""Write the prose sections of a README for this project.

PROJECT OVERVIEW:
Name: {overview['project_name']}
One-liner: {overview['one_liner']}
Type: {overview['project_type']}
Description: {overview['description']}
Main features:
{features}
Tech stack: {', '.join(overview['tech_stack'])}
How it works:
{flow}

SETUP FACTS:
Main language: {scan['main_language']}
Entry points: {', '.join(setup['entry_points']) or 'none found'}
External packages: {', '.join(parsed['external_packages'][:40]) or 'none'}
Environment variables read by the code:
{env_text}

Contents of setup files:
{excerpt_text}

Reply in JSON with exactly these keys:
- "intro": 2-3 sentences introducing the project to a newcomer
- "features": list (max 8) of strings, each "Feature name - short explanation"
- "prerequisites": list of things to install first (e.g. "Python 3.10+", "Redis") - only if supported by the facts
- "installation": list of objects {{"step": "what to do", "command": "shell command or empty string"}}
- "configuration_notes": one or two sentences about configuration, or empty string
- "configuration": list of objects {{"name": "VARIABLE_NAME", "description": "what it controls"}} - ONLY variables from the list above
- "usage": list of objects {{"step": "what to do", "command": "shell command or empty string"}}

Rules: every command must be justified by the setup files, entry points or packages above.
Prefer the project's own scripts (boot.sh, package.json scripts, Dockerfile) when they exist.
Do not invent file names or settings."""


def _steps(raw_list) -> list[dict]:
    steps = []
    for item in raw_list or []:
        if isinstance(item, dict) and item.get("step"):
            steps.append({"step": str(item["step"]).strip(),
                          "command": str(item.get("command") or "").strip()})
        elif isinstance(item, str) and item.strip():
            steps.append({"step": item.strip(), "command": ""})
    return steps[:10]


def normalise_prose(raw: dict, env_vars: dict) -> dict:
    configuration = []
    for item in raw.get("configuration") or []:
        if isinstance(item, dict) and item.get("name") in env_vars:   # only REAL variables
            configuration.append({"name": item["name"],
                                  "description": str(item.get("description", ""))})
    return {
        "intro": str(raw.get("intro", "")).strip(),
        "features": [str(f) for f in (raw.get("features") or []) if f][:8],
        "prerequisites": [str(p) for p in (raw.get("prerequisites") or []) if p][:8],
        "installation": _steps(raw.get("installation")),
        "configuration_notes": str(raw.get("configuration_notes", "")).strip(),
        "configuration": configuration,
        "usage": _steps(raw.get("usage")),
    }


# ---------- markdown assembly (no LLM) ----------
def cell(text) -> str:
    """Make text safe inside a markdown table cell."""
    return str(text).replace("|", "\\|").replace("\n", " ")


def steps_md(steps: list[dict]) -> str:
    out = []
    for n, s in enumerate(steps, start=1):
        out.append(f"{n}. {s['step']}")
        if s["command"]:
            out.append("")
            out.append(f"   {FENCE}bash")
            for line in s["command"].splitlines():
                out.append(f"   {line}")
            out.append(f"   {FENCE}")
            out.append("")
    return "\n".join(out)


def structure_md(hier: dict) -> str:
    lines = []
    for module, info in sorted(hier["modules"].items()):
        label = "./" if module == "(root)" else f"{module}/"
        purpose = info["purpose"][:80]
        lines.append(f"{label:<28} # {info['name']} - {purpose}")
    return f"{FENCE}text\n" + "\n".join(lines) + f"\n{FENCE}"


def assemble_markdown(overview: dict, prose: dict, hier: dict, parsed: dict,
                      setup: dict, commit: str, related_docs: list[str]) -> str:
    md = []
    related = [d for d in related_docs if d in DOC_LINKS]
    has_api_doc = "api_reference" in related
    show_routes_table = bool(parsed["routes"]) and not has_api_doc

    # Title + intro
    md.append(f"# {overview['project_name']}\n")
    if overview["one_liner"]:
        md.append(f"> {overview['one_liner']}\n")
    md.append(prose["intro"] or overview["description"])
    md.append("")

    # Table of contents
    toc = ["Features", "Tech Stack", "Project Structure", "Getting Started", "How It Works"]
    if related:
        toc.append("Documentation")
    if show_routes_table:
        toc.append("API Reference")
    toc.append("Dependencies")
    md.append("## Table of Contents\n")
    for title in toc:
        anchor = title.lower().replace(" ", "-")
        md.append(f"- [{title}](#{anchor})")
    md.append("")

    # Features
    md.append("## Features\n")
    for f in prose["features"] or overview["main_features"]:
        md.append(f"- {f}")
    md.append("")

    # Tech stack
    md.append("## Tech Stack\n")
    for t in overview["tech_stack"]:
        md.append(f"- {t}")
    md.append("")

    # Project structure (facts)
    md.append("## Project Structure\n")
    md.append(structure_md(hier))
    md.append("")

    # Getting started
    md.append("## Getting Started\n")
    if prose["prerequisites"]:
        md.append("### Prerequisites\n")
        for p in prose["prerequisites"]:
            md.append(f"- {p}")
        md.append("")
    if prose["installation"]:
        md.append("### Installation\n")
        md.append(steps_md(prose["installation"]))
        md.append("")

    # Configuration (facts + AI descriptions)
    if setup["env_vars"]:
        md.append("### Configuration\n")
        if prose["configuration_notes"]:
            md.append(prose["configuration_notes"] + "\n")
        descriptions = {c["name"]: c["description"] for c in prose["configuration"]}
        md.append("| Variable | Description | Used in |")
        md.append("|---|---|---|")
        for name, path in setup["env_vars"].items():
            md.append(f"| `{name}` | {cell(descriptions.get(name, '-'))} | `{path}` |")
        md.append("")

    if prose["usage"]:
        md.append("### Usage\n")
        md.append(steps_md(prose["usage"]))
        md.append("")

    # How it works
    md.append("## How It Works\n")
    if overview["architecture_overview"]:
        md.append(overview["architecture_overview"] + "\n")
    for n, step in enumerate(overview["how_it_works"], start=1):
        md.append(f"{n}. {step}")
    md.append("")

    # Links to the other generated documents
    if related:
        md.append("## Documentation\n")
        md.append("| Document | What's inside |")
        md.append("|---|---|")
        for doc_type in related:
            title, filename, description = DOC_LINKS[doc_type]
            md.append(f"| [{title}]({filename}) | {description} |")
        md.append("")

    # API routes (facts) - only when there is no separate API.md
    if show_routes_table:
        md.append("## API Reference\n")
        md.append("| Method | Path | Handler | File |")
        md.append("|---|---|---|---|")
        for r in parsed["routes"][:40]:
            md.append(f"| `{r['method']}` | `{cell(r['path'])}` | `{r['function']}` | `{r['file']}` |")
        if len(parsed["routes"]) > 40:
            md.append(f"\n*...and {len(parsed['routes']) - 40} more routes.*")
        md.append("")

    # Dependencies (facts)
    md.append("## Dependencies\n")
    if parsed["external_packages"]:
        md.append(", ".join(f"`{p}`" for p in parsed["external_packages"]))
    else:
        md.append("No external packages detected.")
    md.append("")

    md.append("---")
    md.append(f"*Documentation generated by **DocSync** from commit `{commit[:7]}` "
              f"on {date.today().isoformat()}.*")
    return "\n".join(md) + "\n"


# ---------- cache ----------
def cache_path(repo_name: str) -> Path:
    folder = config.CACHE_DIR / repo_name
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "readme_prose.json"


def make_hash(*parts) -> str:
    data = json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


# ---------- the agent ----------
def write_readme(repo_path: Path, scan: dict, parsed: dict, hier: dict,
                 related_docs: list[str] | None = None, on_progress=print) -> dict:
    repo_name = scan["repo_name"]
    model = llm.get_model(config.LLM_PROVIDER, "smart")
    overview = hier["overview"]
    setup = collect_setup_facts(repo_path, scan)

    key = make_hash(PROMPT_VERSION, model, overview, setup,
                    parsed["external_packages"], scan["main_language"])
    cache_file = cache_path(repo_name)
    cached = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}

    if cached.get("hash") == key:
        prose = cached["prose"]
        on_progress("README writer: prose cached")
    else:
        on_progress(f"README writer: writing prose with {model}...")
        prompt = build_prompt(overview, setup, scan, parsed)
        raw = llm.chat_json(prompt, system=SYSTEM_PROMPT, tier="smart", max_tokens=3000)
        prose = normalise_prose(raw, setup["env_vars"])
        cache_file.write_text(json.dumps({"hash": key, "prose": prose}, indent=2), encoding="utf-8")
        on_progress("README writer: prose done")

    related = related_docs or []
    markdown = assemble_markdown(overview, prose, hier, parsed, setup, scan["commit"], related)
    if related:
        on_progress(f"README writer: linking to {', '.join(related)}")

    docs_dir = config.OUTPUT_DIR / repo_name / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    readme_path = docs_dir / "README.md"
    readme_path.write_text(markdown, encoding="utf-8")
    on_progress(f"README writer: saved {readme_path}")

    return {"markdown": markdown, "path": str(readme_path), "prose": prose, "setup": setup}