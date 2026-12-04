"""
DocSync - Steps 15-16: web API (FastAPI) + live run logs over WebSocket.
Step 19b: POST /api/runs/{run_id}/cancel stops a run.
Step 20:  GitHub login (routes in auth.py); runs use the signed-in user's token.
Step 21:  commit watcher - auto-update on/off, "Check now".
Step 22:  update history + document diffs (Changes tab).
Step 23:  open a pull request with the docs.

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

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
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


app = FastAPI(title=f"{config.APP_NAME} API", version="0.7.0", lifespan=lifespan)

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
def start_run(body: RunRequest, request: Request):
    """Queue DocSync for a GitHub repo. Returns immediately with the run id.
    If you're signed in with GitHub, your token is used (private repos work)."""
    user = auth.current_user(request)
    try:
        run = jobs.submit(body.url, limit=body.limit, github_user=user)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return run_to_dict(run)


@app.get("/api/runs/{run_id}")
def get_run(run_id: int):
    run = db.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run_to_dict(run, full=True)


@app.post("/api/runs/{run_id}/cancel")
def stop_run(run_id: int):
    """Stop a run. A waiting run is cancelled at once; a running one stops after its
    current step. 'cancel' in the reply is 'cancelled', 'stopping' or the old status."""
    try:
        result = jobs.cancel_run(run_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Run not found")
    return {**run_to_dict(db.get_run(run_id)), "cancel": result}


@app.get("/api/runs/{run_id}/logs")
def get_run_logs(run_id: int, after: int = 0):
    """Log lines of a run. Pass ?after=<last id you have> to get only new lines."""
    if db.get_run(run_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")
    agent = None
    lines = []
    for line in db.get_logs(run_id, after_id=after):
        agent = agent_of(line.message, agent)
        lines.append({"id": line.id, "time": iso(line.created_at),
                      "agent": agent, "message": line.message})
    return lines


@app.get("/api/repos")
def list_repos():
    result = []
    for repo in db.list_repos():
        runs = db.list_runs(repo.id, limit=1)
        result.append({**repo_to_dict(repo),
                       "latest_run": run_to_dict(runs[0]) if runs else None})
    return result


@app.get("/api/repos/{repo_id}")
def get_repo(repo_id: int):
    repo = db.get_repo(repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Repo not found")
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
    repo = watcher.set_watch(repo_id, body.watch, auth.current_user(request))
    if repo is None:
        raise HTTPException(status_code=404, detail="Repo not found")
    return {**repo_to_dict(repo), "watch_status": watcher.status_of(repo_id)}


@app.post("/api/repos/{repo_id}/check")
def check_now(repo_id: int):
    """'Check now': look for a new commit right away; starts a run if there is one."""
    try:
        return watcher.check_repo(repo_id, reason="manual")
    except LookupError:
        raise HTTPException(status_code=404, detail="Repo not found")


@app.get("/api/repos/{repo_id}/changes")
def get_changes(repo_id: int, limit: int = 20):
    """Update history: per finished run, what the update agent decided and which
    documents changed (+added / -removed lines)."""
    if db.get_repo(repo_id) is None:
        raise HTTPException(status_code=404, detail="Repo not found")
    return changes.repo_changes(repo_id, limit=limit)


@app.get("/api/repos/{repo_id}/pr-target")
def get_pr_target(repo_id: int, request: Request):
    """For the Create PR dialog: signed in? default branch? can you push?"""
    repo = db.get_repo(repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Repo not found")
    return publisher.pr_target(repo, auth.current_user(request))


class PullRequestRequest(BaseModel):
    docs: list[str]
    layout: str = "docs"         # "docs" = all in docs/, "root" = README.md at the root


@app.post("/api/repos/{repo_id}/pull-request", status_code=201)
def create_pull_request(repo_id: int, body: PullRequestRequest, request: Request):
    """Open a pull request on GitHub that adds the chosen documents to the repo."""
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
def get_repo_docs(repo_id: int):
    """Latest content of every document of this repo."""
    if db.get_repo(repo_id) is None:
        raise HTTPException(status_code=404, detail="Repo not found")
    return {doc_type: doc_to_dict(d) for doc_type, d in db.latest_docs(repo_id).items()}


@app.get("/api/repos/{repo_id}/docs/{doc_type}/history")
def get_doc_history(repo_id: int, doc_type: str):
    """All versions of one document (newest first), without content."""
    if doc_type not in db.DOC_FILES:
        raise HTTPException(status_code=404, detail=f"Unknown document type: {doc_type}")
    return [doc_to_dict(d, with_content=False) for d in db.doc_history(repo_id, doc_type)]


@app.get("/api/docs/{version_id}")
def get_doc_version(version_id: int):
    with db.get_session() as s:
        doc = s.get(db.DocVersion, version_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document version not found")
    return doc_to_dict(doc)


@app.get("/api/docs/{version_id}/diff")
def get_doc_diff(version_id: int):
    """This version of a document compared with its previous version."""
    result = changes.diff_for_version(version_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Document version not found")
    return result


# ---------- live logs (WebSocket) ----------
@app.websocket("/ws/runs/{run_id}")
async def run_stream(websocket: WebSocket, run_id: int):
    """Streams a run to the browser:
       hello -> (log | status)* -> end.  Reconnecting replays the full log first."""
    await websocket.accept()

    run = await asyncio.to_thread(db.get_run, run_id)
    if run is None:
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