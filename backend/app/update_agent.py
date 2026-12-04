"""
DocSync - Step 22: update agent.

After a new commit, decide WHICH documents really need rewriting:

    git diff --name-status -M <last documented commit>..<new commit>
      -> changed / added / deleted / renamed files
      -> impact rules per file -> regenerate some documents, keep the rest

Kept documents are restored from the database (their last version), so the
README still links to them and the verifier still checks them - with zero LLM calls.

Full rebuild instead when: first run, same commit as last time (= manual Regenerate),
or git can't compare the two commits (e.g. history was rewritten).
"""
import re
from pathlib import PurePosixPath

import git

from app import config, db

DOC_NAMES = {"readme": "README", "architecture": "Architecture", "api_reference": "API"}
MAX_FILES_LISTED = 60
MAX_REASONS = 8

SETUP_FILES = {
    "requirements.txt", "requirements-dev.txt", "pyproject.toml", "setup.py", "setup.cfg", "pipfile",
    "package.json", "dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml",
    "compose.yaml", ".env.example", ".env.sample", ".env.template", "makefile", "procfile",
    "manage.py", "vite.config.js", "vite.config.ts",
}
CODE_EXT = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".kt", ".go", ".rb", ".php",
    ".cs", ".c", ".h", ".cpp", ".hpp", ".rs", ".swift", ".scala", ".vue", ".svelte", ".dart",
}

IMPORT_RE = re.compile(r"^\s*(?:import\s|from\s+[\w.]+\s+import\s|export\s.+\sfrom\s|.*\brequire\(\s*['\"])")
ENV_RE = re.compile(r"os\.getenv|os\.environ|process\.env|import\.meta\.env|\bgetenv\(")
ROUTE_RE = re.compile(
    r"@\w+\.(?:route|get|post|put|patch|delete|api_route|websocket)\("
    r"|\b(?:app|router|api|bp|blueprint)\.(?:get|post|put|patch|delete|route)\("
    r"|\bBlueprint\(|\bAPIRouter\(|register_blueprint|include_router",
    re.IGNORECASE,
)
DEF_RE = re.compile(
    r"^\s*(?:async\s+def|def|class|function|export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const))\s"
)


def _same_commit(a: str, b: str) -> bool:
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


def is_test(path: str) -> bool:
    p = "/" + path.lower()
    name = PurePosixPath(p).name
    return ("/tests/" in p or "/test/" in p or name.startswith("test_") or name.endswith("_test.py")
            or ".test." in name or ".spec." in name)


# ---------- reading the git history ----------
def changed_files(repo: git.Repo, old: str, new: str) -> list[dict]:
    """[{status: added|modified|deleted|renamed, path, old_path?}]"""
    out = repo.git.diff("--name-status", "-M", f"{old}..{new}")
    files = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or not parts[0]:
            continue
        code = parts[0][0]
        if code in "RC" and len(parts) >= 3:
            files.append({"status": "renamed", "path": parts[2], "old_path": parts[1]})
        else:
            status = {"A": "added", "D": "deleted", "M": "modified"}.get(code, "modified")
            files.append({"status": status, "path": parts[1]})
    return files


def _diff_lines(repo: git.Repo, old: str, new: str, paths: list[str]) -> list[str]:
    """Only the added/removed lines of these files (without the +/- sign)."""
    try:
        text = repo.git.diff("--unified=0", f"{old}..{new}", "--", *paths)
    except git.GitCommandError:
        return []
    return [line[1:] for line in text.splitlines()
            if line and line[0] in "+-" and not line.startswith(("+++", "---"))]


# ---------- impact rules ----------
def _file_impacts(f: dict, ctx: dict) -> list[tuple[str, str]]:
    """Which documents one changed file affects, and why."""
    path = f["path"]
    p = PurePosixPath(path)
    name, ext = p.name.lower(), p.suffix.lower()
    paths = [path] + ([f["old_path"]] if f.get("old_path") else [])
    impacts = []

    # 1. a document that mentions this file is probably describing it
    for doc, content in ctx["prev_docs"].items():
        if any(x in content for x in paths):
            impacts.append((doc, "mentioned in the doc"))

    # 2. how to install / run the project
    if name in SETUP_FILES:
        impacts.append(("readme", "setup file changed"))
    if name.startswith("readme") and len(p.parts) == 1:
        impacts.append(("readme", "project README changed"))
    if path in ctx["entry_points"]:
        impacts.append(("readme", "entry point changed"))

    if is_test(path) or ext not in CODE_EXT:
        return impacts

    # 3. code files
    if f["status"] != "modified":
        impacts.append(("architecture", f"file {f['status']}"))

    lines = _diff_lines(ctx["repo"], ctx["old"], ctx["new"], paths)
    if any(IMPORT_RE.match(line) for line in lines):
        impacts.append(("architecture", "imports changed"))
    if any(ENV_RE.search(line) for line in lines):
        impacts.append(("readme", "environment variables changed"))

    info = ctx["parsed_files"].get(path, {})
    has_routes = bool(info.get("routes"))
    has_public = (any(fn.get("is_public") for fn in info.get("functions", []))
                  or any(c.get("is_public") for c in info.get("classes", [])))
    if any(ROUTE_RE.search(line) for line in lines):
        impacts.append(("api_reference", "routes changed"))
    elif has_routes and lines:
        impacts.append(("api_reference", "route handlers changed"))
    elif ctx["library_mode"] and has_public and any(DEF_RE.match(line) for line in lines):
        impacts.append(("api_reference", "public functions changed"))

    return impacts


# ---------- the decision ----------
def plan_update(repo_path, scan: dict, parsed: dict, queue: list, previous: dict) -> dict:
    """Decide which planned documents to regenerate and which to keep."""
    queue = list(queue)
    previous = previous or {}
    old = previous.get("commit") or ""
    new = scan.get("commit") or ""
    prev_docs = {k: v for k, v in (previous.get("docs") or {}).items() if k in DOC_NAMES}

    decision = {"mode": "full", "old_commit": old or None, "new_commit": new, "files": [],
                "counts": {}, "regenerate": queue, "keep": [], "reasons": {}, "summary": ""}

    def full(why: str) -> dict:
        decision["summary"] = f"Update agent: {why} - writing all {len(queue)} documents"
        return decision

    if not old or not prev_docs:
        return full("no previous documentation")
    if _same_commit(old, new):
        return full("same commit as the last run")

    try:
        repo = git.Repo(repo_path)
        files = changed_files(repo, old, new)
    except Exception as e:
        return full(f"could not compare with {old[:7]} ({str(e)[:80]})")

    ctx = {
        "repo": repo, "old": old, "new": new,
        "prev_docs": prev_docs,
        "entry_points": set(scan.get("entry_points") or []),
        "parsed_files": parsed.get("files", {}),
        "library_mode": not parsed.get("routes"),
    }

    reasons: dict[str, list[str]] = {d: [] for d in queue}
    for f in files:
        for doc, why in _file_impacts(f, ctx):
            if doc in reasons and len(reasons[doc]) < MAX_REASONS:
                entry = f"{f['path']}: {why}"
                if entry not in reasons[doc]:
                    reasons[doc].append(entry)

    for d in queue:
        if d not in prev_docs:
            reasons[d].insert(0, "no previous version")
    # The README links to the other documents - if that set changes, rewrite it
    if "readme" in reasons and (set(queue) - {"readme"}) != (set(prev_docs) - {"readme"}):
        reasons["readme"].append("the set of documents changed")

    regenerate = [d for d in queue if reasons[d]]
    keep = [d for d in queue if not reasons[d]]

    counts = {"total": len(files)}
    for f in files:
        counts[f["status"]] = counts.get(f["status"], 0) + 1

    names = lambda docs: ", ".join(DOC_NAMES.get(d, d) for d in docs)
    summary = (f"Update agent: {len(files)} file{'s' if len(files) != 1 else ''} changed since "
               f"{old[:7]} -> regenerate {names(regenerate) or 'nothing'}")
    if keep:
        summary += f"; keep {names(keep)}"

    decision.update(mode="incremental", files=files[:MAX_FILES_LISTED], counts=counts,
                    regenerate=regenerate, keep=keep,
                    reasons={d: r for d, r in reasons.items() if r}, summary=summary)
    return decision


def restore_docs(repo_name: str, prev_docs: dict, keep: list) -> dict:
    """Write the kept documents (last saved versions) to disk for the README links,
    the verifier and save_doc_versions. Returns entries for the state's 'docs'."""
    folder = config.OUTPUT_DIR / repo_name / "kept"
    folder.mkdir(parents=True, exist_ok=True)
    docs = {}
    for doc in keep:
        path = folder / db.DOC_FILES[doc]
        path.write_text(prev_docs[doc], encoding="utf-8")
        docs[doc] = {"status": "done", "path": str(path), "kept": True}
    return docs