// Small helpers shared by several pages.

// The backend stores UTC times without a timezone marker.
// Without a marker, JavaScript would read them as LOCAL time (5:30 off in India),
// so we add "Z" (= UTC) when it's missing.
export function parseTime(iso) {
  if (!iso) return null;
  const hasZone = /([zZ]|[+-]\d\d:\d\d)$/.test(iso);
  return new Date(hasZone ? iso : iso + "Z");
}

export function timeAgo(iso) {
  const date = parseTime(iso);
  if (!date) return "-";
  const seconds = Math.floor((Date.now() - date.getTime()) / 1000);
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.floor(hours / 24);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}

export function shortCommit(sha) {
  return sha ? sha.slice(0, 7) : "-";
}

export const DOC_LABELS = {
  readme: "README",
  architecture: "Architecture",
  api_reference: "API Reference",
  verification: "Verification report",
};