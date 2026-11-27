"""
DocSync - Step 10: Planner agent.
Decides WHICH documents a repo needs, in what order, and what each should focus on.

  1. Rules compute hard signals (routes, modules, public functions...) + a default plan.
  2. The SMART model makes the final decision, with a reason and focus per document.
  3. Guardrails override any decision that contradicts the facts.
"""
import hashlib
import json

from app import config, llm

PROMPT_VERSION = "v1"

DOC_TYPES = {
    "readme": "README.md - overview, setup, usage, structure (always produced)",
    "architecture": "ARCHITECTURE.md - components, module dependencies, data flow, diagrams",
    "api_reference": "API.md - every endpoint / public function with parameters and examples",
}

SYSTEM_PROMPT = (
    "You are a documentation lead planning docs for a software repository. "
    "You make practical decisions based only on the evidence given."
)


# ---------- signals + rules ----------
def collect_signals(scan: dict, parsed: dict, hier: dict) -> dict:
    public_functions = sum(
        1 for info in parsed["files"].values() for fn in info["functions"] if fn["is_public"]
    )
    public_methods = sum(
        1 for info in parsed["files"].values()
        for cls in info["classes"] for m in cls["methods"] if m["is_public"]
    )
    return {
        "project_type": hier["overview"]["project_type"],
        "main_language": scan["main_language"],
        "code_files": scan["code_files"],
        "lines_of_code": scan["total_code_lines"],
        "modules": len(hier["modules"]),
        "module_dependencies": sum(len(v) for v in hier["module_graph"].values()),
        "api_routes": len(parsed["routes"]),
        "public_functions": public_functions,
        "public_methods": public_methods,
        "classes": parsed["totals"]["classes"],
        "entry_points": scan["entry_points"],
        "has_existing_readme": "readme" in scan["special_files"],
        "has_docker": "docker" in scan["special_files"],
    }


def rule_recommendations(s: dict) -> dict:
    """Default decision per doc type: (include, reason)."""
    rec = {"readme": (True, "Every project needs a README.")}

    if s["modules"] >= 3 or s["code_files"] >= 8:
        rec["architecture"] = (True, f"{s['modules']} modules with "
                                     f"{s['module_dependencies']} dependencies between them.")
    else:
        rec["architecture"] = (False, "Small project - its structure fits in the README.")

    if s["api_routes"] > 0:
        rec["api_reference"] = (True, f"{s['api_routes']} HTTP routes found.")
    elif s["project_type"] in ("library", "CLI tool") and s["public_functions"] >= 5:
        rec["api_reference"] = (True, f"Library with {s['public_functions']} public functions.")
    else:
        rec["api_reference"] = (False, "No HTTP routes and few public functions.")
    return rec


# ---------- LLM decision ----------
def build_prompt(overview: dict, signals: dict, rec: dict) -> str:
    doc_lines = "\n".join(f"- {t}: {desc}" for t, desc in DOC_TYPES.items())
    rec_lines = "\n".join(
        f"- {t}: {'include' if inc else 'skip'} ({reason})" for t, (inc, reason) in rec.items()
    )
    signal_lines = "\n".join(f"- {k}: {v}" for k, v in signals.items())

    return f"""Plan the documentation for this repository.

PROJECT: {overview['project_name']} - {overview['one_liner']}
{overview['description']}

SIGNALS (measured from the code):
{signal_lines}

AVAILABLE DOCUMENT TYPES:
{doc_lines}

RULE-BASED RECOMMENDATION (you may disagree if the evidence supports it):
{rec_lines}

Reply in JSON with exactly these keys:
- "docs": list with one object per document type, each:
  {{"type": "<one of {list(DOC_TYPES)}>", "include": true/false, "priority": 1-3 (1 = most important),
    "reason": "one sentence based on the signals",
    "focus": "one sentence on what this document should emphasise for THIS project"}}
- "strategy": one sentence describing the overall documentation approach"""


def make_hash(*parts) -> str:
    data = json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


# ---------- guardrails + final plan ----------
def finalize_plan(raw: dict, rec: dict, signals: dict) -> dict:
    decisions = {}
    for item in raw.get("docs") or []:
        if isinstance(item, dict) and item.get("type") in DOC_TYPES:
            decisions[item["type"]] = item

    docs = []
    for doc_type in DOC_TYPES:
        rule_include, rule_reason = rec[doc_type]
        item = decisions.get(doc_type, {})
        include = bool(item.get("include", rule_include))
        reason = str(item.get("reason") or rule_reason)
        decided_by = "planner" if item else "rules"

        # Guardrails: facts beat opinions
        if doc_type == "readme" and not include:
            include, reason, decided_by = True, "README is always required.", "guardrail"
        if (doc_type == "api_reference" and include
                and signals["api_routes"] == 0 and signals["public_functions"] < 3):
            include, reason, decided_by = False, "No API surface found in the code.", "guardrail"

        try:
            priority = min(3, max(1, int(item.get("priority", 2))))
        except (TypeError, ValueError):
            priority = 2

        docs.append({
            "type": doc_type,
            "include": include,
            "priority": priority,
            "reason": reason,
            "focus": str(item.get("focus", "")),
            "decided_by": decided_by,
        })

    # Other docs first (by priority), README LAST so it can link to them
    others = sorted((d for d in docs if d["include"] and d["type"] != "readme"),
                    key=lambda d: d["priority"])
    queue = [d["type"] for d in others] + ["readme"]

    return {
        "docs": docs,
        "queue": queue,
        "strategy": str(raw.get("strategy", "")),
        "signals": signals,
    }


# ---------- the agent ----------
def make_plan(scan: dict, parsed: dict, hier: dict, on_progress=print) -> dict:
    repo_name = scan["repo_name"]
    model = llm.get_model(config.LLM_PROVIDER, "smart")
    signals = collect_signals(scan, parsed, hier)
    rec = rule_recommendations(signals)

    cache_dir = config.CACHE_DIR / repo_name
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / "plan.json"
    key = make_hash(PROMPT_VERSION, model, signals, hier["overview"])
    cached = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}

    if cached.get("hash") == key:
        on_progress("Planner: plan cached")
        return cached["plan"]

    on_progress(f"Planner: deciding which docs to write with {model}...")
    try:
        raw = llm.chat_json(build_prompt(hier["overview"], signals, rec),
                            system=SYSTEM_PROMPT, tier="smart", max_tokens=1500)
    except Exception as e:
        on_progress(f"Planner: LLM failed ({str(e)[:80]}) - using rule-based plan")
        raw = {"strategy": "Rule-based plan (LLM unavailable)."}

    plan = finalize_plan(raw, rec, signals)
    cache_file.write_text(json.dumps({"hash": key, "plan": plan}, indent=2), encoding="utf-8")
    on_progress(f"Planner: queue = {plan['queue']}")
    return plan