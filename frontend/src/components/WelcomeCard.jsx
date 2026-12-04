import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, loginUrl } from "../api.js";
import { useAuth } from "../useAuth.js";
import "./WelcomeCard.css";

// Two public repos that show off different sides of DocSync
const SAMPLES = [
  {
    url: "https://github.com/miguelgrinberg/microblog",
    name: "miguelgrinberg/microblog",
    meta: "Flask web app",
    shows: "Routes, models and a REST API - see the API reference and the verifier at work.",
  },
  {
    url: "https://github.com/pallets/itsdangerous",
    name: "pallets/itsdangerous",
    meta: "Python library",
    shows: "No web routes - the planner switches to library mode and documents the public functions.",
  },
];
const SAMPLE_LIMIT = 10;   // small first run: about a minute, light on the laptop

// Shown on the dashboard while the visitor hasn't documented anything yet
export default function WelcomeCard() {
  const navigate = useNavigate();
  const auth = useAuth();
  const [starting, setStarting] = useState("");
  const [error, setError] = useState("");

  async function trySample(sample) {
    setStarting(sample.url);
    setError("");
    try {
      const run = await api.startRun(sample.url, SAMPLE_LIMIT);
      navigate(`/runs/${run.id}`);
    } catch (e) {
      setError(e.message);
      setStarting("");
    }
  }

  let note = null;
  if (auth?.signed_in) {
    note = "Or pick one of your own repositories above.";
  } else if (auth?.configured) {
    note = (
      <>
        Repos you document without signing in are kept in this browser.{" "}
        <a href={loginUrl("/dashboard")}>Sign in with GitHub</a> to keep them and use private repos.
      </>
    );
  }

  return (
    <div className="welcome">
      <div className="welcome-kicker">Welcome to DocSync</div>
      <h2 className="welcome-title">Document your first repository</h2>
      <p className="welcome-text">
        Paste any GitHub URL above, or start with a sample. With a small file limit a run takes
        about a minute, and you can watch every agent work live.
      </p>

      <div className="welcome-samples">
        {SAMPLES.map((sample) => (
          <div className="welcome-sample" key={sample.url}>
            <div className="welcome-sample-name">{sample.name}</div>
            <div className="welcome-sample-meta">{sample.meta}</div>
            <p className="welcome-sample-shows">{sample.shows}</p>
            <button className="btn" onClick={() => trySample(sample)} disabled={Boolean(starting)}>
              {starting === sample.url ? "Starting..." : `Try it (${SAMPLE_LIMIT} files)`}
            </button>
          </div>
        ))}
      </div>

      {error && <div className="error-box">{error}</div>}
      {note && <p className="welcome-note">{note}</p>}
    </div>
  );
}