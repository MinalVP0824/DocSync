"""
DocSync - LangGraph orchestrator.
Wires every agent into one graph with shared state:

  scan -> parse -> summarize -> index -> hierarchy -> planner -> update -> dispatch
  dispatch -> (readme | architecture | api_reference) -> dispatch ...
  dispatch (queue empty) -> verify -> [fix -> verify]* -> END

Step 22: the update agent compares with the last documented commit and
filters the planner's queue - unaffected documents are kept, not rewritten.
"""
import operator
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import StateGraph, START, END

from app import (config, scanner, code_parser, summarizer, code_index, hierarchy, planner,
                 update_agent, readme_writer, architecture_writer, api_writer, verifier,
                 api_fixer)

MAX_FIX_ROUNDS = 2

# ---------- progress reporting (the web app replaces this hook) ----------
_progress_hook = print


def set_progress_hook(fn):
    global _progress_hook
    _progress_hook = fn


def log(message: str):
    _progress_hook(message)


def emit(message: str) -> list[str]:
    """Report progress AND return it so it is stored in the state's logs."""
    log(message)
    return [message]


# ---------- shared state ----------
def merge_dicts(a: dict, b: dict) -> dict:
    return {**(a or {}), **(b or {})}


class DocState(TypedDict, total=False):
    url: str
    limit: int | None
    previous: dict                                # last documented commit + doc contents
    repo_name: str
    repo_path: str
    scan: dict
    parsed: dict
    summaries: dict
    index_stats: dict
    hierarchy: dict
    plan: dict
    update: dict                                  # update agent decision (Step 22)
    queue: list
    current_doc: str | None
    docs: Annotated[dict, merge_dicts]            # each writer adds its own entry
    verification: dict                            # latest verifier report
    fix_round: int
    verify_history: Annotated[list, operator.add]  # one summary per verify round
    logs: Annotated[list, operator.add]           # every node appends messages
    errors: Annotated[list, operator.add]


def plan_focus(state: DocState, doc_type: str) -> str:
    """The planner's 'focus' note for one document type."""
    for d in state.get("plan", {}).get("docs", []):
        if d["type"] == doc_type:
            return d.get("focus", "")
    return ""


# ---------- nodes (each one is an agent / step) ----------
def node_scan(state: DocState) -> dict:
    repo_path = scanner.clone_repo(state["url"])
    scan = scanner.scan_repo(repo_path)
    scanner.save_scan(scan)
    return {
        "repo_name": scan["repo_name"],
        "repo_path": str(repo_path),
        "scan": scan,
        "logs": emit(f"Scanner: {scan['code_files']} code files, "
                     f"main language {scan['main_language']}"),
    }


def node_parse(state: DocState) -> dict:
    parsed = code_parser.parse_repo(Path(state["repo_path"]), state["scan"])
    code_parser.save_parsed(parsed)
    return {"parsed": parsed, "logs": emit(f"Parser: {parsed['totals']}")}


def node_summarize(state: DocState) -> dict:
    summaries = summarizer.summarize_repo(
        Path(state["repo_path"]), state["scan"], state["parsed"],
        limit=state.get("limit"), on_progress=log,
    )
    return {"summaries": summaries, "logs": emit(f"Summarizer: {len(summaries)} files summarised")}


def node_index(state: DocState) -> dict:
    try:
        stats = code_index.build_index(Path(state["repo_path"]), state["scan"],
                                       state["parsed"], on_progress=log)
        return {"index_stats": stats, "logs": emit("Code index ready")}
    except Exception as e:
        # Search is helpful but optional - don't stop the whole run (e.g. Ollama not running)
        message = f"Code index skipped: {str(e)[:120]}"
        return {"index_stats": {}, "logs": emit(message), "errors": [message]}


def node_hierarchy(state: DocState) -> dict:
    hier = hierarchy.build_hierarchy(Path(state["repo_path"]), state["scan"],
                                     state["parsed"], state["summaries"], on_progress=log)
    return {"hierarchy": hier, "logs": emit(f"Hierarchy: {len(hier['modules'])} modules + overview")}


def node_plan(state: DocState) -> dict:
    plan = planner.make_plan(state["scan"], state["parsed"], state["hierarchy"], on_progress=log)
    return {"plan": plan, "queue": plan["queue"],
            "logs": emit(f"Planner strategy: {plan['strategy']}")}


def node_update(state: DocState) -> dict:
    """Step 22: only rewrite the documents the new commit actually affects."""
    previous = state.get("previous") or {}
    decision = update_agent.plan_update(Path(state["repo_path"]), state["scan"], state["parsed"],
                                        state.get("queue", []), previous)
    logs = emit(decision["summary"])
    for doc in decision["regenerate"]:
        why = decision["reasons"].get(doc, [])
        if why and decision["mode"] == "incremental":
            name = update_agent.DOC_NAMES.get(doc, doc)
            log(f"  {name}: " + "; ".join(why[:3]) + (" ..." if len(why) > 3 else ""))

    kept = {}
    if decision["keep"]:
        kept = update_agent.restore_docs(state["repo_name"], previous.get("docs", {}),
                                         decision["keep"])
    return {"update": decision, "queue": decision["regenerate"], "docs": kept, "logs": logs}


def node_dispatch(state: DocState) -> dict:
    queue = list(state.get("queue", []))
    if not queue:
        return {"current_doc": None, "logs": emit("Dispatch: all planned documents written")}
    next_doc = queue.pop(0)
    return {"queue": queue, "current_doc": next_doc,
            "logs": emit(f"Dispatch: next document -> {next_doc}")}


def route_next(state: DocState) -> str:
    return state.get("current_doc") or "done"


def node_readme(state: DocState) -> dict:
    # Only link to documents that were actually produced (or kept from the last run)
    finished = [doc_type for doc_type, info in state.get("docs", {}).items()
                if info.get("status") == "done"]
    result = readme_writer.write_readme(Path(state["repo_path"]), state["scan"],
                                        state["parsed"], state["hierarchy"],
                                        related_docs=finished, on_progress=log)
    return {"docs": {"readme": {"status": "done", "path": result["path"]}},
            "logs": emit("README writer: done")}


def node_architecture(state: DocState) -> dict:
    try:
        result = architecture_writer.write_architecture(
            Path(state["repo_path"]), state["scan"], state["parsed"], state["hierarchy"],
            state["summaries"], focus=plan_focus(state, "architecture"), on_progress=log,
        )
        return {"docs": {"architecture": {"status": "done", "path": result["path"]}},
                "logs": emit("Architecture writer: done")}
    except Exception as e:
        message = f"Architecture writer failed: {str(e)[:120]}"
        return {"docs": {"architecture": {"status": "failed", "path": None}},
                "logs": emit(message), "errors": [message]}


def node_api_reference(state: DocState) -> dict:
    try:
        result = api_writer.write_api_docs(
            Path(state["repo_path"]), state["scan"], state["parsed"], state["hierarchy"],
            state["summaries"], focus=plan_focus(state, "api_reference"), on_progress=log,
        )
        return {"docs": {"api_reference": {"status": "done", "path": result["path"]}},
                "logs": emit(f"API docs writer: done ({result['mode']} mode, "
                             f"{result['count']} entries)")}
    except Exception as e:
        message = f"API docs writer failed: {str(e)[:120]}"
        return {"docs": {"api_reference": {"status": "failed", "path": None}},
                "logs": emit(message), "errors": [message]}


def node_verify(state: DocState) -> dict:
    round_no = state.get("fix_round", 0)
    entries = None
    if state.get("docs", {}).get("api_reference", {}).get("status") == "done":
        try:
            # Apply any saved fixes to API.md first, so we verify the latest version
            entries = api_fixer.refresh_api_doc(
                Path(state["repo_path"]), state["scan"], state["parsed"], state["hierarchy"],
                focus=plan_focus(state, "api_reference"), on_progress=log,
            )
        except Exception as e:
            log(f"API fixer refresh failed: {str(e)[:100]}")

    report = verifier.verify(state["scan"], state["parsed"], state["docs"], entries,
                             round_no=round_no, on_progress=log)
    summary = {k: report[k] for k in ("round", "score", "checks", "errors", "warnings", "fixable")}
    history = state.get("verify_history", []) + [summary]
    path = verifier.save_report(state["repo_name"], report, history)
    return {"verification": report, "verify_history": [summary],
            "docs": {"verification": {"status": "report", "path": str(path)}},
            "logs": emit(f"Verifier: score {report['score']}% after round {round_no}")}


def route_after_verify(state: DocState) -> str:
    report = state.get("verification", {})
    update = state.get("update") or {}
    if "api_reference" in update.get("keep", []):
        return "end"      # API.md was kept from the last run - it was already verified and fixed
    if report.get("fixable", 0) > 0 and state.get("fix_round", 0) < MAX_FIX_ROUNDS:
        return "fix"
    return "end"


def node_fix(state: DocState) -> dict:
    round_no = state.get("fix_round", 0) + 1
    result = api_fixer.fix_api(
        Path(state["repo_path"]), state["scan"], state["parsed"], state["hierarchy"],
        focus=plan_focus(state, "api_reference"),
        issues=state["verification"]["issues"], on_progress=log,
    )
    return {"fix_round": round_no,
            "logs": emit(f"Fixer round {round_no}: {result['fixed']} endpoints corrected, "
                         f"{result['cached']} from cache, {result['failed']} failed")}


# ---------- the graph ----------
_graph = None


def build_graph():
    global _graph
    if _graph is not None:
        return _graph

    g = StateGraph(DocState)
    g.add_node("scan", node_scan)
    g.add_node("parse", node_parse)
    g.add_node("summarize", node_summarize)
    g.add_node("index", node_index)
    g.add_node("hierarchy", node_hierarchy)
    g.add_node("planner", node_plan)
    g.add_node("update", node_update)
    g.add_node("dispatch", node_dispatch)
    g.add_node("readme", node_readme)
    g.add_node("architecture", node_architecture)
    g.add_node("api_reference", node_api_reference)
    g.add_node("verify", node_verify)
    g.add_node("fix", node_fix)

    # Fixed pipeline
    g.add_edge(START, "scan")
    g.add_edge("scan", "parse")
    g.add_edge("parse", "summarize")
    g.add_edge("summarize", "index")
    g.add_edge("index", "hierarchy")
    g.add_edge("hierarchy", "planner")
    g.add_edge("planner", "update")
    g.add_edge("update", "dispatch")

    # Dynamic part: dispatch decides which writer runs next
    g.add_conditional_edges("dispatch", route_next, {
        "readme": "readme",
        "architecture": "architecture",
        "api_reference": "api_reference",
        "done": "verify",
    })
    for writer in ("readme", "architecture", "api_reference"):
        g.add_edge(writer, "dispatch")

    # Verify -> fix -> verify loop (max MAX_FIX_ROUNDS)
    g.add_conditional_edges("verify", route_after_verify, {"fix": "fix", "end": END})
    g.add_edge("fix", "verify")

    _graph = g.compile()
    return _graph


def run(url: str, limit: int | None = None, previous: dict | None = None) -> dict:
    """Run the whole agent graph for one repo and return the final state.
    previous = {"commit": last documented commit, "docs": {doc_type: content}}"""
    initial = {"url": url, "limit": limit, "previous": previous or {}, "docs": {},
               "fix_round": 0, "verify_history": [], "logs": [], "errors": []}
    return build_graph().invoke(initial, config={"recursion_limit": 80})


def save_graph_diagram() -> Path:
    """Save the agent workflow as a Mermaid diagram (great for the report/viva)."""
    mermaid = build_graph().get_graph().draw_mermaid()
    path = config.OUTPUT_DIR / "docsync_graph.mmd"
    path.write_text(mermaid, encoding="utf-8")
    return path