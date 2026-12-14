import { ShieldAlert, X } from "lucide-react";
import { useEvents } from "../events/EventProvider";
import { ApprovalCard } from "./ApprovalCard";

/** Global toast stack: appears anywhere in the app when approval.requested arrives. */
export function ApprovalToaster() {
  const { incomingApprovals, dismissApproval } = useEvents();
  const visible = incomingApprovals.filter((a) => (a.status ?? "pending") === "pending").slice(-3);
  if (visible.length === 0) return null;
  return (
    <div className="fixed right-4 bottom-4 z-40 flex w-[380px] flex-col gap-2" aria-live="assertive" aria-label="Approval requests">
      {visible.map((a) => (
        <div key={a.id} className="toast-in rounded-lg shadow-2xl">
          <div className="flex items-center justify-between rounded-t-lg border border-b-0 border-warn/40 bg-warn-soft px-3 py-1.5 text-[11px] font-medium text-warn">
            <span className="inline-flex items-center gap-1.5">
              <ShieldAlert className="size-3.5" aria-hidden /> Approval needed
            </span>
            <button type="button" aria-label="Dismiss" onClick={() => dismissApproval(a.id)} className="hover:text-fg">
              <X className="size-3.5" />
            </button>
          </div>
          <ApprovalCard approval={a} compact className="rounded-t-none" onDecided={() => dismissApproval(a.id)} />
        </div>
      ))}
    </div>
  );
}
