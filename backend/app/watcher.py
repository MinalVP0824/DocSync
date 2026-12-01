"""
DocSync - Step 21: commit watcher ("documentation that stays in sync").

A background thread wakes up every WATCH_INTERVAL_SECONDS and, for every repo
with Watch turned on, asks GitHub for its latest commit:

    git ls-remote https://github.com/owner/repo HEAD     (fast, no download, no API quota)

New commit + nothing queued/running for that repo -> start a run (trigger = "watch").
Private repos use the GitHub token of the user who turned Watch on.

.env (all optional):
    WATCH_ENABLED=true          false = never check automatically ("Check now" still works)
    WATCH_INTERVAL_SECONDS=300  how often to check (minimum 30)
    WATCH_FILE_LIMIT=           cap the files summarised by automatic runs (empty = no cap)
"""
import os
import subprocess
import threading
from datetime import timedelta

from sqlmodel import col, select

from app import config, db, github, jobs   # importing config loads backend/.env


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


ENABLED = os.getenv("WATCH_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")
INTERVAL = max(30, _int_env("WATCH_INTERVAL_SECONDS", 300))
FILE_LIMIT = _int_env("WATCH_FILE_LIMIT", 0) or None
GIT_TIMEOUT = 30

PRIVATE_HINTS = ("authentication", "not found", "could not read username", "terminal prompts disabled")

_status: dict[int, dict] = {}       # repo id -> result of the last check
_triggered: dict[int, str] = {}     # repo id -> commit the watcher already started a run for
_check_lock = threading.Lock()      # one check at a time (schedule vs "Check now")
_wake = threading.Event()
_thread: threading.Thread | None = None
_next_check_at = None


# ---------- asking GitHub ----------
def remote_head(url: str, login: str | None = None, token: str | None = None) -> str:
    """Latest commit sha of the repo's default branch, without downloading anything."""
    try:
        result = subprocess.run(
            ["git", "ls-remote", url, "HEAD"],
            capture_output=True, text=True, timeout=GIT_TIMEOUT,
            env=github.git_env(login, token),
        )
    except FileNotFoundError:
        raise RuntimeError("git is not installed or not on PATH")
    except subprocess.TimeoutExpired:
        raise RuntimeError("GitHub did not answer in time")

    if result.returncode != 0:
        lines = (result.stderr or "").strip().splitlines()
        text = lines[-1] if lines else f"git exited with code {result.returncode}"
        if not token and any(hint in text.lower() for hint in PRIVATE_HINTS):
            text = ("Could not reach the repository - if it's private, "
                    "sign in with GitHub and turn auto-update on again")
        raise RuntimeError(text)

    parts = result.stdout.strip().split()
    if not parts:
        raise RuntimeError("The repository has no commits yet")
    return parts[0]


def _same_commit(a: str | None, b: str | None) -> bool:
    """Full vs short shas both count as the same commit."""
    if not a or not b:
        return False
    return a.startswith(b) or b.startswith(a)


def _owner_with_token(repo: db.Repo) -> db.User | None:
    if not repo.owner_id:
        return None
    with db.get_session() as s:
        user = s.get(db.User, repo.owner_id)
    return user if user and user.access_token else None


# ---------- checking ----------
def _empty_status() -> dict:
    return {"checked_at": None, "remote_commit": None, "result": None, "message": "", "run_id": None}


def status_of(repo_id: int) -> dict:
    """What the UI shows in the auto-update strip."""
    return {
        "enabled": ENABLED,
        "interval_seconds": INTERVAL,
        "file_limit": FILE_LIMIT,
        "next_check_at": _next_check_at.isoformat() if (ENABLED and _next_check_at) else None,
        **_status.get(repo_id, _empty_status()),
    }


def check_repo(repo_id: int, reason: str = "schedule") -> dict:
    """Check one repo for a new commit and start a run if there is one.
    reason = "schedule" (the timer) or "manual" (Check now - always allowed to retry)."""
    with _check_lock:
        repo = db.get_repo(repo_id)
        if repo is None:
            raise LookupError("Repo not found")

        user = _owner_with_token(repo)
        status = _empty_status()
        status["checked_at"] = db.now().isoformat()

        try:
            sha = remote_head(repo.url, user.login if user else None, user.access_token if user else None)
            status["remote_commit"] = sha
            busy = [r for r in db.list_runs(repo.id, limit=5) if r.status in ("queued", "running")]

            if busy:
                status.update(result="busy", run_id=busy[0].id,
                              message=f"Run #{busy[0].id} is already in progress")
            elif _same_commit(sha, repo.last_commit):
                status.update(result="up_to_date", message="Up to date")
            elif reason == "schedule" and _triggered.get(repo.id) == sha:
                status.update(result="already_tried",
                              message=f"Already tried {sha[:7]} - waiting for the next commit")
            else:
                run = jobs.submit(repo.url, limit=FILE_LIMIT, trigger="watch", github_user=user)
                _triggered[repo.id] = sha
                status.update(result="started", run_id=run.id,
                              message=f"New commit {sha[:7]} - started run #{run.id}")
                print(f"[watcher] {repo.url}: new commit {sha[:7]} -> run {run.id}")

        except Exception as e:
            status.update(result="error", message=str(e)[:300])

        _status[repo.id] = status
        return status_of(repo.id)


def check_all():
    with db.get_session() as s:
        ids = [r.id for r in s.exec(select(db.Repo).where(col(db.Repo.watch).is_(True))).all()]
    for repo_id in ids:
        check_repo(repo_id)


# ---------- turning watch on/off ----------
def set_watch(repo_id: int, watch: bool, user: db.User | None = None) -> db.Repo | None:
    """Turn auto-update on/off. If a signed-in user turns it on, their token is used later."""
    with db.get_session() as s:
        repo = s.get(db.Repo, repo_id)
        if repo is None:
            return None
        repo.watch = watch
        if watch and user is not None:
            repo.owner_id = user.id
        s.add(repo)
        s.commit()
        s.refresh(repo)
    _triggered.pop(repo_id, None)            # fresh start for the loop guard
    return repo


# ---------- the background thread ----------
def _loop():
    global _next_check_at
    while True:
        _next_check_at = db.now() + timedelta(seconds=INTERVAL)
        _wake.wait(INTERVAL)                 # first check one interval after start-up
        _wake.clear()
        try:
            check_all()
        except Exception as e:               # never let the watcher thread die
            print(f"[watcher] error: {e}")


def start():
    global _thread
    if not ENABLED:
        print(f"[{config.APP_NAME}] watcher is off (WATCH_ENABLED=false) - 'Check now' still works")
        return
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_loop, daemon=True, name="docsync-watcher")
        _thread.start()
        print(f"[{config.APP_NAME}] watcher: checking watched repos every {INTERVAL}s")