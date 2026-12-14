import { useEffect, useState } from "react";
import { formatAbsolute, formatRelative, parseTs } from "../lib/format";

/** Relative timestamp that re-renders every 30s; absolute time on hover. */
export function RelativeTime({ ts, className }: { ts: string | null | undefined; className?: string }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 30_000);
    return () => clearInterval(t);
  }, []);
  const d = parseTs(ts);
  if (!d) return <span className={className}>—</span>;
  return (
    <time dateTime={d.toISOString()} title={formatAbsolute(ts)} className={className}>
      {formatRelative(ts)}
    </time>
  );
}
