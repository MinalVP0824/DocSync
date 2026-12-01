import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { GITHUB_LOGIN_URL } from "../api.js";
import { signOut, useAuth } from "../useAuth.js";
import "./UserMenu.css";

function initials(user) {
  const source = user.name || user.login || "?";
  const parts = source.trim().split(/\s+/);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : source.slice(0, 2)).toUpperCase();
}

// Top-bar account area.
//   signed out -> "Sign in with GitHub"
//   signed in  -> avatar; click for a small menu
//   login not set up / backend offline -> nothing
export default function UserMenu() {
  const auth = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [imageFailed, setImageFailed] = useState(false);
  const menuRef = useRef(null);

  // Close the menu on a click outside it, or on Escape
  useEffect(() => {
    if (!open) return;
    const onMouseDown = (e) => {
      if (menuRef.current && !menuRef.current.contains(e.target)) setOpen(false);
    };
    const onKeyDown = (e) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  if (!auth || !auth.configured) return null;

  if (!auth.signed_in) {
    return (
      <a className="btn btn-ghost signin-btn" href={GITHUB_LOGIN_URL}>
        Sign in with GitHub
      </a>
    );
  }

  const user = auth.user;

  function goToYourRepos() {
    setOpen(false);
    navigate("/");
    setTimeout(() => {
      document.getElementById("your-repos")?.scrollIntoView({ behavior: "smooth" });
    }, 80);
  }

  async function handleSignOut() {
    setOpen(false);
    await signOut();
  }

  return (
    <div className="user-menu" ref={menuRef}>
      <button
        className={`avatar-btn ${open ? "open" : ""}`}
        onClick={() => setOpen((o) => !o)}
        title={user.login}
        aria-label="Account menu"
        aria-expanded={open}
      >
        {user.avatar_url && !imageFailed ? (
          <img src={user.avatar_url} alt="" onError={() => setImageFailed(true)} />
        ) : (
          initials(user)
        )}
      </button>

      {open && (
        <div className="user-dropdown" role="menu">
          <div className="user-dropdown-head">
            <small>Signed in as</small>
            <strong>{user.login}</strong>
          </div>
          <button role="menuitem" onClick={goToYourRepos}>
            Your repositories
          </button>
          <button role="menuitem" onClick={handleSignOut}>
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}