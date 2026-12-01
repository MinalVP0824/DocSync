import { memo, useMemo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeSlug from "rehype-slug";
import GithubSlugger from "github-slugger";
import Mermaid from "./Mermaid.jsx";

const FENCE = "`".repeat(3);   // markdown code fence (written this way so it copies safely)

// Plugins are created once (new arrays every render would make the document re-render)
const REMARK_PLUGINS = [remarkGfm];
const REHYPE_PLUGINS = [rehypeSlug];

// Headings for the "On this page" outline. Ids are made with the same slugger that
// rehype-slug uses, so clicking an outline item finds the right heading.
export function extractHeadings(markdown, levels = [2, 3]) {
  const slugger = new GithubSlugger();
  const headings = [];
  let inCode = false;

  for (const line of markdown.split("\n")) {
    if (line.trim().startsWith(FENCE)) {
      inCode = !inCode;
      continue;
    }
    if (inCode) continue;

    const match = line.match(/^(#{1,6})\s+(.+?)\s*#*\s*$/);
    if (!match) continue;

    const level = match[1].length;
    const text = match[2]
      .replace(/`/g, "")                              // inline code marks
      .replace(/\*\*|__/g, "")                        // bold marks
      .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")        // [text](link) -> text
      .trim();
    const id = slugger.slug(text);                    // every heading counts, like rehype-slug
    if (levels.includes(level)) headings.push({ level, text, id });
  }
  return headings;
}

// Code blocks: mermaid blocks become diagrams, others stay code.
// Defined outside the component so React always sees the same component.
function CodeBlock({ children }) {
  const child = Array.isArray(children) ? children[0] : children;
  const className = child?.props?.className || "";
  if (className.includes("language-mermaid")) {
    return <Mermaid code={String(child.props.children).replace(/\n$/, "")} />;
  }
  return <pre className="code-block">{children}</pre>;
}

// Wide tables scroll sideways instead of breaking the layout
function TableWrap({ children }) {
  return (
    <div className="table-wrap">
      <table>{children}</table>
    </div>
  );
}

// Renders a markdown document in the Graphite style.
// onDocLink(fileName) is called when a link points to another doc (e.g. "API.md").
function Markdown({ content, onDocLink }) {
  // The renderers are built once (and again only if onDocLink changes).
  // Rebuilding them on every render made React throw away the drawn diagrams.
  const components = useMemo(
    () => ({
      pre: CodeBlock,
      table: TableWrap,

      // Links: in-page anchors scroll, doc links switch tabs, others open a new tab
      a({ href = "", children }) {
        if (href.startsWith("#")) {
          return (
            <a
              href={href}
              onClick={(e) => {
                e.preventDefault();
                document
                  .getElementById(decodeURIComponent(href.slice(1)))
                  ?.scrollIntoView({ behavior: "smooth" });
              }}
            >
              {children}
            </a>
          );
        }
        if (onDocLink && /^[\w.-]+\.md$/i.test(href)) {
          return (
            <a
              href={href}
              onClick={(e) => {
                e.preventDefault();
                onDocLink(href);
              }}
            >
              {children}
            </a>
          );
        }
        return (
          <a href={href} target="_blank" rel="noreferrer">
            {children}
          </a>
        );
      },
    }),
    [onDocLink]
  );

  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={REMARK_PLUGINS}
        rehypePlugins={REHYPE_PLUGINS}
        components={components}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}

// memo: the document only re-renders when its content (or link handler) changes,
// not every time the page scrolls and the outline highlight moves.
export default memo(Markdown);