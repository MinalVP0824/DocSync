"""
DocSync - Step 11: Architecture agent.
Writes ARCHITECTURE.md:
  - Diagrams + component details built from FACTS (module graph, file roles).
  - Overview, design decisions and data flows written by the SMART model,
    then VALIDATED: every participant in a data flow must be a real module,
    a listed external system, or the User. Python draws the Mermaid code itself.
"""
import hashlib
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from app import config, llm

PROMPT_VERSION = "v2"
FENCE = "`" * 3            # markdown code fence (built this way so it copies safely)
MAX_DIAGRAM_MODULES = 25
MAX_NAMES_PER_LAYER = 6    # module names listed inside each layer box

# (file role from Step 6, layer title) - in top-to-bottom order
LAYERS = [
    ("UI component", "User Interface"),
    ("entry point", "Entry Points"),
    ("API/routes", "Routes / API"),
    ("business logic", "Business Logic"),
    ("data model", "Data Models"),
    ("database", "Database"),
    ("utility", "Utilities"),
    ("configuration", "Configuration"),
    ("tests", "Tests"),
    ("other", "Other"),
]
LAYER_ORDER = {role: i for i, (role, _) in enumerate(LAYERS)}
LAYER_TITLE = dict(LAYERS)

SYSTEM_PROMPT = (
    "You are a software architect documenting an existing codebase. "
    "You describe only what the evidence supports and never invent components."
)


# ---------- helpers ----------
def safe(text, limit: int = 60) -> str:
    """Remove characters that break Mermaid diagrams."""
    text = re.sub(r"[\"<>{}\[\]();#:|`]", " ", str(text))
    return " ".join(text.split())[:limit]


def as_text(item) -> str:
    """LLMs sometimes return {"tip": "..."} instead of a plain string - extract the text."""
    if isinstance(item, dict):
        for value in item.values():
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""
    if item is None:
        return ""
    return str(item).strip()


def cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def make_hash(*parts) -> str:
    data = json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


def module_roles(hier: dict, summaries: dict) -> dict:
    """Each module's layer = the most common role among its files."""
    roles = {}
    for module, info in hier["modules"].items():
        counts = Counter(summaries.get(p, {}).get("role", "other") for p in info["files"])
        role = counts.most_common(1)[0][0] if counts else "other"
        roles[module] = role if role in LAYER_ORDER else "other"
    return roles


def reverse_graph(module_graph: dict) -> dict:
    """{module: [modules that depend on it]}"""
    used_by = {}
    for a, deps in module_graph.items():
        for b in deps:
            used_by.setdefault(b, []).append(a)
    return used_by


def pick_modules(hier: dict) -> list[str]:
    """Limit diagram size: prefer connected and larger modules."""
    modules = list(hier["modules"])
    if len(modules) <= MAX_DIAGRAM_MODULES:
        return modules
    graph = hier["module_graph"]
    connected = set(graph) | {d for deps in graph.values() for d in deps}
    ranked = sorted(modules, key=lambda m: (m in connected, len(hier["modules"][m]["files"])),
                    reverse=True)
    return ranked[:MAX_DIAGRAM_MODULES]


# ---------- diagrams built from facts ----------
def dependency_diagram(hier: dict, modules: list) -> str:
    ids = {m: f"M{i}" for i, m in enumerate(modules)}
    lines = ["flowchart LR"]
    for m in modules:
        name = safe(hier["modules"][m]["name"], 40)
        lines.append(f'    {ids[m]}["{name}<br/>{safe(m, 40)}"]')
    for a, deps in hier["module_graph"].items():
        for b in deps:
            if a in ids and b in ids:
                lines.append(f"    {ids[a]} --> {ids[b]}")
    return "\n".join(lines)


def layers_diagram(hier: dict, modules: list, roles: dict, external: list) -> str:
    """One box per layer (listing its modules) - no subgraphs, so it always renders.
    Arrows: layer A -> layer B if any module in A imports a module in B."""
    def layer_id(module):
        return f"L{LAYER_ORDER[roles.get(module, 'other')]}"

    lines = ["flowchart TB"]

    # Layer boxes
    for n, (role, title) in enumerate(LAYERS):
        names = [safe(hier["modules"][m]["name"], 30) for m in modules if roles.get(m) == role]
        if not names:
            continue
        shown = names[:MAX_NAMES_PER_LAYER]
        extra = len(names) - len(shown)
        label = title + "<br/>" + "<br/>".join(f"- {name}" for name in shown)
        if extra > 0:
            label += f"<br/>+ {extra} more"
        lines.append(f'    L{n}["{label}"]')

    # External systems (database shape)
    for i, e in enumerate(external):
        lines.append(f'    E{i}[("{safe(e["name"], 40)}")]')

    # Layer -> layer dependencies (no duplicates, no self-loops)
    layer_edges = set()
    for a, deps in hier["module_graph"].items():
        for b in deps:
            if a in modules and b in modules and layer_id(a) != layer_id(b):
                layer_edges.add((layer_id(a), layer_id(b)))
    for la, lb in sorted(layer_edges):
        lines.append(f"    {la} --> {lb}")

    # Layer -> external system (dotted)
    ext_edges = set()
    for i, e in enumerate(external):
        for m in e["used_by"]:
            if m in modules:
                ext_edges.add((layer_id(m), f"E{i}"))
    for la, ex in sorted(ext_edges):
        lines.append(f"    {la} -.-> {ex}")

    return "\n".join(lines)


def sequence_diagram(flow: dict, labels: dict) -> str:
    order = []
    for s in flow["steps"]:
        for p in (s["from"], s["to"]):
            if p not in order:
                order.append(p)
    alias = {p: ("User" if p == "User" else f"P{i}") for i, p in enumerate(order)}

    lines = ["sequenceDiagram"]
    for p in order:
        if p == "User":
            lines.append("    actor User")
        else:
            lines.append(f"    participant {alias[p]} as {safe(labels.get(p, p), 40)}")
    for s in flow["steps"]:
        lines.append(f"    {alias[s['from']]}->>{alias[s['to']]}: {safe(s['action'], 70)}")
    return "\n".join(lines)


# ---------- LLM part ----------
def build_prompt(hier: dict, roles: dict, parsed: dict, scan: dict, focus: str) -> str:
    o = hier["overview"]
    module_lines = []
    for m, info in hier["modules"].items():
        deps = hier["module_graph"].get(m, [])
        line = f"- {m} ({info['name']}) [{roles[m]}]: {info['purpose']}"
        if deps:
            line += f" | uses: {', '.join(deps)}"
        module_lines.append(line)
    modules_text = "\n".join(module_lines)
    routes = ", ".join(f"{r['method']} {r['path']}" for r in parsed["routes"][:15]) or "none"

    return f"""Document the architecture of this project.

PROJECT: {o['project_name']} ({o['project_type']}) - {o['one_liner']}
Architecture summary so far: {o['architecture_overview']}
Tech stack: {', '.join(o['tech_stack'])}
External packages: {', '.join(parsed['external_packages'][:40]) or 'none'}
Entry points: {', '.join(scan['entry_points']) or 'none'}
Sample routes: {routes}
FOCUS requested by the documentation planner: {focus or 'general architecture'}

MODULES (path (name) [layer]: purpose | uses):
{modules_text}

Reply in JSON with exactly these keys:
- "overview": one paragraph (4-6 sentences) explaining the overall architecture
- "external_systems": list (max 6) of {{"name": "...", "purpose": "...", "used_by": [module paths from the list]}} - databases, caches, search engines, cloud APIs, etc. evidenced by the packages/tech stack
- "data_flows": list (max 2) of the most important flows, each
    {{"name": "...", "description": "one sentence",
      "steps": [{{"from": "...", "to": "...", "action": "short phrase"}}] (3-8 steps)}}
  "from"/"to" MUST be "User", a module path from the MODULES list, or a name from your external_systems.
- "design_decisions": list (max 5) of {{"decision": "...", "rationale": "..."}} visible in the code structure
- "extension_guide": list (max 5) of plain strings, each a short tip on where to add new features"""


def normalise(raw: dict, hier: dict) -> dict:
    modules = set(hier["modules"])

    external = []
    for item in raw.get("external_systems") or []:
        if isinstance(item, dict) and item.get("name"):
            external.append({
                "name": safe(as_text(item["name"]), 40),
                "purpose": as_text(item.get("purpose", "")),
                "used_by": [m for m in (item.get("used_by") or []) if m in modules],
            })
    external = external[:6]

    # Valid participants: User, module paths, module names, external system names
    lookup = {"user": "User"}
    for m, info in hier["modules"].items():
        lookup[m.lower()] = m
        lookup[info["name"].lower()] = m
    for e in external:
        lookup[e["name"].lower()] = e["name"]

    def resolve(name):
        return lookup.get(as_text(name).lower().rstrip("/"))

    flows, removed = [], 0
    for flow in raw.get("data_flows") or []:
        if not isinstance(flow, dict):
            continue
        steps = []
        for s in flow.get("steps") or []:
            if not isinstance(s, dict):
                continue
            a, b = resolve(s.get("from")), resolve(s.get("to"))
            action = as_text(s.get("action"))
            if a and b and action:
                steps.append({"from": a, "to": b, "action": action})
            else:
                removed += 1            # mentions something that doesn't exist -> dropped
        if len(steps) >= 2:
            flows.append({
                "name": as_text(flow.get("name")) or "Main flow",
                "description": as_text(flow.get("description", "")),
                "steps": steps[:10],
            })

    decisions = []
    for d in raw.get("design_decisions") or []:
        if isinstance(d, dict) and d.get("decision"):
            decisions.append({"decision": as_text(d["decision"]),
                              "rationale": as_text(d.get("rationale", ""))})
        elif isinstance(d, str) and d.strip():
            decisions.append({"decision": d.strip(), "rationale": ""})

    tips = [as_text(t) for t in (raw.get("extension_guide") or [])]

    return {
        "overview": as_text(raw.get("overview", "")),
        "external_systems": external,
        "data_flows": flows[:2],
        "design_decisions": decisions[:5],
        "extension_guide": [t for t in tips if t][:5],
        "validation": {"invalid_flow_steps_removed": removed},
    }


# ---------- markdown ----------
def assemble_markdown(hier: dict, prose: dict, roles: dict, commit: str) -> str:
    o = hier["overview"]
    modules = pick_modules(hier)
    used_by = reverse_graph(hier["module_graph"])
    external = prose["external_systems"]

    labels = {"User": "User"}
    for m, info in hier["modules"].items():
        labels[m] = info["name"]
    for e in external:
        labels[e["name"]] = e["name"]

    md = [f"# Architecture - {o['project_name']}\n"]
    md.append(prose["overview"] or o["architecture_overview"])
    md.append("")

    # System overview (layers)
    md.append("## System Overview\n")
    md.append("Each box is a layer listing its modules (grouped by the role of their files). "
              "Solid arrows show which layers depend on which; dotted arrows point to "
              "external systems.\n")
    md.append(f"{FENCE}mermaid\n{layers_diagram(hier, modules, roles, external)}\n{FENCE}\n")

    # External systems
    if external:
        md.append("## External Systems\n")
        md.append("| System | Purpose | Used by |")
        md.append("|---|---|---|")
        for e in external:
            users = ", ".join(f"`{m}`" for m in e["used_by"]) or "-"
            md.append(f"| {cell(e['name'])} | {cell(e['purpose'])} | {users} |")
        md.append("")

    # Module dependencies
    md.append("## Module Dependencies\n")
    md.append("An arrow from A to B means code in A imports code from B.\n")
    md.append(f"{FENCE}mermaid\n{dependency_diagram(hier, modules)}\n{FENCE}\n")
    md.append("| Module | Layer | Depends on | Used by |")
    md.append("|---|---|---|---|")
    for m in sorted(hier["modules"], key=lambda x: (LAYER_ORDER.get(roles[x], 99), x)):
        deps = ", ".join(f"`{d}`" for d in hier["module_graph"].get(m, [])) or "-"
        users = ", ".join(f"`{u}`" for u in used_by.get(m, [])) or "-"
        md.append(f"| `{m}` | {LAYER_TITLE.get(roles[m], 'Other')} | {deps} | {users} |")
    md.append("")

    # Components
    md.append("## Components\n")
    for m in sorted(hier["modules"], key=lambda x: (LAYER_ORDER.get(roles[x], 99), x)):
        info = hier["modules"][m]
        md.append(f"### {info['name']} (`{m}`)\n")
        md.append(f"**Purpose:** {info['purpose']}\n")
        if info["summary"]:
            md.append(info["summary"] + "\n")
        if info["responsibilities"]:
            md.append("**Responsibilities:**")
            for r in info["responsibilities"]:
                md.append(f"- {r}")
            md.append("")
        if info["key_files"]:
            md.append("**Key files:**")
            for kf in info["key_files"]:
                md.append(f"- `{kf['path']}` - {kf['why']}")
            md.append("")

    # Data flows
    if prose["data_flows"]:
        md.append("## Data Flows\n")
        for flow in prose["data_flows"]:
            md.append(f"### {flow['name']}\n")
            if flow["description"]:
                md.append(flow["description"] + "\n")
            md.append(f"{FENCE}mermaid\n{sequence_diagram(flow, labels)}\n{FENCE}\n")
            for n, s in enumerate(flow["steps"], start=1):
                md.append(f"{n}. **{labels.get(s['from'], s['from'])}** -> "
                          f"**{labels.get(s['to'], s['to'])}**: {s['action']}")
            md.append("")

    # Design decisions
    if prose["design_decisions"]:
        md.append("## Design Decisions\n")
        for d in prose["design_decisions"]:
            if d["rationale"]:
                md.append(f"- **{d['decision']}** - {d['rationale']}")
            else:
                md.append(f"- **{d['decision']}**")
        md.append("")

    # Extending
    if prose["extension_guide"]:
        md.append("## Extending the Project\n")
        for tip in prose["extension_guide"]:
            md.append(f"- {tip}")
        md.append("")

    md.append("---")
    md.append(f"*Architecture documentation generated by **DocSync** from commit "
              f"`{commit[:7]}` on {date.today().isoformat()}.*")
    return "\n".join(md) + "\n"


# ---------- the agent ----------
def write_architecture(repo_path: Path, scan: dict, parsed: dict, hier: dict,
                       summaries: dict, focus: str = "", on_progress=print) -> dict:
    repo_name = scan["repo_name"]
    model = llm.get_model(config.LLM_PROVIDER, "smart")
    roles = module_roles(hier, summaries)

    cache_dir = config.CACHE_DIR / repo_name
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / "architecture_prose.json"
    key = make_hash(PROMPT_VERSION, model, hier["overview"], hier["modules"],
                    hier["module_graph"], roles, parsed["external_packages"], focus)
    cached = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}

    if cached.get("hash") == key:
        prose = cached["prose"]
        on_progress("Architecture writer: prose cached")
    else:
        on_progress(f"Architecture writer: analysing architecture with {model}...")
        raw = llm.chat_json(build_prompt(hier, roles, parsed, scan, focus),
                            system=SYSTEM_PROMPT, tier="smart", max_tokens=3500)
        prose = normalise(raw, hier)
        cache_file.write_text(json.dumps({"hash": key, "prose": prose}, indent=2),
                              encoding="utf-8")
        removed = prose["validation"]["invalid_flow_steps_removed"]
        on_progress(f"Architecture writer: {len(prose['data_flows'])} data flows, "
                    f"{removed} invalid steps removed by validation")

    markdown = assemble_markdown(hier, prose, roles, scan["commit"])
    docs_dir = config.OUTPUT_DIR / repo_name / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    path = docs_dir / "ARCHITECTURE.md"
    path.write_text(markdown, encoding="utf-8")
    on_progress(f"Architecture writer: saved {path}")

    return {"markdown": markdown, "path": str(path), "prose": prose}