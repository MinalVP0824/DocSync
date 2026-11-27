"""
DocSync - LangGraph orchestrator.
Wires every agent into one graph with shared state:

  scan -> parse -> summarize -> index -> hierarchy -> planner -> dispatch
  dispatch -> (readme | architecture | api_reference) -> dispatch ... -> END
"""
import operator
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import StateGraph, START, END

from app import (config, scanner, code_parser, summarizer, code_index,
                 hierarchy, planner, readme_writer, architecture_writer, api_writer)

# ---------- progress reporting (the web app will replace this hook later) ----------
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
    repo_name: str
    repo_path: str
    scan: dict
    parsed: dict
    summaries: dict
    index_stats: dict
    hierarchy: dict
    plan: dict
    queue: list
    current_doc: str | None
    docs: Annotated[dict, merge_dicts]          # each writer adds its own entry
    logs: Annotated[list, operator.add]         # every node appends messages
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


def node_dispatch(state: DocState) -> dict:
    queue = list(state.get("queue", []))
    if not queue:
        return {"current_doc": None, "logs": emit("Dispatch: all planned documents done")}
    next_doc = queue.pop(0)
    return {"queue": queue, "current_doc": next_doc,
            "logs": emit(f"Dispatch: next document -> {next_doc}")}


def route_next(state: DocState) -> str:
    return state.get("current_doc") or "done"


def node_readme(state: DocState) -> dict:
    # Only link to documents that were actually produced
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
    g.add_node("dispatch", node_dispatch)
    g.add_node("readme", node_readme)
    g.add_node("architecture", node_architecture)
    g.add_node("api_reference", node_api_reference)

    # Fixed pipeline
    g.add_edge(START, "scan")
    g.add_edge("scan", "parse")
    g.add_edge("parse", "summarize")
    g.add_edge("summarize", "index")
    g.add_edge("index", "hierarchy")
    g.add_edge("hierarchy", "planner")
    g.add_edge("planner", "dispatch")

    # Dynamic part: dispatch decides where to go next
    g.add_conditional_edges("dispatch", route_next, {
        "readme": "readme",
        "architecture": "architecture",
        "api_reference": "api_reference",
        "done": END,
    })
    for writer in ("readme", "architecture", "api_reference"):
        g.add_edge(writer, "dispatch")

    _graph = g.compile()
    return _graph


def run(url: str, limit: int | None = None) -> dict:
    """Run the whole agent graph for one repo and return the final state."""
    initial = {"url": url, "limit": limit, "docs": {}, "logs": [], "errors": []}
    return build_graph().invoke(initial, config={"recursion_limit": 60})


def save_graph_diagram() -> Path:
    """Save the agent workflow as a Mermaid diagram (great for the report/viva)."""
    mermaid = build_graph().get_graph().draw_mermaid()
    path = config.OUTPUT_DIR / "docsync_graph.mmd"
    path.write_text(mermaid, encoding="utf-8")
    return path