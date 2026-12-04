"""
DocSync - Step 20: talking to GitHub.
  - OAuth: trade the one-time login code for an access token
  - REST API: who is this user, which repositories can they see
  - git_auth() / git_env(): let git reach PRIVATE repos with the user's token,
    without ever putting the token in a URL, a log line or .git/config
  - Step 23: create_pull_request() - one commit + branch + PR, all through the API
  - Step 24b: calls without a token (guests checking a public repo)
"""
import base64
import os
from contextlib import contextmanager

import httpx

API = "https://api.github.com"
OAUTH_TOKEN_URL = "https://github.com/login/oauth/access_token"
TIMEOUT = 20

_TOKEN_KEYS = ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0")


class GitHubError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _headers(token: str | None) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DocSync",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def exchange_code(client_id: str, client_secret: str, code: str, redirect_uri: str) -> str:
    """OAuth step 3: one-time code + client secret -> access token."""
    try:
        response = httpx.post(
            OAUTH_TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
            headers={"Accept": "application/json"},
            timeout=TIMEOUT,
        )
        data = response.json()
    except (httpx.HTTPError, ValueError) as e:
        raise GitHubError(f"Could not reach GitHub: {e}")
    if "access_token" not in data:
        raise GitHubError(data.get("error_description") or "GitHub did not return an access token", 400)
    return data["access_token"]


def api_request(token: str | None, method: str, path: str, payload: dict | None = None,
                params: dict | None = None):
    """Call the GitHub REST API (with the user's token, or anonymously if token is None).
    Raises GitHubError with GitHub's own message."""
    try:
        response = httpx.request(method, API + path, headers=_headers(token), json=payload,
                                 params=params, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise GitHubError(f"Could not reach GitHub: {e}")

    if response.status_code == 401:
        raise GitHubError("Your GitHub sign-in has expired. Please sign in again.", 401)
    if response.status_code >= 400:
        try:
            data = response.json()
        except ValueError:
            data = {}
        message = data.get("message") or response.text[:200] or f"error {response.status_code}"
        details = "; ".join(str(e.get("message") or e.get("code"))
                            for e in data.get("errors", []) if isinstance(e, dict))
        if details:
            message += f" ({details})"
        status = response.status_code if response.status_code in (403, 404, 409, 422) else 502
        raise GitHubError(f"GitHub: {message}", status)

    return response.json() if response.content else {}


def get(token: str | None, path: str, params: dict | None = None):
    return api_request(token, "GET", path, params=params)


def get_user(token: str) -> dict:
    """The signed-in user: login, name, avatar_url, ..."""
    return get(token, "/user")


def list_repos(token: str, max_pages: int = 3) -> list[dict]:
    """Repositories the user owns or collaborates on, most recently pushed first."""
    raw = []
    for page in range(1, max_pages + 1):
        batch = get(token, "/user/repos", {
            "per_page": 100,
            "page": page,
            "sort": "pushed",
            "affiliation": "owner,collaborator,organization_member",
        })
        raw.extend(batch)
        if len(batch) < 100:
            break

    return [
        {
            "full_name": r["full_name"],
            "name": r["name"],
            "owner": r["owner"]["login"],
            "url": r["html_url"],
            "private": r["private"],
            "fork": r["fork"],
            "archived": r.get("archived", False),
            "language": r.get("language"),
            "description": r.get("description"),
            "pushed_at": r.get("pushed_at") or r.get("updated_at"),
            "default_branch": r.get("default_branch"),
        }
        for r in raw
    ]


# ---------- repositories + pull requests ----------
def repo_info(token: str | None, owner: str, name: str) -> dict:
    """Default branch, private?, and what you may do (permissions.push).
    Without a token only public repos are visible - private ones answer 404."""
    return get(token, f"/repos/{owner}/{name}")


def _create_branch(token: str, base_path: str, branch: str, sha: str) -> str:
    """Create the branch; if the name is taken, try branch-2, branch-3, ..."""
    for attempt in range(1, 10):
        name = branch if attempt == 1 else f"{branch}-{attempt}"
        try:
            api_request(token, "POST", f"{base_path}/git/refs",
                        {"ref": f"refs/heads/{name}", "sha": sha})
            return name
        except GitHubError as e:
            if e.status == 422 and "already exists" in str(e).lower():
                continue
            raise
    raise GitHubError("Could not find a free branch name for the pull request", 409)


def create_pull_request(token: str, owner: str, name: str, files: dict[str, str],
                        branch: str, title: str, body: str) -> dict:
    """files = {path in repo: text}. Makes ONE commit on top of the default branch,
    puts it on a new branch and opens a pull request. Returns number, url, branch, base."""
    base_path = f"/repos/{owner}/{name}"

    info = repo_info(token, owner, name)
    if not info.get("permissions", {}).get("push"):
        raise GitHubError(f"You don't have write access to {owner}/{name}. DocSync can only open "
                          "pull requests on repositories you can push to.", 403)
    base = info["default_branch"]

    # 1. where the default branch is now
    base_sha = get(token, f"{base_path}/git/ref/heads/{base}")["object"]["sha"]
    base_tree = get(token, f"{base_path}/git/commits/{base_sha}")["tree"]["sha"]

    # 2. a new tree = the current files + our documents
    tree = api_request(token, "POST", f"{base_path}/git/trees", {
        "base_tree": base_tree,
        "tree": [{"path": path, "mode": "100644", "type": "blob", "content": text}
                 for path, text in files.items()],
    })
    if tree["sha"] == base_tree:
        raise GitHubError("These documents are already in the repository exactly like this - "
                          "nothing to change.", 409)

    # 3. one commit with that tree, on a new branch
    commit = api_request(token, "POST", f"{base_path}/git/commits",
                         {"message": title, "tree": tree["sha"], "parents": [base_sha]})
    branch_name = _create_branch(token, base_path, branch, commit["sha"])

    # 4. the pull request
    pr = api_request(token, "POST", f"{base_path}/pulls",
                     {"title": title, "head": branch_name, "base": base, "body": body})
    return {"number": pr["number"], "url": pr["html_url"], "branch": branch_name, "base": base}


# ---------- letting git use the token ----------
def git_settings(login: str | None, token: str | None) -> dict:
    """Environment variables that make git send the token to github.com as an HTTP header
    (GIT_CONFIG_* needs git 2.31+). Password prompts are always switched off, so a private
    repo without sign-in fails quickly instead of opening a login window and hanging."""
    settings = {
        "GIT_TERMINAL_PROMPT": "0",      # no "Username for github.com:" prompt
        "GCM_INTERACTIVE": "never",      # no Git Credential Manager pop-up (Windows)
    }
    if token:
        basic = base64.b64encode(f"{login or 'docsync'}:{token}".encode()).decode()
        settings.update({
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
        })
    return settings


def git_env(login: str | None, token: str | None) -> dict:
    """A full environment for ONE git subprocess (used by the watcher).
    Doesn't touch os.environ, so it's safe while a run is using git in another thread."""
    env = {k: v for k, v in os.environ.items() if k not in _TOKEN_KEYS}
    env.update(git_settings(login, token))
    return env


@contextmanager
def git_auth(login: str | None, token: str | None):
    """Inside this block, every git command of this process uses the user's token.
    Used around a whole run (GitPython starts git itself, so we can't pass env per call)."""
    extra = git_settings(login, token)
    previous = {key: os.environ.get(key) for key in extra}
    os.environ.update(extra)
    try:
        yield
    finally:
        for key, value in previous.items():       # put the environment back exactly as it was
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value