import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api.js";
import StatusBadge from "../components/StatusBadge.jsx";
import ScoreBadge from "../components/ScoreBadge.jsx";
import Markdown, { extractHeadings } from "../components/Markdown.jsx";
import ChangesTab from "../components/ChangesTab.jsx";
import CreatePrDialog from "../components/CreatePrDialog.jsx";
import { timeAgo, shortCommit, parseTime } from "../utils.js";
import "./RepoPage.css";

const TAB_ORDER = ["readme", "architecture", "api_reference", "verification"];
const EXTRA_TABS = ["changes", "runs"];
const TAB_LABELS = {
  readme: "README",
  architecture: "Architecture",
  api_reference: "API",
  verification: "Verification",
  changes: "Changes",
  runs: "Runs",
};
const TAB_FILES = {
  readme: "README.md",
  architecture: "ARCHITECTURE.md",
  api_reference: "API.md",
  verification: "VERIFICATION.md",
};
const FILE_TO_TAB = Object.fromEntries(Object.entries(TAB_FILES).map(([tab, file]) => [file, tab]));
const REFRESH_MS = 20000;   // re-check the repo (watch status, new runs) every 20 s

function formatInterval(seconds) {
  if (!seconds) return "";
  return seconds < 120 ? `${seconds}s` : `${Math.round(seconds / 60)} min`;
}

// "12:done" - changes whenever a new run appears or the latest run changes status
function latestRunKey(repoData) {
  const run = repoData?.runs?.[0];
  return run ? `${run.id}:${run.status}` : "";
}

export default function RepoPage() {
  const { repoId } = useParams();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [repo, setRepo] = useState(null);
  const [docs, setDocs] = useState(null);
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);
  const [activeHeading, setActiveHeading] = useState("");
  const [copied, setCopied] = useState(false);
  const [watchBusy, setWatchBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [prOpen, setPrOpen] = useState(false);
  const [newPr, setNewPr] = useState(null);
  const runKeyRef = useRef("");

  // Load the repo (runs + doc list) and the full content of every document
  useEffect(() => {
    setRepo(null);
    setDocs(null);
    setError("");
    setNewPr(null);
    Promise.all([api.getRepo(repoId), api.getRepoDocs(repoId)])
      .then(([repoData, docsData]) => {
        runKeyRef.current = latestRunKey(repoData);
        setRepo(repoData);
        setDocs(docsData);
      })
      .catch((e) => setError(e.message));
  }, [repoId]);

  // Refresh every 20 s: watch status, run list - and the docs when a new run finished
  useEffect(() => {
    const timer = setInterval(() => {
      api
        .getRepo(repoId)
        .then((fresh) => {
          const key = latestRunKey(fresh);
          const finishedNewRun = key !== runKeyRef.current && fresh.runs?.[0]?.status === "done";
          runKeyRef.current = key;
          setRepo(fresh);
          if (finishedNewRun) api.getRepoDocs(repoId).then(setDocs).catch(() => {});
        })
        .catch(() => {});
    }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [repoId]);

  // Which tab is open (kept in the URL: ?tab=architecture)
  const available = docs ? TAB_ORDER.filter((t) => docs[t]) : [];
  const requested = searchParams.get("tab");
  const tab =
    EXTRA_TABS.includes(requested) || available.includes(requested)
      ? requested
      : available[0] || "runs";
  const isDocTab = TAB_ORDER.includes(tab);
  const doc = docs && isDocTab ? docs[tab] : null;
  const headings = useMemo(() => (doc ? extractHeadings(doc.content) : []), [doc]);

  function openTab(next) {
    setSearchParams({ tab: next });
    window.scrollTo({ top: 0 });
  }

  // Links like "API.md" inside a document switch to that tab.
  // useCallback keeps this the same function between renders, so the
  // document (and its diagrams) is not redrawn while you scroll.
  const handleDocLink = useCallback(
    (file) => {
      const target = FILE_TO_TAB[file];
      if (target && docs?.[target]) {
        setSearchParams({ tab: target });
        window.scrollTo({ top: 0 });
      }
    },
    [docs, setSearchParams]
  );

  const closePrDialog = useCallback(() => setPrOpen(false), []);

  // Highlight the outline item for the section currently on screen
  useEffect(() => {
    if (!headings.length) return;
    const onScroll = () => {
      let current = headings[0].id;
      for (const h of headings) {
        const el = document.getElementById(h.id);
        if (el && el.getBoundingClientRect().top < 140) current = h.id;
      }
      setActiveHeading(current);
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [headings]);

  // Regenerate = start a new run for this repo and open its live panel
  const latestRun = repo?.runs?.[0];
  const runInProgress = latestRun && (latestRun.status === "running" || latestRun.status === "queued");

  async function regenerate() {
    setStarting(true);
    try {
      const run = await api.startRun(repo.url);
      navigate(`/runs/${run.id}`);
    } catch (e) {
      setError(e.message);
      setStarting(false);
    }
  }

  // Auto-update switch (Step 21)
  async function toggleWatch() {
    setWatchBusy(true);
    setError("");
    try {
      const updated = await api.setWatch(repo.id, !repo.watch);
      setRepo((r) => ({ ...r, watch: updated.watch, watch_status: updated.watch_status }));
    } catch (e) {
      setError(e.message);
    } finally {
      setWatchBusy(false);
    }
  }

  // "Check now": look for a new commit right away (starts a run if there is one)
  async function checkNow() {
    setChecking(true);
    setError("");
    try {
      await api.checkRepo(repo.id);
      const fresh = await api.getRepo(repo.id);
      runKeyRef.current = latestRunKey(fresh);
      setRepo(fresh);
    } catch (e) {
      setError(e.message);
    } finally {
      setChecking(false);
    }
  }

  // Pull request opened (Step 23)
  function handlePrCreated(pr) {
    setPrOpen(false);
    setNewPr(pr);
    setRepo((r) => ({ ...r, pull_requests: [pr, ...(r.pull_requests || [])] }));
  }

  async function copyMarkdown() {
    await navigator.clipboard.writeText(doc.content);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  function downloadMarkdown() {
    const blob = new Blob([doc.content], { type: "text/markdown" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = TAB_FILES[tab];
    link.click();
    URL.revokeObjectURL(url);
  }

  if (error && !repo) return <div className="error-box">{error}</div>;
  if (!repo || !docs) return <p className="muted">Loading...</p>;

  const generatedAt = doc ? parseTime(doc.created_at) : null;
  const ws = repo.watch_status || {};
  const showRunLink = ws.run_id && (ws.result === "started" || ws.result === "busy");
  const latestPr = repo.pull_requests?.[0];

  let watchMeta = " / off";
  if (repo.watch) {
    watchMeta = ws.enabled
      ? ` / every ${formatInterval(ws.interval_seconds)}`
      : " / automatic checks are off in .env";
  }

  return (
    <>
      {/* Header */}
      <div className="page-header">
        <div>
          <h1>{repo.display_name}</h1>
          <div className="repo-sub">
            <StatusBadge status={latestRun?.status} />
            {latestRun?.score != null && (
              <>
                <span className="sep">/</span>
                <ScoreBadge score={latestRun.score} />
              </>
            )}
            {repo.last_commit && (
              <>
                <span className="sep">/</span>
                <span className="mono">{shortCommit(repo.last_commit)}</span>
              </>
            )}
            {latestPr && (
              <>
                <span className="sep">/</span>
                <a href={latestPr.url} target="_blank" rel="noreferrer">
                  PR #{latestPr.number}
                </a>
              </>
            )}
            <span className="sep">/</span>
            <a href={repo.url} target="_blank" rel="noreferrer">
              GitHub
            </a>
          </div>
        </div>
        <div className="header-actions">
          {available.length > 0 && (
            <button className="btn btn-ghost" onClick={() => setPrOpen(true)}>
              Create PR
            </button>
          )}
          {runInProgress ? (
            <Link to={`/runs/${latestRun.id}`} className="btn">
              View live run
            </Link>
          ) : (
            <button className="btn" onClick={regenerate} disabled={starting}>
              {starting ? "Starting..." : "Regenerate"}
            </button>
          )}
        </div>
      </div>

      {/* Auto-update strip */}
      <div className="watch-strip">
        <div className="watch-left">
          <button
            type="button"
            role="switch"
            aria-checked={repo.watch}
            aria-label="Auto-update on new commits"
            className={`switch ${repo.watch ? "on" : ""}`}
            onClick={toggleWatch}
            disabled={watchBusy}
          />
          <span className="watch-label">Auto-update on new commits</span>
          <span className="watch-meta">
            {watchMeta}
            {ws.checked_at && ` / checked ${timeAgo(ws.checked_at)}`}
          </span>
        </div>
        <div className="watch-right">
          {ws.message && (
            <span className={`watch-msg ${ws.result === "error" ? "bad" : ""}`}>{ws.message}</span>
          )}
          {showRunLink && (
            <Link to={`/runs/${ws.run_id}`} className="watch-link">
              View run
            </Link>
          )}
          <button className="watch-link" onClick={checkNow} disabled={checking}>
            {checking ? "Checking..." : "Check now"}
          </button>
        </div>
      </div>

      {/* Just opened a pull request */}
      {newPr && (
        <div className="pr-notice">
          <span>PR #{newPr.number} opened on GitHub</span>
          <span className="pr-notice-meta">
            / {newPr.branch} -&gt; {newPr.base} /
          </span>
          <a href={newPr.url} target="_blank" rel="noreferrer">
            View on GitHub
          </a>
          <button className="pr-notice-close" onClick={() => setNewPr(null)} aria-label="Dismiss">
            ×
          </button>
        </div>
      )}

      {error && <div className="error-box" style={{ marginBottom: 16 }}>{error}</div>}

      {/* Tabs */}
      <div className="repo-tabs">
        {[...available, ...EXTRA_TABS].map((t) => (
          <button
            key={t}
            className={`repo-tab ${t === tab ? "active" : ""}`}
            onClick={() => openTab(t)}
          >
            {TAB_LABELS[t]}
          </button>
        ))}
      </div>

      {/* Document tab */}
      {isDocTab && doc && (
        <div className="doc-layout">
          <div>
            <div className="doc-toolbar">
              <span className="doc-meta">
                generated from {shortCommit(doc.commit)} / {(doc.size / 1000).toFixed(1)}k chars
                {generatedAt && ` / ${timeAgo(doc.created_at)}`}
              </span>
              <div className="doc-buttons">
                <button className="btn btn-ghost btn-small" onClick={copyMarkdown}>
                  {copied ? "Copied" : "Copy markdown"}
                </button>
                <button className="btn btn-ghost btn-small" onClick={downloadMarkdown}>
                  Download .md
                </button>
              </div>
            </div>
            <div className="card doc-card">
              <Markdown content={doc.content} onDocLink={handleDocLink} />
            </div>
          </div>

          {headings.length > 0 && (
            <nav className="toc">
              <div className="toc-title">On this page</div>
              {headings.map((h) => (
                <a
                  key={h.id}
                  href={`#${h.id}`}
                  className={`level-${h.level} ${h.id === activeHeading ? "active" : ""}`}
                  onClick={(e) => {
                    e.preventDefault();
                    document.getElementById(h.id)?.scrollIntoView({ behavior: "smooth" });
                  }}
                >
                  {h.text}
                </a>
              ))}
            </nav>
          )}
        </div>
      )}

      {/* No documents yet */}
      {isDocTab && !doc && (
        <div className="empty">No documents yet - click Regenerate to create them.</div>
      )}

      {/* Changes tab (Step 22) */}
      {tab === "changes" && <ChangesTab repoId={repo.id} refreshKey={latestRunKey(repo)} />}

      {/* Runs tab */}
      {tab === "runs" && (
        <div className="card">
          <table className="table">
            <thead>
              <tr>
                <th>Run</th>
                <th>Status</th>
                <th>Trigger</th>
                <th>Score</th>
                <th>LLM calls</th>
                <th>Commit</th>
                <th>When</th>
              </tr>
            </thead>
            <tbody>
              {repo.runs.map((run) => (
                <tr key={run.id}>
                  <td>
                    <Link to={`/runs/${run.id}`}>#{run.id}</Link>
                  </td>
                  <td>
                    <StatusBadge status={run.status} />
                  </td>
                  <td className="muted">{run.trigger}</td>
                  <td>
                    <ScoreBadge score={run.score} />
                  </td>
                  <td>{run.llm_calls}</td>
                  <td className="mono">{shortCommit(run.commit)}</td>
                  <td className="muted">{timeAgo(run.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Create PR dialog (Step 23) */}
      {prOpen && (
        <CreatePrDialog
          repo={repo}
          available={available}
          onClose={closePrDialog}
          onCreated={handlePrCreated}
        />
      )}
    </>
  );
}