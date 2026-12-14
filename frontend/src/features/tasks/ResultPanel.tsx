import { CheckCircle2, CircleDashed, XCircle } from "lucide-react";
import type { TaskResult } from "../../types/api";
import { JsonView } from "../../components/JsonView";
import { arr } from "../../lib/safe";
import { cn } from "../../lib/cn";

/** Shows the outcome honestly: completed and incomplete items side by side. */
export function ResultPanel({ result }: { result: TaskResult }) {
  const completed = arr<string>(result.completed);
  const incomplete = arr<string>(result.incomplete);
  const ok = result.success === true;
  return (
    <section
      aria-label="Task result"
      className={cn("rounded-lg border", ok ? "border-ok/40 bg-ok-soft/40" : "border-danger/40 bg-danger-soft/40")}
    >
      <div className="flex items-start gap-2.5 px-4 py-3">
        {ok ? <CheckCircle2 className="mt-0.5 size-4 text-ok" aria-hidden /> : <XCircle className="mt-0.5 size-4 text-danger" aria-hidden />}
        <div className="min-w-0">
          <p className={cn("text-[13px] font-semibold", ok ? "text-ok" : "text-danger")}>
            {ok ? "Objective achieved" : "Objective not achieved"}
          </p>
          {result.summary && <p className="mt-0.5 text-xs leading-relaxed text-fg">{result.summary}</p>}
        </div>
      </div>
      {(completed.length > 0 || incomplete.length > 0) && (
        <div className="grid gap-px border-t border-line bg-line md:grid-cols-2">
          <div className="bg-surface px-4 py-2.5">
            <p className="mb-1 text-[11px] text-muted">Completed ({completed.length})</p>
            {completed.length === 0 ? (
              <p className="text-xs text-subtle">Nothing confirmed complete.</p>
            ) : (
              <ul className="space-y-1">
                {completed.map((c, i) => (
                  <li key={i} className="flex gap-1.5 text-xs text-fg">
                    <CheckCircle2 className="mt-0.5 size-3 shrink-0 text-ok" aria-hidden />
                    {c}
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="bg-surface px-4 py-2.5">
            <p className="mb-1 text-[11px] text-muted">Incomplete ({incomplete.length})</p>
            {incomplete.length === 0 ? (
              <p className="text-xs text-subtle">No outstanding items reported.</p>
            ) : (
              <ul className="space-y-1">
                {incomplete.map((c, i) => (
                  <li key={i} className="flex gap-1.5 text-xs text-fg">
                    <CircleDashed className="mt-0.5 size-3 shrink-0 text-warn" aria-hidden />
                    {c}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
      {result.verification && (
        <div className="border-t border-line px-4 py-2.5">
          <JsonView value={result.verification} label="Final verification" collapsible defaultOpen={false} />
        </div>
      )}
    </section>
  );
}
