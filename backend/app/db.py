"""
DocSync - Step 14: database (SQLite via SQLModel).

Tables:
  User         - a GitHub account (Step 20), a browser guest (Step 24b) or the 'local' user
  Repo         - a GitHub repository DocSync documents
  RepoAccess   - which user has which repo in their workspace (Step 24b: privacy)
  Run          - one execution of the agent pipeline for a repo
  RunLog       - every progress message of a run (shown live in the web UI)
  DocVersion   - the content of each generated document; a new row only when it changes
                 (Step 22: dates and commit hashes are ignored when comparing)
  PullRequest  - pull requests DocSync opened on GitHub (Step 23)
"""
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlmodel import SQLModel, Field, Session, create_engine, select

from app import config

DB_PATH = config.DATA_DIR / "docsync.db"
engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False},   # allow use from web-server threads
)

DOC_FILES = {                                     # which documents are stored
    "readme": "README.md",
    "architecture": "ARCHITECTURE.md",
    "api_reference": "API.md",
    "verification": "VERIFICATION.md",
}

# Parts of a document that change on every run without the document really changing
_MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
VOLATILE_PATTERNS = [
    re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\b"),
    re.compile(rf"\b{_MONTHS}\s+\d{{1,2}},?\s+\d{{4}}\b"),          # December 4, 2026
    re.compile(rf"\b\d{{1,2}}\s+{_MONTHS}\s+\d{{4}}\b"),             # 4 December 2026
    re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AaPp][Mm]|UTC)?\b"),  # 19:44 / 7:44 PM
    re.compile(r"\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b"),  # commit hashes
]


def comparable(content: str) -> str:
    """The document with dates, times and commit hashes blanked out (for comparing)."""
    for pattern in VOLATILE_PATTERNS:
        content = pattern.sub("~", content)
    return content.strip()


def now() -> datetime:
    return datetime.now(timezone.utc)


# ---------- tables ----------
class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    login: str = Field(index=True, unique=True)   # GitHub login, "guest-xxxx" or "local"
    name: str = ""
    avatar_url: str = ""
    access_token: str = ""            # GitHub token (Step 20) - never sent to the browser
    created_at: datetime = Field(default_factory=now)


class Repo(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    url: str = Field(index=True, unique=True)
    name: str = Field(index=True)     # owner__repo
    owner_id: Optional[int] = Field(default=None, foreign_key="user.id")   # whose token the watcher uses
    last_commit: str = ""
    watch: bool = False               # auto-update docs on new commits (Step 21)
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class RepoAccess(SQLModel, table=True):
    """This repo is in this user's workspace - they may see and manage it."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    repo_id: int = Field(foreign_key="repo.id", index=True)
    created_at: datetime = Field(default_factory=now)


class Run(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    repo_id: int = Field(foreign_key="repo.id", index=True)
    status: str = "queued"            # queued | running | done | failed | cancelled
    trigger: str = "manual"           # manual | watch
    commit: str = ""
    score: Optional[int] = None       # verifier score (%)
    llm_calls: int = 0
    plan_json: str = "{}"             # planner output + update agent decision (Step 22)
    verification_json: str = "{}"
    error: str = ""
    created_at: datetime = Field(default_factory=now)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class RunLog(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="run.id", index=True)
    created_at: datetime = Field(default_factory=now)
    message: str


class DocVersion(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    repo_id: int = Field(foreign_key="repo.id", index=True)
    run_id: int = Field(foreign_key="run.id", index=True)
    doc_type: str = Field(index=True)  # readme | architecture | api_reference | verification
    commit: str = ""
    content: str
    created_at: datetime = Field(default_factory=now)


class PullRequest(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    repo_id: int = Field(foreign_key="repo.id", index=True)
    number: int
    url: str
    branch: str
    base: str = ""
    files: str = ""                   # comma-separated paths in the repo
    commit: str = ""                  # the documented commit
    opened_by: str = ""               # GitHub login
    created_at: datetime = Field(default_factory=now)


# ---------- setup ----------
def _backfill_access():
    """One-time upgrade (Step 24b): repos documented before workspaces existed are
    given to the GitHub account(s) signed in on this machine, so nothing disappears."""
    with get_session() as s:
        if s.exec(select(RepoAccess)).first() is not None:
            return
        repos = s.exec(select(Repo)).all()
        users = s.exec(select(User).where(User.access_token != "")).all()
        if not repos or not users:
            return
        for repo in repos:
            for user in users:
                s.add(RepoAccess(user_id=user.id, repo_id=repo.id))
        s.commit()
        print(f"[db] linked {len(repos)} existing repo(s) to {', '.join(u.login for u in users)}")


def init_db():
    """Create the tables if they don't exist yet (new tables are added to an existing DB)."""
    SQLModel.metadata.create_all(engine)
    _backfill_access()


def get_session() -> Session:
    # expire_on_commit=False: objects stay readable after the session closes
    return Session(engine, expire_on_commit=False)


# ---------- users ----------
def get_or_create_user(login: str = "local", name: str = "Local user") -> User:
    with get_session() as s:
        user = s.exec(select(User).where(User.login == login)).first()
        if user is None:
            user = User(login=login, name=name)
            s.add(user)
            s.commit()
            s.refresh(user)
        return user


def create_guest_user() -> User:
    """A visitor who isn't signed in - identified by a signed browser cookie."""
    with get_session() as s:
        user = User(login=f"guest-{secrets.token_hex(6)}", name="Guest")
        s.add(user)
        s.commit()
        s.refresh(user)
        return user


# ---------- repos ----------
def get_or_create_repo(url: str, name: str, owner_id: int | None = None) -> Repo:
    with get_session() as s:
        repo = s.exec(select(Repo).where(Repo.url == url)).first()
        if repo is None:
            repo = Repo(url=url, name=name, owner_id=owner_id)
            s.add(repo)
            s.commit()
            s.refresh(repo)
        return repo


def update_repo(repo_id: int, **fields) -> Repo:
    with get_session() as s:
        repo = s.get(Repo, repo_id)
        for key, value in fields.items():
            setattr(repo, key, value)
        s.add(repo)
        s.commit()
        s.refresh(repo)
        return repo


def get_repo(repo_id: int) -> Repo | None:
    with get_session() as s:
        return s.get(Repo, repo_id)


def get_repo_by_url(url: str) -> Repo | None:
    with get_session() as s:
        return s.exec(select(Repo).where(Repo.url == url)).first()


def list_repos() -> list[Repo]:
    """ALL repos (internal use only - the API lists per user with list_repos_for)."""
    with get_session() as s:
        return list(s.exec(select(Repo).order_by(Repo.updated_at.desc())))


# ---------- workspaces (Step 24b) ----------
def link_repo(user_id: int, repo_id: int):
    """Put a repo in a user's workspace (does nothing if it's already there)."""
    with get_session() as s:
        exists = s.exec(select(RepoAccess).where(RepoAccess.user_id == user_id,
                                                 RepoAccess.repo_id == repo_id)).first()
        if exists is None:
            s.add(RepoAccess(user_id=user_id, repo_id=repo_id))
            s.commit()


def is_linked(user_id: int, repo_id: int) -> bool:
    with get_session() as s:
        return s.exec(select(RepoAccess).where(RepoAccess.user_id == user_id,
                                               RepoAccess.repo_id == repo_id)).first() is not None


def list_repos_for(user_id: int) -> list[Repo]:
    """The repos in one user's workspace, most recently updated first."""
    with get_session() as s:
        query = (select(Repo)
                 .join(RepoAccess, RepoAccess.repo_id == Repo.id)
                 .where(RepoAccess.user_id == user_id)
                 .order_by(Repo.updated_at.desc()))
        return list(s.exec(query))


def move_repo_links(from_user_id: int, to_user_id: int) -> int:
    """A guest signed in: move their repos into their GitHub account. Returns how many."""
    moved = 0
    with get_session() as s:
        links = s.exec(select(RepoAccess).where(RepoAccess.user_id == from_user_id)).all()
        for link in links:
            already = s.exec(select(RepoAccess).where(RepoAccess.user_id == to_user_id,
                                                      RepoAccess.repo_id == link.repo_id)).first()
            if already is None:
                s.add(RepoAccess(user_id=to_user_id, repo_id=link.repo_id))
                moved += 1
            s.delete(link)
        s.commit()
    return moved


# ---------- runs + logs ----------
def create_run(repo_id: int, trigger: str = "manual") -> Run:
    with get_session() as s:
        run = Run(repo_id=repo_id, trigger=trigger)
        s.add(run)
        s.commit()
        s.refresh(run)
        return run


def update_run(run_id: int, **fields) -> Run:
    with get_session() as s:
        run = s.get(Run, run_id)
        for key, value in fields.items():
            setattr(run, key, value)
        s.add(run)
        s.commit()
        s.refresh(run)
        return run


def get_run(run_id: int) -> Run | None:
    with get_session() as s:
        return s.get(Run, run_id)


def list_runs(repo_id: int, limit: int = 20) -> list[Run]:
    with get_session() as s:
        query = select(Run).where(Run.repo_id == repo_id).order_by(Run.id.desc()).limit(limit)
        return list(s.exec(query))


def add_log(run_id: int, message: str):
    with get_session() as s:
        s.add(RunLog(run_id=run_id, message=message))
        s.commit()


def get_logs(run_id: int, after_id: int = 0) -> list[RunLog]:
    """Log lines of a run, optionally only those newer than after_id (for live updates)."""
    with get_session() as s:
        query = (select(RunLog)
                 .where(RunLog.run_id == run_id, RunLog.id > after_id)
                 .order_by(RunLog.id))
        return list(s.exec(query))


# ---------- documents ----------
def latest_doc(s: Session, repo_id: int, doc_type: str) -> DocVersion | None:
    query = (select(DocVersion)
             .where(DocVersion.repo_id == repo_id, DocVersion.doc_type == doc_type)
             .order_by(DocVersion.id.desc()))
    return s.exec(query).first()


def save_doc_versions(repo_id: int, run_id: int, commit: str, docs: dict) -> list[str]:
    """Store each produced document. A new version is saved only if its content really
    changed (dates, times and commit hashes are ignored). Returns the doc types saved."""
    changed = []
    with get_session() as s:
        for doc_type, info in docs.items():
            path = info.get("path")
            if doc_type not in DOC_FILES or not path or not Path(path).exists():
                continue
            content = Path(path).read_text(encoding="utf-8")
            previous = latest_doc(s, repo_id, doc_type)
            if previous and comparable(previous.content) == comparable(content):
                continue
            s.add(DocVersion(repo_id=repo_id, run_id=run_id, doc_type=doc_type,
                             commit=commit, content=content))
            changed.append(doc_type)
        s.commit()
    return changed


def latest_docs(repo_id: int) -> dict[str, DocVersion]:
    """The newest version of every document of a repo."""
    with get_session() as s:
        result = {}
        for doc_type in DOC_FILES:
            doc = latest_doc(s, repo_id, doc_type)
            if doc:
                result[doc_type] = doc
        return result


def doc_history(repo_id: int, doc_type: str) -> list[DocVersion]:
    """All versions of one document, newest first."""
    with get_session() as s:
        query = (select(DocVersion)
                 .where(DocVersion.repo_id == repo_id, DocVersion.doc_type == doc_type)
                 .order_by(DocVersion.id.desc()))
        return list(s.exec(query))


# ---------- pull requests (Step 23) ----------
def add_pull_request(**fields) -> PullRequest:
    with get_session() as s:
        pr = PullRequest(**fields)
        s.add(pr)
        s.commit()
        s.refresh(pr)
        return pr


def list_pull_requests(repo_id: int, limit: int = 5) -> list[PullRequest]:
    with get_session() as s:
        query = (select(PullRequest).where(PullRequest.repo_id == repo_id)
                 .order_by(PullRequest.id.desc()).limit(limit))
        return list(s.exec(query))