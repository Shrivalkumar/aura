import { useState } from "react";
import { Link } from "react-router";
import { Check, X } from "lucide-react";
import type { Approval } from "../../types/api";
import { Button } from "../../components/Button";
import { PermissionBadge } from "../../components/Badge";
import { JsonView } from "../../components/JsonView";
import { RelativeTime } from "../../components/RelativeTime";
import { ErrorState } from "../../components/States";
import { useDecideApproval } from "../../hooks/useApi";
import { arr, shortId } from "../../lib/safe";
import { cn } from "../../lib/cn";

/** A pending approval with Approve / Deny and an optional note. */
export function ApprovalCard({
  approval,
  compact,
  onDecided,
  className,
}: {
  approval: Approval;
  compact?: boolean;
  onDecided?: (approved: boolean) => void;
  className?: string;
}) {
  const [note, setNote] = useState("");
  const decide = useDecideApproval();
  const perms = arr<string>(approval.permissions);
  const sensitive = perms.some((p) => String(p).toUpperCase() === "SENSITIVE");
  const noteId = `note-${approval.id}`;

  const submit = (approved: boolean) => {
    decide.mutate(
      { id: approval.id, approved, note: note.trim() || undefined },
      { onSuccess: () => onDecided?.(approved) },
    );
  };

  return (
    <article
      aria-label={`Approval request for ${approval.tool ?? "unknown tool"}`}
      className={cn(
        "rounded-lg border bg-surface",
        sensitive ? "border-danger/50" : "border-warn/40",
        className,
      )}
    >
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2">
        <span className="font-mono text-[12px] font-semibold text-fg">{approval.tool || "unknown tool"}</span>
        {perms.map((p) => (
          <PermissionBadge key={p} permission={p} />
        ))}
        <span className="ml-auto text-[11px] text-subtle">
          <RelativeTime ts={approval.created_at} />
        </span>
      </div>
      <div className="space-y-2.5 px-3 py-2.5">
        {approval.reason && <p className="text-xs text-fg">{approval.reason}</p>}
        <div className="flex flex-wrap gap-3 text-[11px] text-muted">
          {approval.task_id && (
            <span>
              task{" "}
              <Link className="font-mono text-accent hover:underline" to={`/tasks/${approval.task_id}`}>
                {shortId(approval.task_id)}
              </Link>
            </span>
          )}
          {approval.step_id && <span>step <span className="font-mono">{shortId(approval.step_id)}</span></span>}
        </div>
        <JsonView value={approval.args ?? {}} label="Arguments" collapsible defaultOpen={!compact} maxHeight={compact ? 140 : 260} />
        <div>
          <label htmlFor={noteId} className="sr-only">
            Decision note
          </label>
          <input
            id={noteId}
            className="field text-xs"
            placeholder="Note (optional)"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </div>
        {decide.error ? <ErrorState compact error={decide.error} /> : null}
        <div className="flex gap-2">
          <Button
            size="sm"
            variant="ok"
            icon={<Check className="size-3.5" />}
            loading={decide.isPending && decide.variables?.approved === true}
            disabled={decide.isPending}
            onClick={() => submit(true)}
          >
            Approve
          </Button>
          <Button
            size="sm"
            variant="danger"
            icon={<X className="size-3.5" />}
            loading={decide.isPending && decide.variables?.approved === false}
            disabled={decide.isPending}
            onClick={() => submit(false)}
          >
            Deny
          </Button>
        </div>
      </div>
    </article>
  );
}
