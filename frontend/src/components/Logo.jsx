import { Link } from "react-router-dom";
import "./Logo.css";

// The DocSync mark: a D shaped like a page with a folded corner, with the S (sync) inside.
// Drawn with currentColor, so it takes the colour of whatever it sits in.
export function LogoMark({ size = 17 }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M8.5 3h2a9 9 0 0 1 0 18H4.5V7z" />
      <path d="M8.5 3v4h-4" />
      <path
        d="M13.8 9.4c-.6-1-1.6-1.6-2.9-1.6-1.6 0-2.8.9-2.8 2.2 0 2.9 5.9 1.6 5.9 4.4 0 1.4-1.3 2.3-3 2.3-1.3 0-2.5-.6-3.1-1.6"
        transform="translate(.4 .2)"
      />
    </svg>
  );
}

// Logo tile + "DocSync" wordmark, linking to the landing page
export function Brand() {
  return (
    <Link to="/" className="brand" aria-label="DocSync home">
      <span className="brand-logo">
        <LogoMark />
      </span>
      <span>
        Doc<span className="accent">Sync</span>
      </span>
    </Link>
  );
}