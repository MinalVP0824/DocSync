import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../useAuth.js";
import UserMenu from "../components/UserMenu.jsx";
import {
  BentoGrid,
  CommitSimulator,
  FeatureCards,
  MiniDocs,
  PipelinePlayer,
  Reveal,
  StatCards,
  TiltCard,
  VerifierToggle,
} from "../components/landing/LandingDemos.jsx";
import "./LandingPage.css";

const WORDS = ["stays in sync", "verifies itself", "updates on every commit", "lands as a pull request"];
const REDUCED_MOTION =
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const SECTIONS = [
  ["pipeline", "How it works"],
  ["update", "Update agent"],
  ["verifier", "Verifier"],
  ["output", "Output"],
];

// Types each word letter by letter, then moves on to the next one
function useTypedWords(words) {
  const [index, setIndex] = useState(0);
  const [count, setCount] = useState(words[0].length);

  useEffect(() => {
    const timer = setInterval(() => {
      setIndex((i) => (i + 1) % words.length);
      setCount(REDUCED_MOTION ? 999 : 0);
    }, 2800);
    return () => clearInterval(timer);
  }, [words.length]);

  useEffect(() => {
    if (count >= words[index].length) return;
    const timer = setTimeout(() => setCount((c) => c + 1), 45);
    return () => clearTimeout(timer);
  }, [count, index, words]);

  return words[index].slice(0, count);
}

function scrollToSection(id) {
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}

export default function LandingPage() {
  const auth = useAuth();
  const signedIn = Boolean(auth?.signed_in);
  const pageRef = useRef(null);
  const typed = useTypedWords(WORDS);

  // One spotlight for the whole page: follows the cursor, no seams between sections.
  // It only moves two CSS variables - React doesn't re-render on mouse moves.
  useEffect(() => {
    const page = pageRef.current;
    const onMove = (e) => {
      page.style.setProperty("--x", `${e.clientX}px`);
      page.style.setProperty("--y", `${e.clientY}px`);
    };
    window.addEventListener("mousemove", onMove, { passive: true });
    return () => window.removeEventListener("mousemove", onMove);
  }, []);

  const primaryCta = signedIn ? (
    <Link to="/dashboard" className="btn">
      Open dashboard
    </Link>
  ) : (
    <Link to="/signin" className="btn">
      Sign in with GitHub
    </Link>
  );

  return (
    <div className="lp" ref={pageRef}>
      <div className="lp-spot" aria-hidden="true" />

      {/* Top bar */}
      <header className="lp-nav">
        <Link to="/" className="brand">
          <span className="brand-logo">D</span>
          <span>
            Doc<span className="accent">Sync</span>
          </span>
        </Link>
        <nav className="lp-links">
          {SECTIONS.map(([id, label]) => (
            <button key={id} onClick={() => scrollToSection(id)}>
              {label}
            </button>
          ))}
        </nav>
        <div className="lp-nav-right">
          {signedIn ? (
            <>
              <Link to="/dashboard" className="btn lp-small">
                Open dashboard
              </Link>
              <UserMenu />
            </>
          ) : (
            <>
              <Link to="/signin" className="lp-signin">
                Sign in
              </Link>
              <Link to="/dashboard" className="btn btn-ghost lp-small">
                Try it
              </Link>
            </>
          )}
        </div>
      </header>

      {/* Hero */}
      <section className="lp-hero">
        <div className="lp-kicker">Agentic documentation for GitHub repositories</div>
        <h1 className="lp-title">
          Documentation that
          <br />
          <span className="lp-typed">{typed}</span>
          <span className="lp-caret" />
        </h1>
        <p className="lp-sub">
          A team of AI agents reads your code, writes the docs, checks every claim against the
          source, and keeps everything current on every commit.
        </p>
        <div className="lp-ctas">
          {primaryCta}
          <Link to="/dashboard" className="btn btn-ghost">
            Try a public repo
          </Link>
        </div>
      </section>

      {/* At a glance: feature cards + stats */}
      <section className="lp-section lp-glance">
        <FeatureCards />
        <Reveal>
          <StatCards />
        </Reveal>
      </section>

      {/* 1. Pipeline */}
      <Reveal as="section" className="lp-section" id="pipeline">
        <div className="lp-section-head">
          <div className="lp-eyebrow">01 / How it works</div>
          <h2 className="lp-h2">
            Eight agents, <span className="accent">one pipeline</span>
          </h2>
          <p className="lp-lead">
            Each agent does one job and hands its results to the next. A LangGraph graph decides
            who runs when, and a planner picks which documents your repo actually needs.
          </p>
        </div>
        <TiltCard>
          <PipelinePlayer />
        </TiltCard>
      </Reveal>

      {/* 2. Update agent */}
      <Reveal as="section" className="lp-section" id="update">
        <div className="lp-section-head">
          <div className="lp-eyebrow">02 / Update agent</div>
          <h2 className="lp-h2">
            Push a commit. <span className="accent">Watch it think.</span>
          </h2>
          <p className="lp-lead">
            DocSync compares the new commit with the last one it documented and rewrites only the
            documents the change affects. Everything else is kept, with zero LLM calls.
          </p>
        </div>
        <TiltCard>
          <CommitSimulator />
        </TiltCard>
      </Reveal>

      {/* 3. Verifier */}
      <Reveal as="section" className="lp-section" id="verifier">
        <div className="lp-split">
          <div className="lp-section-head">
            <div className="lp-eyebrow">03 / Verifier</div>
            <h2 className="lp-h2">
              It checks <span className="accent">its own work</span>
            </h2>
            <p className="lp-lead">
              Language models sound sure even when they're wrong. DocSync's verifier checks every
              file, route, parameter and setting in the docs against the real code, and a fixer
              agent corrects what doesn't match.
            </p>
          </div>
          <TiltCard>
            <VerifierToggle />
          </TiltCard>
        </div>
      </Reveal>

      {/* 4. Output */}
      <Reveal as="section" className="lp-section" id="output">
        <div className="lp-split">
          <TiltCard>
            <MiniDocs />
          </TiltCard>
          <div className="lp-section-head">
            <div className="lp-eyebrow">04 / What you get</div>
            <h2 className="lp-h2">
              Docs you can <span className="accent">ship</span>
            </h2>
            <p className="lp-lead">
              A README, an architecture guide with live diagrams and a full API reference. Read
              them here, see what changed between versions, or open a pull request that puts them
              in your repo.
            </p>
          </div>
        </div>
      </Reveal>

      {/* 5. Under the hood */}
      <section className="lp-section">
        <Reveal className="lp-section-head">
          <div className="lp-eyebrow">05 / Under the hood</div>
          <h2 className="lp-h2">
            Small agents, <span className="accent">careful decisions</span>
          </h2>
        </Reveal>
        <BentoGrid />
      </section>

      {/* Final call to action */}
      <Reveal as="section" className="lp-final">
        <div className="lp-final-card">
          <h2 className="lp-h2">
            Stop writing docs <span className="accent">by hand</span>
          </h2>
          <p className="lp-lead">Point DocSync at a repository and watch the agents work.</p>
          <div className="lp-ctas">
            {primaryCta}
            <Link to="/dashboard" className="btn btn-ghost">
              Try a public repo
            </Link>
          </div>
        </div>
      </Reveal>

      <footer className="lp-footer">
        DocSync - documentation that stays <span className="accent">in sync</span> with your code
      </footer>
    </div>
  );
}