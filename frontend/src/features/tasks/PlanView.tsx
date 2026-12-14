import type { Plan, Subtask } from "../../types/api";
import { StatusPill } from "../../components/Badge";
import { EmptyState } from "../../components/States";
import { arr } from "../../lib/safe";

function Conditions({ label, items }: { label: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <div>
      <p className="text-[11px] text-subtle">{label}</p>
      <ul className="mt-0.5 list-disc space-y-0.5 pl-4 text-[11.5px] text-muted">
        {items.map((c, i) => (
          <li key={i}>{c}</li>
        ))}
      </ul>
    </div>
  );
}

function SubtaskRow({ s, titles }: { s: Subtask; titles: Record<string, string> }) {
  const deps = arr<string>(s.depends_on);
  return (
    <li className="rounded-md border border-line bg-surface px-3 py-2">
      <div className="flex items-start gap-2">
        <span className="mt-0.5 font-mono text-[10px] text-subtle">{s.id}</span>
        <div className="min-w-0 flex-1">
          <p className="text-xs font-medium text-fg">{s.title || "(untitled subtask)"}</p>
          {s.description && <p className="mt-0.5 text-[11.5px] text-muted">{s.description}</p>}
        </div>
        <StatusPill status={s.status} />
      </div>
      {(deps.length > 0 || s.assigned_agent || arr(s.preconditions).length > 0 || arr(s.postconditions).length > 0) && (
        <div className="mt-2 space-y-1.5 border-t border-line pt-2">
          <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted">
            {deps.length > 0 && (
              <span>
                depends on{" "}
                {deps.map((d) => (
                  <span key={d} className="mr-1 font-mono text-fg" title={titles[d]}>
                    {d}
                  </span>
                ))}
              </span>
            )}
            {s.assigned_agent && (
              <span>
                agent <span className="font-mono text-fg">{s.assigned_agent}</span>
              </span>
            )}
            {typeof s.max_steps === "number" && (
              <span>
                max steps <span className="font-mono text-fg">{s.max_steps}</span>
              </span>
            )}
          </div>
          <Conditions label="Preconditions" items={arr<string>(s.preconditions)} />
          <Conditions label="Postconditions" items={arr<string>(s.postconditions)} />
        </div>
      )}
    </li>
  );
}

export function PlanView({ plan }: { plan: Plan | null | undefined }) {
  if (!plan) return <EmptyState title="No plan yet" description="The planner has not produced a plan for this task." />;
  const subtasks = arr<Subtask>(plan.subtasks);
  const done = subtasks.filter((s) => s.status === "done").length;
  const failed = subtasks.filter((s) => s.status === "failed").length;
  const titles: Record<string, string> = {};
  subtasks.forEach((s) => (titles[s.id] = s.title));
  const pct = subtasks.length ? Math.round((done / subtasks.length) * 100) : 0;

  return (
    <div className="space-y-3">
      {plan.summary && <p className="text-xs leading-relaxed text-fg">{plan.summary}</p>}
      <div>
        <div className="mb-1 flex justify-between text-[11px] text-muted">
          <span>
            <span className="font-mono text-fg">{done}</span>/{subtasks.length} done
            {failed > 0 && <span className="text-danger"> · {failed} failed</span>}
          </span>
          <span className="font-mono">plan v{plan.version ?? 1}</span>
        </div>
        <div className="h-1 overflow-hidden rounded-full bg-raised" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="Plan progress">
          <div className="h-full bg-ok transition-[width]" style={{ width: `${pct}%` }} />
        </div>
      </div>
      <ol className="space-y-1.5">
        {subtasks.map((s) => (
          <SubtaskRow key={s.id} s={s} titles={titles} />
        ))}
      </ol>
      {arr(plan.assumptions).length > 0 && <Conditions label="Assumptions" items={arr<string>(plan.assumptions)} />}
      {arr(plan.missing_information).length > 0 && (
        <div className="rounded-md border border-warn/30 bg-warn-soft px-3 py-2">
          <Conditions label="Missing information" items={arr<string>(plan.missing_information)} />
        </div>
      )}
    </div>
  );
}
