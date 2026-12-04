import { useEffect, useState } from "react";
import { api, GITHUB_LOGIN_URL } from "../api.js";
import { shortCommit } from "../utils.js";
import "./CreatePrDialog.css";

const DOCS = [
  ["readme", "README.md"],
  ["architecture", "ARCHITECTURE.md"],
  ["api_reference", "API.md"],
  ["verification", "VERIFICATION.md"],
];

// "Open a pull request" dialog. available = doc types this repo has.
export default function CreatePrDialog({ repo, available, onClose, onCreated }) {
  const [target, setTarget] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [selected, setSelected] = useState(() => available.filter((d) => d !== "verification"));
  const [layout, setLayout] = useState("docs");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  // Ask the backend: signed in? default branch? can you push?
  useEffect(() => {
    let active = true;
    api
      .prTarget(repo.id)
      .then((t) => active && setTarget(t))
      .catch((e) => active && setLoadError(e.message));
    return () => {
      active = false;
    };
  }, [repo.id]);

  // Esc closes (unless the PR is being created)
  useEffect(() => {
    const onKey = (e) => {
      if (e.key === "Escape" && !submitting) onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose, submitting]);

  function toggle(doc) {
    setSelected((s) => (s.includes(doc) ? s.filter((d) => d !== doc) : [...s, doc]));
  }

  async function submit() {
    if (!selected.length) {
      setError("Choose at least one document.");
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      const pr = await api.createPullRequest(repo.id, selected, layout);
      onCreated(pr);
    } catch (e) {
      setError(e.message);
      setSubmitting(false);
    }
  }

  const pathFor = (doc, file) => (layout === "root" && doc === "readme" ? "README.md" : `docs/${file}`);
  const lastDone = repo.runs?.find((r) => r.status === "done");

  let content;
  if (loadError) {
    content = <div className="error-box">{loadError}</div>;
  } else if (!target) {
    content = <p className="pr-text">Checking your access on GitHub...</p>;
  } else if (!target.signed_in) {
    content = (
      <>
        <p className="pr-text">Sign in with GitHub so DocSync can open the pull request as you.</p>
        <div className="pr-actions">
          <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
          <a className="btn" href={GITHUB_LOGIN_URL}>Sign in with GitHub</a>
        </div>
      </>
    );
  } else if (target.error || !target.can_push) {
    content = (
      <>
        <p className="pr-text">
          {target.error ||
            `You don't have write access to ${target.full_name}, so DocSync can't open a pull request there. ` +
              "Use Download .md on each document instead."}
        </p>
        <div className="pr-actions">
          <button className="btn btn-ghost" onClick={onClose}>Close</button>
        </div>
      </>
    );
  } else {
    content = (
      <>
        <div className="pr-section">Documents</div>
        {DOCS.filter(([doc]) => available.includes(doc)).map(([doc, file]) => (
          <label className="pr-option" key={doc}>
            <input type="checkbox" checked={selected.includes(doc)} onChange={() => toggle(doc)} />
            {file}
            <span className="pr-path">{pathFor(doc, file)}</span>
          </label>
        ))}

        <div className="pr-section">Where</div>
        <label className="pr-option">
          <input type="radio" name="layout" checked={layout === "docs"} onChange={() => setLayout("docs")} />
          docs/ folder only (keeps your README)
        </label>
        <label className="pr-option">
          <input type="radio" name="layout" checked={layout === "root"} onChange={() => setLayout("root")} />
          README at the root, others in docs/
        </label>
        {layout === "root" && selected.includes("readme") && (
          <div className="pr-hint">The repo's current README.md will be replaced - you'll review it in the PR.</div>
        )}

        {error && <div className="error-box">{error}</div>}

        <div className="pr-actions">
          <button className="btn btn-ghost" onClick={onClose} disabled={submitting}>Cancel</button>
          <button className="btn" onClick={submit} disabled={submitting}>
            {submitting ? "Opening..." : "Open pull request"}
          </button>
        </div>
      </>
    );
  }

  return (
    <div
      className="pr-overlay"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <div className="pr-dialog" role="dialog" aria-modal="true" aria-label="Open a pull request">
        <h2 className="pr-title">Open a pull request</h2>
        <div className="pr-meta">
          {target?.default_branch ? `into ${target.default_branch} / ` : ""}
          from {shortCommit(repo.last_commit)}
          {lastDone?.score != null && ` / ${lastDone.score}% verified`}
        </div>
        {content}
      </div>
    </div>
  );
}