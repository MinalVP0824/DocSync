import { useEffect, useRef, useState } from "react";

// The interactive pieces of the landing page.
// The numbers come from DocSync's real runs (microblog, EV-Quantum-Charging).

const REDUCED_MOTION =
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const FINE_POINTER = typeof window !== "undefined" && window.matchMedia?.("(pointer: fine)").matches;
const HAS_OBSERVER = typeof window !== "undefined" && "IntersectionObserver" in window;

// true once the element has scrolled into view (stays true)
export function useInView(ref, threshold = 0.25) {
  const [seen, setSeen] = useState(!HAS_OBSERVER);
  useEffect(() => {
    if (seen || !ref.current) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setSeen(true);
          observer.disconnect();
        }
      },
      { threshold }
    );
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [ref, seen, threshold]);
  return seen;
}

// Fades + slides its content in the first time it scrolls into view
export function Reveal({ as: Tag = "div", className = "", delay = 0, children, ...rest }) {
  const ref = useRef(null);
  const seen = useInView(ref, 0.12);
  const shown = seen || REDUCED_MOTION;
  return (
    <Tag
      ref={ref}
      className={`reveal ${shown ? "in" : ""} ${className}`}
      style={delay ? { transitionDelay: `${delay}ms` } : undefined}
      {...rest}
    >
      {children}
    </Tag>
  );
}

// Tilts its content a few degrees towards the cursor (3D). Off on touch / reduced motion.
export function TiltCard({ children, max = 5 }) {
  const ref = useRef(null);
  const enabled = FINE_POINTER && !REDUCED_MOTION;

  function onMove(e) {
    if (!enabled) return;
    const el = ref.current;
    const rect = el.getBoundingClientRect();
    const x = (e.clientX - rect.left) / rect.width - 0.5;
    const y = (e.clientY - rect.top) / rect.height - 0.5;
    el.style.transform = `perspective(1100px) rotateY(${x * max}deg) rotateX(${-y * max}deg)`;
  }

  function onLeave() {
    if (ref.current) ref.current.style.transform = "";
  }

  return (
    <div className="tilt" ref={ref} onMouseMove={onMove} onMouseLeave={onLeave}>
      {children}
    </div>
  );
}

// Small line icons (inline SVG - no icon library needed)
const ICON_PATHS = {
  check: (
    <>
      <circle cx="12" cy="12" r="9" />
      <polyline points="8 12.5 11 15.5 16.5 9.5" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 12a8 8 0 1 1-2.34-5.66" />
      <polyline points="20 4 20 9 15 9" />
    </>
  ),
  pr: (
    <>
      <circle cx="6" cy="6" r="2.2" />
      <circle cx="6" cy="18" r="2.2" />
      <circle cx="18" cy="18" r="2.2" />
      <line x1="6" y1="8.2" x2="6" y2="15.8" />
      <path d="M18 15.8V10a3 3 0 0 0-3-3h-4" />
      <polyline points="13 4.5 10.5 7 13 9.5" />
    </>
  ),
  diagram: (
    <>
      <rect x="3" y="4" width="7" height="5" rx="1.2" />
      <rect x="14" y="4" width="7" height="5" rx="1.2" />
      <rect x="8.5" y="15" width="7" height="5" rx="1.2" />
      <path d="M6.5 9v3h11V9M12 12v3" />
    </>
  ),
  lock: (
    <>
      <rect x="5" y="11" width="14" height="9" rx="2" />
      <path d="M8 11V8a4 4 0 0 1 8 0v3" />
    </>
  ),
  terminal: (
    <>
      <polyline points="5 8 9 12 5 16" />
      <line x1="12" y1="16" x2="19" y2="16" />
      <rect x="2.5" y="3.5" width="19" height="17" rx="2.5" />
    </>
  ),
};

function Icon({ name }) {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
         strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {ICON_PATHS[name]}
    </svg>
  );
}

/* ---------------- Feature cards (glowing border follows the cursor) ---------------- */
const FEATURES = [
  ["check", "Verified, not guessed", "Every file, route, parameter and setting in the docs is checked against the code."],
  ["refresh", "Updates on every commit", "Watches your repo and rewrites only the documents a commit affects."],
  ["pr", "Ships as a pull request", "One click opens a PR that puts the docs straight into your repo."],
  ["diagram", "Live diagrams", "Architecture diagrams drawn from the real import graph, rendered with Mermaid."],
  ["lock", "Private repos", "Sign in with GitHub. Your token stays on the server, never in the browser."],
  ["terminal", "Watch the agents work", "A live terminal streams every step, and you can stop a run at any time."],
];

export function FeatureCards() {
  function onMove(e) {
    const card = e.currentTarget;
    const rect = card.getBoundingClientRect();
    card.style.setProperty("--mx", `${e.clientX - rect.left}px`);
    card.style.setProperty("--my", `${e.clientY - rect.top}px`);
  }

  return (
    <div className="feature-grid">
      {FEATURES.map(([icon, title, text], i) => (
        <Reveal className="feature-card" key={title} delay={i * 70} onMouseMove={onMove}>
          <div className="feature-inner">
            <div className="feature-icon">
              <Icon name={icon} />
            </div>
            <div className="feature-title">{title}</div>
            <p className="feature-text">{text}</p>
          </div>
        </Reveal>
      ))}
    </div>
  );
}

/* ---------------- Stat cards (count up when visible) ---------------- */
const STATS = [
  [8, "", "agents in the pipeline"],
  [115, "", "checks on microblog"],
  [100, "%", "verified after the fixer"],
  [0, "", "LLM calls when nothing changed"],
];

function CountUp({ to, suffix, start }) {
  const [value, setValue] = useState(REDUCED_MOTION ? to : 0);
  useEffect(() => {
    if (!start || REDUCED_MOTION) return;
    let frame;
    const t0 = performance.now();
    const tick = (t) => {
      const p = Math.min(1, (t - t0) / 1300);
      setValue(Math.round(to * (1 - Math.pow(1 - p, 3))));
      if (p < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [start, to]);
  return (
    <>
      {value}
      {suffix}
    </>
  );
}

export function StatCards() {
  const ref = useRef(null);
  const seen = useInView(ref, 0.4);
  return (
    <div className="stat-grid" ref={ref}>
      {STATS.map(([to, suffix, label]) => (
        <div className="stat-card" key={label}>
          <div className="stat-number">
            <CountUp to={to} suffix={suffix} start={seen} />
          </div>
          <div className="stat-label">{label}</div>
        </div>
      ))}
    </div>
  );
}

/* ---------------- "Built with" marquee ---------------- */
const STACK = [
  "LangGraph", "Groq", "gpt-oss-120b", "FastAPI", "React", "Vite", "ChromaDB", "nomic-embed-text",
  "Ollama", "SQLite", "SQLModel", "Mermaid", "GitPython", "Python AST", "WebSockets",
];

export function TechMarquee() {
  const items = [...STACK, ...STACK];   // twice, so the loop is seamless
  return (
    <div className="marquee" aria-label={`Built with ${STACK.join(", ")}`}>
      <div className="marquee-track">
        {items.map((name, i) => (
          <span key={i} aria-hidden={i >= STACK.length}>
            {name} <b>/</b>
          </span>
        ))}
      </div>
    </div>
  );
}

/* ---------------- 1. Agent pipeline player ---------------- */
const AGENTS = [
  { name: "Scanner", tag: "scanner", line: "53 code files, main language Python", what: "Clones the repo and maps every file." },
  { name: "Parser", tag: "parser", line: "routes, functions and classes extracted", what: "Reads the code with Python's AST (and regex for JavaScript)." },
  { name: "Summarizer", tag: "summarizer", line: "[53/53] app/main/routes.py - cached", what: "Summarises every file. Results are cached by content hash." },
  { name: "Code index", tag: "indexer", line: "code chunks embedded for search", what: "Builds semantic code search with ChromaDB." },
  { name: "Hierarchy", tag: "hierarchy", line: "modules + project overview", what: "Files roll up into modules, modules into the whole project." },
  { name: "Planner", tag: "planner", line: "queue = [architecture, api_reference, readme]", what: "Decides which documents this repo actually needs." },
  { name: "Writers", tag: "api_writer", line: "26 endpoints documented", what: "Write the README, Architecture (with diagrams) and API reference." },
  { name: "Verifier", tag: "verifier", line: "score 94% -> fixer -> 100%", what: "Checks every claim against the code and sends mistakes back to be fixed." },
];

export function PipelinePlayer() {
  const boxRef = useRef(null);
  const visible = useInView(boxRef);
  const [step, setStep] = useState(-1);
  const [lines, setLines] = useState([]);
  const [paused, setPaused] = useState(null);   // index of the agent clicked
  const [round, setRound] = useState(0);

  // Advance one agent every 1.1 s once the player is on screen
  useEffect(() => {
    if (!visible || paused !== null || step >= AGENTS.length - 1) return;
    const timer = setTimeout(() => {
      const next = step + 1;
      setStep(next);
      setLines((old) => [...old, { ...AGENTS[next], key: `${round}-${next}` }].slice(-4));
    }, step < 0 ? 400 : 1100);
    return () => clearTimeout(timer);
  }, [visible, step, paused, round]);

  function replay() {
    setPaused(null);
    setLines([]);
    setStep(-1);
    setRound((r) => r + 1);
  }

  const current = paused ?? step;
  const finished = paused === null && step === AGENTS.length - 1;
  let note = "Auto-playing / click an agent to pause";
  if (paused !== null) note = `${AGENTS[paused].name}: ${AGENTS[paused].what}`;
  else if (finished) note = "Done - every document checked against the code.";

  return (
    <div className="demo" ref={boxRef}>
      <div className="pipe-nodes">
        {AGENTS.map((agent, i) => (
          <button
            key={agent.name}
            className={`pipe-node ${i < current ? "done" : ""} ${i === current ? "active" : ""}`}
            onClick={() => setPaused(i)}
          >
            {agent.name}
          </button>
        ))}
      </div>
      <div className="demo-term">
        {lines.map((line) => (
          <div className="demo-line" key={line.key}>
            <span className="demo-agent">{line.tag}</span>
            {line.line}
          </div>
        ))}
        {!finished && <span className="term-caret" />}
      </div>
      <div className="demo-foot">
        <span className="demo-note">{note}</span>
        <button className="btn btn-ghost lp-small" onClick={replay}>
          Replay
        </button>
      </div>
    </div>
  );
}

/* ---------------- 2. Commit simulator ---------------- */
const SIM_DOCS = [
  ["readme", "README"],
  ["architecture", "Architecture"],
  ["api", "API"],
];
const COMMITS = [
  {
    label: "Add a route",
    file: "modified   app/api/users.py",
    change: "+ @bp.route('/users/<id>/followers')",
    impact: { api: "routes changed" },
    diff: [
      ["add", "### GET /api/users/<id>/followers"],
      ["add", "Returns the users following this user, paginated."],
    ],
  },
  {
    label: "Edit a test",
    file: "modified   tests/test_auth.py",
    change: "+ assert response.status_code == 302",
    impact: {},
    diff: [["note", "Nothing to regenerate - 0 LLM calls, the docs stay as they are."]],
  },
  {
    label: "Add a dependency",
    file: "modified   requirements.txt",
    change: "+ redis==5.0",
    impact: { readme: "setup file changed" },
    diff: [
      ["add", "pip install redis        # background jobs"],
      ["add", "REDIS_URL - connection string for the task queue"],
    ],
  },
  {
    label: "Move a module",
    file: "renamed    app/email.py -> app/mail/sender.py",
    change: "~ imports updated in 3 files",
    impact: { architecture: "file renamed, imports changed" },
    diff: [
      ["del", "app/email.py - sends password reset emails"],
      ["add", "app/mail/sender.py - sends password reset emails"],
    ],
  },
];

export function CommitSimulator() {
  const [active, setActive] = useState(null);
  const [phase, setPhase] = useState(0);   // 1 checking, 2 decided, 3 diff shown
  const [round, setRound] = useState(0);

  useEffect(() => {
    if (active === null) return;
    const decide = setTimeout(() => setPhase(2), 700);
    const diff = setTimeout(() => setPhase(3), 1300);
    return () => {
      clearTimeout(decide);
      clearTimeout(diff);
    };
  }, [active, round]);

  function choose(index) {
    setActive(index);
    setPhase(1);
    setRound((r) => r + 1);
  }

  const commit = active !== null ? COMMITS[active] : null;
  const regen = commit ? SIM_DOCS.filter(([key]) => commit.impact[key]).map(([, name]) => name) : [];
  const keep = commit ? SIM_DOCS.filter(([key]) => !commit.impact[key]).map(([, name]) => name) : [];

  return (
    <div className="demo">
      <div className="commit-buttons">
        {COMMITS.map((c, i) => (
          <button key={c.label} className={`chip-btn ${i === active ? "on" : ""}`} onClick={() => choose(i)}>
            {c.label}
          </button>
        ))}
      </div>

      <div className="doc-cards">
        {SIM_DOCS.map(([key, name], i) => {
          let state = "idle";
          let text = "waiting for a commit";
          if (commit && phase < 2) {
            state = "checking";
            text = "checking...";
          } else if (commit) {
            state = commit.impact[key] ? "regen" : "keep";
            text = commit.impact[key] ? `regenerate / ${commit.impact[key]}` : "keep - not affected";
          }
          return (
            <div className={`sim-doc ${state}`} key={key} style={{ transitionDelay: `${i * 120}ms` }}>
              <div className="sim-doc-name">{name}</div>
              <div className="sim-doc-state">{text}</div>
            </div>
          );
        })}
      </div>

      <div className="demo-term">
        {!commit && <div className="demo-dim">Pick a commit above to see what the update agent does.</div>}
        {commit && (
          <div className="demo-line" key={`file-${round}`}>
            <span className="demo-agent">git diff</span>
            {commit.file} <span className="demo-dim">{commit.change}</span>
          </div>
        )}
        {commit && phase === 1 && <div className="demo-dim">update agent: comparing with the last documented commit...</div>}
        {commit && phase >= 2 && (
          <div className="demo-line" key={`decision-${round}`}>
            <span className="demo-agent">update</span>
            regenerate {regen.join(", ") || "nothing"}
            {keep.length > 0 && `; keep ${keep.join(", ")}`}
          </div>
        )}
        {commit &&
          phase >= 3 &&
          commit.diff.map(([type, text], i) => (
            <div className={`demo-line diff-${type}`} key={`diff-${round}-${i}`}>
              {type === "add" ? "+ " : type === "del" ? "- " : ""}
              {text}
            </div>
          ))}
      </div>
    </div>
  );
}

/* ---------------- 3. Verifier toggle ---------------- */
const CLAIMS = [
  ["POST /auth/login accepts remember_me", true],
  ["Reads SECRET_KEY and DATABASE_URL from the environment", true],
  ["GET /users/<id>/delete removes a user", false],
  ["Uses PostgreSQL by default", false],
  ["Passwords are hashed with werkzeug.security", true],
];

export function VerifierToggle() {
  const [verified, setVerified] = useState(false);
  return (
    <div className="demo">
      <div className="toggle-row">
        <button className={`chip-btn ${!verified ? "on" : ""}`} onClick={() => setVerified(false)}>
          Raw LLM draft
        </button>
        <button className={`chip-btn ${verified ? "on" : ""}`} onClick={() => setVerified(true)}>
          After the verifier
        </button>
      </div>
      <div className="claims">
        {CLAIMS.map(([text, ok], i) => {
          const state = !verified ? "unchecked" : ok ? "ok" : "bad";
          const label = !verified ? "unchecked" : ok ? "matches the code" : "not in the code - removed";
          return (
            <div className={`claim ${state}`} key={text} style={{ transitionDelay: `${i * 70}ms` }}>
              <span className="claim-text">{text}</span>
              <span className="claim-label">{label}</span>
            </div>
          );
        })}
      </div>
      <div className="demo-note" style={{ marginTop: 12 }}>
        {verified
          ? "3 of 5 claims hold. 2 hallucinations caught and sent back to be fixed."
          : "Looks confident. Nothing has been checked yet."}
      </div>
    </div>
  );
}

/* ---------------- 4. Mini docs viewer ---------------- */
const MINI_TABS = ["README", "Architecture", "API"];

export function MiniDocs() {
  const [tab, setTab] = useState("README");
  return (
    <div className="demo mini-docs">
      <div className="mini-tabs">
        {MINI_TABS.map((t) => (
          <button key={t} className={`mini-tab ${t === tab ? "on" : ""}`} onClick={() => setTab(t)}>
            {t}
          </button>
        ))}
      </div>
      <div className="mini-body" key={tab}>
        {tab === "README" && (
          <>
            <div className="mini-title">microblog</div>
            <p className="mini-text">
              A Flask microblogging app with users, followers, posts, search and translations.
            </p>
            <div className="demo-term mini-code">
              pip install -r requirements.txt
              <br />
              flask run
            </div>
          </>
        )}
        {tab === "Architecture" && (
          <>
            <div className="mini-flow">
              <span>routes</span>
              <i>→</i>
              <span>forms</span>
              <i>→</i>
              <span>models</span>
              <i>→</i>
              <span>SQLAlchemy</span>
            </div>
            <p className="mini-text center">Diagrams drawn from the real import graph, rendered with Mermaid.</p>
          </>
        )}
        {tab === "API" && (
          <>
            <div className="mini-endpoint">POST /auth/login</div>
            <p className="mini-text">Signs a user in. Form fields: username, password, remember_me.</p>
            <div className="demo-term mini-code">curl -X POST http://localhost:5000/auth/login -d "username=susan"</div>
          </>
        )}
      </div>
    </div>
  );
}

/* ---------------- 5. Bento grid (under the hood) ---------------- */
export function BentoGrid() {
  return (
    <div className="bento">
      <Reveal className="bento-card bento-tall">
        <div className="bento-label">Planner</div>
        <div className="bento-title">Decides what your repo needs</div>
        <p className="bento-text">
          No routes? No API reference. The planner reads routes, entry points and setup files
          before a single document is written.
        </p>
        <div className="bento-code">
          EV-Quantum-Charging
          <br />
          queue = [architecture, readme]
          <br />
          <span>api_reference skipped - no routes</span>
        </div>
      </Reveal>
      <Reveal className="bento-card" delay={80}>
        <div className="bento-label">Cache</div>
        <div className="bento-big">0 calls</div>
        <p className="bento-text">for files that haven't changed - summaries are keyed by content hash</p>
      </Reveal>
      <Reveal className="bento-card" delay={160}>
        <div className="bento-label">Diffs</div>
        <div className="bento-code small">
          <div className="diff-del">- SQLite by default</div>
          <div className="diff-add">+ PostgreSQL via DATABASE_URL</div>
        </div>
        <p className="bento-text">every new version, line by line</p>
      </Reveal>
      <Reveal className="bento-card bento-wide" delay={240}>
        <div className="bento-label">Verifier rounds</div>
        <div className="bento-rounds">
          94% <span>→ fixer →</span> 100%
        </div>
        <p className="bento-text">115 checks on microblog: files, routes, parameters, auth and example requests</p>
      </Reveal>
    </div>
  );
}