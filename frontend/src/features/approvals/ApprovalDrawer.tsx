import { useEffect } from "react";
import { X } from "lucide-react";
import { usePendingApprovals } from "../../hooks/useApi";
import { ApprovalCard } from "./ApprovalCard";
import { EmptyState, ErrorState, LoadingState } from "../../components/States";
import { arr } from "../../lib/safe";
import type { Approval } from "../../types/api";

export function ApprovalDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const q = usePendingApprovals();
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  const items = arr<Approval>(q.data);
  return (
    <div className="fixed inset-0 z-40" onMouseDown={onClose}>
      <aside
        role="dialog"
        aria-label="Pending approvals"
        onMouseDown={(e) => e.stopPropagation()}
        className="absolute top-0 right-0 flex h-full w-[420px] flex-col border-l border-line-strong bg-bg shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-line px-4 py-3">
          <h2 className="text-[13px] font-semibold">Pending approvals</h2>
          <button type="button" aria-label="Close" onClick={onClose} className="text-muted hover:text-fg" autoFocus>
            <X className="size-4" />
          </button>
        </div>
        <div className="flex-1 space-y-3 overflow-y-auto p-4">
          {q.isLoading ? (
            <LoadingState />
          ) : q.error && !q.data ? (
            <ErrorState error={q.error} onRetry={() => void q.refetch()} />
          ) : items.length === 0 ? (
            <EmptyState title="No pending approvals" description="Actions that need a human decision will appear here." />
          ) : (
            items.map((a) => <ApprovalCard key={a.id} approval={a} />)
          )}
        </div>
      </aside>
    </div>
  );
}
