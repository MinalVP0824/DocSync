// Every call to the DocSync backend lives here.
// URLs are relative ("/api/...") - Vite's proxy forwards them to FastAPI on :8000.

async function request(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });

  let data = null;
  try {
    data = await response.json();
  } catch {
    // empty or non-JSON body
  }

  if (!response.ok) {
    // FastAPI puts error messages in "detail"
    const detail = data && data.detail ? data.detail : `${response.status} ${response.statusText}`;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

export const api = {
  health: () => request("/api/health"),
  listRepos: () => request("/api/repos"),
  getRepo: (repoId) => request(`/api/repos/${repoId}`),
  getRepoDocs: (repoId) => request(`/api/repos/${repoId}/docs`),
  getDocHistory: (repoId, docType) => request(`/api/repos/${repoId}/docs/${docType}/history`),
  getDocVersion: (versionId) => request(`/api/docs/${versionId}`),
  startRun: (url, limit) =>
    request("/api/runs", {
      method: "POST",
      body: JSON.stringify({ url, limit: limit || null }),
    }),
  getRun: (runId) => request(`/api/runs/${runId}`),
  getRunLogs: (runId, after = 0) => request(`/api/runs/${runId}/logs?after=${after}`),

  // GitHub login (Step 20)
  me: () => request("/api/auth/me"),
  logout: () => request("/api/auth/logout", { method: "POST" }),
  githubRepos: () => request("/api/github/repos"),

  // Commit watcher (Step 21)
  setWatch: (repoId, watch) =>
    request(`/api/repos/${repoId}/watch`, {
      method: "POST",
      body: JSON.stringify({ watch }),
    }),
  checkRepo: (repoId) => request(`/api/repos/${repoId}/check`, { method: "POST" }),

  // Update history + diffs (Step 22)
  getChanges: (repoId) => request(`/api/repos/${repoId}/changes`),
  getDocDiff: (versionId) => request(`/api/docs/${versionId}/diff`),

  // Pull requests (Step 23)
  prTarget: (repoId) => request(`/api/repos/${repoId}/pr-target`),
  createPullRequest: (repoId, docs, layout) =>
    request(`/api/repos/${repoId}/pull-request`, {
      method: "POST",
      body: JSON.stringify({ docs, layout }),
    }),
};

// Sign-in is a full page visit (the browser goes to GitHub and comes back), not a fetch
export const GITHUB_LOGIN_URL = "/api/auth/github/login";

// Sign-in link that comes back to a given page afterwards, e.g. loginUrl("/repos/3")
export function loginUrl(next) {
  return next ? `${GITHUB_LOGIN_URL}?next=${encodeURIComponent(next)}` : GITHUB_LOGIN_URL;
}

// WebSocket address for live run logs (also goes through the Vite proxy)
export function runSocketUrl(runId) {
  const protocol = window.location.protocol === "https:" ? "wss" : "ws";
  return `${protocol}://${window.location.host}/ws/runs/${runId}`;
}