// Verification score as plain text, e.g. "100% verified".
export default function ScoreBadge({ score }) {
  if (score === null || score === undefined) return null;
  return <span className="meta">{score}% verified</span>;
}