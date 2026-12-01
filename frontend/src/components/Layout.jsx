import { useEffect, useState } from "react";
import { Link, NavLink, Outlet } from "react-router-dom";
import { api } from "../api.js";
import { retryAuthIfOffline } from "../useAuth.js";
import UserMenu from "./UserMenu.jsx";

// The frame around every page: top bar, page content (<Outlet />), footer.
// The status dot checks /api/health every 15 seconds:
//   white = connected (hover to see the model), red + text = backend offline.
// On the right: Sign in with GitHub / your avatar (Step 20).
export default function Layout() {
  const [health, setHealth] = useState(null);
  const [offline, setOffline] = useState(false);

  useEffect(() => {
    let active = true;
    const check = () =>
      api
        .health()
        .then((h) => {
          if (active) {
            setHealth(h);
            setOffline(false);
            retryAuthIfOffline();      // backend is back -> find out who is signed in
          }
        })
        .catch(() => active && setOffline(true));

    check();
    const timer = setInterval(check, 15000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);

  let dotClass = "dot-wait";
  let tooltip = "Connecting to backend...";
  if (offline) {
    dotClass = "dot-bad";
    tooltip = "Backend offline";
  } else if (health) {
    dotClass = "dot-good";
    tooltip = `Connected - ${health.provider} / ${health.smart_model}`;
  }

  return (
    <div className="app">
      <header className="topbar">
        <Link to="/" className="brand">
          <span className="brand-logo">D</span>
          <span>
            Doc<span className="accent">Sync</span>
          </span>
        </Link>
        <nav className="nav">
          <NavLink to="/" end>
            Repositories
          </NavLink>
        </nav>
        <div className="topbar-right">
          <div className="health" title={tooltip}>
            <span className={`dot ${dotClass}`} />
            {offline && "Backend offline"}
          </div>
          <UserMenu />
        </div>
      </header>

      <main className="content">
        <Outlet />
      </main>

      <footer className="footer">
        DocSync - documentation that stays <span className="accent">in sync</span> with your code
      </footer>
    </div>
  );
}