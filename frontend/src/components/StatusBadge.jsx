const LABELS = { queued: "Queued", running: "Running", done: "Done", failed: "Failed" };

// Quiet status: a tiny dot + plain text.
//   done = filled dot, running = pulsing dot, queued / failed = hollow dot
export default function StatusBadge({ status }) {
  if (!status) return null;
  return (
    <span className={`status status-${status}`}>
      <span className="status-dot" />
      {LABELS[status] || status}
    </span>
  );
}