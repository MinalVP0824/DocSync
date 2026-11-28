"""
DocSync - Step 13: Verifier agent.
Checks the generated documents against FACTS from the code (no LLM needed):
  1. File references   - every `path/file.py` mentioned must exist in the repo   (error)
  2. Symbol references - every `name()` mentioned should be defined in the repo  (warning)
  3. API fields        - every field the handler code reads must be documented   (fixable)
  4. API auth          - handlers with a login/token decorator must say Required (fixable)
  5. API examples      - example curl URLs must match the documented path        (fixable)
Fixable problems are sent to the API fixer by the orchestrator (verify -> fix loop).
"""
import json
import re
from collections import Counter
from pathlib import Path

from app import config
from app.api_writer import PATH_PARAM_RE

FENCE_BLOCK_RE = re.compile(r"`{3}.*?`{3}", re.DOTALL)        # code blocks are skipped
BACKTICK_RE = re.compile(r"`([^`\n]{1,150})`")
FILE_EXT_RE = re.compile(
    r"\.(py|js|jsx|ts|tsx|java|go|rs|rb|php|html|css|scss|md|json|ya?ml|toml|sh|txt|cfg|ini)$",
    re.IGNORECASE,
)
CALL_RE = re.compile(r"^([A-Za-z_][\w.]*)\(\)$")

# Fields that handler code reads
QUERY_RE = re.compile(
    r"""request\.args\.get\(\s*['"](\w+)['"]|request\.args\[\s*['"](\w+)['"]\s*\]|req\.query\.(\w+)"""
)
BODY_RE = re.compile(
    r"""\b(?:data|json_data|payload|body)\.get\(\s*['"](\w+)['"]"""
    r"""|\b(?:data|json_data|payload|body)\[\s*['"](\w+)['"]\s*\]"""
    r"""|['"](\w+)['"]\s+(?:not\s+)?in\s+(?:data|json_data|payload|body)\b"""
    r"""|get_json\(\)\[\s*['"](\w+)['"]\s*\]"""
    r"""|request\.form(?:\.get)?[\[(]\s*['"](\w+)['"]"""
    r"""|\b\w+\.(\w+)\.data\b"""
    r"""|req\.body\.(\w+)"""
)
AUTH_RE = re.compile(r"@(?:\w+\.)?login_required|@jwt_required|Depends\(\s*get_current_\w*")
CURL_URL_RE = re.compile(r"""https?://[^/\s'"]+(/[^\s'"?#]*)?""")
IGNORE_FIELDS = {"data", "submit", "csrf_token"}


# ---------- report ----------
class Report:
    def __init__(self):
        self.checks = 0
        self.issues = []

    def check(self):
        self.checks += 1

    def add(self, doc, kind, where, detail, severity="error", fixable=False, key=None):
        self.issues.append({
            "doc": doc, "type": kind, "where": where, "detail": detail,
            "severity": severity, "fixable": fixable, "key": key,
        })

    def to_dict(self, round_no: int) -> dict:
        errors = [i for i in self.issues if i["severity"] == "error"]
        warnings = [i for i in self.issues if i["severity"] == "warning"]
        score = round(100 * (1 - len(errors) / self.checks)) if self.checks else 100
        return {
            "round": round_no,
            "checks": self.checks,
            "errors": len(errors),
            "warnings": len(warnings),
            "fixable": sum(1 for i in self.issues if i["fixable"]),
            "score": max(0, score),
            "by_type": dict(Counter(i["type"] for i in self.issues)),
            "issues": self.issues,
        }


# ---------- helpers ----------
def fields_in(regex: re.Pattern, code: str) -> set[str]:
    found = set()
    for groups in regex.findall(code):
        if isinstance(groups, str):
            groups = (groups,)
        name = next((g for g in groups if g), "")
        if name and name not in IGNORE_FIELDS:
            found.add(name)
    return found


def path_to_regex(path: str) -> re.Pattern:
    """'/user/<username>' -> matches '/user/john'."""
    parts, last = [], 0
    for m in PATH_PARAM_RE.finditer(path):
        parts.append(re.escape(path[last:m.start()]))
        parts.append("[^/]+")
        last = m.end()
    parts.append(re.escape(path[last:]))
    body = "".join(parts).rstrip("/")
    return re.compile("^" + body + "/?$")


def known_symbols(parsed: dict) -> set[str]:
    symbols = set()
    for info in parsed["files"].values():
        for fn in info.get("functions", []):
            symbols.add(fn["name"])
        for cls in info.get("classes", []):
            symbols.add(cls["name"])
            symbols.update(m["name"] for m in cls["methods"])
        symbols.update(c["name"] for c in info.get("constants", []))
    return symbols


# ---------- checks ----------
def check_references(doc_name: str, text: str, files: set, basenames: set,
                     symbols: set, report: Report):
    """Checks 1 and 2: mentioned files must exist, mentioned functions should exist."""
    text = FENCE_BLOCK_RE.sub("", text)
    seen = set()
    for token in BACKTICK_RE.findall(text):
        token = token.strip()
        if token in seen:
            continue
        seen.add(token)

        if " " not in token and not token.startswith(("http", "-")) and FILE_EXT_RE.search(token):
            report.check()
            clean = token.lstrip("./")
            exists = (clean in files or clean in basenames
                      or any(f.endswith("/" + clean) for f in files))
            if not exists:
                report.add(doc_name, "unknown_file", clean,
                           f"`{clean}` is mentioned but does not exist in the repository")

        m = CALL_RE.match(token)
        if m:
            name = m.group(1).split(".")[-1]
            if name not in symbols:
                report.add(doc_name, "unknown_symbol", token,
                           f"`{token}` is not defined in this repository "
                           "(it may be a library function)", severity="warning")


def check_api(entries: list[dict], report: Report):
    """Checks 3, 4 and 5 on every endpoint of API.md."""
    for e in entries:
        d = e["doc"]
        where = f"{', '.join(e['methods'])} {e['paths'][0]}"
        key = f"{e['file']}:{e['line']}:{e['handler']}"
        code = e["code"]

        # 3. Every field the code reads must be documented
        report.check()
        code_fields = fields_in(QUERY_RE, code) | fields_in(BODY_RE, code)
        documented = {p["name"] for p in d["path_params"] + d["query_params"] + d["request_body"]}
        missing = sorted(code_fields - documented)
        if missing:
            report.add("API.md", "missing_field", where,
                       f"The handler code reads {', '.join(missing)} but the documentation "
                       "does not list these as query or body parameters",
                       fixable=True, key=key)

        # 4. Protected handlers must be documented as requiring authentication
        if AUTH_RE.search(code):
            report.check()
            if d["auth"] != "required":
                report.add("API.md", "auth_mismatch", where,
                           "The handler has a login/token decorator, so authentication "
                           "must be 'required'", fixable=True, key=key)

        # 5. Example request must use the documented path
        if d["example_request"]:
            m = CURL_URL_RE.search(d["example_request"])
            if m:
                report.check()
                url_path = (m.group(1) or "/").rstrip("/") or "/"
                if not any(path_to_regex(p).match(url_path) for p in e["paths"]):
                    report.add("API.md", "example_url", where,
                               f"The example request uses {url_path} but the endpoint "
                               f"path is {e['paths'][0]}", fixable=True, key=key)


# ---------- the agent ----------
def verify(scan: dict, parsed: dict, docs: dict, api_entries: list | None,
           round_no: int = 0, on_progress=print) -> dict:
    files = {f["path"] for f in scan["files"]}
    basenames = {p.split("/")[-1] for p in files}
    symbols = known_symbols(parsed)
    report = Report()

    for doc_type, info in docs.items():
        if info.get("status") != "done" or not info.get("path"):
            continue
        path = Path(info["path"])
        if path.exists():
            check_references(path.name, path.read_text(encoding="utf-8"),
                             files, basenames, symbols, report)

    if api_entries:
        check_api(api_entries, report)

    result = report.to_dict(round_no)
    on_progress(f"Verifier (round {round_no}): {result['checks']} checks, "
                f"{result['errors']} errors ({result['fixable']} fixable), "
                f"{result['warnings']} warnings - score {result['score']}%")
    return result


def save_report(repo_name: str, result: dict, history: list[dict]) -> Path:
    out_dir = config.OUTPUT_DIR / repo_name
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "verification.json").write_text(
        json.dumps({"latest": result, "history": history}, indent=2), encoding="utf-8")

    md = ["# Verification Report\n"]
    md.append(f"**Score: {result['score']}%** - {result['checks']} checks, "
              f"{result['errors']} errors, {result['warnings']} warnings.\n")

    md.append("## Verify-and-fix rounds\n")
    md.append("| Round | Score | Checks | Errors | Fixable |")
    md.append("|---|---|---|---|---|")
    for h in history:
        md.append(f"| {h['round']} | {h['score']}% | {h['checks']} | {h['errors']} | {h['fixable']} |")
    md.append("")

    md.append("## Remaining issues\n")
    if result["issues"]:
        md.append("| Severity | Document | Where | Problem |")
        md.append("|---|---|---|---|")
        for i in result["issues"]:
            problem = i["detail"].replace("|", "\\|")
            md.append(f"| {i['severity']} | {i['doc']} | `{i['where']}` | {problem} |")
    else:
        md.append("None - every check passed.")
    md.append("")

    md.append("## What was checked\n")
    md.append("1. Every file mentioned in the docs exists in the repository.")
    md.append("2. Every function mentioned as `name()` is defined in the repository (warning only).")
    md.append("3. Every query/body/form field read by an API handler is documented.")
    md.append("4. Handlers with a login/token decorator are documented as requiring authentication.")
    md.append("5. Example requests use the documented URL path.")

    path = out_dir / "VERIFICATION.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return path