import { Link } from "react-router";
import { Monitor } from "lucide-react";
import { TaskComposer } from "../features/tasks/TaskComposer";
import { TaskTable } from "../features/tasks/TaskTable";
import { SystemSummary } from "../features/system/SystemSummary";
import { ActivityFeed } from "../features/system/ActivityFeed";
import { Card, CardHeader } from "../components/Card";
import { EmptyState, ErrorState, LoadingState } from "../components/States";
import { useTasks } from "../hooks/useApi";
import { arr } from "../lib/safe";
import { TERMINAL_TASK_STATUSES, type Task } from "../types/api";

export function CommandCenterPage() {
  const tasks = useTasks({ limit: 50 }, true);
  const items = arr<Task>(tasks.data?.items);
  const active = items.filter((t) => !TERMINAL_TASK_STATUSES.includes(t.status));
  const history = items.filter((t) => TERMINAL_TASK_STATUSES.includes(t.status)).slice(0, 20);

  const listBody = (list: Task[], empty: { title: string; description: string }) =>
    tasks.isLoading ? (
      <LoadingState />
    ) : tasks.error && !tasks.data ? (
      <ErrorState error={tasks.error} onRetry={() => void tasks.refetch()} />
    ) : list.length === 0 ? (
      <EmptyState title={empty.title} description={empty.description} />
    ) : (
      <TaskTable tasks={list} />
    );

  return (
    <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_340px] lg:grid-cols-[minmax(0,1fr)_300px]">
      <div className="min-w-0 space-y-5">
        <div>
          <h1 className="mb-3 text-lg font-semibold tracking-tight">What should AURA do?</h1>
          <TaskComposer />
        </div>
        <Card>
          <CardHeader
            title="Active tasks"
            description={active.length ? `${active.length} not yet finished` : undefined}
            actions={
              active[0] ? (
                <Link to={`/live/${active[0].id}`} className="inline-flex items-center gap-1 text-xs text-accent hover:underline">
                  <Monitor className="size-3.5" aria-hidden /> Watch live
                </Link>
              ) : null
            }
          />
          {listBody(active, { title: "No active tasks", description: "Start a task above. Running, paused and interrupted tasks show up here." })}
        </Card>
        <Card>
          <CardHeader title="Recent history" description={tasks.data ? `${tasks.data.total ?? items.length} tasks total` : undefined} />
          {listBody(history, { title: "No finished tasks yet", description: "Completed, failed and cancelled tasks are listed here." })}
        </Card>
      </div>
      <aside className="min-w-0 space-y-5">
        <SystemSummary />
        <ActivityFeed />
      </aside>
    </div>
  );
}
