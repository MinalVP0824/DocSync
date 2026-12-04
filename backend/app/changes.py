"""
DocSync - Step 22: what changed between document versions (for the Changes tab).
Line-by-line diffs with Python's built-in difflib.
"""
import difflib
import json

from sqlmodel import select

from app import db

CONTEXT_LINES = 3
MAX_DIFF_LINES = 1500
DOC_ORDER = list(db.DOC_FILES)


def _iso(dt):
    return dt.isoformat() if dt else None


def count_changes(old: str, new: str) -> tuple[int, int]:
    """(lines added, lines removed)"""
    matcher = difflib.SequenceMatcher(None, old.splitlines(), new.splitlines(), autojunk=False)
    added = removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "delete"):
            removed += i2 - i1
        if tag in ("replace", "insert"):
            added += j2 - j1
    return added, removed


def line_diff(old: str, new: str) -> dict:
    """Changed lines with a little context around them; 'gap' marks skipped unchanged parts."""
    old_lines, new_lines = old.splitlines(), new.splitlines()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    lines, added, removed = [], 0, 0

    for group in matcher.get_grouped_opcodes(CONTEXT_LINES):
        if lines:
            lines.append({"type": "gap"})
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for k in range(i1, i2):
                    lines.append({"type": "context", "text": old_lines[k],
                                  "old": k + 1, "new": j1 + (k - i1) + 1})
                continue
            if tag in ("replace", "delete"):
                for k in range(i1, i2):
                    lines.append({"type": "del", "text": old_lines[k], "old": k + 1})
                removed += i2 - i1
            if tag in ("replace", "insert"):
                for k in range(j1, j2):
                    lines.append({"type": "add", "text": new_lines[k], "new": k + 1})
                added += j2 - j1

    return {"lines": lines[:MAX_DIFF_LINES], "truncated": len(lines) > MAX_DIFF_LINES,
            "added": added, "removed": removed}


def diff_for_version(version_id: int) -> dict | None:
    """This version compared with the previous version of the same document."""
    with db.get_session() as s:
        version = s.get(db.DocVersion, version_id)
        if version is None:
            return None
        previous = s.exec(
            select(db.DocVersion)
            .where(db.DocVersion.repo_id == version.repo_id,
                   db.DocVersion.doc_type == version.doc_type,
                   db.DocVersion.id < version.id)
            .order_by(db.DocVersion.id.desc())
        ).first()

    result = {"version_id": version.id, "doc_type": version.doc_type, "run_id": version.run_id,
              "commit": version.commit, "file": db.DOC_FILES.get(version.doc_type, version.doc_type),
              "previous_version_id": previous.id if previous else None,
              "previous_commit": previous.commit if previous else None,
              "first_version": previous is None}
    if previous is None:
        result.update(lines=[], truncated=False, added=len(version.content.splitlines()), removed=0)
    else:
        result.update(line_diff(previous.content, version.content))
    return result


def repo_changes(repo_id: int, limit: int = 20) -> list[dict]:
    """One entry per finished run (newest first): what the update agent decided
    and which documents got a new version (+added / -removed lines)."""
    with db.get_session() as s:
        versions = list(s.exec(select(db.DocVersion)
                               .where(db.DocVersion.repo_id == repo_id)
                               .order_by(db.DocVersion.id)))
        runs = list(s.exec(select(db.Run)
                           .where(db.Run.repo_id == repo_id, db.Run.status == "done")
                           .order_by(db.Run.id.desc())
                           .limit(limit)))

    last_content: dict[str, str] = {}
    by_run: dict[int, list[dict]] = {}
    for v in versions:
        before = last_content.get(v.doc_type)
        if before is None:
            added, removed, first = len(v.content.splitlines()), 0, True
        else:
            added, removed = count_changes(before, v.content)
            first = False
        by_run.setdefault(v.run_id, []).append({
            "doc_type": v.doc_type, "file": db.DOC_FILES.get(v.doc_type, v.doc_type),
            "version_id": v.id, "added": added, "removed": removed, "first_version": first,
        })
        last_content[v.doc_type] = v.content

    entries = []
    for run in runs:
        try:
            plan = json.loads(run.plan_json or "{}")
        except ValueError:
            plan = {}
        docs = sorted(by_run.get(run.id, []),
                      key=lambda d: DOC_ORDER.index(d["doc_type"]) if d["doc_type"] in DOC_ORDER else 99)
        entries.append({
            "run_id": run.id,
            "trigger": run.trigger,
            "commit": run.commit,
            "score": run.score,
            "created_at": _iso(run.created_at),
            "finished_at": _iso(run.finished_at),
            "update": plan.get("update") if isinstance(plan, dict) else None,
            "docs": docs,
        })
    return entries