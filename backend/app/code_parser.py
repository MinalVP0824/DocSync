"""
DocSync - Step 5: parse source code into structured facts.

- Python: parsed exactly with the built-in 'ast' module.
- JavaScript/TypeScript: parsed with regex patterns (good enough for docs).
- Other languages: listed but not parsed (the summarizer still reads their text).

Also builds a dependency graph (which file imports which) and finds
external packages and API routes.
"""
import ast
import json
import posixpath
import re
import sys
from collections import Counter
from pathlib import Path

from app import config

STDLIB = set(sys.stdlib_module_names)          # Python's built-in modules
JS_LANGS = {"JavaScript", "TypeScript"}
JS_EXTENSIONS = ["", ".js", ".jsx", ".ts", ".tsx",
                 "/index.js", "/index.jsx", "/index.ts", "/index.tsx"]
NODE_BUILTINS = {"fs", "path", "http", "https", "os", "crypto", "url", "util",
                 "events", "stream", "child_process", "zlib", "net", "readline"}
ROUTE_METHODS = {"route", "get", "post", "put", "delete", "patch", "websocket"}

# ---------- JavaScript / TypeScript regex patterns ----------
JS_IMPORT_RE = re.compile(
    r"""import\s+(?:[\w*\s{},]+\s+from\s+)?['"]([^'"]+)['"]|require\(\s*['"]([^'"]+)['"]\s*\)"""
)
JS_FUNC_RE = re.compile(
    r"^\s*(export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(\w+)\s*\(([^)]*)\)", re.M
)
JS_ARROW_RE = re.compile(
    r"^\s*(export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s+)?"
    r"(?:\(([^)]*)\)|(\w+))\s*(?::\s*[\w<>\[\]|, ]+)?\s*=>", re.M
)
JS_CLASS_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?class\s+(\w+)(?:\s+extends\s+([\w.]+))?", re.M
)
JS_ROUTE_RE = re.compile(
    r"""\b(?:app|router|server)\.(get|post|put|delete|patch)\(\s*['"`]([^'"`]+)['"`]"""
)

# ---------- Python fallback patterns (for files ast can't parse, e.g. Python 2) ----------
PY_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+(\w+)\s*\(([^)]*)\)", re.M)
PY_CLASS_RE = re.compile(r"^\s*class\s+(\w+)", re.M)
PY_IMPORT_RE = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", re.M)


# ---------- small helpers ----------
def short(text, limit=60) -> str:
    """Collapse whitespace and cut long text."""
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def first_paragraph(doc) -> str:
    """First paragraph of a docstring (the summary part)."""
    if not doc:
        return ""
    return short(doc.strip().split("\n\n")[0], 300)


def line_of(text: str, pos: int) -> int:
    """Line number of a character position."""
    return text.count("\n", 0, pos) + 1


def empty_result(method: str) -> dict:
    return {
        "parse_method": method,   # "ast", "regex", "fallback" or "none"
        "docstring": "",
        "raw_imports": [],
        "functions": [],
        "classes": [],
        "constants": [],
        "routes": [],
    }


# ---------- Python (ast) ----------
def _param_text(arg: ast.arg, default) -> str:
    text = arg.arg
    if arg.annotation is not None:
        text += f": {short(ast.unparse(arg.annotation), 40)}"
    if default is not None:
        text += f" = {short(ast.unparse(default), 30)}"
    return text


def _params(args: ast.arguments) -> list[str]:
    """Readable parameter list, e.g. ['name: str', 'age: int = 0', '*args']."""
    params = []
    positional = args.posonlyargs + args.args
    defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    for arg, default in zip(positional, defaults):
        params.append(_param_text(arg, default))
    if args.vararg:
        params.append("*" + _param_text(args.vararg, None))
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        params.append(_param_text(arg, default))
    if args.kwarg:
        params.append("**" + _param_text(args.kwarg, None))
    return [p for p in params if p not in ("self", "cls")]


def _function_info(node) -> dict:
    params = _params(node.args)
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    returns = short(ast.unparse(node.returns), 40) if node.returns else ""
    signature = f"{prefix} {node.name}({', '.join(params)})"
    if returns:
        signature += f" -> {returns}"
    return {
        "name": node.name,
        "signature": signature,
        "params": params,
        "returns": returns,
        "docstring": first_paragraph(ast.get_docstring(node)),
        "decorators": [short(ast.unparse(d), 60) for d in node.decorator_list],
        "line_start": node.lineno,
        "line_end": node.end_lineno,
        "is_public": not node.name.startswith("_"),
    }


def _routes_from_decorators(node) -> list[dict]:
    """Find Flask/FastAPI routes like @app.get('/users') or @app.route('/x', methods=['POST'])."""
    routes = []
    for dec in node.decorator_list:
        if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)):
            continue
        method = dec.func.attr.lower()
        if method not in ROUTE_METHODS or not dec.args:
            continue
        first = dec.args[0]
        if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
            continue
        path = first.value
        if not path.startswith("/"):
            continue

        if method == "route":
            methods = ["GET"]
            for kw in dec.keywords:
                if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                    methods = [e.value.upper() for e in kw.value.elts
                               if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        else:
            methods = [method.upper()]

        for m in methods:
            routes.append({"method": m, "path": path, "function": node.name, "line": node.lineno})
    return routes


def parse_python(text: str) -> dict:
    tree = ast.parse(text)
    result = empty_result("ast")
    result["docstring"] = first_paragraph(ast.get_docstring(tree))

    # Imports anywhere in the file
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                result["raw_imports"].append({"module": alias.name, "level": 0, "names": []})
        elif isinstance(node, ast.ImportFrom):
            result["raw_imports"].append({
                "module": node.module or "",
                "level": node.level,                       # 1 = "from .", 2 = "from .."
                "names": [a.name for a in node.names],
            })

    # Top-level functions, classes and CONSTANTS
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            result["functions"].append(_function_info(node))
            result["routes"] += _routes_from_decorators(node)

        elif isinstance(node, ast.ClassDef):
            methods = []
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    methods.append(_function_info(item))
                    result["routes"] += _routes_from_decorators(item)
            result["classes"].append({
                "name": node.name,
                "bases": [short(ast.unparse(b), 40) for b in node.bases],
                "docstring": first_paragraph(ast.get_docstring(node)),
                "decorators": [short(ast.unparse(d), 60) for d in node.decorator_list],
                "methods": methods,
                "line_start": node.lineno,
                "line_end": node.end_lineno,
                "is_public": not node.name.startswith("_"),
            })

        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and target.id.isupper() and node.value is not None:
                    result["constants"].append({
                        "name": target.id,
                        "value": short(ast.unparse(node.value), 60),
                    })
    return result


def parse_python_fallback(text: str) -> dict:
    """For Python files ast can't read (syntax errors, Python 2): basic regex."""
    result = empty_result("fallback")
    for m in PY_IMPORT_RE.finditer(text):
        result["raw_imports"].append({"module": m.group(1) or m.group(2), "level": 0, "names": []})
    for m in PY_DEF_RE.finditer(text):
        params = [p.strip() for p in m.group(2).split(",") if p.strip() not in ("", "self", "cls")]
        line = line_of(text, m.start())
        result["functions"].append({
            "name": m.group(1), "signature": f"def {m.group(1)}({', '.join(params)})",
            "params": params, "returns": "", "docstring": "", "decorators": [],
            "line_start": line, "line_end": line, "is_public": not m.group(1).startswith("_"),
        })
    for m in PY_CLASS_RE.finditer(text):
        line = line_of(text, m.start())
        result["classes"].append({
            "name": m.group(1), "bases": [], "docstring": "", "decorators": [], "methods": [],
            "line_start": line, "line_end": line, "is_public": not m.group(1).startswith("_"),
        })
    return result


# ---------- JavaScript / TypeScript (regex) ----------
def _js_function(name: str, params: str, line: int, exported: bool) -> dict:
    param_list = [p.strip() for p in params.split(",") if p.strip()]
    return {
        "name": name,
        "signature": f"function {name}({', '.join(param_list)})",
        "params": param_list,
        "returns": "",
        "docstring": "",
        "decorators": [],
        "line_start": line,
        "line_end": line,
        "is_public": exported or not name.startswith("_"),
    }


def parse_js(text: str) -> dict:
    result = empty_result("regex")

    for m in JS_IMPORT_RE.finditer(text):
        result["raw_imports"].append({"module": m.group(1) or m.group(2), "level": 0, "names": []})

    for m in JS_FUNC_RE.finditer(text):
        result["functions"].append(
            _js_function(m.group(2), m.group(3), line_of(text, m.start()), bool(m.group(1)))
        )

    for m in JS_ARROW_RE.finditer(text):
        params = m.group(3) if m.group(3) is not None else (m.group(4) or "")
        result["functions"].append(
            _js_function(m.group(2), params, line_of(text, m.start()), bool(m.group(1)))
        )

    for m in JS_CLASS_RE.finditer(text):
        line = line_of(text, m.start())
        result["classes"].append({
            "name": m.group(1), "bases": [m.group(2)] if m.group(2) else [],
            "docstring": "", "decorators": [], "methods": [],
            "line_start": line, "line_end": line, "is_public": True,
        })

    for m in JS_ROUTE_RE.finditer(text):
        result["routes"].append({
            "method": m.group(1).upper(), "path": m.group(2),
            "function": "(inline handler)", "line": line_of(text, m.start()),
        })
    return result


def parse_file(text: str, language: str) -> dict:
    if language == "Python":
        try:
            return parse_python(text)
        except SyntaxError:
            return parse_python_fallback(text)
    if language in JS_LANGS:
        return parse_js(text)
    return empty_result("none")


# ---------- resolving imports -> dependency graph ----------
def build_python_index(py_paths: list[str]) -> dict:
    """Map dotted module names to files, e.g. 'app.config' -> 'backend/app/config.py'.
    Full names are added first, then shorter suffixes (for src/ or backend/ layouts)."""
    index = {}
    all_parts = []
    for path in py_paths:
        parts = path[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            all_parts.append((parts, path))

    for parts, path in all_parts:                 # pass 1: full names
        index.setdefault(".".join(parts), path)
    for parts, path in all_parts:                 # pass 2: suffixes
        for i in range(1, len(parts)):
            index.setdefault(".".join(parts[i:]), path)
    return index


def resolve_python(imp: dict, current_path: str, index: dict) -> str | None:
    """Find which repo file a Python import points to (None = external/stdlib)."""
    module = imp["module"]
    if imp["level"] > 0:
        base = current_path.split("/")[:-1]          # the current file's package
        up = imp["level"] - 1
        if up:
            base = base[:-up] if up <= len(base) else []
        full = ".".join(base + ([module] if module else []))
    else:
        full = module

    candidates = [f"{full}.{name}" for name in imp["names"]] + [full]
    for candidate in candidates:
        candidate = candidate.strip(".")
        if candidate in index:
            return index[candidate]
    return None


def resolve_js(spec: str, current_path: str, all_paths: set) -> str | None:
    """Resolve './utils' style imports to a repo file."""
    if not spec.startswith("."):
        return None
    base = posixpath.normpath(posixpath.join(posixpath.dirname(current_path), spec))
    for ext in JS_EXTENSIONS:
        if base + ext in all_paths:
            return base + ext
    return None


def js_package_name(spec: str) -> str | None:
    """'react-dom/client' -> 'react-dom', '@mui/material/Button' -> '@mui/material'."""
    if spec.startswith(".") or spec.startswith("node:"):
        return None
    parts = spec.split("/")
    return "/".join(parts[:2]) if spec.startswith("@") else parts[0]


# ---------- whole repo ----------
def parse_repo(repo_path: Path, scan: dict) -> dict:
    all_paths = {f["path"] for f in scan["files"]}
    py_index = build_python_index([p for p in all_paths if p.endswith(".py")])

    files, graph, routes = {}, {}, []
    external = set()

    for f in scan["files"]:
        if not f["is_code"]:
            continue
        rel = f["path"]
        text = (repo_path / rel).read_text(encoding="utf-8", errors="ignore")
        info = parse_file(text, f["language"])

        internal = set()
        for imp in info.pop("raw_imports"):
            if f["language"] == "Python":
                target = resolve_python(imp, rel, py_index)
                if target:
                    internal.add(target)
                elif imp["level"] == 0:
                    top = imp["module"].split(".")[0]
                    if top and top not in STDLIB:
                        external.add(top)
            elif f["language"] in JS_LANGS:
                target = resolve_js(imp["module"], rel, all_paths)
                if target:
                    internal.add(target)
                else:
                    package = js_package_name(imp["module"])
                    if package and package not in NODE_BUILTINS:
                        external.add(package)

        internal.discard(rel)
        info["language"] = f["language"]
        info["imports_internal"] = sorted(internal)
        for route in info["routes"]:
            route["file"] = rel

        files[rel] = info
        graph[rel] = info["imports_internal"]
        routes.extend(info["routes"])

    # How many files import each file -> the most "central" files of the project
    imported_by = Counter(dep for deps in graph.values() for dep in deps)

    totals = {
        "files_parsed": sum(1 for i in files.values() if i["parse_method"] != "none"),
        "functions": sum(len(i["functions"]) for i in files.values()),
        "methods": sum(len(c["methods"]) for i in files.values() for c in i["classes"]),
        "classes": sum(len(i["classes"]) for i in files.values()),
        "routes": len(routes),
    }

    return {
        "repo_name": scan["repo_name"],
        "commit": scan["commit"],
        "totals": totals,
        "external_packages": sorted(external),
        "routes": routes,
        "dependency_graph": graph,
        "most_imported": imported_by.most_common(10),
        "files": files,
    }


def save_parsed(parsed: dict) -> Path:
    out_dir = config.OUTPUT_DIR / parsed["repo_name"]
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "parsed.json"
    out_path.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    return out_path


def load_parsed(repo_name: str) -> dict | None:
    path = config.OUTPUT_DIR / repo_name / "parsed.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return None