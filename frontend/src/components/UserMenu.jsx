import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { signOut, useAuth } from "../useAuth.js";
import "./UserMenu.css";

function initials(user) {
  const source = user.name || user.login || "?";
  const parts = source.trim().split(/\s+/);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : source.slice(0, 2)).toUpperCase();
}

// Top-bar account area.
//   signed out -> "Sign in" (goes to /signin and comes back here afterwards)
//   signed in  -> avatar; click for a small menu
//   login not set up / backend offline -> nothing
export default function UserMenu() {
  const auth = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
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
    const next = encodeURIComponent(location.pathname + location.search);
    return (
      <Link className="btn btn-ghost signin-btn" to={`/signin?next=${next}`}>
        Sign in
      </Link>
    );
  }

  const user = auth.user;

  function goToYourRepos() {
    setOpen(false);
    navigate("/dashboard");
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