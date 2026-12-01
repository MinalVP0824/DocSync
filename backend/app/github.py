"""
DocSync - Step 20: talking to GitHub.
  - OAuth: trade the one-time login code for an access token
  - REST API: who is this user, which repositories can they see
  - git_auth(): lets git clone/pull PRIVATE repos with the user's token,
    without ever putting the token in a URL, a log line or .git/config
"""
import base64
import os
from contextlib import contextmanager

import httpx

API = "https://api.github.com"
OAUTH_TOKEN_URL = "https://github.com/login/oauth/access_token"
TIMEOUT = 20


class GitHubError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _headers(token: str) -> dict:
    return {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DocSync",
    }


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


def get(token: str, path: str, params: dict | None = None):
    """GET from the GitHub REST API with the user's token."""
    try:
        response = httpx.get(API + path, headers=_headers(token), params=params, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise GitHubError(f"Could not reach GitHub: {e}")
    if response.status_code == 401:
        raise GitHubError("Your GitHub sign-in has expired. Please sign in again.", 401)
    if response.status_code >= 400:
        raise GitHubError(f"GitHub API error {response.status_code}: {response.text[:200]}")
    return response.json()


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


@contextmanager
def git_auth(login: str | None, token: str | None):
    """Inside this block, git commands to github.com carry the user's token as an
    HTTP header (set through GIT_CONFIG_* environment variables, git 2.31+).
    Interactive password prompts are always switched off, so a private repo
    without sign-in fails quickly instead of opening a login window and hanging."""
    extra = {
        "GIT_TERMINAL_PROMPT": "0",      # no "Username for github.com:" prompt
        "GCM_INTERACTIVE": "never",      # no Git Credential Manager pop-up (Windows)
    }
    if token:
        basic = base64.b64encode(f"{login or 'docsync'}:{token}".encode()).decode()
        extra.update({
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
        })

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