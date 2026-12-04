"""
DocSync - Steps 15-16: web API (FastAPI) + live run logs over WebSocket.
Step 19b: POST /api/runs/{run_id}/cancel stops a run.
Step 20:  GitHub login (routes in auth.py); runs use the signed-in user's token.
Step 21:  commit watcher - auto-update on/off, "Check now".
Step 22:  update history + document diffs (Changes tab).
Step 23:  open a pull request with the docs.
Step 24b: workspaces - every visitor only sees the repos THEY documented.

Start the server (from the backend folder, venv active):
    uvicorn app.main:app --reload --reload-dir app --port 8000
Interactive API docs:
    http://localhost:8000/docs
Live logs of a run:
    ws://localhost:8000/ws/runs/{run_id}
"""
import asyncio
import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app import auth, changes, config, db, github, jobs, llm, publisher, watcher

POLL_SECONDS = 0.5                 # how often the WebSocket checks for new log lines
FINISHED = {"done", "failed", "cancelled"}

# Which agent wrote a log line (by its prefix) - used for the agent column in the UI
AGENT_PREFIXES = [
    ("Scanner", "scanner"),
    ("Parser", "parser"),
    ("Summarizer", "summarizer"),
    ("Code index", "indexer"),
    ("Hierarchy", "hierarchy"),
    ("Project overview", "hierarchy"),
    ("Planner", "planner"),
    ("Update agent", "update"),
    ("Dispatch", "dispatch"),
    ("Architecture writer", "architecture"),
    ("API docs writer", "api_writer"),
    ("API writer", "api_writer"),
    ("README writer", "readme"),
    ("Verifier", "verifier"),
    ("API fixer", "fixer"),
    ("Fixer round", "fixer"),
    ("Run ", "system"),
    ("Saved new document", "system"),
]


def agent_of(message: str, previous: str | None) -> str:
    """Agent name for a log line. Lines like '[12/53] ...' belong to the previous agent."""
    for prefix, agent in AGENT_PREFIXES:
        if message.startswith(prefix):
            return agent
    return previous or "system"


# ---------- startup ----------
@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    stale = jobs.fail_stale_runs()
    if stale:
        print(f"[startup] marked {stale} unfinished run(s) from a previous session as failed")
    jobs.start_worker()
    watcher.start()
    login_state = "on" if auth.configured() else "OFF (add GITHUB_CLIENT_ID/SECRET to .env)"
    print(f"[startup] GitHub login: {login_state}")
    print(f"[startup] {config.APP_NAME} API ready - docs at http://localhost:8000/docs")
    yield


app = FastAPI(title=f"{config.APP_NAME} API", version="0.8.0", lifespan=lifespan)

# Allow the React dev server (Vite, Step 17) to call this API from the browser
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# GitHub login + "your repositories" (Step 20)
app.include_router(auth.router)


# ---------- who may see what (Step 24b) ----------
def visible_repo(conn, repo_id: int) -> db.Repo:
    """The repo, if it's in this visitor's workspace. Otherwise 404 - we don't even
    reveal that it exists."""
    repo = db.get_repo(repo_id)
    viewer = auth.viewer(conn)
    if repo is None or viewer is None or not db.is_linked(viewer.id, repo.id):
        raise HTTPException(status_code=404, detail="Repo not found")
    return repo


def visible_run(conn, run_id: int) -> db.Run:
    run = db.get_run(run_id)
    viewer = auth.viewer(conn)
    if run is None or viewer is None or not db.is_linked(viewer.id, run.repo_id):
        raise HTTPException(status_code=404, detail="Run not found")
    return run


def visible_doc(conn, version_id: int) -> db.DocVersion:
    with db.get_session() as s:
        doc = s.get(db.DocVersion, version_id)
    viewer = auth.viewer(conn)
    if doc is None or viewer is None or not db.is_linked(viewer.id, doc.repo_id):
        raise HTTPException(status_code=404, detail="Document version not found")
    return doc


def check_github_access(url: str, user: db.User | None, existing: db.Repo | None):
    """Before a repo enters someone's workspace, ask GitHub whether they can see it.
    Without this, anyone could add the URL of YOUR private repo and read its docs."""
    owner, name = url.rstrip("/").split("/")[-2:]
    try:
        github.repo_info(user.access_token if user else None, owner, name)
    except github.GitHubError as e:
        if e.status == 404:
            if user is None:
                detail = ("Repository not found on GitHub. If it's private, "
                          "sign in with GitHub first.")
            else:
                detail = "Repository not found, or your GitHub account can't access it."
            raise HTTPException(status_code=404, detail=detail)
        if existing is not None:
            # Someone already documented it - we must not hand out its docs unchecked
            raise HTTPException(status_code=503, detail=f"Couldn't check your access on GitHub "
                                f"right now ({e}). Please try again in a minute.")
        # A brand-new repo: the clone itself will prove access, so let it through


# ---------- converting database rows to JSON ----------
def iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def repo_to_dict(repo: db.Repo) -> dict:
    return {
        "id": repo.id,
        "url": repo.url,
        "name": repo.name,
        "display_name": repo.name.replace("__", "/"),
        "last_commit": repo.last_commit,
        "watch": repo.watch,
        "created_at": iso(repo.created_at),
        "updated_at": iso(repo.updated_at),
    }


def run_to_dict(run: db.Run, full: bool = False) -> dict:
    duration = None
    if run.started_at and run.finished_at:
        duration = round((run.finished_at - run.started_at).total_seconds(), 1)
    data = {
        "id": run.id,
        "repo_id": run.repo_id,
        "status": run.status,
        "trigger": run.trigger,
        "commit": run.commit,
        "score": run.score,
        "llm_calls": run.llm_calls,
        "queue_position": jobs.queue_position(run.id) if run.status == "queued" else 0,
        "created_at": iso(run.created_at),
        "started_at": iso(run.started_at),
        "finished_at": iso(run.finished_at),
        "duration_seconds": duration,
    }
    if full:
        data["plan"] = json.loads(run.plan_json or "{}")
        data["verification"] = json.loads(run.verification_json or "{}")
        data["error"] = run.error
    return data


def doc_to_dict(doc: db.DocVersion, with_content: bool = True) -> dict:
    data = {
        "version_id": doc.id,
        "doc_type": doc.doc_type,
        "run_id": doc.run_id,
        "commit": doc.commit,
        "created_at": iso(doc.created_at),
        "size": len(doc.content),
    }
    if with_content:
        data["content"] = doc.content
    return data


def pr_to_dict(pr: db.PullRequest) -> dict:
    return {
        "id": pr.id,
        "number": pr.number,
        "url": pr.url,
        "branch": pr.branch,
        "base": pr.base,
        "files": [f for f in pr.files.split(", ") if f],
        "commit": pr.commit,
        "opened_by": pr.opened_by,
        "created_at": iso(pr.created_at),
    }


# ---------- REST endpoints ----------
@app.get("/api/health")
def health():
    provider = config.LLM_PROVIDER
    return {
        "status": "ok",
        "app": config.APP_NAME,
        "provider": provider,
        "fast_model": llm.get_model(provider, "fast"),
        "smart_model": llm.get_model(provider, "smart"),
        "queue_length": jobs.queue_length(),
        "github_login": auth.configured(),
        "watcher": {"enabled": watcher.ENABLED, "interval_seconds": watcher.INTERVAL},
    }


class RunRequest(BaseModel):
    url: str
    limit: int | None = None     # only summarise the N most important files (faster tests)


@app.post("/api/runs", status_code=202)
def start_run(body: RunRequest, request: Request, response: Response):
    """Queue DocSync for a GitHub repo and put the repo in your workspace.
    Signed in: your token is used (private repos work). Not signed in: you get a
    guest cookie, so the repo shows up in YOUR list in this browser."""
    user = auth.current_user(request)
    visitor = user or auth.current_guest(request)
    try:
        url = jobs.normalize_url(body.url)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    existing = db.get_repo_by_url(url)
    already_mine = visitor is not None and existing is not None and db.is_linked(visitor.id, existing.id)
    if not already_mine:
        check_github_access(url, user, existing)

    if visitor is None:                              # first run in this browser
        visitor = auth.create_guest()
        auth.set_guest_cookie(response, visitor)

    run = jobs.submit(url, limit=body.limit, github_user=user)
    db.link_repo(visitor.id, run.repo_id)
    return run_to_dict(run)


@app.get("/api/runs/{run_id}")
def get_run(run_id: int, request: Request):
    return run_to_dict(visible_run(request, run_id), full=True)


@app.post("/api/runs/{run_id}/cancel")
def stop_run(run_id: int, request: Request):
    """Stop a run. A waiting run is cancelled at once; a running one stops after its
    current step. 'cancel' in the reply is 'cancelled', 'stopping' or the old status."""
    visible_run(request, run_id)
    try:
        result = jobs.cancel_run(run_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Run not found")
    return {**run_to_dict(db.get_run(run_id)), "cancel": result}


@app.get("/api/runs/{run_id}/logs")
def get_run_logs(run_id: int, request: Request, after: int = 0):
    """Log lines of a run. Pass ?after=<last id you have> to get only new lines."""
    visible_run(request, run_id)
    agent = None
    lines = []
    for line in db.get_logs(run_id, after_id=after):
        agent = agent_of(line.message, agent)
        lines.append({"id": line.id, "time": iso(line.created_at),
                      "agent": agent, "message": line.message})
    return lines


@app.get("/api/repos")
def list_repos(request: Request):
    """YOUR documented repositories (signed-in account, or this browser's guest)."""
    visitor = auth.viewer(request)
    if visitor is None:
        return []
    result = []
    for repo in db.list_repos_for(visitor.id):
        runs = db.list_runs(repo.id, limit=1)
        result.append({**repo_to_dict(repo),
                       "latest_run": run_to_dict(runs[0]) if runs else None})
    return result


@app.get("/api/repos/{repo_id}")
def get_repo(repo_id: int, request: Request):
    repo = visible_repo(request, repo_id)
    docs = db.latest_docs(repo_id)
    return {
        **repo_to_dict(repo),
        "runs": [run_to_dict(r) for r in db.list_runs(repo_id)],
        "docs": {doc_type: doc_to_dict(d, with_content=False) for doc_type, d in docs.items()},
        "watch_status": watcher.status_of(repo_id),
        "pull_requests": [pr_to_dict(p) for p in db.list_pull_requests(repo_id)],
    }


class WatchRequest(BaseModel):
    watch: bool


@app.post("/api/repos/{repo_id}/watch")
def set_watch(repo_id: int, body: WatchRequest, request: Request):
    """Turn auto-update on/off. Turning it on while signed in lets the watcher
    use your GitHub token (needed for private repos)."""
    visible_repo(request, repo_id)
    repo = watcher.set_watch(repo_id, body.watch, auth.current_user(request))
    return {**repo_to_dict(repo), "watch_status": watcher.status_of(repo_id)}


@app.post("/api/repos/{repo_id}/check")
def check_now(repo_id: int, request: Request):
    """'Check now': look for a new commit right away; starts a run if there is one."""
    visible_repo(request, repo_id)
    return watcher.check_repo(repo_id, reason="manual")


@app.get("/api/repos/{repo_id}/changes")
def get_changes(repo_id: int, request: Request, limit: int = 20):
    """Update history: per finished run, what the update agent decided and which
    documents changed (+added / -removed lines)."""
    visible_repo(request, repo_id)
    return changes.repo_changes(repo_id, limit=limit)


@app.get("/api/repos/{repo_id}/pr-target")
def get_pr_target(repo_id: int, request: Request):
    """For the Create PR dialog: signed in? default branch? can you push?"""
    repo = visible_repo(request, repo_id)
    return publisher.pr_target(repo, auth.current_user(request))


class PullRequestRequest(BaseModel):
    docs: list[str]
    layout: str = "docs"         # "docs" = all in docs/, "root" = README.md at the root


@app.post("/api/repos/{repo_id}/pull-request", status_code=201)
def create_pull_request(repo_id: int, body: PullRequestRequest, request: Request):
    """Open a pull request on GitHub that adds the chosen documents to the repo."""
    visible_repo(request, repo_id)
    user = auth.current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in with GitHub to open a pull request")
    try:
        pr = publisher.open_pull_request(repo_id, user, body.docs, body.layout)
    except LookupError:
        raise HTTPException(status_code=404, detail="Repo not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except github.GitHubError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    return pr_to_dict(pr)


@app.get("/api/repos/{repo_id}/docs")
def get_repo_docs(repo_id: int, request: Request):
    """Latest content of every document of this repo."""
    visible_repo(request, repo_id)
    return {doc_type: doc_to_dict(d) for doc_type, d in db.latest_docs(repo_id).items()}


@app.get("/api/repos/{repo_id}/docs/{doc_type}/history")
def get_doc_history(repo_id: int, doc_type: str, request: Request):
    """All versions of one document (newest first), without content."""
    visible_repo(request, repo_id)
    if doc_type not in db.DOC_FILES:
        raise HTTPException(status_code=404, detail=f"Unknown document type: {doc_type}")
    return [doc_to_dict(d, with_content=False) for d in db.doc_history(repo_id, doc_type)]


@app.get("/api/docs/{version_id}")
def get_doc_version(version_id: int, request: Request):
    return doc_to_dict(visible_doc(request, version_id))


@app.get("/api/docs/{version_id}/diff")
def get_doc_diff(version_id: int, request: Request):
    """This version of a document compared with its previous version."""
    visible_doc(request, version_id)
    return changes.diff_for_version(version_id)


# ---------- live logs (WebSocket) ----------
@app.websocket("/ws/runs/{run_id}")
async def run_stream(websocket: WebSocket, run_id: int):
    """Streams a run to the browser:
       hello -> (log | status)* -> end.  Reconnecting replays the full log first."""
    await websocket.accept()

    run = await asyncio.to_thread(db.get_run, run_id)
    visitor = await asyncio.to_thread(auth.viewer, websocket)
    allowed = (run is not None and visitor is not None
               and await asyncio.to_thread(db.is_linked, visitor.id, run.repo_id))
    if not allowed:
        await websocket.send_json({"type": "error", "message": "Run not found"})
        await websocket.close()
        return

    await websocket.send_json({"type": "hello", "run": run_to_dict(run)})
    last_id = 0
    agent = None
    last_state = None

    async def send_new_lines():
        nonlocal last_id, agent
        lines = await asyncio.to_thread(db.get_logs, run_id, last_id)
        for line in lines:
            agent = agent_of(line.message, agent)
            await websocket.send_json({
                "type": "log",
                "id": line.id,
                "time": iso(line.created_at),
                "agent": agent,
                "message": line.message,
            })
            last_id = line.id

    try:
        while True:
            await send_new_lines()

            run = await asyncio.to_thread(db.get_run, run_id)
            state = (run.status, jobs.queue_position(run_id))
            if state != last_state:                       # status or queue position changed
                await websocket.send_json({"type": "status", "run": run_to_dict(run)})
                last_state = state

            if run.status in FINISHED:
                await send_new_lines()                    # lines written after the status change
                await websocket.send_json({"type": "end", "run": run_to_dict(run, full=True)})
                await websocket.close()
                return

            await asyncio.sleep(POLL_SECONDS)

    except WebSocketDisconnect:
        return                                            # browser closed the page - that's fine