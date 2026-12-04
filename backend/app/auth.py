"""
DocSync - Step 20: GitHub login (OAuth) + session cookie.
Step 24b: guests (not signed in) get their own signed cookie, so each visitor
only sees their own repos; signing in moves a guest's repos into the account.

  GET  /api/auth/github/login     -> sends the browser to GitHub's "Authorize DocSync" page
                                     (?next=/repos/3 = where to come back to afterwards)
  GET  /api/auth/github/callback  -> GitHub sends the browser back here with a one-time code
  GET  /api/auth/me               -> who is signed in (the frontend asks on page load)
  POST /api/auth/logout           -> sign out (DocSync forgets the token)
  GET  /api/github/repos          -> the signed-in user's repositories (repo picker)

The access token never leaves the backend. The browser only gets signed cookies
"<user id>.<signature>" - editing one breaks the signature, so it can't be faked.
"""
import hashlib
import hmac
import os
import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlmodel import select

from app import config, db, github   # importing config loads backend/.env

CLIENT_ID = os.getenv("GITHUB_CLIENT_ID", "").strip()
CLIENT_SECRET = os.getenv("GITHUB_CLIENT_SECRET", "").strip()
SCOPES = os.getenv("GITHUB_SCOPES", "repo read:user").strip()
REDIRECT_URI = os.getenv("GITHUB_REDIRECT_URI",
                         "http://localhost:5173/api/auth/github/callback").strip()
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173").strip().rstrip("/")

SESSION_SECRET = os.getenv("SESSION_SECRET", "").strip()
if not SESSION_SECRET:
    SESSION_SECRET = secrets.token_hex(32)
    print(f"[{config.APP_NAME}] SESSION_SECRET missing in .env - using a temporary one "
          "(everyone is signed out when the server restarts)")

SESSION_COOKIE = "docsync_session"
GUEST_COOKIE = "docsync_guest"
STATE_COOKIE = "docsync_oauth_state"
NEXT_COOKIE = "docsync_oauth_next"
SESSION_DAYS = 30
DEFAULT_NEXT = "/dashboard"

router = APIRouter()


# ---------- signing ----------
def configured() -> bool:
    return bool(CLIENT_ID and CLIENT_SECRET)


def _sign(value: str) -> str:
    return hmac.new(SESSION_SECRET.encode(), value.encode(), hashlib.sha256).hexdigest()


def _make_cookie(user_id: int, kind: str) -> str:
    value = str(user_id)
    return f"{value}.{_sign(kind + ':' + value)}"


def _read_cookie(cookie: str | None, kind: str) -> int | None:
    """Cookie -> user id, or None if missing / tampered with / the wrong kind."""
    if not cookie or "." not in cookie:
        return None
    value, signature = cookie.rsplit(".", 1)
    if not value.isdigit():
        return None
    if not hmac.compare_digest(signature.encode(), _sign(kind + ":" + value).encode()):
        return None
    return int(value)


def safe_next(path: str | None) -> str:
    """Only allow going back to a page of OUR app ("/repos/3"), never another website."""
    if not path or not path.startswith("/") or path.startswith("//") or "\\" in path:
        return DEFAULT_NEXT
    return path


# ---------- who is this? (works for normal requests AND WebSockets) ----------
def current_user(conn) -> db.User | None:
    """The signed-in GitHub user (with a token), or None."""
    user_id = _read_cookie(conn.cookies.get(SESSION_COOKIE), "session")
    if user_id is None:
        return None
    with db.get_session() as s:
        user = s.get(db.User, user_id)
    if user is None or not user.access_token:
        return None
    return user


def current_guest(conn) -> db.User | None:
    """The guest identity stored in this browser, or None."""
    user_id = _read_cookie(conn.cookies.get(GUEST_COOKIE), "guest")
    if user_id is None:
        return None
    with db.get_session() as s:
        user = s.get(db.User, user_id)
    if user is None or not user.login.startswith("guest-"):
        return None
    return user


def viewer(conn) -> db.User | None:
    """Whoever is looking: the signed-in user, else this browser's guest, else None."""
    return current_user(conn) or current_guest(conn)


def create_guest() -> db.User:
    return db.create_guest_user()


def set_guest_cookie(response, user: db.User):
    response.set_cookie(GUEST_COOKIE, _make_cookie(user.id, "guest"),
                        max_age=SESSION_DAYS * 24 * 3600, httponly=True, samesite="lax")


# ---------- helpers ----------
def user_to_dict(user: db.User) -> dict:
    return {"login": user.login, "name": user.name or user.login, "avatar_url": user.avatar_url}


def save_github_user(info: dict, token: str) -> db.User:
    """Create or update the user row for this GitHub account."""
    with db.get_session() as s:
        user = s.exec(select(db.User).where(db.User.login == info["login"])).first()
        if user is None:
            user = db.User(login=info["login"])
        user.name = info.get("name") or info["login"]
        user.avatar_url = info.get("avatar_url") or ""
        user.access_token = token
        s.add(user)
        s.commit()
        s.refresh(user)
        return user


def _redirect(path: str) -> RedirectResponse:
    return RedirectResponse(FRONTEND_URL + path, status_code=302)


def _signin_error(error: str) -> RedirectResponse:
    """Back to the sign-in page, which shows the error."""
    response = _redirect("/signin?" + urlencode({"login_error": error}))
    response.delete_cookie(STATE_COOKIE)
    response.delete_cookie(NEXT_COOKIE)
    return response


# ---------- endpoints ----------
@router.get("/api/auth/github/login")
def github_login(next_path: str = Query(DEFAULT_NEXT, alias="next")):
    """Step 1 of OAuth: send the browser to GitHub."""
    if not configured():
        raise HTTPException(status_code=503, detail="GitHub login is not set up - add "
                            "GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET to backend/.env")
    state = secrets.token_urlsafe(24)               # anti-forgery value, checked in the callback
    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "state": state,
        "allow_signup": "false",
    }
    response = RedirectResponse("https://github.com/login/oauth/authorize?" + urlencode(params))
    response.set_cookie(STATE_COOKIE, state, max_age=600, httponly=True, samesite="lax")
    response.set_cookie(NEXT_COOKIE, safe_next(next_path), max_age=600, httponly=True, samesite="lax")
    return response


@router.get("/api/auth/github/callback")
def github_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """Step 2-4 of OAuth: GitHub came back with a code -> token -> user -> session cookie."""
    if error:                                        # e.g. the user clicked Cancel on GitHub
        return _signin_error("GitHub sign-in was cancelled")

    expected = request.cookies.get(STATE_COOKIE)
    if not code or not expected or not hmac.compare_digest(state.encode(), expected.encode()):
        return _signin_error("The sign-in link expired - please try again")

    try:
        token = github.exchange_code(CLIENT_ID, CLIENT_SECRET, code, REDIRECT_URI)
        info = github.get_user(token)
    except github.GitHubError as e:
        return _signin_error(str(e))

    user = save_github_user(info, token)
    print(f"[auth] signed in as {user.login}")

    response = _redirect(safe_next(request.cookies.get(NEXT_COOKIE)))

    # Repos documented as a guest in this browser now belong to the account
    guest = current_guest(request)
    if guest is not None:
        moved = db.move_repo_links(guest.id, user.id)
        if moved:
            print(f"[auth] moved {moved} guest repo(s) to {user.login}")
        response.delete_cookie(GUEST_COOKIE)

    response.set_cookie(SESSION_COOKIE, _make_cookie(user.id, "session"),
                        max_age=SESSION_DAYS * 24 * 3600, httponly=True, samesite="lax")
    response.delete_cookie(STATE_COOKIE)
    response.delete_cookie(NEXT_COOKIE)
    return response


@router.get("/api/auth/me")
def me(request: Request):
    user = current_user(request)
    return {
        "configured": configured(),
        "signed_in": user is not None,
        "user": user_to_dict(user) if user else None,
        "guest": user is None and current_guest(request) is not None,
    }


@router.post("/api/auth/logout")
def logout(request: Request):
    user = current_user(request)
    if user is not None:
        with db.get_session() as s:                  # forget the token, not the user
            row = s.get(db.User, user.id)
            row.access_token = ""
            s.add(row)
            s.commit()
    response = JSONResponse({"signed_in": False})
    response.delete_cookie(SESSION_COOKIE)
    return response


@router.get("/api/github/repos")
def my_repos(request: Request):
    """The signed-in user's GitHub repositories, marked if they're already in their workspace."""
    user = current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in with GitHub to see your repositories")
    try:
        repos = github.list_repos(user.access_token)
    except github.GitHubError as e:
        raise HTTPException(status_code=e.status, detail=str(e))

    documented = {r.url.lower(): r.id for r in db.list_repos_for(user.id)}
    for repo in repos:
        repo["repo_id"] = documented.get(repo["url"].lower())
    return repos