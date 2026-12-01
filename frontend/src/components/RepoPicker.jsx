import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api.js";
import { timeAgo } from "../utils.js";
import "./RepoPicker.css";

const SHOW_FIRST = 8;

// The signed-in user's GitHub repositories, with a one-click "Document" button.
// limit = the File limit typed in the form above (used for runs started here too).
export default function RepoPicker({ limit }) {
  const navigate = useNavigate();
  const [repos, setRepos] = useState(null);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [starting, setStarting] = useState("");

  useEffect(() => {
    let active = true;
    api
      .githubRepos()
      .then((data) => active && setRepos(data))
      .catch((e) => active && setError(e.message));
    return () => {
      active = false;
    };
  }, []);

  const filtered = useMemo(() => {
    if (!repos) return [];
    const q = query.trim().toLowerCase();
    if (!q) return repos;
    return repos.filter(
      (r) =>
        r.full_name.toLowerCase().includes(q) ||
        (r.description || "").toLowerCase().includes(q) ||
        (r.language || "").toLowerCase().includes(q)
    );
  }, [repos, query]);

  const visible = showAll || query ? filtered : filtered.slice(0, SHOW_FIRST);
  const fileLimit = limit ? Number(limit) : null;

  async function documentRepo(repo) {
    setStarting(repo.full_name);
    setError("");
    try {
      const run = await api.startRun(repo.url, fileLimit);
      navigate(`/runs/${run.id}`);
    } catch (e) {
      setError(e.message);
      setStarting("");
    }
  }

  return (
    <section className="picker" id="your-repos">
      <div className="section-title">
        <h2>
          Your <span className="accent">repositories</span>
        </h2>
        <span className="muted">
          {fileLimit ? `file limit ${fileLimit}` : "no file limit"}
          {repos && ` / ${repos.length} on GitHub`}
        </span>
      </div>

      {error && <div className="error-box" style={{ marginBottom: 12 }}>{error}</div>}
      {!repos && !error && <p className="muted">Loading your repositories from GitHub...</p>}

      {repos && (
        <>
          <input
            className="input picker-search"
            placeholder="Search your repositories"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <div className="picker-list">
            {visible.length === 0 && <div className="picker-empty">No repositories match "{query}".</div>}
            {visible.map((repo) => (
              <div className="pick-row" key={repo.full_name}>
                <div className="pick-info">
                  <div className="pick-name">{repo.full_name}</div>
                  {repo.description && <div className="pick-desc">{repo.description}</div>}
                  <div className="pick-meta">
                    {[
                      repo.private ? "private" : "public",
                      repo.language,
                      repo.fork && "fork",
                      repo.archived && "archived",
                      repo.pushed_at && `pushed ${timeAgo(repo.pushed_at)}`,
                    ]
                      .filter(Boolean)
                      .join(" / ")}
                  </div>
                </div>
                <div className="pick-action">
                  {repo.repo_id ? (
                    <Link className="pick-done" to={`/repos/${repo.repo_id}`}>
                      documented
                    </Link>
                  ) : (
                    <button
                      className="btn btn-ghost pick-btn"
                      onClick={() => documentRepo(repo)}
                      disabled={Boolean(starting)}
                    >
                      {starting === repo.full_name ? "Starting..." : "Document"}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
          {!query && filtered.length > SHOW_FIRST && (
            <button className="picker-more" onClick={() => setShowAll((s) => !s)}>
              {showAll ? "Show fewer" : `Show all ${filtered.length}`}
            </button>
          )}
        </>
      )}
    </section>
  );
}