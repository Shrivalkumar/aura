import { useState } from "react";
import { Link, useParams } from "react-router";
import { ArrowLeft, Monitor } from "lucide-react";
import { useTask } from "../hooks/useApi";
import { useEvents } from "../features/events/EventProvider";
import { Timeline } from "../features/tasks/Timeline";
import { PlanView } from "../features/tasks/PlanView";
import { ResultPanel } from "../features/tasks/ResultPanel";
import { TaskControls } from "../features/tasks/TaskControls";
import { LiveScreen } from "../features/live/LiveScreen";
import { TaskTable } from "../features/tasks/TaskTable";
import { Card, CardBody, CardHeader, KV } from "../components/Card";
import { StatusPill, Badge } from "../components/Badge";
import { ErrorState, LoadingState, EmptyState } from "../components/States";
import { RelativeTime } from "../components/RelativeTime";
import { JsonView } from "../components/JsonView";
import { Tabs } from "../components/Tabs";
import { elapsed, formatDuration } from "../lib/format";
import { arr, shortId } from "../lib/safe";
import { TERMINAL_TASK_STATUSES, type Checkpoint, type Step, type Task } from "../types/api";

type SideTab = "plan" | "details" | "children";

export function TaskPage() {
  const { id } = useParams();
  const { stream } = useEvents();
  const q = useTask(id, stream.state === "open");
  const [pinned, setPinned] = useState<string | null>(null);
  const [tab, setTab] = useState<SideTab>("plan");

  if (q.isLoading) return <LoadingState label="Loading task…" />;
  if (!q.data) {
    return (
      <div>
        <BackLink />
        <ErrorState error={q.error} title={q.error ? undefined : "Task not found"} onRetry={() => void q.refetch()} />
      </div>
    );
  }

  const t = q.data;
  const steps = arr<Step>(t.steps);
  const checkpoints = arr<Checkpoint>(t.checkpoints);
  const children = arr<Task>(t.children);
  const live = !TERMINAL_TASK_STATUSES.includes(t.status);
  const failedSteps = steps.filter((s) => s.status === "failed").length;
  const retries = steps.filter((s) => (s.attempt ?? 1) > 1).length;
  const subtasks = arr(t.plan?.subtasks);
  const done = subtasks.filter((s) => s.status === "done").length;

  return (
    <div className="space-y-4">
      <BackLink />
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <div className="mb-1.5 flex flex-wrap items-center gap-2">
            <StatusPill status={t.status} />
            <span className="font-mono text-[11px] text-subtle" title={t.id}>
              {t.id}
            </span>
            {t.parent_id && (
              <Link to={`/tasks/${t.parent_id}`} className="font-mono text-[11px] text-accent hover:underline">
                ↑ parent {shortId(t.parent_id)}
              </Link>
            )}
            {q.error ? <Badge tone="warn">refresh failed — showing cached data</Badge> : null}
          </div>
          <h1 className="text-lg leading-snug font-semibold tracking-tight text-fg">{t.objective || "(no objective)"}</h1>
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted">
            <span>
              role <span className="font-mono text-fg">{t.agent_role || "—"}</span>
            </span>
            <span>
              env <span className="font-mono text-fg">{t.options?.environment ?? "browser"}</span>
            </span>
            <span>
              steps <span className="font-mono text-fg">{t.step_count ?? steps.length}</span>
              {t.options?.max_steps ? <span className="font-mono">/{t.options.max_steps}</span> : null}
            </span>
            <span>
              replans <span className="font-mono text-fg">{t.replan_count ?? 0}</span>
            </span>
            {retries > 0 && (
              <span>
                retried steps <span className="font-mono text-orange">{retries}</span>
              </span>
            )}
            {failedSteps > 0 && (
              <span>
                failed steps <span className="font-mono text-danger">{failedSteps}</span>
              </span>
            )}
            {subtasks.length > 0 && (
              <span>
                subtasks <span className="font-mono text-fg">{done}/{subtasks.length}</span>
              </span>
            )}
            <span>
              duration <span className="font-mono text-fg">{formatDuration(elapsed(t.started_at, t.finished_at))}</span>
            </span>
            <span>
              created <RelativeTime ts={t.created_at} className="text-fg" />
            </span>
          </div>
        </div>
        <div className="flex flex-col items-end gap-2">
          <TaskControls task={t} />
          <Link to={`/live/${t.id}`} className="inline-flex items-center gap-1 text-xs text-accent hover:underline">
            <Monitor className="size-3.5" aria-hidden /> Open live view
          </Link>
        </div>
      </div>

      {t.error && (
        <div role="alert" className="rounded-lg border border-danger/40 bg-danger-soft px-4 py-2.5">
          <p className="text-xs font-semibold text-danger">
            Task error <span className="font-mono font-normal">[{t.error.code ?? "error"}]</span>
          </p>
          <p className="mt-0.5 text-xs text-fg">{t.error.message}</p>
          {t.error.details && Object.keys(t.error.details).length > 0 && (
            <JsonView className="mt-2" value={t.error.details} label="Details" collapsible defaultOpen={false} />
          )}
        </div>
      )}
      {t.result && <ResultPanel result={t.result} />}

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_380px] xl:grid-cols-[minmax(0,1fr)_440px]">
        <Card className="min-w-0">
          <CardHeader
            title="Execution timeline"
            description={live ? (stream.state === "open" ? "Updating live" : "Live stream offline — polling every 3s") : `${steps.length} steps`}
          />
          <CardBody>
            <Timeline steps={steps} plan={t.plan} live={live} onShowScreenshot={setPinned} />
          </CardBody>
        </Card>
        <div className="min-w-0 space-y-4">
          <LiveScreen task={t} pinnedId={pinned} onClearPin={() => setPinned(null)} compact />
          <Card>
            <Tabs<SideTab>
              ariaLabel="Task inspector"
              className="px-2"
              value={tab}
              onChange={setTab}
              items={[
                { key: "plan", label: "Plan", count: subtasks.length || undefined },
                { key: "details", label: "Checkpoints & options", count: checkpoints.length || undefined },
                { key: "children", label: "Delegated", count: children.length || undefined },
              ]}
            />
            <div role="tabpanel" className="p-4">
              {tab === "plan" && <PlanView plan={t.plan} />}
              {tab === "details" && (
                <div className="space-y-4">
                  <KV
                    items={[
                      ["Started", <RelativeTime ts={t.started_at} />],
                      ["Finished", <RelativeTime ts={t.finished_at} />],
                      ["Updated", <RelativeTime ts={t.updated_at} />],
                    ]}
                  />
                  <JsonView value={t.options ?? {}} label="Options" />
                  <div>
                    <p className="mb-1 text-xs text-muted">Checkpoints</p>
                    {checkpoints.length === 0 ? (
                      <p className="text-xs text-subtle">No checkpoints recorded.</p>
                    ) : (
                      <ul className="divide-y divide-line rounded-md border border-line">
                        {checkpoints.map((c) => (
                          <li key={c.id} className="flex justify-between px-3 py-1.5 text-xs">
                            <span>
                              after step <span className="font-mono text-fg">#{c.step_index}</span>
                            </span>
                            <span className="text-muted">
                              <RelativeTime ts={c.created_at} />
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                    {t.status === "interrupted" && checkpoints.length > 0 && (
                      <p className="mt-1.5 text-[11px] text-muted">Resume continues from the latest checkpoint.</p>
                    )}
                  </div>
                </div>
              )}
              {tab === "children" &&
                (children.length === 0 ? (
                  <EmptyState title="No delegated tasks" description="Sub-agents spawned by this task appear here." />
                ) : (
                  <div className="-mx-4 -my-4">
                    <TaskTable tasks={children} showEnv={false} />
                  </div>
                ))}
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}

function BackLink() {
  return (
    <Link to="/" className="inline-flex items-center gap-1 text-xs text-muted hover:text-fg">
      <ArrowLeft className="size-3.5" aria-hidden /> Command Center
    </Link>
  );
}
