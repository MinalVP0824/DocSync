"""
DocSync - Step 15: background job queue (+ Step 19b: stopping runs,
Step 20: runs started by a signed-in user can clone their private repos).

POST /api/runs puts a run in the queue and returns immediately.
A single worker thread executes runs one at a time:
  - keeps the Groq free-tier rate limits happy
  - keeps the agents' progress messages from mixing between runs
POST /api/runs/{id}/cancel stops a run (cancel_run below).
"""
import queue
import re
import threading

from sqlmodel import select, col

from app import cancellation, db, scanner, service

# queue item: (run_id, url, limit, github_login, github_token)
_queue: "queue.Queue[tuple[int, str, int | None, str | None, str | None]]" = queue.Queue()
_waiting: list[int] = []          # run ids waiting, in order
_lock = threading.Lock()
_worker: threading.Thread | None = None

GITHUB_URL_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?$"
)


def normalize_url(url: str) -> str:
    """'github.com/Owner/Repo.git/' -> 'https://github.com/Owner/Repo'"""
    match = GITHUB_URL_RE.match(url.strip())
    if not match:
        raise ValueError("Please enter a GitHub repository URL like https://github.com/owner/repo")
    return f"https://github.com/{match.group(1)}/{match.group(2)}"


def submit(url: str, limit: int | None = None, trigger: str = "manual",
           github_user: db.User | None = None) -> db.Run:
    """Create a queued run for this repo and hand it to the worker. Returns the run.
    github_user: the signed-in user - their token is used to clone private repos."""
    url = normalize_url(url)
    db.init_db()
    user = db.get_or_create_user()
    repo = db.get_or_create_repo(url, scanner.repo_name_from_url(url), owner_id=user.id)
    run = db.create_run(repo.id, trigger=trigger)
    who = f" (as {github_user.login})" if github_user else ""
    db.add_log(run.id, f"Run {run.id} queued for {url}{who}")

    login = github_user.login if github_user else None
    token = github_user.access_token if github_user else None
    with _lock:
        _waiting.append(run.id)
    _queue.put((run.id, url, limit, login, token))
    return run


def cancel_run(run_id: int) -> str:
    """Stop a run. Returns:
       'cancelled' - it was waiting in the queue, it is cancelled now
       'stopping'  - it is running, it stops after the current step
       otherwise   - the status it already had (done / failed / cancelled)"""
    run = db.get_run(run_id)
    if run is None:
        raise LookupError("Run not found")
    if run.status not in ("queued", "running"):
        return run.status

    cancellation.request(run_id)          # flag first - the worker and the pipeline check it

    with _lock:
        was_waiting = run_id in _waiting
        if was_waiting:
            _waiting.remove(run_id)

    if was_waiting:
        db.update_run(run_id, status="cancelled", finished_at=db.now())
        db.add_log(run_id, f"Run {run_id} cancelled before it started")
        return "cancelled"

    db.add_log(run_id, f"Run {run_id} stop requested - stopping after the current step...")
    return "stopping"


def queue_position(run_id: int) -> int:
    """1 = next in line, 0 = not waiting (running or finished)."""
    with _lock:
        return _waiting.index(run_id) + 1 if run_id in _waiting else 0


def queue_length() -> int:
    with _lock:
        return len(_waiting)


def _work():
    while True:
        run_id, url, limit, login, token = _queue.get()
        try:
            with _lock:
                if run_id in _waiting:
                    _waiting.remove(run_id)
            if cancellation.is_requested(run_id):    # stopped while it was waiting - skip it
                continue
            service.generate_docs(url, limit=limit, run_id=run_id, echo=True,
                                  github_login=login, github_token=token)
        except cancellation.RunCancelled:            # service handles this; safety net
            db.update_run(run_id, status="cancelled", finished_at=db.now())
        except Exception as e:                       # service already records failures;
            db.update_run(run_id, status="failed",   # this is a last safety net
                          error=str(e)[:2000], finished_at=db.now())
        finally:
            cancellation.clear(run_id)
            _queue.task_done()


def start_worker():
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_work, daemon=True, name="docsync-worker")
        _worker.start()


def fail_stale_runs() -> int:
    """Runs left 'queued'/'running' by a previous server process can never finish."""
    with db.get_session() as s:
        stale = s.exec(select(db.Run).where(col(db.Run.status).in_(["queued", "running"]))).all()
        for run in stale:
            run.status = "failed"
            run.error = "The server restarted before this run finished."
            run.finished_at = db.now()
            s.add(run)
        s.commit()
        return len(stale)