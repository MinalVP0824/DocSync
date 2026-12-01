import { useEffect, useState } from "react";

// Mermaid is a big library, so it is loaded only the first time a page
// actually contains a diagram (keeps the home page fast).
let mermaidPromise = null;
let renderCount = 0;

// Finished diagrams, keyed by their code. A diagram is drawn once and reused,
// even if the component is recreated (tab switch, re-render, etc).
const svgCache = new Map();

// Mermaid can clash when two diagrams render at the same moment,
// so renders are queued and run one after another.
let renderQueue = Promise.resolve();

function loadMermaid() {
  if (!mermaidPromise) {
    mermaidPromise = import("mermaid").then(({ default: mermaid }) => {
      mermaid.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        theme: "base",
        fontFamily: "Manrope, sans-serif",
        themeVariables: {
          // Monochrome to match the Graphite theme
          background: "transparent",
          fontSize: "14px",
          primaryColor: "#1a1a1a",
          primaryTextColor: "#ededed",
          primaryBorderColor: "#6b6b6b",
          secondaryColor: "#141414",
          tertiaryColor: "#0f0f0f",
          lineColor: "#9a9a9a",
          textColor: "#d4d4d4",
          mainBkg: "#1a1a1a",
          nodeBorder: "#6b6b6b",
          clusterBkg: "#111111",
          clusterBorder: "#3a3a3a",
          edgeLabelBackground: "#111111",
          actorBkg: "#1a1a1a",
          actorBorder: "#6b6b6b",
          actorTextColor: "#ededed",
          actorLineColor: "#4a4a4a",
          signalColor: "#bdbdbd",
          signalTextColor: "#ededed",
          labelBoxBkgColor: "#1a1a1a",
          labelBoxBorderColor: "#6b6b6b",
          labelTextColor: "#ededed",
          noteBkgColor: "#222222",
          noteTextColor: "#ededed",
          noteBorderColor: "#555555",
        },
      });
      return mermaid;
    });
  }
  return mermaidPromise;
}

// Draws a diagram (or returns the cached one). Returns a promise with the SVG text.
function renderDiagram(code) {
  if (svgCache.has(code)) return Promise.resolve(svgCache.get(code));

  const job = renderQueue.then(async () => {
    if (svgCache.has(code)) return svgCache.get(code);   // drawn while waiting in the queue
    const mermaid = await loadMermaid();
    const id = `mmd-${++renderCount}`;
    try {
      const { svg } = await mermaid.render(id, code);
      svgCache.set(code, svg);
      return svg;
    } catch (err) {
      document.getElementById("d" + id)?.remove();   // clean up mermaid's leftover error box
      throw err;
    }
  });

  renderQueue = job.catch(() => {});   // a failed diagram must not block the next ones
  return job;
}

// Draws one Mermaid diagram. If the diagram code is broken, shows the code instead.
export default function Mermaid({ code }) {
  const [result, setResult] = useState({ code: null, svg: "", failed: false });

  useEffect(() => {
    if (svgCache.has(code)) return;   // already drawn - nothing to do
    let active = true;
    renderDiagram(code)
      .then((svg) => {
        if (active) setResult({ code, svg, failed: false });
      })
      .catch(() => {
        if (active) setResult({ code, svg: "", failed: true });
      });
    return () => {
      active = false;
    };
  }, [code]);

  const cached = svgCache.get(code);
  const svg = cached || (result.code === code ? result.svg : "");
  const failed = !cached && result.code === code && result.failed;

  if (failed) {
    return (
      <pre className="code-block">
        <code>{code}</code>
      </pre>
    );
  }
  if (!svg) return <div className="mermaid-box mermaid-loading">Drawing diagram...</div>;
  return <div className="mermaid-box" dangerouslySetInnerHTML={{ __html: svg }} />;
}