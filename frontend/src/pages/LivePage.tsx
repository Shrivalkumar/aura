import { Link, useNavigate, useParams } from "react-router";
import { useEffect } from "react";
import { useTask, useTasks } from "../hooks/useApi";
import { useEvents } from "../features/events/EventProvider";
import { LiveScreen } from "../features/live/LiveScreen";
import { TimelineStep } from "../features/tasks/Timeline";
import { PageHeader } from "../components/PageHeader";
import { Card, CardHeader } from "../components/Card";
import { StatusPill } from "../components/Badge";
import { EmptyState, ErrorState, LoadingState } from "../components/States";
import { arr } from "../lib/safe";
import { cn } from "../lib/cn";
import { TERMINAL_TASK_STATUSES, type Step, type Task } from "../types/api";

export function LivePage() {
  const { taskId } = useParams();
  const navigate = useNavigate();
  const { stream } = useEvents();
  const tasks = useTasks({ limit: 50 }, true);
  const items = arr<Task>(tasks.data?.items);
  const active = items.filter((t) => !TERMINAL_TASK_STATUSES.includes(t.status));

  // With no task selected, follow the most recent active task.
  const firstActiveId = active[0]?.id;
  useEffect(() => {
    if (!taskId && firstActiveId) navigate(`/live/${firstActiveId}`, { replace: true });
  }, [taskId, firstActiveId, navigate]);

  const q = useTask(taskId, stream.state === "open");
  const steps = arr<Step>(q.data?.steps);
  const recentSteps = steps.slice(-6).reverse();

  return (
    <div>
      <PageHeader title="Live computer view" description="The agent's latest screen, location and current action." />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_300px]">
        <div className="min-w-0 space-y-4">
          {!taskId ? (
            <Card>
              {tasks.isLoading ? (
                <LoadingState />
              ) : tasks.error && !tasks.data ? (
                <ErrorState error={tasks.error} onRetry={() => void tasks.refetch()} />
              ) : (
                <EmptyState
                  title="No task is running"
                  description="Start a task from the Command Center, or pick a past task on the right to review its screenshots."
                  action={
                    <Link to="/" className="text-xs text-accent hover:underline">
                      Go to Command Center
                    </Link>
                  }
                />
              )}
            </Card>
          ) : q.isLoading ? (
            <LoadingState />
          ) : !q.data ? (
            <Card>
              <ErrorState error={q.error} onRetry={() => void q.refetch()} />
            </Card>
          ) : (
            <>
              <div className="flex items-center gap-2">
                <StatusPill status={q.data.status} />
                <Link to={`/tasks/${q.data.id}`} className="min-w-0 truncate text-[13px] font-medium text-fg hover:text-accent">
                  {q.data.objective}
                </Link>
              </div>
              <LiveScreen task={q.data} />
              <Card>
                <CardHeader title="Latest steps" actions={<Link to={`/tasks/${q.data.id}`} className="text-xs text-accent hover:underline">Full timeline</Link>} />
                <div className="p-4">
                  {recentSteps.length === 0 ? (
                    <EmptyState title="No steps yet" />
                  ) : (
                    <ol className="relative space-y-2.5 before:absolute before:top-2 before:bottom-2 before:left-[13px] before:w-px before:bg-line">
                      {recentSteps.map((s) => (
                        <TimelineStep key={s.id} step={s} />
                      ))}
                    </ol>
                  )}
                </div>
              </Card>
            </>
          )}
        </div>
        <Card className="self-start">
          <CardHeader title="Tasks" description="Select a task to view" />
          {items.length === 0 ? (
            <EmptyState title="No tasks" />
          ) : (
            <ul className="max-h-[640px] divide-y divide-line overflow-y-auto">
              {items.map((t) => (
                <li key={t.id}>
                  <Link
                    to={`/live/${t.id}`}
                    aria-current={t.id === taskId ? "page" : undefined}
                    className={cn("block px-4 py-2 hover:bg-raised", t.id === taskId && "bg-raised")}
                  >
                    <div className="mb-0.5">
                      <StatusPill status={t.status} />
                    </div>
                    <p className="truncate text-xs text-fg">{t.objective}</p>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
