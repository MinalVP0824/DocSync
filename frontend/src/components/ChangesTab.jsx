import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api.js";
import { shortCommit, timeAgo } from "../utils.js";
import "./ChangesTab.css";

const DOC_NAMES = { readme: "README", architecture: "Architecture", api_reference: "API", verification: "Verification" };
const names = (docs = []) => docs.map((d) => DOC_NAMES[d] || d).join(", ");

// One document's diff (loaded only when opened)
function DiffView({ versionId }) {
  const [diff, setDiff] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api
      .getDocDiff(versionId)
      .then((d) => active && setDiff(d))
      .catch((e) => active && setError(e.message));
    return () => {
      active = false;
    };
  }, [versionId]);

  if (error) return <div className="error-box">{error}</div>;
  if (!diff) return <div className="diff"><div className="diff-note">Loading diff...</div></div>;

  return (
    <div className="diff">
      <div className="diff-head">
        <span>{diff.file}</span>
        <span>
          {diff.first_version
            ? `first version / ${shortCommit(diff.commit)}`
            : `${shortCommit(diff.previous_commit)} -> ${shortCommit(diff.commit)}`}
        </span>
      </div>
      {diff.first_version && (
        <div className="diff-note">First version of this document - nothing earlier to compare with.</div>
      )}
      {!diff.first_version && diff.lines.length === 0 && (
        <div className="diff-note">Only dates or commit hashes changed.</div>
      )}
      {diff.lines.map((line, i) =>
        line.type === "gap" ? (
          <div className="diff-gap" key={i}>...</div>
        ) : (
          <div className={`diff-line ${line.type}`} key={i}>
            <span className="diff-num">{line.old ?? ""}</span>
            <span className="diff-num">{line.new ?? ""}</span>
            <span className="diff-text">
              {line.type === "add" ? "+ " : line.type === "del" ? "- " : "  "}
              {line.text}
            </span>
          </div>
        )
      )}
      {diff.truncated && <div className="diff-note">Diff is very long - showing the first part.</div>}
    </div>
  );
}

function outcomeText(update) {
  if (!update || update.mode !== "incremental") return "full regeneration";
  let text = update.regenerate?.length ? `regenerated ${names(update.regenerate)}` : "nothing to regenerate";
  if (update.keep?.length) text += ` / kept ${names(update.keep)}`;
  return text;
}

// The "Changes" tab: what each run changed, and why.
// refreshKey changes when a new run appears/finishes -> reload.
export default function ChangesTab({ repoId, refreshKey }) {
  const [entries, setEntries] = useState(null);
  const [error, setError] = useState("");
  const [openRun, setOpenRun] = useState("auto");   // "auto" = newest entry open
  const [openDocs, setOpenDocs] = useState({});      // run id -> version id (or null)

  useEffect(() => {
    let active = true;
    api
      .getChanges(repoId)
      .then((data) => active && setEntries(data))
      .catch((e) => active && setError(e.message));
    return () => {
      active = false;
    };
  }, [repoId, refreshKey]);

  if (error) return <div className="error-box">{error}</div>;
  if (!entries) return <p className="muted">Loading changes...</p>;
  if (entries.length === 0) {
    return <div className="card changes-empty">No finished runs yet - changes appear here after each update.</div>;
  }

  const activeRun = openRun === "auto" ? entries[0].run_id : openRun;

  return (
    <div>
      {entries.map((entry) => {
        const update = entry.update;
        const isOpen = entry.run_id === activeRun;
        const incremental = update?.mode === "incremental";
        const fileCount = incremental ? update.counts?.total ?? 0 : null;
        const defaultDoc = entry.docs.find((d) => d.doc_type !== "verification") || entry.docs[0];
        const activeDoc = entry.run_id in openDocs ? openDocs[entry.run_id] : defaultDoc?.version_id ?? null;

        return (
          <div className="change-entry" key={entry.run_id}>
            <button className="change-head" onClick={() => setOpenRun(isOpen ? null : entry.run_id)}>
              <span>
                <span className="change-title">Run #{entry.run_id}</span>
                <span className="change-meta">
                  {entry.trigger} / {shortCommit(entry.commit)}
                  {fileCount != null && ` / ${fileCount} file${fileCount === 1 ? "" : "s"} changed`}
                  {` / ${timeAgo(entry.finished_at || entry.created_at)}`}
                </span>
              </span>
              <span className="change-outcome">{outcomeText(update)}</span>
            </button>

            {isOpen && (
              <div className="change-body">
                {incremental && update.files?.length > 0 && (
                  <>
                    <div className="change-section-label">
                      Changed files since {shortCommit(update.old_commit)}
                    </div>
                    <div className="change-files">
                      {update.files.map((f) => (
                        <div className="change-file" key={f.status + f.path}>
                          <span className="change-file-status">{f.status}</span>
                          {f.old_path ? `${f.old_path} -> ${f.path}` : f.path}
                        </div>
                      ))}
                      {update.counts?.total > update.files.length && (
                        <div className="change-file muted">
                          ... and {update.counts.total - update.files.length} more
                        </div>
                      )}
                    </div>
                  </>
                )}

                {incremental && Object.keys(update.reasons || {}).length > 0 && (
                  <>
                    <div className="change-section-label">Why these documents were regenerated</div>
                    <ul className="change-reasons">
                      {Object.entries(update.reasons).map(([doc, reasons]) => (
                        <li key={doc}>
                          <b>{DOC_NAMES[doc] || doc}</b> - {reasons.slice(0, 4).join("; ")}
                          {reasons.length > 4 && " ..."}
                        </li>
                      ))}
                    </ul>
                  </>
                )}

                <div className="change-section-label">Documents that changed</div>
                {entry.docs.length === 0 ? (
                  <p className="change-none">
                    No document changed in this run - the docs already matched the code.{" "}
                    <Link to={`/runs/${entry.run_id}`}>View run</Link>
                  </p>
                ) : (
                  <>
                    <div className="doc-chips">
                      {entry.docs.map((d) => (
                        <button
                          key={d.version_id}
                          className={`doc-chip ${d.version_id === activeDoc ? "active" : ""}`}
                          onClick={() =>
                            setOpenDocs((o) => ({
                              ...o,
                              [entry.run_id]: d.version_id === activeDoc ? null : d.version_id,
                            }))
                          }
                        >
                          {d.file}
                          {d.first_version ? (
                            <span className="muted">new</span>
                          ) : (
                            <>
                              <span className="count-add">+{d.added}</span>
                              <span className="count-del">-{d.removed}</span>
                            </>
                          )}
                        </button>
                      ))}
                    </div>
                    {activeDoc && <DiffView key={activeDoc} versionId={activeDoc} />}
                  </>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}