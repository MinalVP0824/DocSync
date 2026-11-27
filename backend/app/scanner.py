"""
DocSync - Step 4: clone a GitHub repo and build a 'map' of its files.
No AI here - just fast Python. Later agents use this map to plan their work.
"""
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

from git import Repo

from app import config

# Folders that never contain useful source code
SKIP_DIRS = {
    ".git", "node_modules", "venv", ".venv", "env", "__pycache__", "dist", "build",
    ".next", ".idea", ".vscode", "target", "vendor", ".pytest_cache", ".mypy_cache",
    "coverage", ".tox", "site-packages", ".gradle", "bin", "obj",
}

# File extension -> language name
LANGUAGES = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".ts": "TypeScript",
    ".tsx": "TypeScript", ".java": "Java", ".c": "C", ".h": "C", ".cpp": "C++",
    ".hpp": "C++", ".cs": "C#", ".go": "Go", ".rs": "Rust", ".rb": "Ruby",
    ".php": "PHP", ".kt": "Kotlin", ".swift": "Swift", ".html": "HTML", ".css": "CSS",
    ".scss": "CSS", ".sql": "SQL", ".sh": "Shell", ".md": "Markdown", ".json": "JSON",
    ".yml": "YAML", ".yaml": "YAML", ".toml": "TOML", ".cfg": "Config", ".ini": "Config",
}

# Languages that are not "real code" (docs and config) - still useful context
NON_CODE = {"Markdown", "JSON", "YAML", "TOML", "Config"}

# Special files that tell us a lot about a project
SPECIAL_FILES = {
    "readme.md": "readme", "readme.rst": "readme", "readme.txt": "readme",
    "requirements.txt": "python_dependencies", "pyproject.toml": "python_project",
    "setup.py": "python_project", "pipfile": "python_dependencies",
    "package.json": "node_dependencies", "dockerfile": "docker",
    "docker-compose.yml": "docker", "docker-compose.yaml": "docker",
    ".env.example": "env_example", "makefile": "build", "license": "license",
    "license.md": "license", "pom.xml": "java_project", "build.gradle": "java_project",
    "go.mod": "go_project", "cargo.toml": "rust_project",
}

# File names that are usually where a program starts
ENTRY_POINTS = {
    "main.py", "app.py", "manage.py", "run.py", "server.py", "wsgi.py", "__main__.py",
    "index.js", "server.js", "app.js", "main.js", "index.ts", "main.ts", "server.ts",
    "main.go", "main.rs", "main.java", "program.cs",
}

MAX_FILE_BYTES = 200_000   # skip files bigger than ~200 KB (usually generated/data)


def repo_name_from_url(url: str) -> str:
    """'https://github.com/owner/repo' -> 'owner__repo' (safe folder name)."""
    url = url.strip().rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    match = re.search(r"github\.com[/:]([^/]+)/([^/]+)$", url)
    if not match:
        raise ValueError(f"Not a valid GitHub repo URL: {url}")
    return f"{match.group(1)}__{match.group(2)}"


def clone_repo(url: str) -> Path:
    """Clone the repo (or pull latest changes if already cloned). Returns its folder."""
    name = repo_name_from_url(url)
    dest = config.REPOS_DIR / name

    if (dest / ".git").exists():
        print(f"[scanner] {name} already cloned - pulling latest changes...")
        Repo(dest).remotes.origin.pull()
    else:
        print(f"[scanner] Cloning {url} ...")
        Repo.clone_from(url, dest)

    return dest


def is_binary(path: Path) -> bool:
    """Binary files (images, compiled code) contain null bytes near the start."""
    with open(path, "rb") as f:
        return b"\0" in f.read(1024)


def scan_repo(repo_path: Path) -> dict:
    """Walk the repo and return a map of its files and structure."""
    files = []
    skipped = Counter()
    special = defaultdict(list)
    entry_points = []
    folder_counts = Counter()

    for root, dirs, filenames in os.walk(repo_path):
        # Remove junk folders so os.walk never goes inside them
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]

        for filename in filenames:
            path = Path(root) / filename
            rel = path.relative_to(repo_path).as_posix()
            lower = filename.lower()

            kind = SPECIAL_FILES.get(lower)
            language = LANGUAGES.get(path.suffix.lower())

            if language is None and kind is None:
                skipped["unknown file type"] += 1
                continue

            size = path.stat().st_size
            if size > MAX_FILE_BYTES:
                skipped["too large"] += 1
                continue
            if is_binary(path):
                skipped["binary"] += 1
                continue

            text = path.read_text(encoding="utf-8", errors="ignore")
            language = language or "Config"

            files.append({
                "path": rel,
                "language": language,
                "is_code": language not in NON_CODE,
                "size": size,
                "lines": text.count("\n") + 1,
            })

            if kind:
                special[kind].append(rel)
            if lower in ENTRY_POINTS:
                entry_points.append(rel)

            top_folder = rel.split("/")[0] if "/" in rel else "(root)"
            folder_counts[top_folder] += 1

    # Languages ranked by lines of real code
    code_lines = Counter()
    for f in files:
        if f["is_code"]:
            code_lines[f["language"]] += f["lines"]

    # Info about the latest commit (used later for change detection)
    repo = Repo(repo_path)
    head = repo.head.commit

    return {
        "repo_name": repo_path.name,
        "commit": head.hexsha,
        "commit_message": head.message.strip().split("\n")[0],
        "total_files": len(files),
        "code_files": sum(1 for f in files if f["is_code"]),
        "total_code_lines": sum(code_lines.values()),
        "main_language": code_lines.most_common(1)[0][0] if code_lines else "Unknown",
        "languages": dict(code_lines.most_common()),
        "special_files": dict(special),
        "entry_points": entry_points,
        "folders": dict(folder_counts.most_common()),
        "skipped": dict(skipped),
        "files": files,
    }


def save_scan(scan: dict) -> Path:
    """Save the scan to data/output/<repo>/scan.json and return the path."""
    out_dir = config.OUTPUT_DIR / scan["repo_name"]
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "scan.json"
    out_path.write_text(json.dumps(scan, indent=2), encoding="utf-8")
    return out_path


def load_scan(repo_name: str) -> dict | None:
    """Load a saved scan, or None if it doesn't exist yet."""
    path = config.OUTPUT_DIR / repo_name / "scan.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return None