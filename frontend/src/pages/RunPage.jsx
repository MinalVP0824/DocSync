import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api.js";
import StatusBadge from "../components/StatusBadge.jsx";
import ScoreBadge from "../components/ScoreBadge.jsx";

export default function RunPage() {
  const { runId } = useParams();
  const [run, setRun] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .getRun(runId)
      .then(setRun)
      .catch((e) => setError(e.message));
  }, [runId]);

  if (error) return <div className="error-box">{error}</div>;
  if (!run) return <p className="muted">Loading...</p>;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Run #{run.id}</h1>
          <div className="card-row">
            <StatusBadge status={run.status} />
            <ScoreBadge score={run.score} />
          </div>
        </div>
        <Link to={`/repos/${run.repo_id}`} className="btn btn-ghost">
          Open repository
        </Link>
      </div>
      <div className="card">
        <p className="muted">
          The live agent panel arrives in Step 18. For now, refresh this page to see the status change.
        </p>
      </div>
    </>
  );
}