import { useMemo, useState } from "react";
import { Link } from "react-router";
import { Octagon, RotateCcw, ShieldCheck, ShieldOff } from "lucide-react";
import { PageHeader } from "../components/PageHeader";
import { Card, CardBody, CardHeader } from "../components/Card";
import { Badge, PermissionBadge, StatusPill, statusTone } from "../components/Badge";
import { Button } from "../components/Button";
import { ConfirmDialog } from "../components/Modal";
import { JsonView } from "../components/JsonView";
import { EmptyState, ErrorState, LoadingState } from "../components/States";
import { RelativeTime } from "../components/RelativeTime";
import { Table, TBody, TD, TH, THead, TR } from "../components/Table";
import { Tabs } from "../components/Tabs";
import { ApprovalCard } from "../features/approvals/ApprovalCard";
import { useApprovals, useAudit, useEmergencyStop, usePendingApprovals, useRelease, useSafety } from "../hooks/useApi";
import { arr, shortId } from "../lib/safe";
import type { Approval, AuditEntry, PermissionLevel } from "../types/api";
import { cn } from "../lib/cn";

function EmergencyPanel() {
  const safety = useSafety();
  const stop = useEmergencyStop();
  const release = useRelease();
  const [reason, setReason] = useState("");
  const [confirmRelease, setConfirmRelease] = useState(false);
  const ks = safety.data?.killswitch;
  const engaged = ks?.engaged === true;

  return (
    <Card className={cn(engaged && "border-danger/60")}>
      <CardBody className="flex flex-wrap items-center gap-4">
        <div className={cn("grid size-10 place-items-center rounded-full", engaged ? "bg-danger text-white" : "bg-ok-soft text-ok")}>
          {engaged ? <Octagon className="size-5" aria-hidden /> : <ShieldCheck className="size-5" aria-hidden />}
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-[13px] font-semibold">
            {safety.isLoading ? "Checking emergency stop…" : !safety.data ? "Emergency stop status unknown" : engaged ? "Emergency stop engaged" : "Agent is allowed to act"}
          </p>
          <p className="text-xs text-muted">
            {engaged ? (
              <>
                {ks?.reason ? `Reason: ${ks.reason}. ` : ""}
                {ks?.since && (
                  <>
                    Since <RelativeTime ts={ks.since} />.
                  </>
                )}{" "}
                No tool calls are executed until it is released.
              </>
            ) : (
              "Stopping halts all agent activity immediately and cancels running tasks."
            )}
          </p>
          {stop.data && arr(stop.data.cancelled_tasks).length > 0 && (
            <p className="mt-1 text-[11px] text-muted">
              Cancelled:{" "}
              {arr<string>(stop.data.cancelled_tasks).map((id) => (
                <Link key={id} to={`/tasks/${id}`} className="mr-1.5 font-mono text-accent hover:underline">
                  {shortId(id)}
                </Link>
              ))}
            </p>
          )}
        </div>
        {engaged ? (
          <Button icon={<RotateCcw className="size-3.5" />} onClick={() => setConfirmRelease(true)}>
            Release
          </Button>
        ) : (
          <div className="flex items-center gap-2">
            <label htmlFor="stop-reason" className="sr-only">
              Reason for emergency stop
            </label>
            <input id="stop-reason" className="field h-8 w-64 text-xs" placeholder="Reason (optional)" value={reason} onChange={(e) => setReason(e.target.value)} />
            <Button variant="danger" icon={<Octagon className="size-3.5" />} loading={stop.isPending} onClick={() => stop.mutate(reason.trim() || undefined)}>
              Emergency stop
            </Button>
          </div>
        )}
        {(stop.error || release.error || (safety.error && !safety.data)) && (
          <ErrorState compact className="w-full" error={stop.error ?? release.error ?? safety.error} />
        )}
      </CardBody>
      <ConfirmDialog
        open={confirmRelease}
        title="Release emergency stop?"
        message="The agent will be allowed to execute actions again."
        confirmLabel="Release"
        loading={release.isPending}
        onCancel={() => setConfirmRelease(false)}
        onConfirm={() => release.mutate(undefined, { onSettled: () => setConfirmRelease(false) })}
      />
    </Card>
  );
}

function ListBlock({ title, items, empty, mono = true }: { title: string; items: string[]; empty: string; mono?: boolean }) {
  return (
    <div>
      <p className="mb-1.5 text-xs text-muted">
        {title} <span className="font-mono text-subtle">({items.length})</span>
      </p>
      {items.length === 0 ? (
        <p className="text-xs text-subtle">{empty}</p>
      ) : (
        <div className="flex max-h-40 flex-wrap gap-1 overflow-y-auto">
          {items.map((x) => (
            <span key={x} className={cn("rounded border border-line bg-sunken px-1.5 py-0.5 text-[11px] text-fg", mono && "font-mono")}>
              {x}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

function PolicyCard() {
  const safety = useSafety();
  const s = safety.data;
  return (
    <Card>
      <CardHeader title="Policy" description="Read-only. Configured in the backend environment." />
      {safety.isLoading ? (
        <LoadingState />
      ) : !s ? (
        <ErrorState error={safety.error} onRetry={() => void safety.refetch()} />
      ) : (
        <>
          <Table>
            <THead>
              <tr>
                <TH>Permission level</TH>
                <TH>Description</TH>
                <TH>Approval</TH>
              </tr>
            </THead>
            <TBody>
              {arr<PermissionLevel>(s.permission_levels).map((l) => (
                <TR key={l.level}>
                  <TD>
                    <PermissionBadge permission={l.level} />
                  </TD>
                  <TD className="text-muted">{l.description}</TD>
                  <TD>{l.auto_approved ? <Badge tone="ok">auto-approved</Badge> : <Badge tone="warn">human approval</Badge>}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
          <div className="space-y-4 border-t border-line p-4">
            <div className="flex items-center gap-2 text-xs">
              {s.sandboxed ? <ShieldCheck className="size-4 text-ok" aria-hidden /> : <ShieldOff className="size-4 text-warn" aria-hidden />}
              <span className={s.sandboxed ? "text-ok" : "text-warn"}>{s.sandboxed ? "Commands run sandboxed" : "Commands are not sandboxed"}</span>
            </div>
            <ListBlock title="Workspace directories" items={arr<string>(s.workspace_dirs)} empty="No workspace directories: filesystem tools have no access." />
            <ListBlock title="Command allowlist" items={arr<string>(s.command_allowlist)} empty="No commands are allowed." />
            <ListBlock title="Blocked browser domains" items={arr<string>(s.browser_blocked_domains)} empty="No domains are blocked." />
          </div>
        </>
      )}
    </Card>
  );
}

type ApprovalTab = "pending" | "approved" | "denied" | "expired";

function ApprovalsCard() {
  const [tab, setTab] = useState<ApprovalTab>("pending");
  const pending = usePendingApprovals();
  const history = useApprovals(tab === "pending" ? "" : tab);
  const q = tab === "pending" ? pending : history;
  const items = arr<Approval>(q.data);
  return (
    <Card>
      <Tabs<ApprovalTab>
        ariaLabel="Approvals"
        className="px-2"
        value={tab}
        onChange={setTab}
        items={[
          { key: "pending", label: "Pending approvals", count: arr(pending.data).length },
          { key: "approved", label: "Approved" },
          { key: "denied", label: "Denied" },
          { key: "expired", label: "Expired" },
        ]}
      />
      <div role="tabpanel" className="p-4">
        {q.isLoading ? (
          <LoadingState />
        ) : q.error && !q.data ? (
          <ErrorState error={q.error} onRetry={() => void q.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState title={tab === "pending" ? "Nothing waiting for you" : `No ${tab} approvals`} description={tab === "pending" ? "Write, execute, external and sensitive actions that need a decision appear here." : undefined} />
        ) : tab === "pending" ? (
          <div className="grid gap-3 xl:grid-cols-2">
            {items.map((a) => (
              <ApprovalCard key={a.id} approval={a} />
            ))}
          </div>
        ) : (
          <div className="-m-4">
            <Table>
              <THead>
                <tr>
                  <TH>Requested</TH>
                  <TH>Tool</TH>
                  <TH>Permissions</TH>
                  <TH>Status</TH>
                  <TH>Decided by</TH>
                  <TH>Note</TH>
                  <TH>Task</TH>
                </tr>
              </THead>
              <TBody>
                {items
                  .filter((a) => tab === a.status || !a.status)
                  .map((a) => (
                    <TR key={a.id}>
                      <TD className="text-muted">
                        <RelativeTime ts={a.created_at} />
                      </TD>
                      <TD className="font-mono text-fg">{a.tool}</TD>
                      <TD>
                        <div className="flex gap-1">
                          {arr<string>(a.permissions).map((p) => (
                            <PermissionBadge key={p} permission={p} />
                          ))}
                        </div>
                      </TD>
                      <TD>
                        <StatusPill status={a.status} />
                      </TD>
                      <TD className="text-muted">
                        {a.decided_by ?? "—"} {a.decided_at && <RelativeTime ts={a.decided_at} className="text-subtle" />}
                      </TD>
                      <TD className="max-w-[240px] truncate text-muted" title={a.decision_note ?? undefined}>
                        {a.decision_note || "—"}
                      </TD>
                      <TD>
                        {a.task_id ? (
                          <Link to={`/tasks/${a.task_id}`} className="font-mono text-accent hover:underline">
                            {shortId(a.task_id)}
                          </Link>
                        ) : (
                          "—"
                        )}
                      </TD>
                    </TR>
                  ))}
              </TBody>
            </Table>
          </div>
        )}
      </div>
    </Card>
  );
}

function AuditCard() {
  const [taskId, setTaskId] = useState("");
  const [limit, setLimit] = useState(100);
  const [eventFilter, setEventFilter] = useState("");
  const [decision, setDecision] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);
  const audit = useAudit({ task_id: taskId.trim() || undefined, limit });
  const all = arr<AuditEntry>(audit.data);
  const decisions = useMemo(() => Array.from(new Set(all.map((e) => e.decision).filter(Boolean))) as string[], [all]);
  const rows = all.filter(
    (e) =>
      (!eventFilter || `${e.event} ${e.tool ?? ""}`.toLowerCase().includes(eventFilter.toLowerCase())) &&
      (!decision || e.decision === decision),
  );
  return (
    <Card>
      <CardHeader title="Audit log" description="Every policy decision and tool execution, as recorded by the executor." />
      <div className="flex flex-wrap items-end gap-2 border-b border-line px-4 py-2">
        <div>
          <label htmlFor="audit-task" className="label">
            Task ID
          </label>
          <input id="audit-task" className="field h-7 w-56 font-mono text-xs" value={taskId} onChange={(e) => setTaskId(e.target.value)} placeholder="any" />
        </div>
        <div>
          <label htmlFor="audit-event" className="label">
            Event / tool contains
          </label>
          <input id="audit-event" className="field h-7 w-48 text-xs" value={eventFilter} onChange={(e) => setEventFilter(e.target.value)} />
        </div>
        <div>
          <label htmlFor="audit-decision" className="label">
            Decision
          </label>
          <select id="audit-decision" className="field h-7 w-36 py-0 text-xs" value={decision} onChange={(e) => setDecision(e.target.value)}>
            <option value="">any</option>
            {decisions.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="audit-limit" className="label">
            Limit
          </label>
          <select id="audit-limit" className="field h-7 w-24 py-0 text-xs" value={limit} onChange={(e) => setLimit(Number(e.target.value))}>
            {[50, 100, 250, 500].map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </div>
        <span className="ml-auto text-[11px] text-subtle">
          {rows.length} of {all.length} shown
        </span>
      </div>
      {audit.isLoading ? (
        <LoadingState />
      ) : audit.error && !audit.data ? (
        <ErrorState error={audit.error} onRetry={() => void audit.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title="No audit entries" description={all.length ? "No entries match the filters." : "Entries appear once the agent takes actions."} />
      ) : (
        <Table>
          <THead>
            <tr>
              <TH>Time</TH>
              <TH>Event</TH>
              <TH>Tool</TH>
              <TH>Decision</TH>
              <TH>Task</TH>
              <TH>Detail</TH>
            </tr>
          </THead>
          <TBody>
            {rows.map((e) => (
              <TR key={e.id}>
                <TD className="whitespace-nowrap text-muted">
                  <RelativeTime ts={e.ts} />
                </TD>
                <TD className="font-mono text-fg">{e.event}</TD>
                <TD className="font-mono text-muted">{e.tool ?? "—"}</TD>
                <TD>{e.decision ? <Badge tone={statusTone(e.decision)} mono>{e.decision}</Badge> : <span className="text-subtle">—</span>}</TD>
                <TD>
                  {e.task_id ? (
                    <Link to={`/tasks/${e.task_id}`} className="font-mono text-accent hover:underline">
                      {shortId(e.task_id)}
                    </Link>
                  ) : (
                    "—"
                  )}
                </TD>
                <TD className="w-[40%]">
                  {e.detail && Object.keys(e.detail).length > 0 ? (
                    expanded === e.id ? (
                      <div>
                        <JsonView value={e.detail} maxHeight={220} />
                        <button type="button" className="mt-1 text-[11px] text-muted hover:text-fg" onClick={() => setExpanded(null)}>
                          collapse
                        </button>
                      </div>
                    ) : (
                      <button type="button" className="block max-w-full truncate text-left font-mono text-[11px] text-muted hover:text-fg" onClick={() => setExpanded(e.id)}>
                        {JSON.stringify(e.detail)}
                      </button>
                    )
                  ) : (
                    <span className="text-subtle">—</span>
                  )}
                </TD>
              </TR>
            ))}
          </TBody>
        </Table>
      )}
    </Card>
  );
}

export function SafetyPage() {
  return (
    <div className="space-y-5">
      <PageHeader title="Safety center" description="Emergency stop, approvals, policy and the audit trail." />
      <EmergencyPanel />
      <div className="grid gap-5 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <ApprovalsCard />
        <PolicyCard />
      </div>
      <AuditCard />
    </div>
  );
}
