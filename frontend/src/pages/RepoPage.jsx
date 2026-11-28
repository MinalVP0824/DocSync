import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api.js";
import StatusBadge from "../components/StatusBadge.jsx";
import ScoreBadge from "../components/ScoreBadge.jsx";
import { timeAgo, shortCommit, DOC_LABELS } from "../utils.js";

export default function RepoPage() {
  const { repoId } = useParams();
  const [repo, setRepo] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .getRepo(repoId)
      .then(setRepo)
      .catch((e) => setError(e.message));
  }, [repoId]);

  if (error) return <div className="error-box">{error}</div>;
  if (!repo) return <p className="muted">Loading...</p>;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>{repo.display_name}</h1>
          <a href={repo.url} target="_blank" rel="noreferrer">
            {repo.url}
          </a>
        </div>
      </div>

      <div className="two-col">
        <div className="card">
          <h2 className="card-heading">Runs</h2>
          <table className="table">
            <thead>
              <tr>
                <th>Run</th>
                <th>Status</th>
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

        <div className="card">
          <h2 className="card-heading">Documents</h2>
          {Object.keys(repo.docs).length === 0 && <p className="muted">No documents yet.</p>}
          {Object.entries(repo.docs).map(([type, doc]) => (
            <div className="doc-row" key={type}>
              <span>{DOC_LABELS[type] || type}</span>
              <span className="muted">{(doc.size / 1000).toFixed(1)}k chars</span>
            </div>
          ))}
          <p className="muted small">The full docs viewer arrives in Step 19.</p>
        </div>
      </div>
    </>
  );
}