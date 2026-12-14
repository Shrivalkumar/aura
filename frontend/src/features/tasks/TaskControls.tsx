import { useState } from "react";
import { Pause, Play, Square, Trash2 } from "lucide-react";
import { useNavigate } from "react-router";
import type { Task } from "../../types/api";
import { TERMINAL_TASK_STATUSES } from "../../types/api";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Modal";
import { ErrorState } from "../../components/States";
import { useDeleteTask, useTaskControl } from "../../hooks/useApi";

export function TaskControls({ task }: { task: Task }) {
  const ctl = useTaskControl();
  const del = useDeleteTask();
  const navigate = useNavigate();
  const [confirm, setConfirm] = useState<"cancel" | "delete" | null>(null);
  const s = task.status;
  const terminal = TERMINAL_TASK_STATUSES.includes(s);
  const canPause = s === "running" || s === "planning" || s === "waiting_approval";
  const canResume = s === "paused" || s === "interrupted";
  const busy = ctl.isPending ? ctl.variables?.action : null;

  return (
    <div className="flex flex-col items-end gap-2">
      <div className="flex items-center gap-2">
        {canPause && (
          <Button size="sm" icon={<Pause className="size-3.5" />} loading={busy === "pause"} onClick={() => ctl.mutate({ id: task.id, action: "pause" })}>
            Pause
          </Button>
        )}
        {canResume && (
          <Button size="sm" variant="primary" icon={<Play className="size-3.5" />} loading={busy === "resume"} onClick={() => ctl.mutate({ id: task.id, action: "resume" })}>
            {s === "interrupted" ? "Resume from checkpoint" : "Resume"}
          </Button>
        )}
        {!terminal && (
          <Button size="sm" variant="danger" icon={<Square className="size-3.5" />} loading={busy === "cancel"} onClick={() => setConfirm("cancel")}>
            Cancel
          </Button>
        )}
        {terminal && (
          <Button size="sm" variant="ghost" icon={<Trash2 className="size-3.5" />} onClick={() => setConfirm("delete")}>
            Delete
          </Button>
        )}
      </div>
      {ctl.error || del.error ? <ErrorState compact error={ctl.error ?? del.error} /> : null}
      <ConfirmDialog
        open={confirm === "cancel"}
        title="Cancel this task?"
        message="The agent stops after the current action. Completed steps are not rolled back."
        confirmLabel="Cancel task"
        danger
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          setConfirm(null);
          ctl.mutate({ id: task.id, action: "cancel" });
        }}
      />
      <ConfirmDialog
        open={confirm === "delete"}
        title="Delete this task?"
        message="The task, its steps and checkpoints are removed permanently. Audit log entries are kept."
        confirmLabel="Delete task"
        danger
        loading={del.isPending}
        onCancel={() => setConfirm(null)}
        onConfirm={() =>
          del.mutate(task.id, {
            onSuccess: () => navigate("/"),
            onSettled: () => setConfirm(null),
          })
        }
      />
    </div>
  );
}
