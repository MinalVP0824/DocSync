import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, loginUrl } from "../api.js";
import { useAuth } from "../useAuth.js";
import StatusBadge from "../components/StatusBadge.jsx";
import ScoreBadge from "../components/ScoreBadge.jsx";
import RepoPicker from "../components/RepoPicker.jsx";
import WelcomeCard from "../components/WelcomeCard.jsx";
import { timeAgo, shortCommit } from "../utils.js";

const STEPS = [
  ["01", "Read", "Scans and parses the code: files, functions, routes and dependencies."],
  ["02", "Understand", "Agents summarise every file, then each module, then the whole project."],
  ["03", "Plan & write", "A planner decides which docs the repo needs; writer agents produce them."],
  ["04", "Verify & fix", "A verifier checks every doc against the code and sends mistakes back."],
];

// The dashboard (/dashboard): start a run, your GitHub repos, your documented repos.
export default function HomePage() {
  const navigate = useNavigate();
  const auth = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const [url, setUrl] = useState("");
  const [limit, setLimit] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState("");
  const [repos, setRepos] = useState(null);
  const [loadError, setLoadError] = useState("");

  const loginError = searchParams.get("login_error");   // older sign-in errors land here
  const signedIn = Boolean(auth?.signed_in);

  // Load YOUR documented repos (signed-in account, or this browser's guest)
  useEffect(() => {
    api
      .listRepos()
      .then(setRepos)
      .catch((e) => setLoadError(e.message));
  }, [signedIn]);

  async function handleSubmit(event) {
    event.preventDefault();
    setFormError("");
    if (!url.trim()) {
      setFormError("Paste a GitHub repository URL first.");
      return;
    }
    setSubmitting(true);
    try {
      const run = await api.startRun(url.trim(), limit ? Number(limit) : null);
      navigate(`/runs/${run.id}`); // go to the run page to watch it
    } catch (e) {
      setFormError(e.message);
      setSubmitting(false);
    }
  }

  let hint = "Public repositories only - GitHub login is not set up";
  if (signedIn) hint = `Signed in as ${auth.user.login} - private repositories work too`;
  else if (auth?.configured) hint = null; // shown below with a sign-in link

  const listTitle = signedIn ? (
    <>
      Your documented <span className="accent">repositories</span>
    </>
  ) : (
    <>
      Documented in <span className="accent">this browser</span>
    </>
  );

  return (
    <>
      {loginError && (
        <div className="error-box" style={{ marginBottom: 16 }}>
          GitHub sign-in failed: {loginError}{" "}
          <button className="btn btn-ghost" style={{ marginLeft: 10, padding: "4px 10px" }}
                  onClick={() => setSearchParams({})}>
            Dismiss
          </button>
        </div>
      )}

      <section className="hero">
        <h1>
          Documentation that
          <br />
          <span className="accent">stays in sync</span>
        </h1>
        <p>
          Paste a GitHub repository. A team of AI agents reads the code, plans the docs,
          writes them, and verifies every claim against the source.
        </p>

        <form className="url-form" onSubmit={handleSubmit}>
          <input
            className="input"
            placeholder="https://github.com/owner/repo"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            disabled={submitting}
          />
          <input
            className="input input-small"
            type="number"
            min="1"
            placeholder="File limit"
            title="Optional: only summarise the N most important files (faster)"
            value={limit}
            onChange={(e) => setLimit(e.target.value)}
            disabled={submitting}
          />
          <button className="btn" type="submit" disabled={submitting}>
            {submitting ? "Starting..." : "Generate docs"}
          </button>
        </form>
        {formError && <div className="form-error">{formError}</div>}
        <div className="form-hint">
          {hint ?? (
            <>
              Public repositories work as is - <a href={loginUrl("/dashboard")}>sign in with GitHub</a> for
              private ones
            </>
          )}
        </div>
      </section>

      {/* Your GitHub repositories (only when signed in) */}
      {signedIn && <RepoPicker limit={limit} />}

      <section className="steps">
        {STEPS.map(([num, title, text]) => (
          <div className="step" key={num}>
            <div className="step-num">{num}</div>
            <h3>{title}</h3>
            <p>{text}</p>
          </div>
        ))}
      </section>

      <div className="section-title">
        <h2>{listTitle}</h2>
        {repos && repos.length > 0 && <span className="muted">{repos.length} total</span>}
      </div>

      {loadError && <div className="error-box">Could not load repositories: {loadError}</div>}
      {!repos && !loadError && <p className="muted">Loading...</p>}

      {/* First visit: nothing documented yet */}
      {repos && repos.length === 0 && <WelcomeCard />}

      {repos && repos.length > 0 && (
        <div className="grid">
          {repos.map((repo) => {
            const run = repo.latest_run;
            return (
              <Link to={`/repos/${repo.id}`} className="card" key={repo.id}>
                <div className="card-title">{repo.display_name}</div>
                <div className="card-sub">{repo.url}</div>
                <div className="card-row">
                  <StatusBadge status={run?.status} />
                  {run?.score != null && (
                    <>
                      <span className="sep">/</span>
                      <ScoreBadge score={run.score} />
                    </>
                  )}
                  {repo.last_commit && (
                    <>
                      <span className="sep">/</span>
                      <span className="mono">{shortCommit(repo.last_commit)}</span>
                    </>
                  )}
                  {repo.watch && (
                    <>
                      <span className="sep">/</span>
                      <span>watching</span>
                    </>
                  )}
                  <span className="sep">/</span>
                  <span>updated {timeAgo(repo.updated_at)}</span>
                </div>
              </Link>
            );
          })}
        </div>
      )}
    </>
  );
}