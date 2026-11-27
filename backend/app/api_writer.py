"""
DocSync - Step 12: API docs agent.
Writes API.md in one of two modes, chosen from the facts:
  - HTTP mode: every route the parser found (Flask / FastAPI / Express).
  - Library mode: every public function and class (when there are no routes).

Facts first:
  - routes that share a handler are merged (GET+POST /login -> one entry)
  - blueprint URL prefixes (register_blueprint(..., url_prefix='/api')) are applied
The model reads the REAL handler code (in batches) and returns structured JSON.
Python then VALIDATES it:
  - every answer must name its handler; mixed-up answers are re-aligned or rejected
  - path parameters must actually appear in the URL
  - function parameters must actually exist in the signature
If a whole batch fails, its items are retried one at a time.
"""
import hashlib
import json
import posixpath
import re
from datetime import date
from pathlib import Path

from app import config, llm

PROMPT_VERSION = "v2"
FENCE = "`" * 3            # markdown code fence (built this way so it copies safely)
TIER = "fast"              # many batches -> use the fast model's quota
ROUTE_BATCH = 5            # endpoints per LLM call
ITEM_BATCH = 8             # functions/classes per LLM call
CODE_CHARS = 1500          # max code characters per endpoint/function
MAX_ROUTES = 60
MAX_ITEMS = 60
SKIP_PATH_WORDS = ("test", "migrations", "alembic")

# Path parameters: Flask <int:id> / <id>, FastAPI {id}, Express :id
PATH_PARAM_RE = re.compile(r"<(?:\w+:)?(\w+)>|\{(\w+)(?::[^}]*)?\}|:(\w+)")

# Blueprint registration: app.register_blueprint(api_bp, url_prefix='/api')
REGISTER_RE = re.compile(
    r"""register_blueprint\(\s*([\w.]+)\s*,[^)]*?url_prefix\s*=\s*['"]([^'"]+)['"]"""
)
# from app.api import bp as api_bp   /   from .api import bp   /   from app import api
IMPORT_RE = re.compile(r"from\s+(\.*[\w.]*)\s+import\s+(\w+)(?:\s+as\s+(\w+))?")

AUTH_LABEL = {"required": "Required", "none": "Not required", "unknown": "Unknown"}

SYSTEM_PROMPT = (
    "You are a technical writer documenting an API from its source code. "
    "You only describe parameters and behaviour that the code actually shows."
)


# ---------- helpers ----------
def as_text(item) -> str:
    """Plain text from whatever the model returned (string, number, or {"x": "..."})."""
    if isinstance(item, dict):
        for value in item.values():
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""
    if item is None:
        return ""
    return str(item).strip()


def as_code(item) -> str:
    """Examples may come back as a dict/list (JSON) - turn them into formatted text."""
    if isinstance(item, (dict, list)):
        return json.dumps(item, indent=2)
    return as_text(item)


def cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def make_hash(*parts) -> str:
    data = json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


def module_of(path: str) -> str:
    return posixpath.dirname(path) or "(root)"


def path_params(path: str) -> list[str]:
    return [a or b or c for a, b, c in PATH_PARAM_RE.findall(path)]


def param_name(param: str) -> str:
    """'max_age: int = None' -> 'max_age', '*args' -> 'args'"""
    return param.split(":")[0].split("=")[0].strip().lstrip("*")


def item_name(item: dict) -> str:
    """The name the model must echo back: handler for endpoints, name for functions."""
    return item.get("handler") or item.get("name", "")


def item_label(item: dict) -> str:
    if "methods" in item:
        return f"{'/'.join(item['methods'])} {item['paths'][0]}"
    return item.get("name", "?")


class FileReader:
    """Reads repo files once and returns text or line ranges."""

    def __init__(self, repo_path: Path):
        self.repo_path = repo_path
        self.cache = {}

    def text(self, rel: str) -> str:
        if rel not in self.cache:
            self.cache[rel] = (self.repo_path / rel).read_text(encoding="utf-8", errors="ignore")
        return self.cache[rel]

    def snippet(self, rel: str, start: int, end: int) -> str:
        lines = self.text(rel).splitlines()
        start = max(1, start)
        end = min(len(lines), max(start, end))
        return "\n".join(lines[start - 1:end])[:CODE_CHARS]


def find_function(parsed: dict, file: str, line: int) -> dict | None:
    """The parsed function/method that starts at this line."""
    info = parsed["files"].get(file, {})
    candidates = list(info.get("functions", []))
    for cls in info.get("classes", []):
        candidates += cls["methods"]
    for fn in candidates:
        if fn["line_start"] == line:
            return fn
    return None


def code_end(fn: dict, limit: int) -> int:
    """Last line to show. JS functions only have a start line, so show the next 25 lines."""
    end = fn["line_end"] if fn["line_end"] > fn["line_start"] else fn["line_start"] + 25
    return min(end, fn["line_start"] + limit)


# ---------- blueprint URL prefixes (facts) ----------
def resolve_module_folder(module: str, current_file: str) -> str:
    """'app.api' -> 'app/api'; '.api' (inside app/__init__.py) -> 'app/api'."""
    if module.startswith("."):
        level = len(module) - len(module.lstrip("."))
        base = posixpath.dirname(current_file)
        for _ in range(level - 1):
            base = posixpath.dirname(base)
        rest = module.lstrip(".").replace(".", "/")
        return posixpath.join(base, rest) if rest else base
    return module.replace(".", "/")


def blueprint_prefixes(scan: dict, reader: FileReader) -> dict:
    """{folder: url_prefix} found from register_blueprint(..., url_prefix=...) calls."""
    prefixes = {}
    for f in scan["files"]:
        if f["language"] != "Python":
            continue
        text = reader.text(f["path"])
        if "register_blueprint" not in text:
            continue

        imports = {}       # local name -> (module, imported name)
        for m in IMPORT_RE.finditer(text):
            module, name, alias = m.groups()
            imports[alias or name] = (module, name)

        for m in REGISTER_RE.finditer(text):
            var, prefix = m.groups()
            root = var.split(".")[0]
            if root not in imports:
                continue
            module, name = imports[root]
            folder = resolve_module_folder(module, f["path"])
            if "." in var:                       # from app import api ; api.bp
                folder = posixpath.join(folder, name)
            prefixes[folder.strip("/")] = prefix
    return prefixes


def apply_prefix(path: str, file: str, prefixes: dict) -> str:
    """Add the blueprint prefix that belongs to this file's folder (longest match wins)."""
    module = module_of(file)
    best_folder, best_prefix = "", ""
    for folder, prefix in prefixes.items():
        matches = (module == folder or module.endswith("/" + folder)
                   or module.startswith(folder + "/"))
        if matches and len(folder) > len(best_folder):
            best_folder, best_prefix = folder, prefix
    if not best_prefix:
        return path
    prefix = best_prefix.rstrip("/")
    return prefix if path == "/" else prefix + path


# ---------- collecting what to document (facts) ----------
def collect_routes(parsed: dict, reader: FileReader, prefixes: dict) -> list[dict]:
    """One entry per HANDLER: routes sharing a function are merged."""
    groups = {}
    for r in parsed["routes"]:
        key = (r["file"], r["line"], r["function"])
        full_path = apply_prefix(r["path"], r["file"], prefixes)

        if key not in groups:
            fn = find_function(parsed, r["file"], r["line"])
            if fn:
                start = r["line"] - len(fn["decorators"])      # include decorators
                end = code_end(fn, 60)
                docstring = fn["docstring"]
            else:
                start, end, docstring = r["line"], r["line"] + 25, ""
            groups[key] = {
                "methods": [], "paths": [], "routes": 0,
                "handler": r["function"], "file": r["file"], "line": r["line"],
                "docstring": docstring,
                "code": reader.snippet(r["file"], start, end),
            }

        g = groups[key]
        g["routes"] += 1
        if r["method"] not in g["methods"]:
            g["methods"].append(r["method"])
        if full_path not in g["paths"]:
            g["paths"].append(full_path)

    items = list(groups.values())[:MAX_ROUTES]
    for it in items:
        names = []
        for p in it["paths"]:
            for name in path_params(p):
                if name not in names:
                    names.append(name)
        it["path_params"] = names
    return items


def collect_public_items(parsed: dict, summaries: dict, reader: FileReader) -> list[dict]:
    items = []
    for path, info in sorted(parsed["files"].items()):
        if any(word in path.lower() for word in SKIP_PATH_WORDS):
            continue
        if summaries.get(path, {}).get("role") in ("tests", "configuration"):
            continue

        for fn in info.get("functions", []):
            if not fn["is_public"]:
                continue
            items.append({
                "kind": "function",
                "name": fn["name"],
                "signature": fn["signature"],
                "params": [param_name(p) for p in fn["params"]],
                "docstring": fn["docstring"],
                "file": path,
                "line": fn["line_start"],
                "methods": [],
                "code": reader.snippet(path, fn["line_start"], code_end(fn, 40)),
            })

        for cls in info.get("classes", []):
            if not cls["is_public"]:
                continue
            init = next((m for m in cls["methods"] if m["name"] == "__init__"), None)
            public_methods = [m["signature"] for m in cls["methods"] if m["is_public"]]
            bases = f"({', '.join(cls['bases'])})" if cls["bases"] else ""
            end = cls["line_end"] if cls["line_end"] > cls["line_start"] else cls["line_start"] + 25
            items.append({
                "kind": "class",
                "name": cls["name"],
                "signature": f"class {cls['name']}{bases}",
                "params": [param_name(p) for p in (init["params"] if init else [])],
                "docstring": cls["docstring"],
                "file": path,
                "line": cls["line_start"],
                "methods": public_methods[:15],
                "code": reader.snippet(path, cls["line_start"], min(end, cls["line_start"] + 40)),
            })
    return items[:MAX_ITEMS]


# ---------- prompts ----------
def route_prompt(context: str, batch: list[dict]) -> str:
    blocks = []
    for i, it in enumerate(batch, start=1):
        also = f"  (also served at: {', '.join(it['paths'][1:])})" if len(it["paths"]) > 1 else ""
        blocks.append(
            f"[{i}] {', '.join(it['methods'])} {it['paths'][0]}{also}\n"
            f"Handler: {it['handler']} in {it['file']}\n"
            f"Path parameters in the URL: {', '.join(it['path_params']) or 'none'}\n"
            f"Docstring: {it['docstring'] or 'none'}\n"
            f"----- BEGIN CODE -----\n{it['code']}\n----- END CODE -----"
        )
    joined = "\n\n".join(blocks)
    return f"""Document these HTTP endpoints of {context} using their source code.
Each numbered entry is ONE handler function (it may accept several methods/paths).

{joined}

Reply in JSON with one key "endpoints": a list with EXACTLY one object per numbered entry:
{{"index": <the number in brackets>,
  "handler": "<the handler name of that entry>",
  "summary": "one short line",
  "description": "1-3 sentences (mention what each HTTP method does if there are several)",
  "auth": "required" or "none" or "unknown",
  "path_params": [{{"name": "...", "type": "...", "description": "..."}}],
  "query_params": [{{"name": "...", "type": "...", "required": true/false, "description": "..."}}],
  "request_body": [{{"name": "...", "type": "...", "required": true/false, "description": "..."}}],
  "responses": [{{"status": "200", "description": "..."}}],
  "example_request": "a curl command",
  "example_response": "example JSON as a string, or empty string for HTML pages"}}

Rules:
- Only list query/body fields the code actually reads (request.args, request.get_json(), form fields, function parameters).
- "auth" is "required" only if the code shows a login/token check (a decorator or an explicit check).
- If unsure, use "unknown" or leave a list empty. Never invent fields."""


def item_prompt(context: str, batch: list[dict]) -> str:
    blocks = []
    for i, it in enumerate(batch, start=1):
        methods = f"\nPublic methods: {'; '.join(it['methods'])}" if it["methods"] else ""
        blocks.append(
            f"[{i}] {it['kind']} {it['name']}  (in {it['file']})\n"
            f"Signature: {it['signature']}\n"
            f"Parameters: {', '.join(it['params']) or 'none'}{methods}\n"
            f"Docstring: {it['docstring'] or 'none'}\n"
            f"----- BEGIN CODE -----\n{it['code']}\n----- END CODE -----"
        )
    joined = "\n\n".join(blocks)
    return f"""Document these public functions/classes of {context} using their source code.

{joined}

Reply in JSON with one key "items": a list with EXACTLY one object per numbered entry:
{{"index": <the number in brackets>,
  "name": "<the function/class name of that entry>",
  "summary": "one short line",
  "description": "1-3 sentences",
  "params": [{{"name": "...", "type": "...", "description": "..."}}],
  "returns": "what it returns, or empty string",
  "raises": ["ExceptionName - when", ...],
  "example": "a short usage example in code"}}

Rules: only document parameters listed under "Parameters". Never invent behaviour."""


# ---------- validation ----------
def _fields(raw_list, with_required: bool = False) -> list[dict]:
    rows = []
    for f in raw_list or []:
        if isinstance(f, dict) and f.get("name"):
            row = {
                "name": as_text(f["name"]),
                "type": as_text(f.get("type")) or "-",
                "description": as_text(f.get("description")) or "-",
            }
            if with_required:
                row["required"] = bool(f.get("required", False))
            rows.append(row)
    return rows[:15]


def _check_params(raw_list, real_names: list[str], stats: dict) -> list[dict]:
    """Keep only parameters that really exist; add any real ones the model missed."""
    proposed = _fields(raw_list)
    kept = [p for p in proposed if p["name"] in real_names]
    stats["removed"] += len(proposed) - len(kept)
    named = {p["name"] for p in kept}
    for name in real_names:
        if name not in named:
            kept.append({"name": name, "type": "-", "description": "-"})
            stats["added"] += 1
    return kept


def normalise_endpoint(raw: dict, item: dict, stats: dict) -> dict:
    auth = as_text(raw.get("auth")).lower()
    responses = []
    for r in raw.get("responses") or []:
        if isinstance(r, dict) and r.get("status") is not None:
            responses.append({"status": as_text(r["status"]),
                              "description": as_text(r.get("description")) or "-"})
    return {
        "summary": as_text(raw.get("summary")),
        "description": as_text(raw.get("description")),
        "auth": auth if auth in AUTH_LABEL else "unknown",
        "path_params": _check_params(raw.get("path_params"), item["path_params"], stats),
        "query_params": _fields(raw.get("query_params"), with_required=True),
        "request_body": _fields(raw.get("request_body"), with_required=True),
        "responses": responses[:8],
        "example_request": as_code(raw.get("example_request")),
        "example_response": as_code(raw.get("example_response")),
    }


def normalise_item(raw: dict, item: dict, stats: dict) -> dict:
    raises = [as_text(x) for x in (raw.get("raises") or [])]
    return {
        "summary": as_text(raw.get("summary")),
        "description": as_text(raw.get("description")),
        "params": _check_params(raw.get("params"), item["params"], stats),
        "returns": as_text(raw.get("returns")),
        "raises": [x for x in raises if x][:5],
        "example": as_code(raw.get("example")),
    }


def match_replies(raws: list, batch: list[dict], stats: dict) -> dict:
    """Pair each reply with the right item. The reply's index is trusted only if the
    handler/name it mentions matches; otherwise it is re-aligned by name or rejected."""
    by_index, by_name = {}, {}
    for r in raws:
        if not isinstance(r, dict):
            continue
        try:
            by_index.setdefault(int(r.get("index")), r)
        except (TypeError, ValueError):
            pass
        name = as_text(r.get("handler") or r.get("name"))
        if name:
            by_name.setdefault(name, r)

    matched = {}
    for i, item in enumerate(batch, start=1):
        expected = item_name(item)
        reply = by_index.get(i)
        if reply is not None:
            claimed = as_text(reply.get("handler") or reply.get("name"))
            if not claimed or claimed == expected:
                matched[i] = reply
                continue
        if expected in by_name:
            matched[i] = by_name[expected]
            stats["realigned"] += 1
        elif reply is not None:
            stats["rejected"] += 1           # answer was about a different item
    return matched


# ---------- running the batches ----------
def call_llm(prompt: str, reply_key: str) -> list:
    reply = llm.chat_json(prompt, system=SYSTEM_PROMPT, tier=TIER, max_tokens=4000)
    return reply.get(reply_key) or []


def run_batches(items, batch_size, make_prompt, reply_key, normalise_fn,
                context, cache, cache_file, model, stats, on_progress) -> list[dict]:
    results = []
    batches = [items[i:i + batch_size] for i in range(0, len(items), batch_size)]

    def save_cache():
        cache_file.write_text(json.dumps(cache, indent=2), encoding="utf-8")

    for b, batch in enumerate(batches, start=1):
        prompt = make_prompt(context, batch)
        key = make_hash(PROMPT_VERSION, model, prompt)

        if key in cache:
            raws = cache[key]
            on_progress(f"API writer: batch {b}/{len(batches)} - cached")
        else:
            try:
                raws = call_llm(prompt, reply_key)
                cache[key] = raws
                save_cache()
                on_progress(f"API writer: batch {b}/{len(batches)} - done")
            except Exception as e:
                # Whole batch failed -> retry each item on its own (shorter replies, fewer errors)
                on_progress(f"API writer: batch {b}/{len(batches)} failed "
                            f"({str(e)[:60]}) - retrying one by one")
                raws = []
                for i, item in enumerate(batch, start=1):
                    single_prompt = make_prompt(context, [item])
                    single_key = make_hash(PROMPT_VERSION, model, single_prompt)
                    try:
                        if single_key in cache:
                            single = cache[single_key]
                        else:
                            single = call_llm(single_prompt, reply_key)
                            cache[single_key] = single
                            save_cache()
                        for r in single:
                            if isinstance(r, dict):
                                raws.append({**r, "index": i})   # renumber to batch position
                                break
                    except Exception as e2:
                        on_progress(f"   {item_label(item)} failed: {str(e2)[:60]}")
                on_progress(f"API writer: batch {b}/{len(batches)} - "
                            f"recovered {len(raws)}/{len(batch)} one by one")

        matched = match_replies(raws, batch, stats)
        for i, item in enumerate(batch, start=1):
            raw = matched.get(i, {})
            if not raw:
                stats["missing"] += 1
            results.append({**item, "doc": normalise_fn(raw, item, stats)})
    return results


# ---------- markdown ----------
def fields_table(rows: list[dict], with_required: bool) -> list[str]:
    if with_required:
        out = ["| Name | Type | Required | Description |", "|---|---|---|---|"]
        for r in rows:
            req = "yes" if r.get("required") else "no"
            out.append(f"| `{cell(r['name'])}` | {cell(r['type'])} | {req} | {cell(r['description'])} |")
    else:
        out = ["| Name | Type | Description |", "|---|---|---|"]
        for r in rows:
            out.append(f"| `{cell(r['name'])}` | {cell(r['type'])} | {cell(r['description'])} |")
    return out


def group_by_file(entries: list[dict]) -> dict:
    groups = {}
    for e in entries:
        groups.setdefault(e["file"], []).append(e)
    return groups


def group_title(hier: dict, file: str) -> str:
    module = module_of(file)
    name = hier["modules"].get(module, {}).get("name", module)
    return f"{name} - `{file}`"


def http_markdown(project: str, endpoints: list[dict], hier: dict, commit: str,
                  prefixes: dict) -> str:
    auth_counts = {k: sum(1 for e in endpoints if e["doc"]["auth"] == k) for k in AUTH_LABEL}
    total_routes = sum(e["routes"] for e in endpoints)

    md = [f"# API Reference - {project}\n"]
    md.append(f"This document describes **{len(endpoints)} endpoints** ({total_routes} "
              "method/path combinations) found in the code, grouped by source file. "
              "Each entry was written from the handler's actual code.\n")
    md.append(f"Authentication: **{auth_counts['required']}** require it, "
              f"**{auth_counts['none']}** do not, **{auth_counts['unknown']}** unclear.\n")
    if prefixes:
        found = ", ".join(f"`{p}` for `{f}/`" for f, p in sorted(prefixes.items()))
        md.append(f"URL prefixes detected from blueprint registration: {found}.\n")

    md.append("## Endpoint Overview\n")
    md.append("| Methods | Path | Summary | Auth |")
    md.append("|---|---|---|---|")
    for e in endpoints:
        d = e["doc"]
        md.append(f"| `{', '.join(e['methods'])}` | `{cell(e['paths'][0])}` "
                  f"| {cell(d['summary'] or '-')} | {AUTH_LABEL[d['auth']]} |")
    md.append("")

    for file, group in group_by_file(endpoints).items():
        md.append(f"## {group_title(hier, file)}\n")
        for e in group:
            d = e["doc"]
            md.append(f"### `{', '.join(e['methods'])} {e['paths'][0]}`\n")
            if d["summary"]:
                md.append(f"**{d['summary']}**\n")
            if d["description"]:
                md.append(d["description"] + "\n")
            md.append(f"- **Handler:** `{e['handler']}` (`{e['file']}`, line {e['line']})")
            if len(e["paths"]) > 1:
                md.append(f"- **Also available at:** "
                          + ", ".join(f"`{p}`" for p in e["paths"][1:]))
            md.append(f"- **Authentication:** {AUTH_LABEL[d['auth']]}\n")

            if d["path_params"]:
                md.append("**Path parameters:**\n")
                md += fields_table(d["path_params"], with_required=False)
                md.append("")
            if d["query_params"]:
                md.append("**Query parameters:**\n")
                md += fields_table(d["query_params"], with_required=True)
                md.append("")
            if d["request_body"]:
                md.append("**Request body:**\n")
                md += fields_table(d["request_body"], with_required=True)
                md.append("")
            if d["responses"]:
                md.append("**Responses:**\n")
                md.append("| Status | Description |")
                md.append("|---|---|")
                for r in d["responses"]:
                    md.append(f"| `{cell(r['status'])}` | {cell(r['description'])} |")
                md.append("")
            if d["example_request"]:
                md.append("**Example request:**\n")
                md.append(f"{FENCE}bash\n{d['example_request']}\n{FENCE}\n")
            if d["example_response"]:
                md.append("**Example response:**\n")
                md.append(f"{FENCE}json\n{d['example_response']}\n{FENCE}\n")

    md.append("---")
    md.append(f"*API documentation generated by **DocSync** from commit `{commit[:7]}` "
              f"on {date.today().isoformat()}.*")
    return "\n".join(md) + "\n"


def library_markdown(project: str, items: list[dict], hier: dict, commit: str,
                     language: str) -> str:
    lang = "python" if language == "Python" else "javascript"
    functions = sum(1 for i in items if i["kind"] == "function")
    classes = len(items) - functions

    md = [f"# API Reference - {project}\n"]
    md.append(f"This document describes the **public API**: {functions} functions and "
              f"{classes} classes, grouped by source file. Each entry was written from the "
              "actual code.\n")

    md.append("## Overview\n")
    md.append("| Name | Kind | File | Summary |")
    md.append("|---|---|---|---|")
    for it in items:
        md.append(f"| `{it['name']}` | {it['kind']} | `{it['file']}` | {cell(it['doc']['summary'] or '-')} |")
    md.append("")

    for file, group in group_by_file(items).items():
        md.append(f"## {group_title(hier, file)}\n")
        for it in group:
            d = it["doc"]
            md.append(f"### `{it['name']}`\n")
            md.append(f"{FENCE}{lang}\n{it['signature']}\n{FENCE}\n")
            if d["summary"]:
                md.append(f"**{d['summary']}**\n")
            if d["description"]:
                md.append(d["description"] + "\n")
            md.append(f"*Defined in `{it['file']}`, line {it['line']}.*\n")

            if d["params"]:
                md.append("**Parameters:**\n")
                md += fields_table(d["params"], with_required=False)
                md.append("")
            if d["returns"]:
                md.append(f"**Returns:** {d['returns']}\n")
            if d["raises"]:
                md.append("**Raises:**")
                for r in d["raises"]:
                    md.append(f"- {r}")
                md.append("")
            if it["methods"]:
                md.append("**Public methods:**")
                for m in it["methods"]:
                    md.append(f"- `{m}`")
                md.append("")
            if d["example"]:
                md.append("**Example:**\n")
                md.append(f"{FENCE}{lang}\n{d['example']}\n{FENCE}\n")

    md.append("---")
    md.append(f"*API documentation generated by **DocSync** from commit `{commit[:7]}` "
              f"on {date.today().isoformat()}.*")
    return "\n".join(md) + "\n"


# ---------- the agent ----------
def write_api_docs(repo_path: Path, scan: dict, parsed: dict, hier: dict,
                   summaries: dict, focus: str = "", on_progress=print) -> dict:
    repo_name = scan["repo_name"]
    project = hier["overview"]["project_name"]
    model = llm.get_model(config.LLM_PROVIDER, TIER)
    reader = FileReader(repo_path)
    context = f'the project "{project}" (documentation focus: {focus or "general"})'

    cache_dir = config.CACHE_DIR / repo_name
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / "api_batches.json"
    cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}
    stats = {"removed": 0, "added": 0, "missing": 0, "realigned": 0, "rejected": 0}

    if parsed["routes"]:
        mode = "http"
        prefixes = blueprint_prefixes(scan, reader)
        if prefixes:
            on_progress(f"API writer: URL prefixes detected: {prefixes}")
        items = collect_routes(parsed, reader, prefixes)
        on_progress(f"API writer: HTTP mode - {len(parsed['routes'])} routes merged into "
                    f"{len(items)} endpoints, batches of {ROUTE_BATCH}")
        docs = run_batches(items, ROUTE_BATCH, route_prompt, "endpoints", normalise_endpoint,
                           context, cache, cache_file, model, stats, on_progress)
        markdown = http_markdown(project, docs, hier, scan["commit"], prefixes)
    else:
        mode = "library"
        items = collect_public_items(parsed, summaries, reader)
        on_progress(f"API writer: library mode - {len(items)} public functions/classes "
                    f"in batches of {ITEM_BATCH}")
        docs = run_batches(items, ITEM_BATCH, item_prompt, "items", normalise_item,
                           context, cache, cache_file, model, stats, on_progress)
        markdown = library_markdown(project, docs, hier, scan["commit"], scan["main_language"])

    on_progress(f"API writer: validation - removed {stats['removed']} invented parameters, "
                f"added {stats['added']} missing, re-aligned {stats['realigned']} mixed-up answers, "
                f"rejected {stats['rejected']}, {stats['missing']} entries without AI output")

    docs_dir = config.OUTPUT_DIR / repo_name / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    path = docs_dir / "API.md"
    path.write_text(markdown, encoding="utf-8")
    on_progress(f"API writer: saved {path}")

    return {"markdown": markdown, "path": str(path), "mode": mode,
            "count": len(docs), "stats": stats}