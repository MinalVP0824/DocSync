import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, runSocketUrl } from "../api.js";
import StatusBadge from "../components/StatusBadge.jsx";
import { parseTime, shortCommit } from "../utils.js";
import "./RunPage.css";

// The 8 stages of the pipeline, and which backend agent tags belong to each
const STAGES = [
  { key: "scanner", label: "Scanner", agents: ["scanner"] },
  { key: "parser", label: "Parser", agents: ["parser"] },
  { key: "summarizer", label: "Summarizer", agents: ["summarizer"] },
  { key: "indexer", label: "Code index", agents: ["indexer"] },
  { key: "hierarchy", label: "Hierarchy", agents: ["hierarchy"] },
  { key: "planner", label: "Planner", agents: ["planner"] },
  { key: "writers", label: "Writers", agents: ["dispatch", "architecture", "api_writer", "readme"] },
  { key: "verifier", label: "Verifier", agents: ["verifier", "fixer"] },
];

const DOC_NAMES = { readme: "README", architecture: "Architecture", api_reference: "API reference" };

// Read short details ("53 files", "35 routes", "100%") out of log messages
function updateDetails(details, line) {
  const msg = line.message;
  let m;
  switch (line.agent) {
    case "scanner":
      if ((m = msg.match(/(\d+) code files/))) details.scanner = `${m[1]} files`;
      break;
    case "parser": {
      const routes = msg.match(/'routes': (\d+)/);
      const functions = msg.match(/'functions': (\d+)/);
      if (routes && Number(routes[1]) > 0) details.parser = `${routes[1]} routes`;
      else if (functions) details.parser = `${functions[1]} functions`;
      break;
    }
    case "summarizer":
      if ((m = msg.match(/^\[(\d+)\/(\d+)\]/))) {
        details.summarizer = `${m[1]}/${m[2]}`;
        details.summarizerFraction = Number(m[1]) / Number(m[2]);
      } else if ((m = msg.match(/(\d+) files summarised/))) {
        details.summarizer = `${m[1]} files`;
        details.summarizerFraction = 1;
      }
      break;
    case "indexer":
      if ((m = msg.match(/'total_chunks': (\d+)/))) details.indexer = `${m[1]} chunks`;
      else if (msg.includes("skipped")) details.indexer = "skipped";
      break;
    case "hierarchy":
      if ((m = msg.match(/(\d+) modules/))) details.hierarchy = `${m[1]} modules`;
      break;
    case "planner":
      if ((m = msg.match(/queue = \[(.*)\]/))) {
        details.planner = `${m[1].split(",").filter((s) => s.trim()).length} docs`;
      }
      break;
    case "dispatch":
      if ((m = msg.match(/next document -> (\w+)/))) details.writers = DOC_NAMES[m[1]] || m[1];
      break;
    case "verifier":
      if ((m = msg.match(/score (\d+)%/))) details.verifier = `${m[1]}%`;
      break;
    default:
      break;
  }
}

// Work out each stage's state from the log lines received so far
function buildTimeline(lines, run, final) {
  const details = {};
  let furthest = -1;
  for (const line of lines) {
    const index = STAGES.findIndex((s) => s.agents.includes(line.agent));
    if (index > furthest) furthest = index;
    updateDetails(details, line);
  }

  // When the run is over, fill in details that cached runs don't log
  const queue = final?.plan?.queue;
  if (queue) {
    details.planner = details.planner || `${queue.length} docs`;
    details.writers = `${queue.length} docs`;
  }

  const status = run?.status;
  const stages = STAGES.map((stage, i) => {
    let state = "pending";
    if (status === "done") state = "done";
    else if (i < furthest) state = "done";
    else if (i === furthest) {
      if (status === "failed") state = "failed";
      else if (status === "cancelled") state = "stopped";
      else state = "active";
    }
    const detail = details[stage.key] || "";
    return {
      ...stage,
      state,
      detail: state === "stopped" ? `stopped${detail ? ` at ${detail}` : ""}` : detail,
    };
  });

  // Progress: finished stages + how far the summarizer is (it's the slow one)
  let progress = 0;
  if (status === "done") progress = 1;
  else if (furthest >= 0) {
    const partial = STAGES[furthest].key === "summarizer" ? details.summarizerFraction || 0 : 0.5;
    progress = (furthest + partial) / STAGES.length;
  }
  return { stages, progress };
}

function formatDuration(totalSeconds) {
  const s = Math.max(0, Math.floor(totalSeconds));
  const minutes = String(Math.floor(s / 60)).padStart(2, "0");
  const seconds = String(s % 60).padStart(2, "0");
  return `${minutes}:${seconds}`;
}

// Ask the backend to stop a run (waiting runs stop at once, running ones after the current step)
async function requestStop(runId) {
  const res = await fetch(`/api/runs/${runId}/cancel`, { method: "POST" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Could not stop the run (error ${res.status})`);
  }
  return res.json();
}

export default function RunPage() {
  const { runId } = useParams();
  const [run, setRun] = useState(null);         // latest run info (status, queue position...)
  const [final, setFinal] = useState(null);     // full run info, arrives when the run ends
  const [lines, setLines] = useState([]);       // log lines received so far
  const [repo, setRepo] = useState(null);
  const [error, setError] = useState("");
  const [now, setNow] = useState(Date.now());
  const [stickToBottom, setStickToBottom] = useState(true);
  const [stopping, setStopping] = useState(false);
  const terminalRef = useRef(null);

  // 1. Connect to the live log stream for this run
  useEffect(() => {
    let closedByUs = false;
    let ended = false;
    setRun(null);
    setFinal(null);
    setLines([]);
    setError("");
    setStopping(false);

    const socket = new WebSocket(runSocketUrl(runId));

    socket.onmessage = (event) => {
      if (closedByUs) return;
      const msg = JSON.parse(event.data);
      if (msg.type === "hello" || msg.type === "status") {
        setRun(msg.run);
      } else if (msg.type === "log") {
        setLines((previous) => [...previous, msg]);
      } else if (msg.type === "end") {
        ended = true;
        setRun(msg.run);
        setFinal(msg.run);
      } else if (msg.type === "error") {
        setError(msg.message);
      }
    };

    socket.onclose = () => {
      if (!closedByUs && !ended) setError("Lost connection to the server - refresh the page to reconnect.");
    };

    return () => {
      closedByUs = true;
      socket.close();
    };
  }, [runId]);

  // 2. Load the repo name once we know which repo this run belongs to
  const repoId = run?.repo_id;
  useEffect(() => {
    if (repoId) api.getRepo(repoId).then(setRepo).catch(() => {});
  }, [repoId]);

  // 3. Tick the elapsed timer every second while the run is active
  const isActive = run && (run.status === "running" || run.status === "queued");
  useEffect(() => {
    if (!isActive) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [isActive]);

  // 4. Auto-scroll the terminal - unless the user scrolled up to read
  useEffect(() => {
    const el = terminalRef.current;
    if (el && stickToBottom) el.scrollTop = el.scrollHeight;
  }, [lines, stickToBottom]);

  function handleScroll() {
    const el = terminalRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    setStickToBottom(atBottom);
  }

  // 5. Stop button
  async function stopRun() {
    setStopping(true);
    try {
      await requestStop(run.id);       // the live log shows the rest ("stop requested" -> "stopped")
    } catch (e) {
      setError(e.message);
      setStopping(false);
    }
  }

  const { stages, progress } = useMemo(() => buildTimeline(lines, run, final), [lines, run, final]);

  if (error && !run) return <div className="error-box">{error}</div>;
  if (!run) return <p className="muted">Connecting to run #{runId}...</p>;

  const started = parseTime(run.started_at);
  const finished = parseTime(run.finished_at);
  const elapsed = started ? ((finished ? finished.getTime() : now) - started.getTime()) / 1000 : 0;
  const history = final?.verification?.history || [];
  const queue = final?.plan?.queue || [];
  const stoppedStage = stages.find((s) => s.state === "stopped");
  const hasDocs = repo?.docs && Object.keys(repo.docs).length > 0;

  return (
    <>
      {/* Header */}
      <div className="run-head">
        <div>
          <h1>{repo ? repo.display_name : `Run #${run.id}`}</h1>
          <div className="run-sub">
            <StatusBadge status={run.status} />
            <span className="sep">/</span>
            <span>run #{run.id}</span>
            {run.commit && (
              <>
                <span className="sep">/</span>
                <span className="mono">{shortCommit(run.commit)}</span>
              </>
            )}
            {run.status === "queued" && run.queue_position > 0 && (
              <>
                <span className="sep">/</span>
                <span>position {run.queue_position} in queue</span>
              </>
            )}
          </div>
        </div>
        <div className="run-actions">
          <span className="elapsed">{formatDuration(elapsed)} elapsed</span>
          {isActive && (
            <button className="btn btn-ghost" onClick={stopRun} disabled={stopping}>
              {stopping ? "Stopping..." : "Stop run"}
            </button>
          )}
          <Link to={`/repos/${run.repo_id}`} className="btn btn-ghost">
            Repository
          </Link>
        </div>
      </div>

      <div className="run-progress">
        <div className="run-progress-fill" style={{ width: `${Math.round(progress * 100)}%` }} />
      </div>

      {/* Timeline + terminal */}
      <div className="run-grid">
        <div className="card timeline">
          <div className="timeline-title">Agents</div>
          {stages.map((stage) => (
            <div className={`stage stage-${stage.state}`} key={stage.key}>
              <span className="stage-dot" />
              <span className="stage-name">{stage.label}</span>
              <span className="stage-detail">{stage.detail}</span>
            </div>
          ))}
        </div>

        <div className="terminal">
          <div className="terminal-bar">
            <div className="terminal-lights">
              <span />
              <span />
              <span />
            </div>
            <span>{lines.length} lines</span>
            {!stickToBottom ? (
              <button className="jump-latest" onClick={() => setStickToBottom(true)}>
                Jump to latest
              </button>
            ) : (
              <span>live</span>
            )}
          </div>
          <div className="terminal-body" ref={terminalRef} onScroll={handleScroll}>
            {lines.map((line, i) => {
              const latest = i === lines.length - 1 && run.status === "running";
              const classes = ["log-line"];
              if (latest) classes.push("latest");
              if (line.agent === "system") classes.push("system");
              return (
                <div className={classes.join(" ")} key={line.id} title={line.time || ""}>
                  <span className="log-agent">{line.agent}</span>
                  <span className="log-msg">{line.message}</span>
                </div>
              );
            })}
            {isActive && (
              <div className="log-line">
                <span className="log-agent" />
                <span className="log-msg">
                  <span className="cursor" />
                </span>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Result (when the run is finished) */}
      {final && final.status === "done" && (
        <div className="card run-result">
          <div>
            <div className="result-score">
              {final.score ?? "--"}
              <small>%</small>
            </div>
            <div className="result-score-label">verified</div>
          </div>

          <div className="result-meta">
            <div>
              <div className="result-meta-label">Verify rounds</div>
              <div>{history.length ? history.map((h) => `${h.score}%`).join("  →  ") : "-"}</div>
            </div>
            <div>
              <div className="result-meta-label">Documents</div>
              <div>{queue.length ? queue.map((d) => DOC_NAMES[d] || d).join(", ") : "-"}</div>
            </div>
            <div>
              <div className="result-meta-label">LLM calls</div>
              <div>{final.llm_calls}</div>
            </div>
            <div>
              <div className="result-meta-label">Time</div>
              <div>{formatDuration(final.duration_seconds || elapsed)}</div>
            </div>
          </div>

          <div className="result-actions">
            <Link to={`/repos/${final.repo_id}`} className="btn">
              Open documentation
            </Link>
            <Link to="/dashboard" className="btn btn-ghost">
              New run
            </Link>
          </div>
        </div>
      )}

      {/* Stopped by the user */}
      {final && final.status === "cancelled" && (
        <div className="card" style={{ marginTop: 16 }}>
          <div className="card-title">Run stopped</div>
          <p className="muted" style={{ margin: "8px 0 16px" }}>
            {stoppedStage ? `Stopped during ${stoppedStage.label}.` : "Stopped before it started."}{" "}
            Finished work is cached, and docs from earlier runs are unchanged.
          </p>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <Link to="/dashboard" className="btn">
              New run
            </Link>
            {hasDocs && (
              <Link to={`/repos/${final.repo_id}`} className="btn btn-ghost">
                Open documentation
              </Link>
            )}
          </div>
        </div>
      )}

      {final && final.status === "failed" && (
        <div className="error-box" style={{ marginTop: 16 }}>
          This run failed. {lines.length ? lines[lines.length - 1].message : ""}
          {final.error && (
            <details className="error-details">
              <summary>Technical details</summary>
              <pre>{final.error}</pre>
            </details>
          )}
        </div>
      )}

      {error && run && <div className="error-box" style={{ marginTop: 16 }}>{error}</div>}
    </>
  );
}